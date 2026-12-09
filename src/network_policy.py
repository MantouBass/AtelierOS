"""Application-wide API routing, independent of provider credentials.

Only application-level HTTP/WebSocket proxies are controlled here. OS routing,
VPNs and transparent TUN interception remain outside an HTTP client's control.
"""
from __future__ import annotations

import functools
import json
import os
from pathlib import Path
import threading
import urllib.request
from urllib.parse import unquote, urlsplit
import uuid

import requests

from .runtime import get_data_dir

_lock = threading.RLock()
_cache = {}
_read_error = '无法读取 API 全局网络设置；请到设置 → API供应商检查，未自动切换线路。'


def _path():
    return get_data_dir() / 'network.json'


def _read(path: Path):
    try:
        stat = path.stat()
    except FileNotFoundError:
        return {'direct': True, 'revision': 'default'}
    except OSError:
        raise ValueError(_read_error) from None
    stamp = (stat.st_mtime_ns, stat.st_size)
    cached = _cache.get(path)
    if cached and cached[0] == stamp:
        return dict(cached[1])
    try:
        if stat.st_size > 4096:
            raise ValueError()
        row = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(row, dict) or row.get('version') != 1 or type(row.get('direct')) is not bool \
                or not isinstance(row.get('revision'), str) or len(row['revision']) != 32:
            raise ValueError()
        value = {'direct': row['direct'], 'revision': row['revision']}
    except (OSError, ValueError, UnicodeError):
        raise ValueError(_read_error) from None
    _cache[path] = (stamp, value)
    return dict(value)


def settings():
    with _lock:
        row = _read(_path())
    return {**row, 'mode': 'direct' if row['direct'] else 'system'}


class NetworkConflict(ValueError):
    pass


def save_settings(direct: bool, revision: str):
    if type(direct) is not bool:
        raise ValueError('API 直连开关必须是布尔值')
    with _lock:
        path = _path()
        current = _read(path)
        if current['revision'] != revision:
            raise NetworkConflict('全局网络设置已在其他页面修改，请重新读取后再操作。')
        if current['direct'] == direct:
            return {**current, 'mode': 'direct' if direct else 'system'}
        row = {'version': 1, 'direct': direct, 'revision': uuid.uuid4().hex}
        temp = path.with_name('network-' + uuid.uuid4().hex + '.tmp')
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with temp.open('x', encoding='utf-8') as stream:
                json.dump(row, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        except OSError:
            raise ValueError('全局网络设置保存失败，原设置保留；请检查目录权限或磁盘空间。') from None
        finally:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
        _cache.pop(path, None)
        return {'direct': direct, 'revision': row['revision'], 'mode': 'direct' if direct else 'system'}


def is_direct():
    # Demo connections retain their existing local-only, no-proxy isolation.
    return os.getenv('SCRIPT_TOOLBOX_DEMO') == '1' or settings()['direct']


def mode_note():
    return '全局直连' if is_direct() else '跟随系统／环境代理'


def proxies_for(url: str):
    if is_direct():
        return {}
    proxies = urllib.request.getproxies()
    # Includes NO_PROXY and Windows system bypass rules; never turn a local
    # ComfyUI exclusion into a mandatory proxy hop.
    target = url.replace('wss://', 'https://', 1).replace('ws://', 'http://', 1)
    if requests.utils.should_bypass_proxies(target, no_proxy=proxies.get('no')):
        return {}
    return {key: value for key, value in proxies.items() if key in ('http', 'https', 'all') and value}


def websocket_options(url: str):
    target = url.replace('wss://', 'https://', 1).replace('ws://', 'http://', 1)
    proxy = requests.utils.select_proxy(target, proxies_for(url))
    if not proxy:
        # websocket-client discards http_no_proxy if proxy_host is empty.
        # Keep a nonempty local placeholder so its real resolver retains '*'
        # and bypasses ALL proxies; the placeholder is never resolved/used.
        return {'http_proxy_host': 'localhost', 'http_proxy_port': 80,
                'http_proxy_auth': None, 'http_no_proxy': ['*'], 'proxy_type': 'http'}
    parsed = urlsplit(proxy if '://' in proxy else 'http://' + proxy)
    return {'http_proxy_host': parsed.hostname, 'http_proxy_port': parsed.port or (443 if parsed.scheme == 'https' else 80),
            'http_proxy_auth': (unquote(parsed.username or ''), unquote(parsed.password or '')) if parsed.username else None,
            'http_no_proxy': [], 'proxy_type': parsed.scheme}


def install_network_policy():
    """Install once in the backend before SDKs start any work.

    Requests is also used inside legacy/DashScope SDKs. Enforcing at send keeps
    their existing sessions, timeouts and retry behavior, while applying the
    latest global choice to each new request (including redirects/downloads).
    No environment, registry, provider record or third-party file is modified.
    """
    with _lock:
        original = requests.sessions.Session.send
        if not getattr(original, '_script_toolbox_network_policy', False):
            @functools.wraps(original)
            def send(session, request, **kwargs):
                kwargs['proxies'] = proxies_for(request.url)
                # Requests rebuilds this header from the previous route during
                # redirects. Don't leak old proxy credentials to a bypassed host
                # or another proxy. HTTPAdapter supplies the chosen proxy's auth.
                request.headers.pop('Proxy-Authorization', None)
                return original(session, request, **kwargs)
            send._script_toolbox_network_policy = True
            requests.sessions.Session.send = send
        try:
            from websocket import WebSocket
        except ImportError:
            return
        connect = WebSocket.connect
        if not getattr(connect, '_script_toolbox_network_policy', False):
            @functools.wraps(connect)
            def websocket_connect(socket, url, **options):
                options.update(websocket_options(url))
                return connect(socket, url, **options)
            websocket_connect._script_toolbox_network_policy = True
            WebSocket.connect = websocket_connect


def httpx_client(**kwargs):
    """SDK client whose routing also changes without recreating cached clients."""
    import httpx

    class RoutingTransport(httpx.BaseTransport):
        def __init__(self):
            self.transports = {}
            self.lock = threading.Lock()

        def handle_request(self, request):
            proxy = requests.utils.select_proxy(str(request.url), proxies_for(str(request.url)))
            with self.lock:
                if proxy not in self.transports:
                    self.transports[proxy] = httpx.HTTPTransport(proxy=proxy, trust_env=False)
                transport = self.transports[proxy]
            return transport.handle_request(request)

        def close(self):
            with self.lock:
                transports, self.transports = list(self.transports.values()), {}
            for transport in transports:
                transport.close()

    return httpx.Client(transport=RoutingTransport(), trust_env=False, **kwargs)
