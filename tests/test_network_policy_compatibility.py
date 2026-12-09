"""Existing product flows through real Requests preparation and policy hooks.

Only HTTPAdapter.send is simulated: credentials, protocol serialization
and file handling execute normally, without sockets.
"""
from io import BytesIO
import json
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
import requests

from src import network_policy as policy
from src.apps.playground.connections import ConnectionStore
from src.apps.playground.transport import Transport
from src.apps.providers.runtime import ProviderModel
from src.apps.providers.service import ProviderForm, ProviderService
from .test_network_policy import isolated, choose


@pytest.fixture
def boundary(monkeypatch):
    state = SimpleNamespace(calls=[], reply=None)

    class Raw(BytesIO):
        def read(self, size=-1, decode_content=False):
            return super().read(-1 if size is None else size)

    def send(adapter, request, **kwargs):
        state.calls.append((request, kwargs))
        status, content, mime = state.reply(request)
        response = requests.Response()
        response.request, response.url, response.status_code = request, request.url, status
        response.raw = Raw(content)
        response.headers['Content-Type'] = mime
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, 'send', send)
    # Restore the intentional process-wide hooks when the test finishes.
    monkeypatch.setattr(requests.sessions.Session, 'send', requests.sessions.Session.send)
    import websocket
    monkeypatch.setattr(websocket.WebSocket, 'connect', websocket.WebSocket.connect)
    policy.install_network_policy()
    return state


def json_reply(value, status=200):
    return status, json.dumps(value).encode(), 'application/json'


def connection(tmp_path, protocol='openai_chat', **values):
    service = ProviderService(ConnectionStore(tmp_path / 'connections.json'))
    form = ProviderForm(name='synthetic provider', base_url='https://provider.example.test',
                        request_format=protocol, model='sample-model', api_key='synthetic-key',
                        supports_images=False, **values)
    return service, form, service.resolve(form)[0]


@pytest.mark.parametrize('direct', [True, False])
@pytest.mark.parametrize('protocol', ['openai_chat', 'codex_responses', 'gemini', 'claude'])
def test_model_discovery_and_four_text_protocols_keep_authentication_and_payload(tmp_path, boundary, protocol, direct):
    choose(direct)
    service, form, _ = connection(tmp_path, protocol, network='proxy', proxy_url='http://obsolete.invalid:18888')
    def reply(request):
        if request.method == 'GET':
            return json_reply({'data': [{'id': 'sample-model'}], 'models': [{'name': 'models/sample-model'}]})
        path = urlsplit(request.url).path
        if path.endswith('/responses'):
            return json_reply({'output_text': 'OK', 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': 'OK'}]}]})
        if ':streamGenerateContent' in path:
            return json_reply({'candidates': [{'content': {'parts': [{'text': 'OK'}]}}]})
        if path.endswith('/messages'):
            return json_reply({'content': [{'type': 'text', 'text': 'OK'}]})
        return json_reply({'choices': [{'message': {'role': 'assistant', 'content': 'OK'}, 'finish_reason': 'stop'}]})
    boundary.reply = reply
    assert service.models(form)['models'][0]['id'] == 'sample-model'
    assert service.test(form)['response'] == 'OK'
    assert len(boundary.calls) == 2
    for request, options in boundary.calls:
        assert bool(options['proxies']) is (not direct)
        assert 'Proxy-Authorization' not in request.headers
        if protocol == 'gemini':
            assert request.headers['x-goog-api-key'] == 'synthetic-key'
        elif protocol == 'claude':
            assert request.headers['x-api-key'] == 'synthetic-key'
        else:
            assert request.headers['Authorization'] == 'Bearer synthetic-key'
    body = json.loads(boundary.calls[-1][0].body)
    assert body.get('messages') or body.get('input') or body.get('contents')


@pytest.mark.parametrize('direct', [True, False])
def test_generation_and_cdn_download_keep_provider_auth_separate(tmp_path, boundary, direct):
    choose(direct)
    boundary.reply = lambda request: json_reply({'data': [{'url': 'https://cdn.example.test/result.png'}]}) \
        if request.method == 'POST' else (200, b'synthetic-image', 'image/png')
    http = Transport({'base_url': 'https://provider.example.test', 'api_key': 'synthetic-key', 'network': 'direct'})
    try:
        result = http.json('POST', '/images/generations', json={'prompt': 'synthetic', 'size': '1024x1024'})
        target = tmp_path / 'download.png'
        http.download(result['data'][0]['url'], target)
    finally:
        http.close()
    assert target.read_bytes() == b'synthetic-image' and not target.with_suffix('.png.part').exists()
    submit, download = boundary.calls
    assert submit[0].headers['Authorization'] == 'Bearer synthetic-key'
    assert json.loads(submit[0].body)['size'] == '1024x1024'
    assert 'Authorization' not in download[0].headers and 'Proxy-Authorization' not in download[0].headers
    assert all(bool(options['proxies']) is (not direct) for _, options in boundary.calls)


@pytest.mark.parametrize('direct', [True, False])
def test_transport_failure_never_resubmits_generation(tmp_path, boundary, direct):
    choose(direct)
    def timeout(_):
        raise requests.Timeout('synthetic timeout')
    boundary.reply = timeout
    http = Transport({'base_url': 'https://provider.example.test', 'api_key': 'synthetic-key'})
    try:
        with pytest.raises(ValueError, match='超时'):
            http.json('POST', '/images/generations', json={'prompt': 'synthetic'})
    finally:
        http.close()
    assert len(boundary.calls) == 1
