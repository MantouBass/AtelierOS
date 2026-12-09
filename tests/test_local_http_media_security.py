"""Pure ASGI/file tests: no sockets, user state, models, or subprocesses."""
from contextlib import nullcontext
import json
from pathlib import Path
import re

import anyio
from fastapi import FastAPI, File, UploadFile
from PIL import Image
import pytest
from starlette.responses import JSONResponse

from src.local_http_security import LocalHttpSecurity, SESSION_HEADER, install_local_http_security
from src.media_security import PassiveMediaFiles, image_is_valid, safe_file_response


TOKEN = "synthetic-local-session-token-at-least-32-chars"


def finish(coroutine):
    """Every await in these tests completes immediately; no event loop needed."""
    try:
        coroutine.send(None)
    except StopIteration as result:
        return result.value
    finally:
        coroutine.close()
    raise AssertionError("Test unexpectedly scheduled asynchronous external work")


def request(app, path="/projects/id/merge", method="POST", headers=None, chunks=(b"{}",)):
    pairs = [] if "host" in (headers or {}) else [(b"host", b"127.0.0.1:17651")]
    pairs.extend((name.lower().encode(), value.encode("latin-1")) for name, value in (headers or {}).items())
    messages = []
    iterator = iter(chunks)

    async def receive():
        try:
            body = next(iterator)
            return {"type": "http.request", "body": body, "more_body": True}
        except StopIteration:
            return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}, "http_version": "1.1", "method": method,
             "path": path, "raw_path": path.encode(), "root_path": "", "scheme": "http", "query_string": b"",
             "server": ("127.0.0.1", 17651), "client": ("127.0.0.1", 12345), "headers": pairs}
    finish(app(scope, receive, send))
    start = next(message for message in messages if message["type"] == "http.response.start")
    response_headers = {name.decode().lower(): value.decode() for name, value in start["headers"]}
    body = b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")
    return start["status"], response_headers, body


async def echo(scope, receive, send):
    while (await receive()).get("more_body"):
        pass
    await JSONResponse({"ok": True})(scope, receive, send)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SCRIPT_TOOLBOX_DATA_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("SCRIPT_TOOLBOX_BACKEND_PORT", "17651")
    monkeypatch.setenv("SCRIPT_TOOLBOX_FRONTEND_PORT", "3068")

    async def inline(function, *args, **kwargs):
        kwargs.pop("abandon_on_cancel", None)
        kwargs.pop("limiter", None)
        return function(*args, **kwargs)

    monkeypatch.setattr(anyio.to_thread, "run_sync", inline)


@pytest.mark.parametrize("path", [
    "/projects/id/merge", "/config/env", "/studio-plugins/demo/uploads",
    "/workspace/versions", "/providers", "/studio-plugins/demo/media",
])
def test_foreign_origin_is_rejected_for_every_path(path):
    status, headers, _ = request(LocalHttpSecurity(echo, token=TOKEN), path,
                                 headers={"origin": "https://outside.invalid", SESSION_HEADER: TOKEN})
    assert status == 403 and "access-control-allow-origin" not in headers


@pytest.mark.parametrize("host", ["outside.invalid", "outside.invalid:17651", "127.0.0.1:9999", "localhost:3068", "127.0.0.1:17651@outside.invalid"])
def test_supplied_host_never_expands_allowed_origins(host):
    status, _, _ = request(LocalHttpSecurity(echo, token=TOKEN), headers={"host": host, "origin": "http://" + host, SESSION_HEADER: TOKEN})
    assert status == 403


def test_local_session_bootstrap_and_cors_without_api_secrets():
    app = FastAPI()
    app.add_api_route("/projects/id/merge", lambda: {"ok": True}, methods=["POST"])
    install_local_http_security(app)
    status, headers, body = request(app, "/local-session", "GET", {"origin": "http://127.0.0.1:3068"})
    token = json.loads(body)["token"]
    assert status == 200 and len(token) >= 32
    assert headers["cache-control"] == "no-store" and headers["access-control-allow-origin"] == "http://127.0.0.1:3068"
    status, headers, _ = request(app, headers={"origin": "http://127.0.0.1:3068", SESSION_HEADER: token})
    assert status == 200 and headers["access-control-allow-origin"] == "http://127.0.0.1:3068"
    assert request(app, headers={"origin": "http://127.0.0.1:3068"})[0] == 403


@pytest.mark.parametrize("value", ["", "wrong", "\xff" * 32, "x" * 300])
def test_missing_or_invalid_session_does_not_reach_mutation(value):
    called = []
    async def mutate(scope, receive, send):
        called.append(True)
    assert request(LocalHttpSecurity(mutate, token=TOKEN), headers={SESSION_HEADER: value})[0] == 403
    assert not called


def test_cross_site_request_without_origin_cannot_get_token():
    assert request(LocalHttpSecurity(echo, token=TOKEN), "/local-session", "GET", {"sec-fetch-site": "cross-site"})[0] == 403


@pytest.mark.parametrize("referer,allowed", [("http://localhost:3068/project/id", True),
    ("http://127.0.0.1:3068/", True), ("https://outside.invalid/", False),
    ("http://localhost:3068.outside.invalid/", False), ("http://localhost:3068@outside.invalid/", False),
    ("http://localhost:9999/", False)])
def test_cross_alias_media_without_origin_requires_exact_local_referrer(referer, allowed):
    app = LocalHttpSecurity(echo, token=TOKEN)
    status, _, _ = request(app, "/studio-plugins/demo/media", "GET", {"sec-fetch-site": "cross-site", "referer": referer})
    assert status == (200 if allowed else 403)
    assert request(app, "/local-session", "GET", {"sec-fetch-site": "cross-site", "referer": referer})[0] == 403


def test_allowed_preflight_and_disallowed_origin():
    app = FastAPI()
    install_local_http_security(app)
    headers = {"origin": "http://localhost:3068", "access-control-request-method": "POST", "access-control-request-headers": SESSION_HEADER}
    path = "/studio-plugins/demo/uploads"
    assert request(app, path, "OPTIONS", headers)[0] == 200
    headers["origin"] = "null"
    assert request(app, path, "OPTIONS", headers)[0] == 403


@pytest.mark.parametrize('origin',['http://localhost:3068','http://127.0.0.1:3068','http://[::1]:3068'])
@pytest.mark.parametrize('endpoint',['/projects/id/storyboard/drafts','/projects/id/story/generate'])
def test_text_operation_preflight_allows_the_browser_headers_without_running_the_model(origin,endpoint):
    app=FastAPI();called=[]
    app.add_api_route(endpoint,lambda:called.append('model'),methods=['POST'])
    install_local_http_security(app)
    status,headers,_=request(app,endpoint,'OPTIONS',{
        'origin':origin,'access-control-request-method':'POST',
        'access-control-request-headers':'content-type,x-script-toolbox-session,x-text-operation-id',
    })
    assert status==200
    assert headers['access-control-allow-origin']==origin
    assert 'x-text-operation-id' in headers['access-control-allow-headers'].lower()
    assert not called
    # The preflight permission is separate from authorization of the actual mutation.
    assert request(app,endpoint,headers={'origin':origin,'x-text-operation-id':'request-id'})[0]==403
    assert not called
    _,_,body=request(app,'/local-session','GET',{'origin':origin})
    assert request(app,endpoint,headers={'origin':origin,SESSION_HEADER:json.loads(body)['token'],
                                      'x-text-operation-id':'request-id'})[0]==200
    assert called==['model']


@pytest.mark.parametrize('origin,extra,status',[
    ('https://outside.invalid','x-text-operation-id',403),
    ('http://localhost:3068','x-unknown-command',400),
])
def test_text_preflight_keeps_other_origins_and_unregistered_headers_blocked(origin,extra,status):
    app=FastAPI();install_local_http_security(app)
    code,_,_=request(app,'/projects/id/storyboard/drafts','OPTIONS',{
        'origin':origin,'access-control-request-method':'POST',
        'access-control-request-headers':'content-type,x-script-toolbox-session,'+extra,
    })
    assert code==status


@pytest.mark.parametrize(("path", "limit_mib"), [
    ("/studio-plugins/demo/uploads", 101),  # 100 MiB file plus 1 MiB for multipart framing.
    ("/studio-plugins/demo/assist", 28),
    ("/providers", 16),
])
def test_declared_and_streamed_body_limits_happen_before_parsing(path, limit_mib):
    calls = []

    async def parsing_app(scope, receive, send):
        calls.append("parsing")
        await echo(scope, receive, send)

    app = LocalHttpSecurity(parsing_app, token=TOKEN)
    headers = {SESSION_HEADER: TOKEN}
    mib = 1024 * 1024
    limit = limit_mib * mib

    status, _, _ = request(app, path, headers={**headers, "content-length": str(limit + 1)})
    assert status == 413
    assert calls == []

    chunks = (b"x" * mib,) * limit_mib
    assert request(app, path, headers=headers, chunks=chunks + (b"x",))[0] == 413
    assert calls == ["parsing"]
    assert request(app, path, headers=headers, chunks=chunks)[0] == 200


def test_endpoint_cannot_convert_stream_limit_to_success(monkeypatch):
    import src.local_http_security as security
    monkeypatch.setattr(security, "request_body_limit", lambda path: 2)
    async def swallow(scope, receive, send):
        try:
            await receive()
        except Exception:
            await JSONResponse({"incorrect": "success"})(scope, receive, send)
    assert request(LocalHttpSecurity(swallow, token=TOKEN), headers={SESSION_HEADER: TOKEN}, chunks=(b"large",))[0] == 413


def test_multipart_limit_closes_parser_spool_before_endpoint(monkeypatch):
    import src.local_http_security as security
    import starlette.formparsers as parsers
    monkeypatch.setattr(security, "request_body_limit", lambda path: 180)
    original = parsers.SpooledTemporaryFile
    spools, reached = [], []
    def create_spool(**kwargs):
        handle = original(**kwargs)
        spools.append(handle)
        return handle
    monkeypatch.setattr(parsers, "SpooledTemporaryFile", create_spool)
    app = FastAPI()
    async def upload(file: UploadFile = File(...)):
        reached.append(True)
        return {"ok": True}
    path = "/studio-plugins/demo/uploads"
    app.add_api_route(path, upload, methods=["POST"])
    boundary = b'--test\r\nContent-Disposition: form-data; name="file"; filename="sample.png"\r\nContent-Type: image/png\r\n\r\n'
    status, _, _ = request(LocalHttpSecurity(app, token=TOKEN), path, headers={SESSION_HEADER: TOKEN, "content-type": "multipart/form-data; boundary=test"}, chunks=(boundary, b"x" * 200, b"\r\n--test--\r\n"))
    assert status == 413 and reached == []
    assert spools and all(handle.closed for handle in spools)


def test_streaming_response_body_and_headers_are_preserved():
    async def stream(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]})
        await send({"type": "http.response.body", "body": b'data: {"event":"tool"}\n\n', "more_body": True})
        await send({"type": "http.response.body", "body": b"data: done\n\n", "more_body": False})
    status, headers, body = request(LocalHttpSecurity(stream, token=TOKEN), "/assistant/sessions/test/stream", headers={SESSION_HEADER: TOKEN})
    assert status == 200 and headers["content-type"] == "text/event-stream"
    assert body == b'data: {"event":"tool"}\n\ndata: done\n\n'


@pytest.mark.parametrize("length", ["-1", "9" * 5000, "not-a-number"])
def test_invalid_lengths_are_bounded_bad_requests(length):
    assert request(LocalHttpSecurity(echo, token=TOKEN), headers={SESSION_HEADER: TOKEN, "content-length": length})[0] == 400


def test_media_only_mount_aliases_and_ranges(tmp_path, monkeypatch):
    monkeypatch.setattr(anyio, "CancelScope", lambda **kwargs: nullcontext())
    app = FastAPI()
    root = tmp_path / "output"
    root.mkdir()
    (root / "projects.json").write_text('{"private":"synthetic"}', encoding='utf-8')
    (root / "config.env").write_text("FAKE_SECRET=synthetic", encoding='utf-8')
    (root / "clip.mp4").write_bytes(b"0123456789abcdef")
    (root / "old.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding='utf-8')
    prefixes = ("/files/outputs/videos", "/files/outputs/assets", "/files/outputs", "/files/videos", "/files/assets", "/files/files", "/files/playground", "/files")
    for prefix in prefixes:
        app.mount(prefix, PassiveMediaFiles(directory=root))
    install_local_http_security(app)
    for prefix in prefixes:
        assert request(app, prefix + "/projects.json", "GET")[0] == 404
        assert request(app, prefix + "/config.env", "GET")[0] == 404
        status, headers, body = request(app, prefix + "/clip.mp4", "GET", {"range": "bytes=2-5"})
        assert status == 206 and body == b"2345" and headers["content-range"] == "bytes 2-5/16"
        status, _, body = request(app, prefix + "/clip.mp4", "HEAD")
        assert status == 200 and body == b""
        status, headers, _ = request(app, prefix + "/old.svg", "GET")
        assert status == 200 and headers["content-type"] == "application/octet-stream"
        assert headers["content-disposition"].startswith("attachment") and "sandbox" in headers["content-security-policy"]
    for path in ("/files/../projects.json", "/files/..\\projects.json", "/files/clip.mp4:projects.json", "/files/.private.mp4", "/files/%2e%2e/projects.json"):
        assert request(app, path, "GET")[0] == 404


def test_managed_documents_download_and_images_preview(tmp_path):
    document = tmp_path / "storyboard.json"
    document.write_text('{"shots":[]}', encoding='utf-8')
    response = safe_file_response(document)
    assert response.headers["content-disposition"].startswith("attachment")
    assert response.headers["content-type"] == "application/octet-stream"
    image = tmp_path / "reference.png"
    Image.new("RGB", (2, 2), "white").save(image)
    response = safe_file_response(image)
    assert response.headers["content-disposition"].startswith("inline")


def test_image_validation_rejects_svg_and_invalid_files(tmp_path):
    png = tmp_path / "reference.png"
    Image.new("RGB", (2, 2), "white").save(png)
    image_is_valid(png)

    svg = tmp_path / "reference.svg"
    svg.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"/>')
    with pytest.raises(ValueError):
        image_is_valid(svg)

    fake_png = tmp_path / "fake.png"
    fake_png.write_bytes(b"not a PNG")
    with pytest.raises(ValueError):
        image_is_valid(fake_png)


def test_host_app_uses_local_http_security_and_no_static_output_mount():
    source = Path(__file__).resolve().parents[1] / "src/apps/comic_gen/api.py"
    host_app = source.read_text(encoding="utf-8-sig")
    assert "install_local_http_security(app)" in host_app
    assert not re.search(r"""StaticFiles\(\s*directory\s*=\s*["']output(?:/|["'])""", host_app)
    assert not re.search(r"""\.mount\(\s*(?:path\s*=\s*)?["']/files(?:/|["'])""", host_app)
