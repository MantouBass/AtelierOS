"""Limit returned files to the registered plugin and its preflight media roots."""
from pathlib import Path
from urllib.parse import urlencode

from ...media_security import safe_file_response
from .registry import Mounted, external_directory

SUFFIXES = frozenset(".png .jpg .jpeg .webp .wav .flac .mp3 .m4a .ogg .aac .opus .mp4 .webm .md .json .abc .ass .srt .txt".split())
MEDIA_FIELDS = {"path", "thumbnail", "thumbnail_path", "reference_image", "first_frame", "last_frame", "tail_frame",
                "master_path", "url", "waveform_path", "preview_path", "bgm", "raw_video", "preview_video",
                "upscaled_video", "master_video", "mp3_path", "abc_path", "active_wav", "drive_wav", "staged_path",
                "master_flac", "master_mp3", "preview_audio", "cover_path", "subtitle_ass", "subtitle_srt",
                "readme_path", "subtitled_video"}
PRIVATE_FIELDS = {"project_path", "project_dir", "workspace_dir", "output_dir", "output_root", "legacy_workspace_dir"}
_STATE_MAP_PATHS = {("project", "stage_gates"): "unlocked", ("action_states",): "enabled"}


def media_roots(plugin: Mounted, preflight: dict) -> tuple[Path, ...]:
    roots = [plugin.plugin_dir]
    for key in ("workspace_dir", "output_root", "legacy_workspace_dir"):
        value = preflight.get(key)
        if isinstance(value, str) and value:
            try:
                resolved = external_directory(value)
            except (ValueError, OSError):
                continue
            if resolved not in roots:
                roots.append(resolved)
    return tuple(roots)


def media_path(plugin: Mounted, roots: tuple[Path, ...], value: str) -> Path:
    try:
        path = Path(value)
        if not path.is_absolute():
            path = plugin.plugin_dir / path
        if ".." in path.parts:
            raise ValueError
        path = path.resolve()
        if path.suffix.lower() in SUFFIXES and path.is_file() and any(path.is_relative_to(root) for root in roots):
            return path
    except (OSError, ValueError, RuntimeError):
        pass
    raise FileNotFoundError("素材不存在或超出插件允许范围")


def media_response(plugin: Mounted, roots: tuple[Path, ...], value: str, *, cache_inline: bool = True):
    return safe_file_response(media_path(plugin, roots, value), cache_inline=cache_inline)


def media_url(plugin: Mounted, roots: tuple[Path, ...], value: str) -> str | None:
    try:
        path = media_path(plugin, roots, value)
        version = path.stat().st_mtime_ns
    except OSError:
        return None
    return f"/studio-plugins/{plugin.manifest.id}/media?" + urlencode({"path": str(path), "v": version})


def _strip_private_fields(value, state_flag: str | None = None):
    if isinstance(value, dict):
        return {
            key: _strip_private_fields(item)
            for key, item in value.items()
            if key not in PRIVATE_FIELDS or (
                state_flag is not None and isinstance(item, dict) and isinstance(item.get(state_flag), bool)
            )
        }
    if isinstance(value, list):
        return [_strip_private_fields(item) for item in value]
    return value


def public_payload(value, plugin: Mounted, roots: tuple[Path, ...]):
    def convert(value, path):
        if path in _STATE_MAP_PATHS:
            return _strip_private_fields(value, _STATE_MAP_PATHS[path])
        if isinstance(value, list):
            return [convert(item, (*path, None)) for item in value]
        if isinstance(value, dict):
            return {
                key: media_url(plugin, roots, item) if key in MEDIA_FIELDS and isinstance(item, str)
                else [media_url(plugin, roots, frame) if isinstance(frame, str) else convert(frame, (*path, key, None))
                      for frame in item] if key == "qa_frames" and isinstance(item, list)
                else convert(item, (*path, key))
                for key, item in value.items() if key not in PRIVATE_FIELDS
            }
        return value

    return convert(value, ())
