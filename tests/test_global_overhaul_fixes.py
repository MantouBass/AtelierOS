import asyncio
import json
import wave
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image
from starlette.requests import Request
from starlette.responses import JSONResponse

from src import media_security
from src.apps.playground.connections import ConnectionStore
from src.apps.studio_plugins import api, runner
from src.apps.studio_plugins.registry import PluginRegistry
from src.local_http_security import SESSION_HEADER, LocalHttpSecurity


@pytest.fixture
def plugin_adapter(tmp_path, monkeypatch):
    root = tmp_path / "plugin"
    root.mkdir()
    (root / "adapter.py").write_text("# test adapter", encoding="utf-8")
    (root / "studio.plugin.json").write_text(
        json.dumps({
            "contract_version": "1.0.0",
            "id": "demo",
            "name": "Demo",
            "version": "1.0",
            "layout_mode": "workbench",
            "surfaces": ["artifact_shelf"],
            "adapter": {
                "type": "python_cli",
                "script": "adapter.py",
                "python_discovery": ["system_python"],
            },
        }),
        encoding="utf-8",
    )
    registry = PluginRegistry(tmp_path / "registry", ConnectionStore(tmp_path / "connections.json"))
    plugin = registry.mount_local_plugin(str(root))
    monkeypatch.setattr(api, "registry", registry)
    monkeypatch.setattr(api, "artifact_cache", api.shelf.ArtifactCache())
    monkeypatch.setattr(api, "cached_preflight", api._PreflightCache())
    monkeypatch.setattr(api, "cached_projects", api._ProjectsCache())
    monkeypatch.setattr(api, "cached_manifest", api._ManifestCache())
    monkeypatch.setattr(api, "cached_capabilities", api._CapabilitiesCache())

    responses = {"preflight": {"status": "ok"}}
    calls = []

    def run_adapter(argv, **kwargs):
        operation = next(arg for arg in argv if arg in {"preflight", "projects", "manifest"})
        calls.append(operation)
        return SimpleNamespace(returncode=0, stdout=json.dumps(responses[operation]).encode())

    monkeypatch.setattr(runner.subprocess, "run", run_adapter)
    return plugin, responses, calls


def test_invalidate_plugin_caches_preserves_preflight_unless_requested(plugin_adapter):
    plugin, responses, calls = plugin_adapter
    plugin_id = plugin.manifest.id

    assert api.preflight_data(plugin) == responses["preflight"]
    assert calls == ["preflight"]

    api.invalidate_plugin_caches(plugin_id, include_preflight=False)
    assert api.preflight_data(plugin) == responses["preflight"]
    assert calls == ["preflight"]

    api.invalidate_plugin_caches(plugin_id, include_preflight=True)
    assert api.preflight_data(plugin) == responses["preflight"]
    assert calls == ["preflight", "preflight"]


def test_collect_shelf_exports_reuses_projects_and_manifest_caches(plugin_adapter, tmp_path):
    plugin, responses, calls = plugin_adapter
    output = tmp_path / "output"
    output.mkdir()
    audio_path = output / "take.wav"
    with wave.open(str(audio_path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\x00\x00" * 8)

    responses["preflight"]["output_root"] = str(output)
    responses["projects"] = {"projects": [{"id": "draft", "title": "Draft"}]}
    responses["manifest"] = {"surfaces": {"artifact_shelf": {"exports": [
        {"id": "take", "kind": "audio", "path": str(audio_path)},
    ]}}}

    plugin_id = plugin.manifest.id
    api.projects(plugin_id)
    api.manifest(plugin_id, project="draft", stage="")
    assert calls.count("projects") == calls.count("manifest") == 1
    calls.clear()

    items, complete = api.collect_shelf_exports(plugin)

    assert complete is True
    (item,) = items
    assert (item["id"], item["kind"], item["project_id"]) == ("take", "audio", "draft")
    assert not {"projects", "manifest"}.intersection(calls)


def test_local_http_security_assist_body_limit_between_16_and_28_mib(monkeypatch):
    monkeypatch.setenv("SCRIPT_TOOLBOX_BACKEND_PORT", "17651")
    mib = 1024 * 1024
    chunk = b"x" * mib

    async def read_body(scope, receive, send):
        size = 0
        async for data in Request(scope, receive).stream():
            size += len(data)
        await JSONResponse({"size": size})(scope, receive, send)

    async def body(size):
        for offset in range(0, size, mib):
            yield chunk[:size - offset]

    async def post_bodies():
        app = LocalHttpSecurity(read_body, token="test-session")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:17651",
            headers={SESSION_HEADER: "test-session"},
        ) as client:
            path = "/studio-plugins/demo/assist"
            accepted = await client.post(path, content=body(17 * mib))
            rejected = await client.post(path, content=body(28 * mib + 1024))
            return accepted, rejected

    accepted, rejected = asyncio.run(post_bodies())

    assert accepted.status_code == 200
    assert accepted.json() == {"size": 17 * mib}
    assert rejected.status_code == 413


def test_image_is_valid_cache_and_invalidation(tmp_path, monkeypatch):
    image_path = tmp_path / "preview.png"
    Image.new("RGB", (8, 8), "red").save(image_path)
    original_size = image_path.stat().st_size

    # Header caching applies to passive previews.
    monkeypatch.setattr(media_security, "_image_header_cache", type(media_security._image_header_cache)())
    original_open = Image.open
    opened = []

    def open_image(path, *args, **kwargs):
        opened.append(path)
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Image, "open", open_image)
    media_security.image_is_valid(image_path, reference=None, decode=False)
    media_security.image_is_valid(image_path, reference=None, decode=False)
    assert len(opened) == 1

    image_path.write_bytes(b"invalid PNG")
    assert image_path.stat().st_size != original_size
    for expected_calls in (2, 3):
        with pytest.raises(ValueError):
            media_security.image_is_valid(image_path, reference=None, decode=False)
        assert len(opened) == expected_calls


def test_stx01_r04_preview_cache_requires_matching_content_and_extension(tmp_path, monkeypatch):
    import os

    path = tmp_path / "preview.png"
    Image.new("RGB", (8, 8), "blue").save(path)
    original = path.read_bytes()
    stat = path.stat()
    monkeypatch.setattr(media_security, "_image_header_cache", type(media_security._image_header_cache)())
    original_open = Image.open
    opened = []

    def open_image(stream, *args, **kwargs):
        opened.append(stream)
        return original_open(stream, *args, **kwargs)

    monkeypatch.setattr(Image, "open", open_image)
    for _ in range(2):
        media_security.image_is_valid(path, reference=None, decode=False)
    assert len(opened) == 1
    assert opened[0].closed

    path.write_bytes(b"not an image".ljust(stat.st_size))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert (path.stat().st_mtime_ns, path.stat().st_size) == (stat.st_mtime_ns, stat.st_size)
    with pytest.raises(ValueError, match="不是有效的图片"):
        media_security.image_is_valid(path, reference=None, decode=False)
    assert len(opened) == 2

    path.write_bytes(original)
    renamed = tmp_path / "wrong.jpg"
    renamed.write_bytes(original)
    with pytest.raises(ValueError, match="图片格式不匹配"):
        media_security.image_is_valid(renamed, reference=None, decode=False)
    assert len(opened) == 3
    media_security.image_is_valid(path, reference=None, decode=False)
    assert len(opened) == 3
    media_security.image_is_valid(path)  # Strict verify + full decode does not use the preview hit.
    assert len(opened) == 5 and all(stream.closed for stream in opened)
