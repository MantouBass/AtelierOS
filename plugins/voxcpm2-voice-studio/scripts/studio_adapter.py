import argparse
import asyncio
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
DEFAULT_PROJECT_ID = "default_voice_studio"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
_REAL_STDOUT = sys.stdout


def _plugin_version() -> str:
    try:
        return (SKILL_DIR / "VERSION").read_text(encoding="utf-8-sig").strip() or "1.0.0"
    except (OSError, ValueError):
        return "1.0.0"


def _detect_comfy_root(cli_root: str = "") -> Path:
    for raw_root in (cli_root, os.environ.get("COMFYUI_ROOT")):
        if raw_root:
            candidate = Path(raw_root).expanduser().resolve()
            if (candidate / "ComfyUI" / "main.py").is_file():
                return candidate
    for candidate in (*SKILL_DIR.resolve().parents, Path.cwd().resolve()):
        if (candidate / "ComfyUI" / "main.py").is_file():
            return candidate
    raise FileNotFoundError("Could not locate the portable ComfyUI root")


def _shared_film_scripts(comfy_root: Path) -> Path:
    scripts = comfy_root / ".agents" / "skills" / "ai-film-studio" / "scripts"
    if not (scripts / "run_tts_audio.py").is_file():
        raise FileNotFoundError(scripts / "run_tts_audio.py")
    return scripts


def _normalize_comfy_base_url(raw_url: str) -> tuple[str, str, int]:
    value = raw_url.strip().rstrip("/")
    if "://" not in value:
        value = f"http://{value}"
    parts = urlsplit(value)
    if (parts.scheme not in {"http", "https"} or not parts.hostname
            or parts.username is not None or parts.query or parts.fragment):
        raise ValueError("Expected a ComfyUI HTTP or HTTPS base URL")
    port = parts.port
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    if port == 0:
        raise ValueError("ComfyUI port must be between 1 and 65535")
    return parts.geturl(), parts.hostname, port


def _active_comfy_url(host: str, port: int) -> str:
    address = f"[{host}]" if ":" in host else host
    return os.environ.get("STUDIO_COMFY_URL") or f"http://{address}:{port}"


def _apply_env_overrides(args: argparse.Namespace) -> tuple[str, int, Path, Path, Path]:
    comfy_root = _detect_comfy_root(getattr(args, "comfy_root", ""))
    raw_url = (getattr(args, "comfy_url", "") or os.environ.get("STUDIO_COMFY_URL")
               or os.environ.get("COMFYUI_URL") or "http://127.0.0.1:8188")
    comfy_url, host, port = _normalize_comfy_base_url(raw_url)
    output_root = (comfy_root / "ComfyUI" / "output" / "AI_Voice_Studio").resolve()
    ws_raw = getattr(args, "workspace_dir", "")
    workspace_dir = Path(ws_raw).expanduser().resolve() if ws_raw else output_root
    os.environ["COMFYUI_ROOT"] = str(comfy_root)
    os.environ["STUDIO_COMFY_URL"] = comfy_url
    film_scripts = comfy_root / ".agents" / "skills" / "ai-film-studio" / "scripts"
    sys.path.insert(0, str(film_scripts))
    return host, port, comfy_root, output_root, workspace_dir


class _JsonlLogStream(io.TextIOBase):
    def __init__(self, stream_name: str) -> None:
        super().__init__()
        self._stream_name = stream_name

    def write(self, value: str) -> int:
        for text in value.splitlines():
            if text.strip():
                _emit_event("log", stream=self._stream_name, text=text)
        return len(value)


def _emit_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False), file=_REAL_STDOUT, flush=True)


def _emit_event(
    event: str | dict[str, Any] | io.TextIOBase,
    payload: dict[str, Any] | None = None,
    /,
    **details: Any,
) -> None:
    if isinstance(event, str):
        _emit_json({"event": event, **details})
    elif isinstance(event, dict):
        _emit_json(event)
    elif isinstance(payload, dict):
        _emit_json(payload)
    else:
        raise TypeError("Expected an event name or a dictionary payload")


def _load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return data


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _check_comfy_http(host: str, port: int) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{_active_comfy_url(host, port)}/system_stats", timeout=2) as response:
            return response.status == 200
    except OSError:
        return False


def _load_run_params(args: argparse.Namespace) -> dict[str, Any]:
    params_file = getattr(args, "params_file", None)
    if params_file and params_file != "-":
        return _load_json(Path(params_file).expanduser())
    raw_json = sys.stdin.read().lstrip("\ufeff") if params_file == "-" else getattr(args, "params_json", None)
    if raw_json is None:
        return {}
    params = json.loads(raw_json)
    if not isinstance(params, dict):
        raise ValueError("Run parameters must be a JSON object")
    return params


def _resolve_portable_file(raw_path: str | Path | None, project_dir: Path, output_root: Path) -> Path | None:
    if not raw_path:
        return None
    path = Path(raw_path).expanduser()
    if path.is_absolute():
        return path.resolve()
    project_path = (project_dir / path).resolve()
    if project_path.is_file():
        return project_path
    output_path = (output_root / path).resolve()
    return output_path if output_path.is_file() else project_path


def _ensure_voice_manifest(
    workspace_dir: Path, project_id: str = DEFAULT_PROJECT_ID
) -> tuple[Path, dict[str, Any]]:
    pid = (project_id or DEFAULT_PROJECT_ID).strip() or DEFAULT_PROJECT_ID
    if ".." in pid or pid.endswith(".") or re.search(r'[<>:"/\\|?*\x00-\x1f]', pid):
        raise ValueError("project_id must be a valid directory name")
    if getattr(os.path, "isreserved", lambda _p: False)(pid):
        raise ValueError("project_id must be a valid directory name")

    workspace = workspace_dir.resolve()
    pdir = (workspace / pid).resolve()
    if workspace not in pdir.parents:
        raise ValueError("project_id must resolve inside the workspace")

    mpath = pdir / "voice_manifest.json"
    if mpath.exists():
        data = json.loads(mpath.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("voice_manifest.json must contain a JSON object")
    else:
        data = {
            "project_id": pid,
            "title": "VoxCPM2 声优配音室",
            "active_voice_id": "",
            "voices": {},
            "tracks": [],
        }
        _atomic_write_json(mpath, data)
    if not isinstance(data.get("voices"), dict):
        data["voices"] = {}
    if not isinstance(data.get("tracks"), list):
        data["tracks"] = []
    return mpath, data


def _runtime_checks(comfy_root: Path, *, include_python: bool) -> list[dict[str, Any]]:
    python_exe = None
    configured_ffmpeg = None
    config_error = ""
    models_ok = False
    model_detail = "VoxCPM2 model validation failed"
    sys.path.insert(0, str(_shared_film_scripts(comfy_root)))
    try:
        with contextlib.redirect_stdout(sys.stderr):
            try:
                import studio_config as sc

                if include_python:
                    python_exe = sc.PYTHON_EXE
                configured_ffmpeg = sc.FFMPEG_EXE
            except Exception as exc:
                config_error = str(exc)
            try:
                import run_tts_audio as rta

                models_ok = rta.validate_voxcpm2_models() is not False
                if models_ok:
                    model_detail = "VoxCPM2 models validated"
            except Exception as exc:
                model_detail = str(exc)
    finally:
        sys.path.pop(0)

    ffmpeg_exe = shutil.which("ffmpeg")
    if configured_ffmpeg and Path(configured_ffmpeg).is_file():
        ffmpeg_exe = str(configured_ffmpeg)
    checks = [
        {
            "id": "voxcpm2_models", "required": True,
            "status": "ok" if models_ok else "error", "detail": model_detail,
        },
        {
            "id": "ffmpeg", "required": True,
            "status": "ok" if ffmpeg_exe else "error",
            "detail": ffmpeg_exe or config_error or "FFmpeg executable is missing",
        },
    ]
    if include_python:
        python_ok = bool(python_exe and Path(python_exe).is_file())
        checks.insert(0, {
            "id": "python_runtime", "required": True,
            "status": "ok" if python_ok else "error",
            "detail": str(python_exe) if python_ok else config_error or "Python executable is missing",
        })
    return checks


def cmd_preflight(args: argparse.Namespace) -> int:
    payload = {
        "contract_version": "1.0.0",
        "plugin_id": "voxcpm2-voice-studio",
        "plugin_version": _plugin_version(),
    }
    try:
        host, port, comfy_root, output_root, workspace_dir = _apply_env_overrides(args)
    except Exception as exc:
        _emit_json({**payload, "status": "blocked", "checks": [], "error": str(exc)})
        return 3

    online = _check_comfy_http(host, port)
    checks = [{
        "id": "comfyui_service", "required": False,
        "status": "ok" if online else "warn",
        "detail": "ComfyUI is online" if online else "ComfyUI is offline",
    }]
    checks.extend(_runtime_checks(comfy_root, include_python=True))
    blocked = any(check["required"] and check["status"] == "error" for check in checks)
    _emit_json({
        **payload,
        "status": "blocked" if blocked else ("warn" if any(c["status"] == "warn" for c in checks) else "ok"),
        "comfy_url": _active_comfy_url(host, port),
        "comfy_online": online,
        "workspace_dir": str(workspace_dir),
        "output_root": str(output_root),
        "checks": checks,
    })
    return 3 if blocked else 0


def cmd_capabilities(args: argparse.Namespace) -> int:
    _apply_env_overrides(args)
    plugin = json.loads((SKILL_DIR / "studio.plugin.json").read_text(encoding="utf-8"))
    _emit_json({
        "contract_version": "1.0.0",
        "plugin_id": "voxcpm2-voice-studio",
        "plugin_version": _plugin_version(),
        "layout_mode": "workbench",
        "controls": plugin["controls"],
        "actions": [
            {"id": "generate_audio", "label": "立即生成 48kHz 音频", "cost": "zero_token"},
            {"id": "select_voice_take", "label": "拍板选定试音轨", "cost": "zero_token"},
            {"id": "archive_voice", "label": "归档至全局声优库", "cost": "zero_token"},
            {"id": "delete_asset", "label": "删除音频", "cost": "zero_token"},
            {"id": "start_comfyui", "label": "手动启动本机 ComfyUI", "cost": "zero_token"},
            {"id": "stop_comfyui", "label": "手动停止本机 ComfyUI", "cost": "zero_token"},
        ],
    })
    return 0


def _voice_project_item(path, data):
    from datetime import datetime, timezone

    manifest_path = path / "voice_manifest.json"
    return {
        "project_id": data.get("project_id") or path.name,
        "title": str(data.get("title") or "VoxCPM2 声优配音室"),
        "workspace_dir": str(path),
        "project_path": str(manifest_path),
        "updated_at": data.get("updated_at") or datetime.fromtimestamp(
            manifest_path.stat().st_mtime, timezone.utc
        ).isoformat(),
    }


def cmd_projects(args: argparse.Namespace) -> int:
    _, _, _, _, workspace_dir = _apply_env_overrides(args)
    workspace = workspace_dir.resolve()
    projects = []
    if workspace.is_dir():
        for path in sorted(workspace.iterdir()):
            manifest_path = path / "voice_manifest.json"
            if not path.is_dir() or workspace not in path.resolve().parents or not manifest_path.is_file():
                continue
            try:
                data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            except (ValueError, OSError):
                data = {}
            projects.append(_voice_project_item(path, data if isinstance(data, dict) else {}))
    if not projects:
        manifest_path, data = _ensure_voice_manifest(workspace_dir)
        projects.append(_voice_project_item(manifest_path.parent, data))
    _emit_json({
        "contract_version": "1.0.0",
        "plugin_id": "voxcpm2-voice-studio",
        "workspace_dir": str(workspace_dir),
        "projects": projects,
    })
    return 0


def _emit_validation(errors: list[str]) -> int:
    passed = not errors
    exit_code = 0 if passed else 2
    _emit_json({
        "contract_version": "1.0.0",
        "plugin_id": "voxcpm2-voice-studio",
        "passed": passed,
        "exit_code": exit_code,
        "errors": errors,
        "warnings": [],
        "summary": "VoxCPM2 and FFmpeg checks passed" if passed else "Validation failed",
    })
    return exit_code


def cmd_validate(args: argparse.Namespace) -> int:
    _, _, comfy_root, _, _ = _apply_env_overrides(args)
    checks = _runtime_checks(comfy_root, include_python=False)
    errors = [f"{check['id']}: {check['detail']}" for check in checks if check["status"] == "error"]
    return _emit_validation(errors)


def _voice_deck_wav(record, pdir, output_root):
    for field in ("project_wav", "raw_output_path", "wav_path", "path", "wav"):
        raw = record.get(field)
        if raw:
            fpath = _resolve_portable_file(raw, pdir, output_root)
            if fpath is not None and fpath.is_file():
                return fpath
    return None


def _voice_deck_takes(vid, voice):
    takes = voice.get("audition_takes") or []
    if not takes:
        yield f"{vid}:master", "master", voice, True
        return
    selected_take = voice.get("selected_take")
    for index, take in enumerate(takes, start=1):
        fallback_code = "ABC"[index - 1] if index <= 3 else str(index)
        code = str(take.get("take") or take.get("take_code") or take.get("label") or fallback_code).upper()
        selected = code == str(selected_take).upper() if selected_take else bool(take.get("selected"))
        yield f"{vid}:{code}", code, take, selected


def _voice_deck_tracks(data):
    for index, track in enumerate(data.get("tracks", []), start=1):
        yield str(track.get("id") or track.get("track_id") or f"track_{index}"), track


def _voice_deck_metrics(record):
    qc = record.get("qc") or {}
    f0_stats = record.get("f0_stats") or {}
    return {
        "f0_median_hz": record.get("f0_median_hz", qc.get("f0_median_hz", f0_stats.get("median_hz"))),
        "centroid_hz": record.get("centroid_hz", qc.get("centroid_hz", f0_stats.get("centroid_hz"))),
        "f0_drift_pct": record.get("f0_drift_pct", qc.get("f0_drift_pct")),
    }


def _voice_deck_duration(record):
    return record.get(
        "duration_sec", record.get("duration", record.get("duration_s", record.get("duration_seconds", 0)))
    )


def _voice_deck_export(item_id, title, fpath):
    return {
        "kind": "audio", "id": item_id, "title": title, "path": str(fpath),
        "source_plugin": "voxcpm2-voice-studio",
    }


def cmd_manifest(args: argparse.Namespace) -> int:
    host, port, _, output_root, workspace_dir = _apply_env_overrides(args)
    mpath, data = _ensure_voice_manifest(workspace_dir, args.project_id)
    pdir = mpath.parent
    auditions, tracks, shelf_exports = [], [], []
    for vid, vrec in data.get("voices", {}).items():
        cast_label = vrec.get("cast_label") or vid
        voice_title = vrec.get("title") or cast_label
        voice_takes = []
        selected_path = None
        for take_id, take_code, take, selected in _voice_deck_takes(vid, vrec):
            fpath = _voice_deck_wav(take, pdir, output_root)
            if fpath is None:
                continue
            title = str(take.get("title") or (voice_title if take_code == "master" else f"{voice_title} · {take_code}"))
            dur = _voice_deck_duration(take)
            metrics = _voice_deck_metrics(take)
            f0, centroid = metrics["f0_median_hz"], metrics["centroid_hz"]
            badges = ["已选定"] if selected else []
            if f0 is not None:
                badges.append(f"F0 {f0} Hz")
            if centroid is not None:
                badges.append(f"频谱质心 {centroid} Hz")
            actions = []
            if take_code in ("A", "B", "C"):
                actions.append({
                    "id": "select_voice_take", "label": "拍板此轨",
                    "params": {"voice_id": vid, "take": take_code},
                })
            actions.extend([
                {
                    "id": "archive_voice", "label": "归档至声优库",
                    "params": {"voice_id": vid, "take": take_code, "cast_label": cast_label},
                },
                {
                    "id": "delete_asset", "label": "删除", "variant": "danger",
                    "confirm": f"确认删除试音「{title}」？",
                    "params": {"kind": "audition", "voice_id": vid, "take": take_code, "item_id": take_id},
                },
            ])
            voice_takes.append({
                "id": take_id, "title": title, "status": "ready",
                "url": str(fpath), "path": str(fpath), "duration": dur, "duration_sec": dur,
                "selected": selected, "f0_median_hz": f0, "centroid_hz": centroid,
                "badges": badges, "actions": actions,
            })
            if selected:
                selected_path = fpath
        if voice_takes:
            auditions.append({"id": vid, "title": str(voice_title), "takes": voice_takes})
        master_path = _voice_deck_wav(vrec, pdir, output_root) or selected_path
        if master_path is not None:
            shelf_exports.append(_voice_deck_export(f"{vid}:master", str(voice_title), master_path))

    for tid, track in _voice_deck_tracks(data):
        fpath = _voice_deck_wav(track, pdir, output_root)
        if fpath is None:
            continue
        title = str(track.get("title") or track.get("label") or tid)
        dur = _voice_deck_duration(track)
        drift = _voice_deck_metrics(track)["f0_drift_pct"]
        tracks.append({
            "id": tid, "title": title, "status": "ready",
            "url": str(fpath), "path": str(fpath), "duration": dur, "duration_sec": dur,
            "f0_drift_pct": drift, "badges": [] if drift is None else [f"F0 漂移 {drift}%"],
            "actions": [{
                "id": "delete_asset", "label": "删除", "variant": "danger",
                "confirm": f"确认删除配音轨「{title}」？",
                "params": {"kind": "track", "item_id": tid},
            }],
        })
        shelf_exports.append(_voice_deck_export(tid, title, fpath))

    auditions_heading = "① 声优捏声试音池（3 选 1 定角并可归档至全局声优库）"
    tracks_heading = "② 可控克隆成品配音轨（48kHz VoxCPM2 WAV）"
    _emit_json({
        "contract_version": "1.0.0",
        "plugin_id": "voxcpm2-voice-studio",
        "plugin_version": _plugin_version(),
        "layout_mode": "workbench",
        "comfy_url": _active_comfy_url(host, port),
        "project": {
            "project_id": data["project_id"],
            "title": str(data.get("title") or "VoxCPM2 声优配音室"),
            "project_path": str(mpath), "project_dir": str(pdir), "output_dir": str(output_root),
        },
        "surfaces": {
            "audio_deck": {
                "auditions_heading": auditions_heading, "auditionsHeading": auditions_heading,
                "tracks_heading": tracks_heading, "tracksHeading": tracks_heading,
                "auditions": auditions, "tracks": tracks,
            },
            "artifact_shelf": {"exports": shelf_exports},
        },
    })
    return 0


def _remove_deck_record(container, record) -> bool:
    if isinstance(container, dict):
        for key, value in container.items():
            if value is record:
                del container[key]
                return True
            if _remove_deck_record(value, record):
                return True
    elif isinstance(container, list):
        for index, value in enumerate(container):
            if value is record:
                del container[index]
                return True
            if _remove_deck_record(value, record):
                return True
    return False


def _handle_clone_audio(args, params, host, port, pdir, mpath, data, seed) -> int:
    import asyncio
    import re
    import shutil
    import time
    from contextlib import redirect_stderr, redirect_stdout
    from datetime import datetime, timezone

    import studio_config as sc
    import run_tts_audio as rta

    project_id = data["project_id"]

    def invalid_input(summary: str) -> int:
        _emit_event({
            "event": "result", "action": args.action, "project_id": project_id,
            "ok": False, "exit_code": 2, "summary": summary,
        })
        return 2

    speech_text = str(params.get("speech_text") or "").strip()
    if not speech_text:
        return invalid_input("请填写配音台词 / 旁白正文 (speech_text)")

    ref_raw = params.get("reference_audio")
    if isinstance(ref_raw, dict):
        ref_raw = ref_raw.get("path")
    ref_raw = str(ref_raw or "").strip()
    cast_voice = str(params.get("cast_voice") or "").strip()
    prosody_instruct = str(params.get("prosody_instruct") or "").strip()
    intensity = str(params.get("intensity") or "dramatic").strip().lower()
    if intensity not in ("calm", "dramatic", "climax"):
        intensity = "dramatic"
    cfg_value = float(params.get("cfg_value", rta.DEFAULT_VOXCPM2_CLONE_CFG))
    inference_timesteps = int(params.get("inference_timesteps", rta.DEFAULT_VOXCPM2_TIMESTEPS))

    def first_existing_path(*paths) -> Path | None:
        for value in paths:
            if value:
                candidate = Path(value).expanduser()
                if candidate.is_file():
                    return candidate
        return None

    voices = data["voices"]
    ref_src: Path | None = None
    ref_label: str = ""
    if ref_raw:
        ref_path = Path(ref_raw).expanduser()
        candidates = [ref_path]
        if not ref_path.is_absolute():
            candidates.extend((pdir / ref_raw, sc.INPUT_DIR / ref_raw))
        ref_src = first_existing_path(*candidates)
        if ref_src is None:
            return invalid_input(f"找不到参考音频 (reference_audio)：{ref_raw}")
        ref_label = ref_src.stem
    elif cast_voice:
        voice = voices.get(cast_voice) or {}
        cast_dir = rta.STUDIO_CAST_LIBRARY_DIR
        ref_src = first_existing_path(
            voice.get("project_wav"), voice.get("raw_output_path"),
            cast_dir / f"Cast_{cast_voice}.wav", cast_dir / cast_voice,
        )
        index_path = cast_dir / "cast_index.json"
        if ref_src is None and index_path.is_file():
            try:
                cast_index = json.loads(index_path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                cast_index = {}
            if isinstance(cast_index, dict):
                entry = cast_index.get(cast_voice)
                if isinstance(entry, dict):
                    ref_src = first_existing_path(entry.get("wav_path"))
                if ref_src is None:
                    ref_src = first_existing_path(*(
                        entry.get("wav_path") for entry in cast_index.values()
                        if isinstance(entry, dict) and entry.get("label") == cast_voice
                    ))
        if ref_src is None:
            return invalid_input(f"找不到声优参考音频 (cast_voice)：{cast_voice}")
        ref_label = cast_voice
    else:
        active_id = data.get("active_voice_id") or (next(iter(voices), "") if len(voices) == 1 else "")
        voice = voices.get(active_id) or {}
        ref_src = first_existing_path(
            voice.get("project_wav"), voice.get("staged_input_path"), voice.get("raw_output_path"),
        )
        ref_label = active_id

    if ref_src is None or not ref_src.is_file():
        return invalid_input("未找到可用参考声优音频，请先捏声选角、输入已归档声优代号或上传参考音频")

    ref_key = re.sub(r"[^\w-]+", "_", ref_label).strip("_") or "ref"
    staged_name = f"VoiceStudio_{project_id}_{ref_key}.wav"
    staged_dst = sc.INPUT_DIR / staged_name
    rta.convert_to_pcm_wav(ref_src, staged_dst, sample_rate=48000, channels=1, trim_silence=True)

    track_id = f"speech_{time.strftime('%Y%m%d_%H%M%S')}_{seed % 10000:04d}"
    project = {
        "project_id": project_id,
        "voice_assets": [{"id": ref_key, "save_as": staged_name}],
        "sequences": [{
            "id": track_id,
            "mode": "standalone",
            "narration": {
                "voice": ref_key, "text": speech_text, "prosody_instruct": prosody_instruct,
                "intensity": intensity, "cfg_value": cfg_value,
                "inference_timesteps": inference_timesteps, "seed": seed,
            },
            "segments": [{"duration": 6}],
        }],
    }
    _emit_event({
        "event": "start", "action": args.action, "project_id": project_id,
        "message": f"开始生成配音 {track_id}",
    })
    _emit_event({
        "event": "progress", "action": args.action, "project_id": project_id,
        "percent": 15, "message": "正在准备配音任务",
    })

    original_output_dir = rta.studio_output_dir
    try:
        rta.studio_output_dir = lambda _pid, sub="": (pdir / sub) if sub else pdir
        with redirect_stdout(_JsonlLogStream("stdout")), redirect_stderr(_JsonlLogStream("stderr")):
            jobs = rta.prepare_narration_jobs(project, pdir, strict_voice_files=True)
            results = asyncio.run(rta.execute_narration_jobs(host, port, jobs, resume=False, free_after=True))
    finally:
        rta.studio_output_dir = original_output_dir

    res0 = results[0] if isinstance(results, list) and results else {}
    if res0.get("error") or res0.get("ok") is False:
        raise RuntimeError(res0.get("error") or f"配音 {track_id} 生成失败")

    nar_wav = pdir / "audio" / "narration" / f"{track_id}.wav"
    final_wav = pdir / "audio" / "speech" / f"{track_id}.wav"
    final_wav.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(nar_wav, final_wav)
    dur = rta.probe_audio_duration(final_wav)
    f0_stats = rta.probe_voice_f0_hz(final_wav) or {}
    track = {
        "id": track_id,
        "title": speech_text[:40],
        "path": str(final_wav),
        "wav_path": str(final_wav),
        "text": speech_text,
        "voice_id": ref_key,
        "prosody_instruct": prosody_instruct,
        "intensity": intensity,
        "cfg_used": res0.get("cfg_used", cfg_value),
        "f0_drift_pct": res0.get("f0_drift_pct"),
        "f0_median_hz": f0_stats.get("f0_median_hz", f0_stats.get("median_hz")),
        "centroid_hz": f0_stats.get("centroid_hz", f0_stats.get("spectral_centroid_hz")),
        "duration_sec": dur,
        "seed_used": res0.get("seed_used", seed),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    data["tracks"] = [track, *data["tracks"]][:200]
    _atomic_write_json(mpath, data)

    _emit_event({"event": "artifact", "kind": "audio", "item_id": track_id, "path": str(final_wav)})
    _emit_event({
        "event": "result", "action": args.action, "project_id": project_id,
        "ok": True, "exit_code": 0, "summary": f"已生成配音 {track_id}", "refresh_manifest": True,
    })
    return 0


def _handle_generate_audio(args, params, host, port, comfy_root, output_root, workspace_dir) -> int:
    import asyncio
    import random
    import re
    from contextlib import redirect_stderr, redirect_stdout
    from datetime import datetime, timezone

    import run_tts_audio as rta

    seed = params.get("seed")
    if isinstance(seed, str):
        seed = seed.strip()
        if re.fullmatch(r"[+-]?\d+", seed):
            seed = int(seed)
    if seed is None or seed == "":
        seed = random.randint(1, 2_147_483_647)
    if type(seed) is not int or seed < 0:
        raise ValueError("seed must be a non-negative integer")

    mode = params.get("mode", "design")
    if mode not in ("design", "clone"):
        raise ValueError("mode must be design or clone")
    mpath, data = _ensure_voice_manifest(workspace_dir, args.project_id)
    pdir = mpath.parent
    if mode == "clone":
        return _handle_clone_audio(args, params, host, port, pdir, mpath, data, seed)

    voice_name = str(params.get("voice_name") or "").strip()
    voice_id = re.sub(r"[^\w-]+", "_", voice_name).strip("_") or "narrator_01"
    voice_role = params.get("voice_role", "narrator")
    if voice_role not in ("narrator", "character"):
        raise ValueError("voice_role must be narrator or character")
    gender = params.get("gender", "neutral")
    age_group = params.get("age_group", "adult")
    voice_instruct = str(params.get("voice_instruct") or "").strip()
    sample_text = str(params.get("sample_text") or "")
    if not voice_instruct or not sample_text.strip():
        _emit_event({
            "event": "result", "action": args.action, "project_id": data["project_id"],
            "ok": False, "exit_code": 2,
            "summary": "请填写声线描述 (voice_instruct) 和试音台词 (sample_text)",
        })
        return 2
    takes_n = params.get("audition_takes", 3)
    if isinstance(takes_n, str) and takes_n.strip() in ("1", "3"):
        takes_n = int(takes_n)
    if type(takes_n) is not int or takes_n not in (1, 3):
        raise ValueError("audition_takes must be 1 or 3")

    register_prefixes = {
        ("male", "child"): "儿童男声自然中高音区，",
        ("male", "young"): "青年男声自然中音区，",
        ("male", "adult"): "成年男声自然中低音区，",
        ("male", "middle"): "中年男声自然中低音区，",
        ("male", "elder"): "老年男声自然中低音区，",
        ("female", "child"): "儿童女声自然中高音区，",
        ("female", "young"): "青年女声自然中高音区，",
        ("female", "adult"): "成年女声自然中音区，",
        ("female", "middle"): "中年女声自然中音区，",
        ("female", "elder"): "老年女声自然中低音区，",
        ("neutral", "child"): "儿童中性声线自然中高音区，",
        ("neutral", "young"): "青年中性声线自然中音区，",
        ("neutral", "adult"): "成年中性声线自然中音区，",
        ("neutral", "middle"): "中年中性声线自然中音区，",
        ("neutral", "elder"): "老年中性声线自然中低音区，",
    }
    register_prefix = register_prefixes.get((gender, age_group))
    if register_prefix is None:
        raise ValueError("Invalid gender or age_group")
    register_pattern = (
        r"低音|中低音|中音|中高音|高音|低沉|醇厚|偏低|偏高|"
        r"(?<![A-Za-z])(?:mid-low|low|mid|alto|baritone|tenor)(?![A-Za-z])"
    )
    full_instruct = voice_instruct
    if not re.search(register_pattern, voice_instruct, re.IGNORECASE):
        full_instruct = register_prefix + voice_instruct

    project_id = data["project_id"]
    save_as = f"Voice_{project_id}_{voice_id}.wav"
    project = {
        "project_id": project_id,
        "voice_assets": [{
            "id": voice_id,
            "role": voice_role,
            "save_as": save_as,
            "instruct": full_instruct,
            "sample_text": sample_text,
            "audition_takes": takes_n,
            "seed": seed,
        }],
    }
    _emit_event({
        "event": "start", "action": "generate_audio", "project_id": project_id,
        "message": f"开始生成声线 {voice_id}",
    })
    _emit_event({
        "event": "progress", "action": "generate_audio", "project_id": project_id,
        "percent": 15, "message": f"正在准备 {takes_n} 条试音",
    })

    original_output_dir = rta.studio_output_dir
    try:
        rta.studio_output_dir = lambda _pid, sub="": (pdir / sub) if sub else pdir
        with redirect_stdout(_JsonlLogStream("stdout")), redirect_stderr(_JsonlLogStream("stderr")):
            jobs, _ = rta.prepare_voice_jobs(project, pdir, default_audition_takes=takes_n)
            results = asyncio.run(rta.execute_voice_jobs(host, port, jobs, free_after=True))
    finally:
        rta.studio_output_dir = original_output_dir

    result = next((item for item in (results if isinstance(results, list) else []) if isinstance(item, dict) and item.get("id") == voice_id), results[0] if isinstance(results, list) and results else (results.get(voice_id) if isinstance(results, dict) else None))
    if not result:
        raise RuntimeError(f"未生成声线 {voice_id}")
    if result.get("error") or result.get("ok") is False:
        raise RuntimeError(result.get("error") or f"声线 {voice_id} 生成失败")

    rec = {
        "id": voice_id,
        "title": voice_name or voice_id,
        "role": voice_role,
        "save_as": save_as,
        "instruct": full_instruct,
        "sample_text": sample_text,
        "selected_take": result.get("selected_take"),
        "audition_takes": result.get("audition_takes") or [],
        "f0_stats": result.get("f0_stats") or {},
        "duration_seconds": result.get("duration_seconds", _voice_deck_duration(result)),
        "project_wav": result.get("project_wav"),
        "staged_input_path": result.get("staged_input_path"),
        "raw_output_path": result.get("raw_output_path"),
        "seed_used": result.get("seed_used", seed),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    data["voices"][voice_id] = rec
    data["active_voice_id"] = voice_id
    _atomic_write_json(mpath, data)

    _emit_event({"event": "artifact", "kind": "audio", "item_id": voice_id, "path": rec["project_wav"]})
    _emit_event({
        "event": "result", "action": "generate_audio", "project_id": project_id,
        "ok": True, "exit_code": 0, "summary": f"已生成声线 {voice_id}", "refresh_manifest": True,
    })
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    from contextlib import redirect_stdout

    host, port, comfy_root, output_root, workspace_dir = _apply_env_overrides(args)
    import studio_config as sc
    import run_tts_audio as rta

    params = _load_run_params(args)
    action = args.action

    if action in ("start_comfyui", "stop_comfyui"):
        script = comfy_root / ".agents" / "skills" / "ai-film-studio" / "scripts" / f"{action}.py"
        _emit_event(_REAL_STDOUT, {"event": "start", "action": action})
        completed = subprocess.run(
            [str(sc.PYTHON_EXE), "-X", "utf8", str(script)],
            cwd=str(comfy_root), capture_output=True, encoding="utf-8", errors="replace",
            creationflags=_NO_WINDOW,
        )
        for stream, output in (("stdout", completed.stdout), ("stderr", completed.stderr)):
            for line in output.splitlines():
                _emit_event(_REAL_STDOUT, {
                    "event": "log", "action": action, "stream": stream, "message": line,
                })
        _emit_event(_REAL_STDOUT, {
            "event": "result", "action": action, "ok": completed.returncode == 0,
            "exit_code": completed.returncode, "refresh_manifest": False,
        })
        return completed.returncode

    if action in ("select_voice_take", "archive_voice"):
        vid = params["voice_id"]
        mpath, data = _ensure_voice_manifest(workspace_dir, args.project_id)
        pdir = mpath.parent
        vrec = data["voices"][vid]
        save_as = vrec.get("save_as") or f"Voice_{data['project_id']}_{vid}.wav"
        asset = {"id": vid, "save_as": save_as}
        project = {"project_id": data["project_id"], "voice_assets": [asset]}
        with redirect_stdout(sys.stderr):
            if action == "select_voice_take":
                tcode = str(params["take"]).upper()
                rta.select_voice_take(project, pdir, data, vid, tcode)
                data["active_voice_id"] = vid
            else:
                take = params.get("take")
                cast_label = params.get("cast_label")
                asset.update(role=vrec.get("role") or vid, instruct=vrec.get("instruct") or "",
                             sample_text=vrec.get("sample_text") or "")
                project_wav = _voice_deck_wav(vrec, pdir, output_root) or (pdir / save_as)
                project_wav_exists = project_wav.is_file() and pdir.resolve() in project_wav.resolve().parents
                if take in ("A", "B", "C") and (vrec.get("selected_take") != take or not project_wav_exists):
                    rta.select_voice_take(project, pdir, data, vid, take)
                rec = rta.archive_voice_to_cast_library(project, pdir, data, vid, cast_label=cast_label or None)
                data.setdefault("archived_cast", {})[rec["cast_id"]] = rec
        _atomic_write_json(mpath, data)
        _emit_event(_REAL_STDOUT, {"event": "result", "action": action, "ok": True, "refresh_manifest": True})
        return 0

    if action == "delete_asset":
        kind = params["kind"]
        vid = params.get("voice_id")
        take = params.get("take")
        item_id = params.get("item_id")
        mpath, data = _ensure_voice_manifest(workspace_dir, args.project_id)
        pdir = mpath.parent
        voices = data.get("voices", {})
        vrec = voices.get(vid)
        record = None
        if kind == "audition" and vrec is not None:
            for take_id, take_code, candidate, _ in _voice_deck_takes(vid, vrec):
                if (item_id is None or item_id == take_id) and (take is None or take == take_code):
                    if item_id is None and take is None:
                        break
                    record = candidate
                    if take_code == "master":
                        kind = "voice"
                    elif _remove_deck_record(vrec, record) and vrec.get("selected_take") == take_code:
                        vrec.pop("selected_take", None)
                    break
        if kind == "voice" and vrec is not None:
            record = vrec if record is None else record
            voices.pop(vid)
            if data.get("active_voice_id") == vid:
                data.pop("active_voice_id", None)
        elif kind == "track":
            for tid, candidate in _voice_deck_tracks(data):
                if tid == item_id:
                    record = candidate
                    _remove_deck_record(data, record)
                    break
        elif kind not in ("audition", "voice"):
            raise ValueError(f"未知资源类型: {kind}")

        fpath = _voice_deck_wav(record, pdir, output_root) if record is not None else None
        if fpath is not None:
            fpath = fpath.resolve()
            if (
                fpath.suffix.lower() == ".wav"
                and (pdir.resolve() in fpath.parents or output_root.resolve() in fpath.parents)
                and all(part.lower() != "studio_voice_cast" for part in fpath.parts)
            ):
                fpath.unlink(missing_ok=True)
        _atomic_write_json(mpath, data)
        _emit_event(_REAL_STDOUT, {
            "event": "result", "action": action, "ok": True,
            "refresh_manifest": True, "refresh_projects": True,
        })
        return 0

    if action == "generate_audio":
        return _handle_generate_audio(args, params, host, port, comfy_root, output_root, workspace_dir)

    _emit_event(_REAL_STDOUT, {
        "event": "result", "action": action, "ok": False, "exit_code": 2, "summary": f"未知动作: {action}",
    })
    return 2


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--comfy-root")
    common.add_argument("--comfy-url")
    common.add_argument("--workspace-dir")
    project = argparse.ArgumentParser(add_help=False)
    project.add_argument("--project", "--project-id", dest="project_id", default=DEFAULT_PROJECT_ID)
    parser = argparse.ArgumentParser(description="VoxCPM2 Voice Studio adapter", parents=[common])
    commands = parser.add_subparsers(dest="command", required=True)
    for name, handler in (("preflight", cmd_preflight), ("capabilities", cmd_capabilities),
                          ("projects", cmd_projects)):
        commands.add_parser(name, parents=[common]).set_defaults(handler=handler)
    commands.add_parser("validate", parents=[common, project]).set_defaults(handler=cmd_validate)
    manifest = commands.add_parser("manifest", parents=[common, project])
    manifest.add_argument("--stage")
    manifest.set_defaults(handler=cmd_manifest)
    run = commands.add_parser("run", parents=[common, project])
    run.add_argument("--action", required=True)
    run.add_argument("--params-json")
    run.add_argument("--params-file", "--params", dest="params_file")
    run.set_defaults(handler=cmd_run)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        return args.handler(args)
    except Exception as exc:
        if args.command == "run":
            _emit_event(_REAL_STDOUT, {
                "event": "result", "action": getattr(args, "action", ""), "ok": False,
                "exit_code": 1, "summary": str(exc),
            })
            return 1
        if args.command == "validate":
            return _emit_validation([str(exc)])
        blocked = args.command == "preflight"
        _emit_json({
            "contract_version": "1.0.0",
            "plugin_id": "voxcpm2-voice-studio",
            "status": "blocked" if blocked else "error",
            "error": str(exc),
        })
        if blocked:
            return 3
        return 1


if __name__ == "__main__":
    sys.exit(main())
