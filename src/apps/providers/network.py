"""Host-scoped network bridge for online provider protocols."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import http.client
import socket
import sys
import urllib.error
import urllib.request
import requests
from requests.adapters import HTTPAdapter
import urllib3.connection
import urllib3.connectionpool
import urllib3.poolmanager
from urllib3.exceptions import ConnectTimeoutError, NewConnectionError, ProtocolError, ReadTimeoutError, SSLError

from ..playground.transport import Transport
from ... import network_policy


_connection = ContextVar("script_toolbox_provider", default=None)
_response_observer = ContextVar("script_toolbox_provider_response_observer", default=None)
_request_observer = ContextVar("script_toolbox_provider_request_observer", default=None)
_cancel_event = ContextVar('script_toolbox_provider_cancel_event', default=None)
_pinned_hosts: ContextVar[dict[str, tuple[str, ...]] | None] = ContextVar(
    "script_toolbox_provider_pinned_hosts", default=None
)


@contextmanager
def pin_host(hostname: str, ips: tuple[str, ...]):
    normalized = hostname.rstrip(".").lower()
    existing = _pinned_hosts.get() or {}
    merged = {**existing, normalized: tuple(ips)}
    token = _pinned_hosts.set(merged)
    try:
        yield
    finally:
        _pinned_hosts.reset(token)


@contextmanager
def using(connection, response_observer=None, request_observer=None, cancel_event=None):
    token = _connection.set(connection)
    observer_token = _response_observer.set(response_observer)
    request_token = _request_observer.set(request_observer)
    cancel_token = _cancel_event.set(cancel_event)
    try:
        yield
    finally:
        _cancel_event.reset(cancel_token)
        _request_observer.reset(request_token)
        _response_observer.reset(observer_token)
        _connection.reset(token)


def _connect_pinned_ips(conn, ips: tuple[str, ...]) -> socket.socket:
    last_err = None
    for ip in ips:
        af = socket.AF_INET6 if ":" in ip else socket.AF_INET
        sock = None
        try:
            sock = socket.socket(af, socket.SOCK_STREAM)
            for opt in conn.socket_options or ():
                sock.setsockopt(*opt)
            if conn.timeout is not socket._GLOBAL_DEFAULT_TIMEOUT and conn.timeout is not None:
                sock.settimeout(conn.timeout)
            if conn.source_address:
                sock.bind(conn.source_address)
            sock.connect((ip, conn.port))
            sys.audit("http.client.connect", conn, conn.host, conn.port)
            return sock
        except OSError as error:
            last_err = error
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    if isinstance(last_err, TimeoutError):
        raise ConnectTimeoutError(
            conn, f"Connection to {conn.host} timed out. (connect timeout={conn.timeout})"
        ) from last_err
    raise NewConnectionError(conn, f"Failed to establish a new connection: {last_err}") from last_err


class _PinnedHostAdapter(HTTPAdapter):
    def __init__(self, *, pinned_hosts: dict[str, tuple[str, ...]], **kwargs):
        self._pinned_hosts = dict(pinned_hosts)
        super().__init__(**kwargs)

    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        super().init_poolmanager(connections, maxsize, block=block, **pool_kwargs)
        pinned_hosts = self._pinned_hosts

        class _PinnedHTTPConnection(urllib3.connection.HTTPConnection):
            def _new_conn(self):
                ips = pinned_hosts.get(self.host.rstrip(".").lower())
                if ips:
                    return _connect_pinned_ips(self, ips)
                return super()._new_conn()

        class _PinnedHTTPSConnection(urllib3.connection.HTTPSConnection):
            def _new_conn(self):
                ips = pinned_hosts.get(self.host.rstrip(".").lower())
                if ips:
                    return _connect_pinned_ips(self, ips)
                return super()._new_conn()

        class _PinnedHTTPPool(urllib3.connectionpool.HTTPConnectionPool):
            ConnectionCls = _PinnedHTTPConnection

        class _PinnedHTTPSPool(urllib3.connectionpool.HTTPSConnectionPool):
            ConnectionCls = _PinnedHTTPSConnection

        self.poolmanager.pool_classes_by_scheme = {"http": _PinnedHTTPPool, "https": _PinnedHTTPSPool}


class ProviderReadInterrupted(http.client.HTTPException):
    """An existing response ended early; never trigger a second request."""


class ProviderResponse:
    """Urllib-style response adapter for the provider runtime."""

    def __init__(self, response, session, cancel_event=None):
        self.response, self.session = response, session
        self.cancel_event = cancel_event
        self.headers, self.status = response.headers, response.status_code
        self.response.raw.decode_content = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def __iter__(self):
        return iter(self.readline, b'')

    def read(self, size=-1):
        return self._read(self.response.raw.read, None if size is None or size < 0 else size, decode_content=True)

    def readline(self, size=-1):
        return self._read(self.response.raw.readline, size)

    @staticmethod
    def _read(reader, *args, **kwargs):
        try:
            return reader(*args, **kwargs)
        except ReadTimeoutError:
            raise TimeoutError('等待在线接口继续返回内容超时') from None
        except ProtocolError:
            raise ProviderReadInterrupted('接口响应在读取中途被断开，未取得完整数据') from None
        except SSLError:
            raise urllib.error.URLError('读取响应时TLS连接中断') from None

    def getcode(self):
        return self.status

    def geturl(self):
        return self.response.url

    def close(self):
        if self.cancel_event is not None and self.cancel_event.is_set():
            # Wake a blocked reader before urllib3.close takes its read lock.
            connection = getattr(self.response.raw, '_connection', None)
            sock = getattr(connection, 'sock', None)
            if sock is None:
                fp = getattr(getattr(self.response.raw, '_fp', None), 'fp', None)
                sock = getattr(getattr(fp, 'raw', None), '_sock', None)
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        try:
            self.response.close()
        finally:
            self.session.close()


class ObservedResponse:
    """Observe a whole reply without changing bytes or reading the socket twice."""

    def __init__(self, response, observer):
        self.response, self.observer = response, observer

    def __getattr__(self, name):
        return getattr(self.response, name)

    def __enter__(self):
        self.response.__enter__()
        return self

    def __exit__(self, *args):
        return self.response.__exit__(*args)

    def __iter__(self):
        return iter(self.readline, b'')

    def _observe(self, result):
        try:
            self.observer(result)
        except Exception:
            pass

    def readline(self, size=-1):
        raw = self.response.readline(size)
        # Observe counters and finish reasons in the same SSE line the runtime
        # consumes. Do not retain or emit content/reasoning or read ahead.
        if raw.startswith(b'data:'):
            data = raw[5:].strip()
            if data and data != b'[DONE]':
                try:
                    self._observe(json.loads(data))
                except (ValueError, UnicodeError):
                    pass
        return raw

    def read(self, size=-1):
        raw = self.response.read(size)
        if size is None or size < 0:
            # This callback captures its request before the transport starts reading.
            # Never retain the body or allow diagnostics to replace a model reply.
            try:
                try:
                    result = json.loads(raw)
                except (ValueError, UnicodeError):
                    chunks = []
                    for line in raw.decode('utf-8').splitlines():
                        if line.startswith('data:'):
                            data = line[5:].strip()
                            if data and data != '[DONE]':
                                chunks.append(json.loads(data))
                    result = chunks
                self._observe(result)
            except Exception:
                pass
        return raw


def request_limits(request):
    """Extract only the numeric output limit; never forward prompts or headers."""
    if request.get_method() != 'POST' or not request.data:
        return None
    payload = json.loads(request.data)
    if not isinstance(payload, dict):
        return None
    generation = payload.get('generationConfig')
    candidates = [(key, payload.get(key)) for key in ('max_completion_tokens', 'max_tokens', 'max_output_tokens')]
    if isinstance(generation, dict):
        candidates.append(('generationConfig.maxOutputTokens', generation.get('maxOutputTokens')))
    for name, value in candidates:
        if type(value) is int and value > 0:
            return {'output_limit_parameter': name, 'max_output_tokens': value}
    return {'output_limit_parameter': None, 'max_output_tokens': None}


def scoped_open():
    connection = _connection.get()
    observer = _response_observer.get()
    request_observer = _request_observer.get()
    cancel_event = _cancel_event.get()
    pinned_hosts = _pinned_hosts.get()
    if connection is None:
        raise ValueError("供应商请求缺少本项目网络上下文")
    def perform(request, timeout=60, **kwargs):
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError('任务已取消')
        Transport._check_demo_url(request.full_url)
        if request_observer:
            try:
                limits = request_limits(request)
                if limits is not None:
                    request_observer(limits)
            except Exception:
                pass
        proxies = network_policy.proxies_for(request.full_url)
        session = requests.Session()
        # Use precisely the configured route. No .netrc credentials, implicit
        # proxy fallback, redirects, cookies shared with another supplier, or
        # retry of a possibly accepted generation POST.
        session.trust_env = False
        session.proxies.update(proxies)
        if not proxies and pinned_hosts:
            adapter = _PinnedHostAdapter(pinned_hosts=pinned_hosts, max_retries=0)
            session.mount('https://', adapter)
            session.mount('http://', adapter)
        else:
            session.mount('https://', HTTPAdapter(max_retries=0))
            session.mount('http://', HTTPAdapter(max_retries=0))
        try:
            response = session.request(
                request.get_method(), request.full_url, data=request.data,
                headers=dict(request.header_items()), stream=True,
                timeout=min(timeout, connection.get('timeout', 900)),
                allow_redirects=False,
            )
        except requests.Timeout:
            session.close()
            raise TimeoutError('等待在线接口响应超时') from None
        except requests.exceptions.SSLError:
            session.close()
            raise urllib.error.URLError('TLS连接失败，请核对网络或指定代理的证书配置') from None
        except requests.ConnectionError as error:
            session.close()
            if 'RemoteDisconnected' in str(error) or 'Remote end closed connection without response' in str(error):
                raise http.client.RemoteDisconnected('Remote end closed connection without response') from None
            raise urllib.error.URLError('连接在线接口失败，请核对当前直连或代理线路') from None
        except requests.RequestException:
            session.close()
            raise urllib.error.URLError('在线接口传输失败，未自动切换线路或重试') from None
        adapted = ProviderResponse(response, session, cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            adapted.close()
            raise RuntimeError('任务已取消')
        if response.status_code >= 300:
            raise urllib.error.HTTPError(request.full_url, response.status_code, '在线接口返回HTTP错误', response.headers, adapted)
        return ObservedResponse(adapted, observer) if observer else adapted
    return perform


def open(request, timeout=60, **kwargs):
    return scoped_open()(request, timeout=timeout, **kwargs)


def proxy_state():
    return {"note": network_policy.mode_note()}
