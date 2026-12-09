import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi import FastAPI


def test_shutdown_desktop_runtime_signals_server_and_stops_agents():
    import main

    server = SimpleNamespace(should_exit=False)
    cleanup = threading.Event()
    stop_agents = Mock()

    def wait_for_shutdown():
        while not server.should_exit:
            if cleanup.wait(0.01):
                return

    thread = threading.Thread(target=wait_for_shutdown, daemon=True)
    thread.start()
    try:
        main.shutdown_desktop_runtime(server, thread, stop_agents, timeout=2.0)

        assert server.should_exit is True
        assert not thread.is_alive()
        stop_agents.assert_called_once_with()
    finally:
        cleanup.set()
        thread.join(timeout=2.0)


class _ServerWithFailingExitSignal:
    def __setattr__(self, name, value):
        raise RuntimeError("cannot signal shutdown")


@pytest.mark.parametrize(
    "server",
    [
        pytest.param(None, id="no-server"),
        pytest.param(_ServerWithFailingExitSignal(), id="signal-fails"),
    ],
)
def test_shutdown_desktop_runtime_stops_agents_when_server_cannot_be_signaled(server):
    import main

    stop_agents = Mock()

    main.shutdown_desktop_runtime(server, None, stop_agents, timeout=2.0)

    stop_agents.assert_called_once_with()


@pytest.mark.parametrize("path", ["/providers/models", "/providers"])
def test_providers_422_redacts_api_key_from_validation_errors(path):
    from src.apps.providers.api import router

    app = FastAPI()
    app.include_router(router, prefix="/providers")
    secret = "sk-secret-12345"

    async def post_invalid_form():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(path, json={"api_key": [secret]})

    response = asyncio.run(post_invalid_form())

    assert response.status_code == 422
    assert secret not in response.text
    detail = response.json()["detail"]
    assert any(error["loc"] == ["body", "api_key"] for error in detail)
    assert all("input" not in error for error in detail)


@pytest.mark.parametrize(
    "image_url",
    [
        pytest.param("not-a-dict", id="string-part"),
        pytest.param({"url": 123}, id="numeric-url"),
        pytest.param({}, id="missing-url"),
    ],
)
def test_providers_text_rejects_malformed_image_url_with_value_error(monkeypatch, image_url):
    from src.apps.providers import text

    connection = {
        "kind": "online",
        "name": "vision",
        "model": "vision-model",
        "protocol": "openai_chat",
        "request_format": "openai_chat",
        "base_url": "https://example.invalid",
        "supports_images": True,
    }
    monkeypatch.setattr(text, "resolve_connection", lambda settings: connection)
    provider_model = Mock(side_effect=AssertionError("malformed input reached the provider"))
    monkeypatch.setattr(text, "ProviderModel", provider_model)
    messages = [
        {"role": "user", "content": [{"type": "image_url", "image_url": image_url}]}
    ]

    with pytest.raises(ValueError, match="image_url"):
        text.chat_result(messages)

    provider_model.assert_not_called()


@pytest.mark.parametrize("protocol", ["bogus_proto", "openai_chat"])
def test_providers_runtime_invalid_request_format_raises_value_error_not_text_provider_error(
    monkeypatch, protocol
):
    from src.apps.providers.runtime import ProviderModel, TextProviderError

    model = ProviderModel(
        {
            "kind": "online",
            "name": "bad",
            "model": "m",
            "protocol": protocol,
            "request_format": "bogus_proto",
            "base_url": "https://example.invalid",
        }
    )
    complete = Mock(side_effect=AssertionError("invalid request format reached the provider"))
    monkeypatch.setattr(model.runtime, "complete", complete)

    with pytest.raises(ValueError) as exc_info:
        model.complete({}, [{"role": "user", "content": "hi"}], {}, lambda _: None)

    assert type(exc_info.value) is ValueError
    assert not isinstance(exc_info.value, TextProviderError)
    complete.assert_not_called()
