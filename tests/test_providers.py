"""Online and local provider protocols through a mocked HTTP transport."""
from io import BytesIO
import json
from urllib.parse import urlsplit

import pytest
import requests as http_requests

from src.apps.providers import text
from src.apps.providers.runtime import ProviderModel
from src.apps.providers.service import ProviderForm, ProviderService
from src.apps.playground.connections import ConnectionInput, ConnectionStore, generation_connection


LOCAL_PROTOCOLS = ("ollama", "lm_studio", "llama_cpp", "unsloth")
ONLINE_ENDPOINTS = (
    ("openai_chat", "/v1/chat/completions"),
    ("codex_responses", "/v1/responses"),
    ("claude", "/v1/messages"),
    ("gemini", "/v1beta/models/sample-model:streamGenerateContent"),
)
WEATHER_TOOL = {
    "name": "lookup_weather",
    "description": "Look up the weather in a city.",
    "parameters": {
        "type": "object",
        "properties": {"city": {"type": "string"}},
        "required": ["city"],
    },
}
WEATHER_ARGUMENTS = {"city": "Paris"}


@pytest.fixture
def wire_responses():
    return {}


@pytest.fixture
def wire(monkeypatch, wire_responses):
    monkeypatch.delenv("SCRIPT_TOOLBOX_DEMO", raising=False)
    requests = []

    class Raw(BytesIO):
        def read(self, size=-1, decode_content=False):
            return super().read(-1 if size is None else size)

    def request(session, method, url, **kwargs):
        assert session.trust_env is False
        assert kwargs['allow_redirects'] is False
        assert all(adapter.max_retries.total == 0 for adapter in session.adapters.values())
        path = urlsplit(url).path
        body = json.loads(kwargs['data']) if kwargs.get('data') else None
        requests.append((path, body, kwargs.get('headers', {})))
        status = 200
        model = {"id": "sample-model", "name": "sample-model", "context_window": 16384, "max_output_tokens": 2048, "supports_images": False}
        if (method, path) in wire_responses:
            status, value = wire_responses[method, path]
        elif method == 'GET':
            value = {"models": [{"name": "models/sample-model", "inputTokenLimit": 16384, "outputTokenLimit": 2048}]} if path == '/v1beta/models' else {"data": [model], "models": [model]}
        elif body.get('model') == 'reject-model':
            value, status = {"error": {"message": "reflected-fake-key test-key-only"}}, 503
        elif path.endswith('/responses'):
            value = {"output_text": "OK", "output": [{"type": "message", "content": [{"type": "output_text", "text": "OK"}]}]}
        elif ':streamGenerateContent' in path:
            value = {"candidates": [{"content": {"parts": [{"text": "OK"}]}}]}
        elif path.endswith('/messages'):
            value = {"content": [{"type": "text", "text": "OK"}]}
        else:
            value = {"choices": [{"message": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}]}
        response = http_requests.Response()
        response.status_code, response.url = status, url
        if isinstance(value, bytes):
            response.headers['Content-Type'] = 'text/event-stream'
            response.raw = Raw(value)
        else:
            response.headers['Content-Type'] = 'application/json'
            response.raw = Raw(json.dumps(value).encode())
        return response

    monkeypatch.setattr(http_requests.Session, 'request', request)
    return 'https://provider.example.test', requests


def form(url, protocol="openai_chat", **values):
    return ProviderForm(**{**dict(name="wire test", base_url=url, kind="online", request_format=protocol, model="sample-model", api_key="test-key-only", supports_images=False), **values})


def test_provider_secret_endpoint_requires_post_and_local_session(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.apps.providers import api as providers_api
    from src.local_http_security import SESSION_HEADER, install_local_http_security

    monkeypatch.setenv("SCRIPT_TOOLBOX_BACKEND_PORT", "17651")
    service = ProviderService(ConnectionStore(tmp_path / "connections.json"))
    monkeypatch.setattr(providers_api, "service", service)
    saved = service.save(form("https://provider.example.test", api_key="test-secret-value"))
    url = f"/providers/{saved['id']}/secret"

    app = FastAPI()
    app.include_router(providers_api.router, prefix="/providers")
    install_local_http_security(app)

    with TestClient(app, base_url="http://127.0.0.1:17651") as client:
        assert client.get(url).status_code == 405

        denied = client.post(url)
        assert denied.status_code == 403
        assert denied.json()["code"] == "local_session_required"

        session = client.get("/local-session")
        assert session.status_code == 200
        response = client.post(url, headers={SESSION_HEADER: session.json()["token"]}, params={"expected_revision": saved["revision"]})
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json() == {"api_key": "test-secret-value"}


@pytest.mark.parametrize("protocol,endpoint", ONLINE_ENDPOINTS)
def test_four_online_protocols_discover_models_and_run_inference_shape(tmp_path, wire, protocol, endpoint):
    url, requests = wire
    service = ProviderService(ConnectionStore(tmp_path / "connections.json"))
    value = form(url, protocol)
    catalog = service.models(value)
    assert catalog["models"][0]["id"] == "sample-model"
    result = service.test(value)
    assert result["response"] == "OK" and result["capability_source"] == "explicit"
    posted = [(body, {key.lower(): value for key, value in headers.items()}) for path, body, headers in requests if path == endpoint and body is not None]
    assert len(posted) == 1
    body, headers = posted[0]
    if protocol in ('openai_chat', 'claude'):
        assert body['model'] == 'sample-model' and body['messages'][-1]['role'] == 'user'
    elif protocol == 'codex_responses':
        assert body['model'] == 'sample-model' and body['input']
    else:
        assert body['contents'][-1]['role'] == 'user' and headers['x-goog-api-key'] == 'test-key-only'
    if protocol == 'claude':
        assert headers['x-api-key'] == 'test-key-only' and headers['anthropic-version']
    elif protocol != 'gemini':
        assert headers['authorization'] == 'Bearer test-key-only'
    saved = service.save(value)
    assert saved["text_capable"] and saved["protocol"] == protocol
    assert "api_key" not in saved and "protected_key" not in saved
    assert saved['has_key']


def test_edit_keeps_same_id_encrypted_key_and_generation_abilities(tmp_path, wire):
    url, _ = wire
    store = ConnectionStore(tmp_path / "connections.json")
    old = store.save(ConnectionInput(name="old image", kind="online", protocol="openai_images", base_url=url, model="sample-model", api_key="test-key-only"))
    cipher = json.loads(store.path.read_text(encoding='utf-8'))[0]["protected_key"]
    service = ProviderService(store)
    updated = service.save(form(url, id=old["id"], expected_revision=old['revision'], api_key="", image_protocol="openai_images", context_window=8192, temperature=0))
    assert old["id"] == updated["id"] and updated["has_key"]
    assert json.loads(store.path.read_text(encoding='utf-8'))[0]["protected_key"] == cipher
    assert set(updated["modes"]) == {"t2i", "i2i"}
    assert not updated["text_capable"]
    assert generation_connection(updated, "t2i")["protocol"] == "openai_images"
    with pytest.raises(ValueError, match="本地 ComfyUI"):
        generation_connection(updated, "t2v")
    with pytest.raises(ValueError, match="在线视频 API 已停用"):
        service.save(form(url, video_protocol="openai_video"))
    assert service.models(form(url, id=old["id"], api_key=""))["models"]
    with pytest.raises(ValueError, match="已改变"):
        service.models(form(url + "/new-host", id=old["id"], api_key=""))


@pytest.mark.parametrize("protocol", LOCAL_PROTOCOLS)
def test_local_provider_saves_discovers_and_tests_without_a_key(tmp_path, wire, protocol):
    _, requests = wire
    service = ProviderService(ConnectionStore(tmp_path / "connections.json"))
    value = ProviderForm(preset_id=protocol, model="sample-model", api_key="", supports_images=False)

    connection, _ = service.resolve(value, require_model=True)
    address = urlsplit(connection["base_url"])
    assert (address.scheme, address.hostname) == ("http", "127.0.0.1")
    assert address.port is not None
    assert connection["kind"] == "local"
    assert connection["request_format"] == protocol
    assert connection["api_key"] == ""

    saved = service.save(value)
    assert saved["kind"] == "local" and saved["protocol"] == protocol
    assert saved["text_capable"] and saved["has_key"] is False
    assert requests == []

    saved_form = value.model_copy(update={"id": saved["id"], "expected_revision": saved["revision"]})
    assert [model["id"] for model in service.models(saved_form)["models"]] == ["sample-model"]
    result = service.test(saved_form)
    assert result["ok"] and result["response"] == "OK"
    assert [path for path, _, _ in requests] == ["/v1/models", "/v1/chat/completions"]
    assert requests[-1][1]["model"] == "sample-model"
    for _, _, headers in requests:
        assert "authorization" not in {name.lower() for name in headers}


@pytest.mark.parametrize(
    "value,error",
    [
        pytest.param(form("http://provider.example.test"), "HTTPS", id="online-http"),
        pytest.param(
            form("http://provider.example.test:11434/v1", "ollama", kind="local", api_key=""),
            "HTTPS|本机|回环", id="local-http",
        ),
        pytest.param(form("https://provider.example.test", "moss_audio"), "MOSS.*退役", id="moss-audio"),
        pytest.param(form("https://provider.example.test", preset_id="moss-audio"), "MOSS.*退役", id="moss-preset"),
    ],
)
def test_invalid_provider_is_rejected_without_request(tmp_path, wire, value, error):
    _, requests = wire
    service = ProviderService(ConnectionStore(tmp_path / "connections.json"))
    for operation in (service.resolve, service.save, service.models, service.test):
        with pytest.raises(ValueError, match=error):
            operation(value)
    assert requests == []


@pytest.mark.parametrize(
    "primary_response",
    [
        pytest.param((404, {"error": {"message": "No model list"}}), id="failed-v1-models"),
        pytest.param((200, {"data": []}), id="empty-v1-models"),
    ],
)
def test_ollama_model_listing_falls_back_to_tags(tmp_path, wire, wire_responses, primary_response):
    _, requests = wire
    wire_responses["GET", "/v1/models"] = primary_response
    wire_responses["GET", "/api/tags"] = (200, {"models": [{"name": "example:latest"}, {"model": "other:7b"}]})
    service = ProviderService(ConnectionStore(tmp_path / "connections.json"))

    result = service.models(ProviderForm(preset_id="ollama", base_url="http://127.0.0.1:11434/v1"))

    assert result["models"] == [
        {"id": "example:latest", "name": "example:latest"},
        {"id": "other:7b", "name": "other:7b"},
    ]
    assert [path for path, _, _ in requests] == ["/v1/models", "/api/tags"]
    for _, _, headers in requests:
        assert "authorization" not in {name.lower() for name in headers}


def test_optional_parameters_and_reasoning_reach_the_wire(tmp_path, wire):
    url, requests = wire
    service = ProviderService(ConnectionStore(tmp_path / "connections.json"))
    connection, _ = service.resolve(form(url, temperature=0, max_output_tokens=256, reasoning_effort="high"))
    ProviderModel(connection).complete({}, [{"role": "user", "content": "Hello"}], {}, lambda _: None)
    body = [body for _, body, _ in requests if body and "messages" in body][-1]
    assert body["temperature"] == 0 and body["max_tokens"] == 256 and body["reasoning_effort"] == "high"
    connection, _ = service.resolve(form(url))
    ProviderModel(connection).complete({}, [{"role": "user", "content": "Hello"}], {}, lambda _: None)
    body = [body for _, body, _ in requests if body and "messages" in body][-1]
    assert "temperature" not in body and "max_tokens" not in body


@pytest.mark.parametrize("protocol,endpoint", ONLINE_ENDPOINTS)
def test_json_tool_call_round_trip(tmp_path, wire, wire_responses, protocol, endpoint):
    url, requests = wire
    service = ProviderService(ConnectionStore(tmp_path / "connections.json"))
    connection, _ = service.resolve(form(url, protocol, reasoning_effort="high"))
    model = ProviderModel(connection)
    name = WEATHER_TOOL["name"]
    arguments_json = json.dumps(WEATHER_ARGUMENTS)
    call_id = "call_0" if protocol == "gemini" else "call_weather"
    reasoning = "Use the weather lookup."
    tool_call = {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments_json}}
    tool_use = {"type": "tool_use", "id": call_id, "name": name, "input": WEATHER_ARGUMENTS}
    function_call = {"functionCall": {"name": name, "args": WEATHER_ARGUMENTS}}
    responses = {
        "openai_chat": {"choices": [{"message": {
            "role": "assistant", "content": None, "reasoning_content": reasoning, "tool_calls": [tool_call],
        }, "finish_reason": "tool_calls"}]},
        "codex_responses": {"output": [{
            "type": "function_call", "id": "fc_weather", "call_id": call_id,
            "name": name, "arguments": arguments_json,
        }]},
        "claude": {"content": [tool_use], "stop_reason": "tool_use"},
        "gemini": {"candidates": [{"content": {"role": "model", "parts": [function_call]}}]},
    }
    wire_responses["POST", endpoint] = (200, responses[protocol])
    messages = [{"role": "user", "content": "What is the weather in Paris?"}]
    options = {"tools": [WEATHER_TOOL], "stream": False}

    assert model.complete({}, messages, options, lambda _: None) == ""
    assert model.last_tool_calls == [{"id": call_id, "name": name, "arguments": WEATHER_ARGUMENTS}]

    assistant = {"role": "assistant", "content": "", "tool_calls": model.last_tool_calls}
    if protocol == "openai_chat":
        assistant["reasoning_content"] = model.last_reasoning
    reply = "Sunny, 20 C"
    history = [*messages, assistant, {"role": "tool", "tool_call_id": call_id, "name": name, "content": reply}]
    del wire_responses["POST", endpoint]
    assert model.complete({}, history, options, lambda _: None) == "OK"
    assert [path for path, _, _ in requests] == [endpoint, endpoint]
    _, initial_body, _ = requests[0]
    _, body, _ = requests[1]
    assert initial_body["tools"] == body["tools"]
    if protocol == "openai_chat":
        assert body["tools"] == [{"type": "function", "function": WEATHER_TOOL}]
        assert body["reasoning_effort"] == "high"
        assert body["messages"][1:] == [
            {"role": "assistant", "content": None, "reasoning_content": reasoning, "tool_calls": [tool_call]},
            {"role": "tool", "tool_call_id": call_id, "content": reply},
        ]
    elif protocol == "codex_responses":
        assert body["tools"] == [{"type": "function", **WEATHER_TOOL, "strict": False}]
        assert body["input"][1:] == [
            {"type": "function_call", "call_id": call_id, "name": name, "arguments": arguments_json},
            {"type": "function_call_output", "call_id": call_id, "output": reply},
        ]
    elif protocol == "claude":
        assert body["tools"] == [{
            "name": name, "description": WEATHER_TOOL["description"], "input_schema": WEATHER_TOOL["parameters"],
        }]
        assert body["messages"][1:] == [
            {"role": "assistant", "content": [tool_use]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": call_id, "content": reply}]},
        ]
    else:
        assert body["tools"] == [{"functionDeclarations": [WEATHER_TOOL]}]
        assert body["contents"][1:] == [
            {"role": "model", "parts": [function_call]},
            {"role": "user", "parts": [{"functionResponse": {"name": name, "response": {"result": reply}}}]},
        ]


@pytest.mark.parametrize("protocol,endpoint", ONLINE_ENDPOINTS)
def test_sse_accumulates_tool_calls_without_text(tmp_path, wire, wire_responses, protocol, endpoint):
    url, requests = wire
    service = ProviderService(ConnectionStore(tmp_path / "connections.json"))
    connection, _ = service.resolve(form(url, protocol))
    model = ProviderModel(connection)
    call_id = "call_weather"
    name = WEATHER_TOOL["name"]
    fragments = ('{"city":', '"Paris"}')
    events = {
        "openai_chat": [
            {"choices": [{"delta": {"tool_calls": [{
                "index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": ""},
            }]}}]},
            *[{"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": fragment}}]}}]}
              for fragment in fragments],
        ],
        "codex_responses": [
            {"type": "response.output_item.added", "output_index": 0, "item": {
                "type": "function_call", "id": "fc_weather", "call_id": call_id, "name": name, "arguments": "",
            }},
            *[{"type": "response.function_call_arguments.delta", "item_id": "fc_weather", "delta": fragment}
              for fragment in fragments],
        ],
        "claude": [
            {"type": "content_block_start", "index": 0, "content_block": {
                "type": "tool_use", "id": call_id, "name": name, "input": {},
            }},
            *[{"type": "content_block_delta", "index": 0,
               "delta": {"type": "input_json_delta", "partial_json": fragment}} for fragment in fragments],
        ],
        "gemini": [
            {"candidates": [{"content": {"parts": [{"functionCall": {"name": name, "args": arguments}}]}}]}
            for arguments in (WEATHER_ARGUMENTS, {"city": "Rome"})
        ],
    }
    sse = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in events[protocol]).encode()
    wire_responses["POST", endpoint] = (200, sse)
    messages = [{"role": "user", "content": "Look up the weather."}]

    assert model.complete({}, messages, {"tools": [WEATHER_TOOL], "stream": True}, lambda _: None) == ""
    expected = [{"id": call_id, "name": name, "arguments": WEATHER_ARGUMENTS}]
    if protocol == "gemini":
        expected = [
            {"id": "call_0", "name": name, "arguments": WEATHER_ARGUMENTS},
            {"id": "call_1", "name": name, "arguments": {"city": "Rome"}},
        ]
    assert model.last_tool_calls == expected
    [(path, body, headers)] = requests
    assert path == endpoint
    assert {key.lower(): value for key, value in headers.items()}["accept"] == "text/event-stream"
    if protocol != "gemini":
        assert body["stream"] is True


@pytest.mark.parametrize("kind", ("online", "local"))
def test_chat_turn_result_returns_tool_only_turn_and_chat_result_requires_text(
    tmp_path, monkeypatch, wire, wire_responses, kind,
):
    url, requests = wire
    store = ConnectionStore(tmp_path / "connections.json")
    monkeypatch.setattr(text, "ConnectionStore", lambda: store)
    options = {"max_output_tokens": 256, "text_stream": False}
    if kind == "online":
        value = form(url, **options)
    else:
        value = ProviderForm(preset_id="ollama", model="sample-model", **options)
    saved = ProviderService(store).save(value)
    settings = text.TextSelection(connection_id=saved["id"])
    messages = [{"role": "user", "content": "What is the weather in Paris?"}]
    endpoint = "/v1/chat/completions"
    reasoning = "A weather lookup is needed."
    call = {"id": "call_weather", "name": WEATHER_TOOL["name"], "arguments": WEATHER_ARGUMENTS}
    tool_reply = (200, {
        "choices": [{"message": {
            "role": "assistant", "content": "", "reasoning_content": reasoning,
            "tool_calls": [{"id": call["id"], "type": "function", "function": {
                "name": call["name"], "arguments": json.dumps(call["arguments"]),
            }}],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 13, "completion_tokens": 7, "total_tokens": 20},
    })
    wire_responses["POST", endpoint] = tool_reply

    result = text.chat_turn_result(messages, settings, tools=[WEATHER_TOOL])

    assert isinstance(result, text.TextTurnResult)
    assert result.text == ""
    assert result.tool_calls == [call]
    assert result.reasoning == reasoning
    assert result.usage == {"input_tokens": 13, "output_tokens": 7, "total_tokens": 20}
    assert result.finish_reason == "tool_calls"
    assert result.max_output_tokens == 256
    assert result.source == {key: saved[key] for key in ("id", "name", "model", "protocol")}

    with pytest.raises(ValueError, match="文本接口未返回有效内容"):
        text.chat_result(messages, settings)
    del wire_responses["POST", endpoint]
    assert text.chat_result(messages, settings) == text.TextResult("OK", "stop", 256, result.source)
    assert [path for path, _, _ in requests] == [endpoint] * 3
    assert [body.get("tools") for _, body, _ in requests] == [
        [{"type": "function", "function": WEATHER_TOOL}], None, None,
    ]


def test_failed_paid_request_is_not_retried_or_leaked(tmp_path, wire):
    url, requests = wire
    service = ProviderService(ConnectionStore(tmp_path / "connections.json"))
    with pytest.raises(ValueError) as error:
        service.test(form(url, model="reject-model"))
    assert "test-key-only" not in str(error.value)
    assert len([r for r in requests if r[1] and r[1].get("model") == "reject-model"]) == 1


def test_native_preset_table_is_complete_and_supports_key_only_defaults(tmp_path):
    service = ProviderService(ConnectionStore(tmp_path / "connections.json"))
    presets = service.options()["presets"]
    online = [preset for preset in presets if preset["kind"] == "online"]
    local = [preset for preset in presets if preset["kind"] == "local"]
    assert len(presets) == 15
    assert len(online) == 11
    assert len(local) == 4
    online_formats = {preset["request_format"] for preset in online}
    assert online_formats == {"openai_chat", "gemini", "claude"}
    assert online_formats < {protocol for protocol, _ in ONLINE_ENDPOINTS}
    assert {preset["id"] for preset in local} == set(LOCAL_PROTOCOLS)

    for preset in online:
        assert preset["key_required"] is True
        if preset["id"] == "custom":
            assert preset["base_url"] == preset["model"] == ""
            continue
        saved = service.save(ProviderForm(preset_id=preset["id"], api_key="test-key-only"))
        assert saved["kind"] == "online" and saved["has_key"]
        assert saved["protocol"] == preset["request_format"]
        assert saved["base_url"] == preset["base_url"]
        assert saved["model"] == preset["model"] and saved["model"]

    for preset in local:
        assert preset["request_format"] == preset["id"]
        assert preset["key_required"] is False
        assert urlsplit(preset["base_url"]).hostname == "127.0.0.1"


def test_preset_registration_uses_system_browser_and_only_known_urls(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr("src.apps.providers.service.webbrowser.open", lambda url: opened.append(url) or True)
    service = ProviderService(ConnectionStore(tmp_path / "connections.json"))
    assert service.open_preset("openai")["ok"]
    assert opened == ["https://platform.openai.com/"]
    with pytest.raises(ValueError):
        service.open_preset("https://arbitrary.invalid/")


def test_internal_validation_never_echoes_form_secret(tmp_path):
    service = ProviderService(ConnectionStore(tmp_path / "connections.json"))
    fake_key = "fake-private-input-do-not-echo"
    with pytest.raises(ValueError) as error:
        service.resolve(ProviderForm(name="Invalid", base_url="not-a-url", api_key=fake_key))
    assert fake_key not in str(error.value)
    assert "input_value" not in str(error.value)
