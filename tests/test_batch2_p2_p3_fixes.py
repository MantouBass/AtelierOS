import asyncio
import socket
import threading
import time
import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import src.apps.providers.text as text_mod
import src.apps.providers.text_operations as ops
import src.apps.studio_plugins.api as sp_api
from src.apps.studio_plugins.runner import AdapterRun
from src.apps.studio_plugins.shelf import ArtifactCache


def test_image_part_accepts_inline_png_without_opening_network(monkeypatch):
    monkeypatch.setattr(text_mod.network, "open", Mock(side_effect=AssertionError("must not open")))

    assert text_mod.image_part("data:image/png;base64,AAAA", {}) == {
        "type": "image",
        "media_type": "image/png",
        "data": "AAAA",
    }
    text_mod.network.open.assert_not_called()


@pytest.mark.parametrize(
    ("url", "family", "address"),
    [
        ("http://127.0.0.1/a.png", socket.AF_INET, ("127.0.0.1", 80)),
        ("http://localhost/a.png", socket.AF_INET, ("127.0.0.1", 80)),
        ("http://sub.localhost/a.png", socket.AF_INET, ("127.0.0.1", 80)),
        ("http://169.254.169.254/latest/meta-data/", socket.AF_INET, ("169.254.169.254", 80)),
        ("http://public.example.test/a.png", socket.AF_INET, ("10.0.0.1", 80)),
        ("http://ipv6mapped.example.test/a.png", socket.AF_INET6, ("::ffff:127.0.0.1", 80, 0, 0)),
    ],
)
def test_image_part_rejects_local_and_private_addresses(monkeypatch, url, family, address):
    monkeypatch.setattr(text_mod.network, "open", Mock(side_effect=AssertionError("must not open")))
    monkeypatch.setattr(
        text_mod.socket,
        "getaddrinfo",
        Mock(return_value=[(family, socket.SOCK_STREAM, 6, "", address)]),
    )

    with pytest.raises(ValueError, match="不允许访问本机或内网地址"):
        text_mod.image_part(url, {})

    text_mod.network.open.assert_not_called()


def test_adapter_run_astream_delivers_threaded_event_and_cleans_up():
    run = AdapterRun("demo")

    def publish():
        time.sleep(0.02)
        with run.condition:
            run._append({"event": "log", "text": "hello"})
            run.done = True
            run._notify_all_locked()

    async def collect():
        worker = threading.Thread(target=publish, daemon=True)
        worker.start()
        try:
            async with asyncio.timeout(2):
                return [chunk async for chunk in run.astream(0)]
        finally:
            worker.join(timeout=2)

    chunks = asyncio.run(collect())
    assert chunks
    assert chunks[0].startswith("id: 1\ndata: ")
    assert "hello" in chunks[0]
    assert run._async_waiters == []


def test_adapter_run_astream_cleans_up_on_early_disconnect():
    run = AdapterRun("demo")

    async def disconnect():
        gen = run.astream(0)
        try:
            with run.condition:
                run._append({"event": "log", "text": "hello"})
                run._notify_all_locked()
            async with asyncio.timeout(2):
                chunk = await gen.__anext__()
            assert "hello" in chunk
            assert run.done is False
        finally:
            await gen.aclose()

        assert run._async_waiters == []

    asyncio.run(disconnect())


def test_artifact_cache_bounds_wait_for_in_flight_load():
    cache = ArtifactCache()
    version = cache.version("demo")
    started = threading.Event()
    release = threading.Event()

    def blocked_load():
        started.set()
        release.wait(timeout=5)
        return [], True

    worker = threading.Thread(
        target=cache.get_or_load, args=("demo", version, blocked_load), daemon=True
    )
    worker.start()
    try:
        assert started.wait(timeout=2)
        start = time.monotonic()
        result = cache.get_or_load("demo", version, lambda: ([], True), wait_timeout=0.05)
        elapsed = time.monotonic() - start
        assert result is None
        assert elapsed < 1.0
    finally:
        release.set()
        worker.join(timeout=2)


@pytest.mark.parametrize("malformed", [{"surfaces": None}, {"surfaces": {"artifact_shelf": None}}])
def test_studio_plugin_get_export_rejects_malformed_manifest(monkeypatch, malformed):
    monkeypatch.setattr(sp_api, "preflight_data", lambda plugin, url: {})
    monkeypatch.setattr(sp_api, "media_roots", lambda plugin, preflight: [])
    plugin = SimpleNamespace(manifest=SimpleNamespace(id="demo"))

    with pytest.raises(ValueError, match="素材引用已不可用"):
        sp_api.get_export(
            plugin, "proj1", "item1", "image", url="", manifests={("demo", "proj1"): malformed}
        )


def test_text_operations_evicts_oldest_cancelled_operation_at_capacity(monkeypatch):
    original_operations = ops._operations
    monkeypatch.setattr(ops, "_operations", {})
    try:
        with monkeypatch.context() as clock_patch:
            clock_patch.setattr(time, "monotonic", lambda: 1.0)
            clock_patch.setattr(time, "time", lambda: 1.0)
            for _ in range(2000):
                operation_id = str(uuid.uuid4())
                assert ops.reserve("owner", operation_id) is not None
                ops.cancel("owner", operation_id)

            assert len(ops._operations) == 2000
            oldest_key = next(iter(ops._operations))
            for updated, operation in enumerate(ops._operations.values(), start=1):
                operation.updated = float(updated)

            op = ops.reserve("owner", str(uuid.uuid4()))
            assert op is not None
            assert len(ops._operations) == 2000
            assert oldest_key not in ops._operations
    finally:
        ops._operations = original_operations
