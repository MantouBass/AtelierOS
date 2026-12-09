"""Image validation and passive local media responses."""
from __future__ import annotations

from collections import OrderedDict
import hashlib
from pathlib import Path
from threading import Lock
from typing import BinaryIO

from fastapi import HTTPException
from starlette.responses import FileResponse
from starlette.staticfiles import StaticFiles

IMAGE_EXTENSIONS = frozenset((".png", ".jpg", ".jpeg", ".webp"))
RASTER_EXTENSIONS = IMAGE_EXTENSIONS | {".gif", ".bmp", ".ico"}
AUDIO_EXTENSIONS = frozenset((".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".opus", ".weba"))
VIDEO_EXTENSIONS = frozenset((".mp4", ".webm", ".mov", ".avi", ".mkv"))
DOCUMENT_EXTENSIONS = frozenset((".txt", ".md", ".pdf", ".json"))
PASSIVE_EXTENSIONS = RASTER_EXTENSIONS | AUDIO_EXTENSIONS | VIDEO_EXTENSIONS
MIB = 1024 * 1024

_IMAGE_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP", ".gif": "GIF", ".bmp": "BMP", ".ico": "ICO"}
_IMAGE_HEADER_CACHE_LIMIT = 512
_image_header_cache: OrderedDict[bytes, str] = OrderedDict()
_image_header_cache_lock = Lock()


def _image_fingerprint(stream: BinaryIO) -> bytes:
    # Timestamps cannot reliably detect same-size, in-place edits on all filesystems.
    stream.seek(0)
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(128 * 1024), b""):
        digest.update(chunk)
    return digest.digest()


def image_is_valid(path: Path, *, reference: bool | None = True, decode: bool = True) -> None:
    """Validate an image, with content-keyed validation caching for passive previews."""
    from PIL import Image, UnidentifiedImageError

    suffix = path.suffix.lower()
    allowed = IMAGE_EXTENSIONS if reference else RASTER_EXTENSIONS
    if suffix not in allowed:
        raise ValueError("生图参考仅支持可解码的 PNG/JPEG/WebP 图片")
    expected_format = _IMAGE_FORMATS[suffix]
    try:
        with path.open("rb") as stream:
            cache_key = None
            if reference is None and not decode:
                cache_key = _image_fingerprint(stream)
                with _image_header_cache_lock:
                    if _image_header_cache.get(cache_key) == expected_format:
                        _image_header_cache.move_to_end(cache_key)
                        return
                stream.seek(0)
            with Image.open(stream) as image:
                if image.format != expected_format or image.width * image.height > 40_000_000 or max(image.size) > 16384:
                    raise ValueError("图片格式不匹配或尺寸过大，请使用4000万像素以内的图片")
                image.verify()
            if decode:
                stream.seek(0)
                with Image.open(stream) as image:
                    image.load()
            if cache_key is not None:
                if _image_fingerprint(stream) != cache_key:
                    raise ValueError("图片在校验期间发生变化，请重试")
                with _image_header_cache_lock:
                    _image_header_cache[cache_key] = expected_format
                    _image_header_cache.move_to_end(cache_key)
                    if len(_image_header_cache) > _IMAGE_HEADER_CACHE_LIMIT:
                        _image_header_cache.popitem(last=False)
    except (OSError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ValueError("文件不是有效的图片，请重新选择 PNG/JPEG/WebP 图片") from None


def safe_file_response(path, *, download: bool = False, cache_inline: bool = True) -> FileResponse:
    path = Path(path)
    inline = path.suffix.lower() in PASSIVE_EXTENSIONS and not download
    if inline and path.suffix.lower() in RASTER_EXTENSIONS:
        image_is_valid(path, reference=None, decode=False)
    return FileResponse(path, filename=path.name, content_disposition_type="inline" if inline else "attachment",
                        media_type=None if inline else "application/octet-stream", headers={
                            "X-Content-Type-Options": "nosniff",
                            "Content-Security-Policy": "default-src 'none'; sandbox",
                            "Referrer-Policy": "no-referrer",
                            "Cache-Control": "private, max-age=3600" if inline and cache_inline else "no-store",
                        })


class PassiveMediaFiles(StaticFiles):
    """Legacy aliases expose media, never database JSON or executable documents."""
    async def get_response(self, path, scope):
        normalized = path.replace("\\", "/")
        parts = normalized.split("/")
        extension = Path(normalized).suffix.lower()
        if any(part in (".", "..") or ":" in part or part.startswith(".") for part in parts if part) or extension not in PASSIVE_EXTENSIONS | {".svg"}:
            raise HTTPException(404, "素材不存在")
        response = await super().get_response(path, scope)
        full_path, stat = self.lookup_path(path)
        if stat and extension in RASTER_EXTENSIONS:
            try:
                image_is_valid(Path(full_path), reference=None, decode=False)
            except ValueError:
                raise HTTPException(404, "素材不是有效图片") from None
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
        response.headers["Referrer-Policy"] = "no-referrer"
        if extension == ".svg":
            passive = safe_file_response(Path(full_path))
            response.headers["Content-Type"] = "application/octet-stream"
            response.headers["Content-Disposition"] = passive.headers["Content-Disposition"]
        return response
