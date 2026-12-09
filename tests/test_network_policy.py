"""Global routing against synthetic settings and fake transport boundaries."""
import httpx
import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src import network_policy as policy


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv('SCRIPT_TOOLBOX_DATA_DIR', str(tmp_path / 'runtime'))
    monkeypatch.delenv('SCRIPT_TOOLBOX_DEMO', raising=False)
    monkeypatch.setattr(policy.urllib.request, 'getproxies', lambda: {
        'https': 'http://127.0.0.1:18999', 'http': 'http://127.0.0.1:18999', 'no': 'localhost,127.0.0.1'})
    # Keep Windows registry decisions outside this synthetic test.
    monkeypatch.setattr(policy.urllib.request, 'proxy_bypass', lambda host: host.split(':')[0] in ('localhost', '127.0.0.1'))
    monkeypatch.setattr(requests.utils, 'proxy_bypass', lambda host: host.split(':')[0] in ('localhost', '127.0.0.1'))


def choose(direct):
    return policy.save_settings(direct, policy.settings()['revision'])


def test_default_is_direct_without_writing_any_configuration():
    assert policy.settings() == {'direct': True, 'revision': 'default', 'mode': 'direct'}
    assert policy.proxies_for('https://provider.example.test') == {}
    assert not policy._path().exists()


def test_persists_global_choice_and_respects_system_proxy_exclusions():
    row = choose(False)
    policy._cache.clear()
    assert policy.settings() == row
    assert policy.proxies_for('https://provider.example.test') == {
        'https': 'http://127.0.0.1:18999', 'http': 'http://127.0.0.1:18999'}
    assert policy.proxies_for('http://127.0.0.1:8188/prompt') == {}
    assert policy.proxies_for('ws://localhost:8188/ws') == {}
    assert choose(True)['direct'] is True
    assert policy.proxies_for('https://provider.example.test') == {}


def test_save_rejects_stale_revision_and_disk_failure_preserves_choice(monkeypatch):
    row = choose(False)
    before = policy._path().read_bytes()
    with pytest.raises(policy.NetworkConflict):
        policy.save_settings(True, 'default')
    def fail(*args):
        raise OSError('synthetic disk full')
    monkeypatch.setattr(policy.os, 'replace', fail)
    with pytest.raises(ValueError, match='原设置保留'):
        policy.save_settings(True, row['revision'])
    assert policy._path().read_bytes() == before
    assert policy.settings() == row
    assert list(policy._path().parent.glob('*.tmp')) == []


@pytest.mark.parametrize('contents', ['[]', '{broken', '{"version":1,"direct":"false","revision":"x"}', '\ufffd'])
def test_corrupt_settings_block_routing_without_overwriting(contents):
    path = policy._path()
    path.parent.mkdir(parents=True)
    path.write_text(contents, encoding='utf-8')
    with pytest.raises(ValueError, match='未自动切换线路'):
        policy.proxies_for('https://provider.example.test')
    assert path.read_text(encoding='utf-8') == contents


def test_demo_remains_direct_even_if_global_setting_is_system(monkeypatch):
    choose(False)
    monkeypatch.setenv('SCRIPT_TOOLBOX_DEMO', '1')
    assert policy.proxies_for('http://127.0.0.1:17659') == {}
    assert policy.websocket_options('wss://provider.example.test')['http_no_proxy'] == ['*']


def test_system_without_a_proxy_does_not_restore_an_old_provider_proxy(monkeypatch):
    choose(False)
    monkeypatch.setattr(policy.urllib.request, 'getproxies', lambda: {})
    assert policy.proxies_for('https://provider.example.test') == {}
    assert policy.mode_note() == '跟随系统／环境代理'


def test_a_newly_imported_provider_automatically_inherits_the_global_choice(monkeypatch, tmp_path):
    from src.apps.playground.connections import ConnectionStore, ConnectionInput
    from src.apps.playground.transport import Transport
    choose(False)
    store = ConnectionStore(tmp_path / 'synthetic-connections.json')
    added = store.save(ConnectionInput(name='newly imported', kind='online', protocol='openai_images',
        base_url='https://new-provider.example.test', model='synthetic-model'))
    assert added['network'] == 'direct'  # Historical default must not win.
    seen = []
    def request(session, method, url, **kwargs):
        seen.append(kwargs['proxies'])
        raise requests.Timeout()
    monkeypatch.setattr(requests.Session, 'request', request)
    http = Transport(added)
    with pytest.raises(ValueError, match='超时'):
        http.request('GET', '/models')
    assert seen[0]['https'] == 'http://127.0.0.1:18999'
    choose(True)
    with pytest.raises(ValueError, match='超时'):
        http.request('GET', '/models')
    assert seen[1] == {}
    http.close()


def test_existing_requests_session_ignores_explicit_proxy_and_switches_live(monkeypatch):
    captured = []
    class Capture(requests.adapters.BaseAdapter):
        def send(self, request, **kwargs):
            captured.append((request.url, dict(kwargs['proxies'])))
            response = requests.Response()
            response.status_code, response.url, response._content = 200, request.url, b'{}'
            return response
        def close(self):
            pass
    # Register restorations before installing the intentional process policy.
    monkeypatch.setattr(requests.sessions.Session, 'send', requests.sessions.Session.send)
    import websocket
    monkeypatch.setattr(websocket.WebSocket, 'connect', websocket.WebSocket.connect)
    session = requests.Session()
    session.proxies = {'https': 'http://old-provider-proxy.example.test:8888'}
    session.mount('https://', Capture())
    policy.install_network_policy()
    wrapped = requests.sessions.Session.send
    policy.install_network_policy()
    assert requests.sessions.Session.send is wrapped
    session.get('https://provider.example.test/models', proxies={'https': 'http://another.invalid:8888'})
    choose(False)
    session.get('https://provider.example.test/models')
    choose(True)
    session.get('https://provider.example.test/models')
    assert [entry[1] for entry in captured] == [{}, {
        'https': 'http://127.0.0.1:18999', 'http': 'http://127.0.0.1:18999'}, {}]
    session.close()


def test_websocket_client_uses_network_policy(monkeypatch):
    import websocket
    captured = []
    monkeypatch.setattr(requests.sessions.Session, 'send', requests.sessions.Session.send)
    monkeypatch.setattr(websocket.WebSocket, 'connect', lambda self, url, **kw: captured.append(kw))
    policy.install_network_policy()
    socket = websocket.WebSocket()
    socket.connect('wss://provider.example.test', http_proxy_host='old.invalid')
    assert captured[-1]['http_no_proxy'] == ['*']
    assert captured[-1]['http_proxy_auth'] is None
    choose(False)
    socket.connect('wss://provider.example.test')
    assert captured[-1]['http_proxy_host'] == '127.0.0.1'
    assert captured[-1]['http_proxy_port'] == 18999


def test_cached_sdk_httpx_client_changes_route_without_recreation(monkeypatch):
    seen, closed = [], []
    class Capture(httpx.BaseTransport):
        def __init__(self, proxy=None, **kwargs):
            self.proxy = proxy
        def handle_request(self, request):
            seen.append(self.proxy)
            return httpx.Response(200, json={'ok': True}, request=request)
        def close(self):
            closed.append(self.proxy)
    monkeypatch.setattr(httpx, 'HTTPTransport', Capture)
    with policy.httpx_client() as client:
        assert client.get('https://provider.example.test/models').json() == {'ok': True}
        choose(False)
        client.get('https://provider.example.test/models')
        choose(True)
        client.get('https://provider.example.test/models')
    assert seen == [None, 'http://127.0.0.1:18999', None]
    assert set(closed) == {None, 'http://127.0.0.1:18999'}


@pytest.mark.parametrize('old_mode', ['direct', 'system', 'proxy'])
def test_managed_transports_override_old_provider_mode_and_do_not_retry(monkeypatch, old_mode):
    from src.apps.playground.transport import Transport
    from src.apps.providers import network
    from urllib.request import Request
    seen = []
    def fail(session, method, url, **kwargs):
        seen.append((dict(session.proxies), kwargs.get('proxies')))
        raise requests.Timeout()
    monkeypatch.setattr(requests.Session, 'request', fail)
    connection = {'base_url': 'https://provider.example.test', 'network': old_mode,
                  'proxy_url': 'http://old.invalid:8888', 'timeout': 30}
    http = Transport(connection)
    with pytest.raises(ValueError, match='超时'):
        http.request('POST', '/generate')
    assert seen == [({}, {})]
    choose(False)
    seen.clear()
    with network.using(connection):
        assert network.proxy_state()['note'] == '跟随系统／环境代理'
        with pytest.raises(TimeoutError):
            network.open(Request('https://provider.example.test/generate', data=b'{}'))
    assert len(seen) == 1
    assert seen[0][0] == {'https': 'http://127.0.0.1:18999', 'http': 'http://127.0.0.1:18999'}
    http.close()


def test_network_endpoint_roundtrip_validation_and_conflict():
    from src.apps.providers.api import router
    app = FastAPI()
    app.include_router(router, prefix='/providers')
    with TestClient(app) as client:
        response = client.get('/providers/network')
        assert response.headers['cache-control'] == 'no-store'
        row = response.json()
        assert row['direct'] is True
        assert client.put('/providers/network', json={'direct': 'false', 'revision': row['revision']}).status_code == 422
        response = client.put('/providers/network', json={'direct': False, 'revision': row['revision']})
        assert response.status_code == 200 and response.json()['direct'] is False
        assert client.get('/providers/network').json() == response.json()
        assert client.put('/providers/network', json={'direct': True, 'revision': row['revision']}).status_code == 409


@pytest.mark.parametrize('direct', [True, False])
def test_legacy_websocket_bypass_reaches_the_actual_library_resolver(monkeypatch, direct):
    from websocket import _http
    if not direct:
        choose(False)
    # Exercise websocket-client's real proxy_info, which used to discard the
    # no-proxy list when the proxy host was None. No DNS or socket is opened.
    monkeypatch.delenv('https_proxy', raising=False)
    monkeypatch.setenv('HTTPS_PROXY', 'http://environment-proxy.invalid:18888')
    monkeypatch.delenv('NO_PROXY', raising=False)
    monkeypatch.delenv('no_proxy', raising=False)
    resolved = []
    monkeypatch.setattr(_http.socket, 'getaddrinfo', lambda host, port, *args: resolved.append((host, port)) or ['synthetic'])
    url = 'wss://provider.example.test/speech' if direct else 'wss://localhost:8188/ws'
    options = policy.websocket_options(url)
    _, tunnel, auth = _http._get_addrinfo_list(
        'provider.example.test' if direct else 'localhost', 443 if direct else 8188,
        True, _http.proxy_info(**options))
    assert resolved == [('provider.example.test', 443) if direct else ('localhost', 8188)]
    assert tunnel is False and auth is None


def test_redirect_to_bypassed_host_does_not_forward_proxy_credentials(monkeypatch):
    choose(False)
    monkeypatch.setattr(policy.urllib.request, 'getproxies', lambda: {
        'http': 'http://proxy-user:proxy-password@127.0.0.1:18999', 'no': 'cdn.example.test'})
    captured = []
    class Capture(requests.adapters.BaseAdapter):
        def send(self, request, **kwargs):
            captured.append((request.url, dict(request.headers), kwargs['proxies']))
            response = requests.Response()
            response.request, response.url, response._content = request, request.url, b'complete'
            response.status_code = 302 if request.url.endswith('/start') else 200
            if response.status_code == 302:
                response.headers['Location'] = 'http://cdn.example.test/result'
            return response
        def close(self):
            pass
    monkeypatch.setattr(requests.sessions.Session, 'send', requests.sessions.Session.send)
    import websocket
    monkeypatch.setattr(websocket.WebSocket, 'connect', websocket.WebSocket.connect)
    policy.install_network_policy()
    with requests.Session() as session:
        session.trust_env = False
        session.mount('http://', Capture())
        assert session.get('http://provider.example.test/start').content == b'complete'
    assert len(captured) == 2 and captured[0][2]['http']
    assert captured[1][2] == {}
    assert 'Proxy-Authorization' not in captured[1][1]
