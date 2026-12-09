"""Keep test-generated temporary files inside this project on Windows as well."""
from pathlib import Path
from email.message import Message
from io import BytesIO
import importlib.util
import json
import os
import tempfile
from types import SimpleNamespace

import pytest
import requests


def pytest_configure(config):
    root = Path(__file__).resolve().parents[1]
    run = Path(os.environ.get('SCRIPT_TOOLBOX_TEST_RUN_DIR', root / 'work' / 'python-temp')).resolve()
    temp = (run / 'temp').resolve()
    if not temp.is_relative_to((root / 'work').resolve()):
        raise RuntimeError("Test temporary directory must stay within the project")
    temp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(temp)


@pytest.fixture
def mock_comfy_http(monkeypatch):
    """Execute the deterministic HTTP handler in memory through requests.

    Keep multipart upload, transport/error handling and graph/result processing
    active, without opening a listening socket or permitting a model request.
    """
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location('test_comfy_handler', root / 'scripts' / 'mock-creation-server.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []

    class Handler(module.Handler):
        def __init__(self, prepared):
            self.path = prepared.path_url
            self.headers = Message()
            for key, value in prepared.headers.items():
                self.headers[key] = str(value)
            raw = prepared.body or b''
            self.rfile = BytesIO(raw.encode() if isinstance(raw, str) else raw)
            self.server = SimpleNamespace(server_port=17659)

        def reply(self, value, status=200):
            self.media(json.dumps(value).encode(), 'application/json', status)

        def media(self, value, mime, status=200):
            self.result = requests.Response()
            self.result.status_code = status
            self.result.headers['Content-Type'] = mime
            self.result._content = value
            self.result._content_consumed = True

    def request(session, method, url, **kwargs):
        prepared = requests.Request(method, url, headers=kwargs.get('headers'), json=kwargs.get('json'), data=kwargs.get('data'), files=kwargs.get('files'), params=kwargs.get('params')).prepare()
        calls.append((method, prepared.path_url))
        handler = Handler(prepared)
        getattr(handler, 'do_' + method)()
        handler.result.url = url
        return handler.result

    monkeypatch.setattr(requests.Session, 'request', request)
    module.calls = calls
    return module
