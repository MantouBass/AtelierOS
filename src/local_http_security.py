"""Local browser boundary. No API keys or workspace state enter this session."""
from __future__ import annotations

import hmac
import os
import re
import secrets
from urllib.parse import urlsplit

from starlette.middleware.cors import CORSMiddleware
from starlette.formparsers import MultiPartException
from starlette.responses import JSONResponse


SESSION_HEADER = "x-script-toolbox-session"
SAFE_METHODS = frozenset(("GET", "HEAD", "OPTIONS"))


def _port(name: str, default: str) -> str:
    value = os.getenv(name, default)
    return value if len(value) <= 5 and value.isdecimal() and 0 < int(value) < 65536 else default


def local_origins() -> set[str]:
    ports = {_port("SCRIPT_TOOLBOX_BACKEND_PORT", "17651"), _port("SCRIPT_TOOLBOX_FRONTEND_PORT", "3068")}
    return {f"http://{host}:{port}" for host in ("127.0.0.1", "localhost", "[::1]") for port in ports} | {
        "tauri://localhost", "https://tauri.localhost", "http://tauri.localhost"
    }


def request_body_limit(path: str) -> int:
    """Count actual ASGI bytes before multipart spooling, including boundaries."""
    mib = 1024 * 1024
    if re.fullmatch(r"/studio-plugins/[^/]+/uploads", path):
        return 100 * mib + mib
    if re.fullmatch(r"/studio-plugins/[^/]+/assist", path):
        # Allow four 6 MiB base64 images plus compile context and text attachments.
        return 28 * mib
    return 16 * mib


class RequestBodyTooLarge(MultiPartException):
    """Also triggers Starlette's explicit close of multipart spool files."""

    def __init__(self):
        super().__init__("Request body exceeds the upload limit")


class LocalHttpSecurity:
    def __init__(self, app, *, token: str | None = None):
        self.app = app
        self.token = token or secrets.token_urlsafe(32)
        self.origins = local_origins()
        backend_port = _port("SCRIPT_TOOLBOX_BACKEND_PORT", "17651")
        self.hosts = {f"{host}:{backend_port}" for host in ("127.0.0.1", "localhost", "[::1]")}

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers: dict[str, list[str]] = {}
        for key, value in scope.get("headers", ()):
            headers.setdefault(key.decode("latin-1").lower(), []).append(value.decode("latin-1"))
        host = headers.get("host", [])
        origin = headers.get("origin", [])
        fetch_site = headers.get("sec-fetch-site", [""])[0]
        path, method = scope["path"], scope.get("method", "GET").upper()
        local_media_referrer = False
        if method in ("GET", "HEAD") and re.fullmatch(r"/studio-plugins/[^/]+/media", path):
            referer = headers.get("referer", [])
            if len(referer) == 1:
                try:
                    parsed = urlsplit(referer[0])
                    local_media_referrer = not parsed.username and not parsed.password and f"{parsed.scheme}://{parsed.netloc}" in self.origins
                except ValueError:
                    pass
        trusted = len(host) == 1 and host[0].lower() in self.hosts
        trusted = trusted and (not origin or len(origin) == 1 and origin[0] in self.origins)
        trusted = trusted and (fetch_site != "cross-site" or bool(origin and origin[0] in self.origins) or local_media_referrer)
        def response(body, status=200, extra=None):
            values = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", **(extra or {})}
            if len(origin) == 1 and origin[0] in self.origins:
                values.update({"Access-Control-Allow-Origin": origin[0], "Vary": "Origin"})
            result = JSONResponse(body, status, headers=values)
            if method == "HEAD":
                result.body = b""
            return result
        if scope["type"] == "websocket":
            # There are no browser websocket endpoints in this application.
            return await send({"type": "websocket.close", "code": 1008})
        if not trusted:
            return await response({"detail": "请从本机 AtelierOS 页面操作"}, 403)(scope, receive, send)
        if path == "/local-session" and method in ("GET", "HEAD"):
            return await response({"token": self.token})(scope, receive, send)
        if method not in SAFE_METHODS:
            provided = headers.get(SESSION_HEADER, [])
            if len(provided) != 1 or not provided[0].isascii() or len(provided[0]) > 256 or not hmac.compare_digest(provided[0], self.token):
                return await response({"detail": "本机会话已更新，请刷新 AtelierOS 页面后再操作", "code": "local_session_required"}, 403)(scope, receive, send)
        limit = request_body_limit(path)
        lengths = headers.get("content-length", [])
        if lengths and (len(lengths) != 1 or len(lengths[0]) > 12 or not lengths[0].isascii() or not lengths[0].isdecimal() or "transfer-encoding" in headers):
            return await response({"detail": "请求长度无效"}, 400)(scope, receive, send)
        if lengths and int(lengths[0]) > limit:
            return await response({"detail": "上传或请求内容超过大小限制"}, 413)(scope, receive, send)
        count, exceeded, started = 0, False, False

        async def limited_receive():
            nonlocal count, exceeded
            message = await receive()
            if message["type"] == "http.request":
                count += len(message.get("body", b""))
                if count > limit:
                    exceeded = True
                    raise RequestBodyTooLarge()
            return message

        async def safe_send(message):
            nonlocal started
            if exceeded:
                # An endpoint may catch the read error. It still must not turn
                # an oversized request into a 500 or a successful upload.
                if message["type"] == "http.response.start" and not started:
                    started = True
                    await response({"detail": "上传或请求内容超过大小限制"}, 413)(scope, receive, send)
                return
            if message["type"] == "http.response.start":
                started = True
                extra = list(message.get("headers", ()))
                if not any(key.lower() == b"x-content-type-options" for key, _ in extra):
                    extra.append((b"x-content-type-options", b"nosniff"))
                message = {**message, "headers": extra}
            await send(message)

        try:
            await self.app(scope, limited_receive, safe_send)
        except Exception:
            if not exceeded:
                raise
            if not started:
                await response({"detail": "上传或请求内容超过大小限制"}, 413)(scope, receive, send)


def install_local_http_security(app):
    # Installed last: this is the outermost boundary, including CORS preflights.
    app.add_middleware(CORSMiddleware, allow_origins=sorted(local_origins()), allow_credentials=False,
                       allow_methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                       # Text requests carry their operation ID for deduplication and stop/status tracking.
                       allow_headers=["Content-Type", "Range", SESSION_HEADER, "X-Text-Operation-ID"],
                       expose_headers=["Content-Disposition", "Content-Range", "Accept-Ranges"])
    app.add_middleware(LocalHttpSecurity)
