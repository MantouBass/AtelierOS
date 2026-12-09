#!/usr/bin/env python3
"""Studio Plugin Contract v1.0 adapter for the MOSS image workbench."""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import secrets
import shutil
import subprocess
import sys
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
PLUGIN_ID = "moss-image-lab"
BACKEND_ID = "moss"
GALLERY_TITLE = "MOSS 画廊"
DEFAULT_PROJECT_ID = "default_gallery"
_CONTRACT = {"contract_version": "1.0.0", "plugin_id": PLUGIN_ID}
_REAL_STDOUT = sys.stdout
_ACTIONS = [
    {"id": "generate_image", "label": "立即生成 MOSS 图片", "cost": "zero_token"},
    {"id": "delete_asset", "label": "删除画廊图片", "cost": "zero_token"},
    {"id": "start_comfyui", "label": "启动本机 ComfyUI", "cost": "zero_token"},
    {"id": "stop_comfyui", "label": "停止本机 ComfyUI", "cost": "zero_token"},
]


def _plugin_version() -> str:
    version_file = SKILL_DIR / "VERSION"
    return (version_file.read_text(encoding="utf-8-sig").strip() or "1.0.0"
            if version_file.is_file() else "1.0.0")


def _detect_comfy_root(cli_root: str = "") -> Path:
    for candidate in (cli_root, os.environ.get("COMFYUI_ROOT", "").strip()):
        if candidate:
            root = Path(candidate).expanduser().resolve()
            if (root / "ComfyUI" / "main.py").is_file():
                return root
    for root in (*SKILL_DIR.resolve().parents, Path.cwd().resolve()):
        if (root / "ComfyUI" / "main.py").is_file():
            return root
    raise FileNotFoundError("Could not locate ComfyUI portable root. Set COMFYUI_ROOT or pass --comfy-root.")


def _shared_film_scripts(comfy_root: Path) -> Path:
    cand = comfy_root / ".agents" / "skills" / "ai-film-studio" / "scripts"
    if (cand / "image_backends" / "moss.py").is_file():
        return cand
    raise FileNotFoundError(f"Shared MOSS image backend not found under {cand}")


def _normalize_comfy_base_url(raw_url: str) -> tuple[str, str, int]:
    raw = (raw_url or "").strip() or "http://127.0.0.1:8188"
    parsed = urlsplit(raw if "://" in raw else f"http://{raw}")
    scheme = "https" if parsed.scheme == "https" else "http"
    host = parsed.hostname or "127.0.0.1"
    default_port = 443 if scheme == "https" else 80
    port = parsed.port if parsed.port is not None else default_port
    netloc = f"[{host}]" if ":" in host else host
    if parsed.port is not None:
        netloc = f"{netloc}:{port}"
    return f"{scheme}://{netloc}{parsed.path.rstrip('/')}", host, port


def _active_comfy_url(host: str, port: int) -> str:
    env_url = os.environ.get("STUDIO_COMFY_URL", "").strip()
    if env_url:
        base_url, env_host, env_port = _normalize_comfy_base_url(env_url)
        if (env_host, env_port) == (host, port):
            return base_url
    return f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"


def _apply_env_overrides(args: argparse.Namespace) -> tuple[str, int, Path, Path, Path]:
    comfy_root = _detect_comfy_root(getattr(args, "comfy_root", "") or "")
    os.environ["COMFYUI_ROOT"] = str(comfy_root)
    film_scripts = str(_shared_film_scripts(comfy_root))
    if film_scripts not in sys.path:
        sys.path.insert(0, film_scripts)
    comfy_url = getattr(args, "comfy_url", None) or os.environ.get("STUDIO_COMFY_URL", "")
    base_url, host, port = _normalize_comfy_base_url(comfy_url)
    os.environ["STUDIO_COMFY_URL"] = base_url
    ws_raw = getattr(args, "workspace_dir", None) or os.environ.get("STUDIO_WORKSPACE_DIR", "").strip()
    output_root = (comfy_root / "ComfyUI" / "output" / "AI_Image_Lab" / BACKEND_ID).resolve()
    workspace_dir = Path(ws_raw).expanduser().resolve() if ws_raw else output_root
    return host, port, comfy_root, workspace_dir, output_root


def _emit_json(payload: dict[str, Any]) -> None:
    _REAL_STDOUT.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    _REAL_STDOUT.flush()


def _emit_event(event: dict[str, Any]) -> None:
    _REAL_STDOUT.write(json.dumps(event, ensure_ascii=False) + "\n")
    _REAL_STDOUT.flush()


class _JsonlLogStream(io.TextIOBase):
    def __init__(self, stream_name: str, *, action: str = "", project_id: str = "", current_item: str = "") -> None:
        self._stream_name = stream_name
        self._action = action
        self._project_id = project_id
        self._current_item = current_item
        self._buffer = ""

    def write(self, text: str) -> int:
        lines = (self._buffer + text).split("\n")
        self._buffer = lines.pop()
        for line in lines:
            self._emit_line(line)
        return len(text)

    def flush(self) -> None:
        self._emit_line(self._buffer)
        self._buffer = ""

    def _emit_line(self, line: str) -> None:
        text = line.strip()
        if not text:
            return
        _emit_event({"event": "log", "stream": self._stream_name, "text": text})
        if self._stream_name == "stdout" and self._action == "generate_image" and text.startswith("[T2I "):
            _emit_event({"event": "progress", "action": self._action, "project_id": self._project_id,
                         "percent": 35, "current_item": self._current_item, "message": text})


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"JSON root in {path} must be an object")
    return data


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False) as stream:
        tmp = Path(stream.name)
        try:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.close()
            os.replace(tmp, path)
        finally:
            stream.close()
            tmp.unlink(missing_ok=True)


def _check_comfy_http(host: str, port: int, timeout: float | None = None) -> tuple[bool, dict[str, Any] | str]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    if timeout is None:
        timeout = 0.6 if host in ("127.0.0.1", "localhost", "::1") else 2.5
    try:
        with opener.open(f"{_active_comfy_url(host, port)}/system_stats", timeout=timeout) as response:
            stats = json.load(response)
            if isinstance(stats, dict):
                return True, stats
            return False, "Invalid ComfyUI system_stats response"
    except Exception as exc:
        return False, str(exc)


def _load_run_params(args: argparse.Namespace) -> dict[str, Any]:
    params_file = getattr(args, "params_file", "")
    if params_file:
        raw = sys.stdin.read() if params_file == "-" else Path(params_file).read_text(encoding="utf-8-sig")
    else:
        raw = getattr(args, "params_json", "") or ""
    data = json.loads(raw) if raw.strip() else {}
    if not isinstance(data, dict):
        raise ValueError("Run parameters must be a JSON object")
    return data


def _resolve_portable_file(raw_path: Any, project_dir: Path, output_root: Path) -> str | None:
    raw = str(raw_path or "").strip()
    if not raw:
        return None
    path = Path(raw)
    if path.is_absolute() and path.is_file():
        return str(path.resolve())
    output = output_root.resolve()
    candidates = [(output, Path(path.name))]
    if not path.anchor:
        candidates[:0] = [(project_dir.resolve(), path), (output, path)]
    for root, relative in candidates:
        candidate = (root / relative).resolve()
        if candidate.is_relative_to(root) and candidate.is_file():
            return str(candidate)
    return str(path.resolve()) if path.is_file() else None


def _read_gallery_manifest(workspace_dir: Path, project_id: str = DEFAULT_PROJECT_ID) -> tuple[Path, dict[str, Any]]:
    pid = project_id or DEFAULT_PROJECT_ID
    workspace = workspace_dir.resolve()
    project_dir = (workspace / pid).resolve()
    if project_dir == workspace or not project_dir.is_relative_to(workspace):
        raise ValueError("Invalid gallery project_id")
    mpath = project_dir / "gallery_manifest.json"
    if not mpath.is_file():
        return mpath, {"project_id": pid, "title": GALLERY_TITLE, "items": []}
    data = _load_json(mpath)
    if not isinstance(data.get("items"), list):
        data["items"] = []
    return mpath, data


def _ensure_gallery_manifest(workspace_dir: Path, project_id: str = DEFAULT_PROJECT_ID) -> tuple[Path, dict[str, Any]]:
    mpath, data = _read_gallery_manifest(workspace_dir, project_id)
    if not mpath.is_file():
        _atomic_write_json(mpath, data)
    return mpath, data


def cmd_preflight(args: argparse.Namespace) -> int:
    payload = {**_CONTRACT, "plugin_version": _plugin_version()}
    try:
        host, port, comfy_root, workspace_dir, output_root = _apply_env_overrides(args)
    except (OSError, ValueError) as exc:
        _emit_json({**payload, "status": "blocked", "checks": [
            {"id": "comfy_root", "label": "ComfyUI 根目录与 MOSS 适配器", "status": "error",
             "required": True, "detail": str(exc), "fix_hint": "请在连接绑定中配置正确的 COMFYUI_ROOT。"},
        ]})
        return 3

    online, stats = _check_comfy_http(host, port)
    runtime = comfy_root / "python_embeded" / "python.exe"
    runtime_ok = runtime.is_file()
    checks = [
        {"id": "comfyui_service", "label": f"ComfyUI 服务 ({host}:{port})", "status": "ok" if online else "warn",
         "required": False, "detail": "在线" if online else str(stats),
         "fix_hint": "" if online else "启动本机 ComfyUI 或检查远程节点。"},
        {"id": "python_runtime", "label": "Python 运行环境", "status": "ok" if runtime_ok else "error",
         "required": True, "detail": str(runtime), "fix_hint": "" if runtime_ok else "恢复 ComfyUI 内置 Python。"},
    ]
    models = comfy_root / "ComfyUI" / "models"
    for check_id, label, directory, pattern in (
        ("moss_models", "MOSS 主模型权重", "diffusion_models/Moss_image", "*.safetensors"),
        ("moss_loras", "MOSS 风格 LoRA", "loras/Moss_image", "*.safetensors"),
        ("text_encoders", "Qwen3.5 9B 文本编码器", "text_encoders", "qwen3.5_9b*"),
        ("vae", "Flux 2 VAE", "vae", "flux2-vae*"),
        ("omnisr", "OmniSR 2× 放大模型", "upscale_models", "OmniSR_X2_DIV2K.safetensors"),
    ):
        files = sorted(path.name for path in (models / directory).glob(pattern) if path.is_file())
        checks.append({"id": check_id, "label": label, "status": "ok" if files else "warn", "required": False,
                       "detail": ", ".join(files) if files else f"未检测到本地权重 ({pattern})",
                       "fix_hint": "" if files else f"检查 ComfyUI/models/{directory}/。"})
    status = "blocked" if not runtime_ok else "warn" if any(c["status"] == "warn" for c in checks) else "ok"
    _emit_json({**payload, "status": status, "comfy_url": _active_comfy_url(host, port), "comfy_online": online,
                "workspace_dir": str(workspace_dir), "output_root": str(output_root), "checks": checks})
    return 0 if runtime_ok else 3


def cmd_capabilities(args: argparse.Namespace) -> int:
    _apply_env_overrides(args)
    from image_backends.moss import MOSS_LORA_PRESETS, MOSS_SPECTRUM_STYLES

    meta = _load_json(SKILL_DIR / "studio.plugin.json")
    _emit_json({**_CONTRACT, "plugin_version": _plugin_version(), "layout_mode": "workbench",
                "styles": [{"id": key, "description": value.get("description", "")}
                           for key, value in MOSS_SPECTRUM_STYLES.items()],
                "lora_presets": [{"id": key, "description": value.get("description", "")}
                                 for key, value in MOSS_LORA_PRESETS.items()],
                "controls": meta.get("controls", []), "actions": _ACTIONS})
    return 0


def cmd_projects(args: argparse.Namespace) -> int:
    _, _, _, workspace_dir, output_root = _apply_env_overrides(args)
    projects = []
    children = sorted(workspace_dir.iterdir()) if workspace_dir.is_dir() else []
    ids = [child.name for child in children if child.resolve().is_relative_to(workspace_dir)
           and (child / "gallery_manifest.json").is_file()]
    for pid in ids or [DEFAULT_PROJECT_ID]:
        mpath, data = _read_gallery_manifest(workspace_dir, pid)
        items = data["items"]
        thumbnail = None
        for row in items:
            if isinstance(row, dict):
                thumbnail = _resolve_portable_file(row.get("path"), mpath.parent, output_root)
                if thumbnail:
                    break
        mtime = mpath.stat().st_mtime if mpath.is_file() else None
        projects.append({"project_id": pid, "title": str(data.get("title") or (GALLERY_TITLE if pid == DEFAULT_PROJECT_ID else pid)),
                         "project_path": str(mpath), "image_count": len(items), "thumbnail_path": thumbnail,
                         "updated_at": datetime.fromtimestamp(mtime, timezone.utc).isoformat() if mtime is not None else None})
    projects.sort(key=lambda project: project["updated_at"] or "", reverse=True)
    _emit_json({**_CONTRACT, "workspace_dir": str(workspace_dir), "projects": projects})
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    host, port, _, _, _ = _apply_env_overrides(args)
    online, error = _check_comfy_http(host, port)
    exit_code = 0 if online else 2
    _emit_json({**_CONTRACT, "passed": online, "exit_code": exit_code, "warnings": [],
                "errors": [] if online else [f"ComfyUI ({_active_comfy_url(host, port)}) 未连接: {error}"],
                "summary": "MOSS 独立工作台就绪" if online else "ComfyUI 未连接，暂不可出图"})
    return exit_code


def cmd_manifest(args: argparse.Namespace) -> int:
    host, port, _, workspace_dir, output_root = _apply_env_overrides(args)
    pid = (getattr(args, "project", "") or "").strip() or DEFAULT_PROJECT_ID
    mpath, data = _read_gallery_manifest(workspace_dir, pid)
    online, _ = _check_comfy_http(host, port)
    generate, delete, *_ = _ACTIONS
    gallery_items, shelf_exports = [], []
    for row in data["items"]:
        if not isinstance(row, dict):
            continue
        fpath = _resolve_portable_file(row.get("path"), mpath.parent, output_root)
        if not fpath:
            continue
        item_id = str(row.get("id") or row.get("asset_id") or Path(fpath).stem)
        title = str(row.get("title") or Path(fpath).name)
        style = str(row.get("style") or "")
        aspect = str(row.get("aspect") or "1:1")
        resolution = str(row.get("resolution") or "1080p")
        actual_resolution = str(row.get("actual_resolution") or resolution)
        seed_val = row.get("seed")
        if seed_val is not None and seed_val != "":
            actual_resolution += f" · seed {seed_val}"
        prompt = str(row.get("prompt") or "")
        gallery_items.append({
            "id": item_id, "title": title, "group": style, "aspect": aspect,
            "status": "ready", "path": fpath, "backend": f"moss ({resolution})",
            "resolution": actual_resolution, "seed": seed_val, "prompt": prompt,
            "actions": [
                {**generate, "params": {
                    "prompt": prompt, "negative_prompt": str(row.get("negative_prompt") or ""),
                    "style": style, "lora_preset": str(row.get("lora_preset") or "none"),
                    "aspect": aspect, "resolution": resolution,
                }},
                {**delete, "params": {"item_id": item_id}},
            ],
        })
        shelf_exports.append({"kind": "image", "id": item_id, "title": f"MOSS · {title}",
                              "path": fpath, "source_plugin": PLUGIN_ID})

    _emit_json({**_CONTRACT, "plugin_version": _plugin_version(), "layout_mode": "workbench",
                "project": {"project_id": pid, "title": str(data.get("title") or GALLERY_TITLE),
                            "project_path": str(mpath), "project_dir": str(mpath.parent),
                            "output_dir": str(output_root)},
                "workspace_dir": str(workspace_dir), "output_root": str(output_root),
                "comfy_url": _active_comfy_url(host, port), "comfy_online": online,
                "surfaces": {"image_gallery": {"items": gallery_items},
                             "artifact_shelf": {"exports": shelf_exports}}})
    return 0


def _delete_gallery_item(workspace_dir: Path, output_root: Path, pid: str, item_id: str) -> Path:
    if not item_id:
        raise ValueError("item_id is required")
    mpath, data = _read_gallery_manifest(workspace_dir, pid)
    remaining = []
    for row in data["items"]:
        if not isinstance(row, dict):
            remaining.append(row)
            continue
        fpath = _resolve_portable_file(row.get("path"), mpath.parent, output_root)
        row_id = str(row.get("id") or row.get("asset_id") or Path(fpath or str(row.get("path") or "")).stem)
        if row_id != item_id:
            remaining.append(row)
            continue
        if fpath:
            image = Path(fpath).resolve()
            if image.is_relative_to(output_root) or image.is_relative_to(mpath.parent):
                image.unlink(missing_ok=True)
    if len(remaining) != len(data["items"]):
        data["items"] = remaining
        _atomic_write_json(mpath, data)
    return mpath


def _generate_gallery_item(
    params: dict[str, Any], *, pid: str, host: str, port: int,
    comfy_root: Path, workspace_dir: Path, output_root: Path,
) -> tuple[Path, dict[str, Any]]:
    prompt = params.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt is required")
    prompt = prompt.strip()
    resolution = str(params.get("resolution") or "1080p").strip().lower()
    if resolution not in ("1080p", "2k", "4k"):
        raise ValueError("resolution must be 1080p, 2k, or 4k")
    raw_seed = params.get("seed")
    if raw_seed is None or (isinstance(raw_seed, str) and not raw_seed.strip()):
        seed = (secrets.randbits(31) or 1)
    else:
        if type(raw_seed) not in (int, str):
            raise ValueError("seed must be a non-negative integer")
        seed = int(raw_seed)
        if seed < 0:
            raise ValueError("seed must be a non-negative integer")

    _read_gallery_manifest(workspace_dir, pid)
    from run_t2i import execute_image_jobs, prepare_image_jobs

    item_id = f"moss_{uuid4().hex}"
    save_name = f"{item_id}.png"
    filename_prefix = f"AI_Image_Lab/moss/{item_id}"
    save_as = f"{filename_prefix}.png"
    style = str(params.get("style") or "paxsinica_v3").strip() or "paxsinica_v3"
    lora_preset = str(params.get("lora_preset") or "none").strip()
    aspect = str(params.get("aspect") or "1:1").strip()
    negative_prompt = str(params.get("negative_prompt") or "").strip()
    title = str(params.get("title") or prompt[:80])
    spec = {
        "project_id": pid,
        "aspect": aspect,
        "image_backend": BACKEND_ID,
        "image_resolution": resolution,
        "image_assets": [{
            "id": item_id,
            "category": "keyframe",
            "backend": BACKEND_ID,
            "title": title,
            "prompt": prompt,
            "negative_prompt": negative_prompt,
            "style": style,
            "lora_preset": "" if lora_preset == "none" else lora_preset,
            "aspect": aspect,
            "resolution": resolution,
            "seed": seed,
            "save_as": save_as,
            "filename_prefix": filename_prefix,
        }],
    }
    jobs, _ = prepare_image_jobs(spec, base_dir=workspace_dir)
    if not jobs:
        raise RuntimeError("MOSS did not produce any runnable image job")
    for j in jobs:
        j["filename_prefix"] = filename_prefix
    output_root.mkdir(parents=True, exist_ok=True)
    records = asyncio.run(execute_image_jobs(host=host, port=port, jobs=jobs, free_after=True))
    if not records:
        raise RuntimeError("MOSS did not return an image")
    rec = records[0]
    src_out = (workspace_dir / rec["output_path"]).resolve()
    output_path = src_out
    if not src_out.is_relative_to(output_root):
        output_path = output_root / save_name
        shutil.copy2(src_out, output_path)
    if not output_path.is_file():
        raise FileNotFoundError(f"MOSS output image not found: {output_path}")

    staging_root = (comfy_root / "ComfyUI" / "input" / "AI_Image_Lab" / BACKEND_ID).resolve()
    staged = staging_root / save_name
    if staged.resolve().is_relative_to(staging_root) and staged.resolve() != output_path:
        staged.unlink(missing_ok=True)

    mpath, data = _ensure_gallery_manifest(workspace_dir, pid)
    data["items"].append({
        "id": item_id, "title": title, "path": str(output_path), "style": style,
        "lora_preset": lora_preset, "aspect": aspect, "resolution": resolution,
        "actual_resolution": rec.get("resolution") or resolution, "seed": seed,
        "prompt": prompt, "negative_prompt": negative_prompt,
    })
    _atomic_write_json(mpath, data)
    return mpath, {"kind": "image", "id": item_id, "title": f"MOSS · {title}",
                   "path": str(output_path), "source_plugin": PLUGIN_ID}


def cmd_run(args: argparse.Namespace) -> int:
    action = args.action
    pid = (args.project or "").strip() or DEFAULT_PROJECT_ID
    event_data = {"action": action, "project_id": pid}
    stdout = _JsonlLogStream("stdout", action=action, project_id=pid)
    stderr = _JsonlLogStream("stderr", action=action, project_id=pid)
    result = {"event": "result", **event_data}
    try:
        with redirect_stdout(stdout), redirect_stderr(stderr):
            host, port, comfy_root, workspace_dir, output_root = _apply_env_overrides(args)
            params = _load_run_params(args)
            if action in ("start_comfyui", "stop_comfyui"):
                film_scripts = _shared_film_scripts(comfy_root)
                script = film_scripts / ("start_comfyui.py" if action == "start_comfyui" else "stop_comfyui.py")
                process = subprocess.run([sys.executable, "-X", "utf8", str(script)], cwd=comfy_root,
                                         capture_output=True, encoding="utf-8", errors="replace")
                stdout.write(process.stdout)
                stderr.write(process.stderr)
                exit_code = process.returncode
                if exit_code:
                    result["message"] = f"{script.name} exited with code {exit_code}"
            elif action == "delete_asset":
                item_id = str(params.get("item_id") or "").strip()
                mpath = _delete_gallery_item(workspace_dir, output_root, pid, item_id)
                result.update(
                    item_id=item_id, project_path=str(mpath),
                    refresh_manifest=True, refresh_projects=True, summary=f"已删除图片：{item_id}",
                )
                exit_code = 0
            else:
                _emit_event({"event": "start", **event_data, "message": "正在通过 MOSS 生成图片..."})
                _emit_event({"event": "progress", **event_data, "percent": 15, "message": "已提交 ComfyUI 任务队列"})
                mpath, artifact = _generate_gallery_item(
                    params, pid=pid, host=host, port=port, comfy_root=comfy_root,
                    workspace_dir=workspace_dir, output_root=output_root,
                )
                _emit_event({"event": "artifact", **event_data, **artifact})
                result.update(
                    item_id=artifact["id"], output_path=artifact["path"], project_path=str(mpath),
                    refresh_manifest=True, refresh_projects=True, summary=f"已生成 MOSS 图片：{artifact['id']}",
                )
                exit_code = 0
    except Exception as exc:
        _emit_event({"event": "log", "stream": "stderr", "text": f"{type(exc).__name__}: {exc}"})
        exit_code = 1
        result["message"] = str(exc)
        result["summary"] = str(exc)
    finally:
        stdout.flush()
        stderr.flush()
    _emit_event({**result, "ok": exit_code == 0, "exit_code": exit_code})
    return exit_code


def build_parser() -> argparse.ArgumentParser:
    connection = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    connection.add_argument("--comfy-url")
    connection.add_argument("--comfy-root")
    connection.add_argument("--workspace-dir")
    parser = argparse.ArgumentParser(description=__doc__, parents=[connection])
    commands = parser.add_subparsers(dest="command", required=True)
    for name, handler in (("preflight", cmd_preflight), ("capabilities", cmd_capabilities),
                          ("projects", cmd_projects), ("validate", cmd_validate),
                          ("manifest", cmd_manifest), ("run", cmd_run)):
        command = commands.add_parser(name, parents=[connection])
        command.set_defaults(handler=handler)
        if name in ("validate", "manifest", "run"):
            command.add_argument("--project", default=DEFAULT_PROJECT_ID)
        if name == "run":
            command.add_argument("--action", required=True, choices=[action["id"] for action in _ACTIONS])
            params = command.add_mutually_exclusive_group()
            params.add_argument("--params-json")
            params.add_argument("--params-file")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
