#!/usr/bin/env python3
"""Studio Plugin Contract v1.0 adapter for the Krea2+MOSS dual-pass workbench."""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import re
import secrets
import subprocess
import sys
import urllib.request
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

PLUGIN_ID = "krea2-moss-dual-lab"
BACKEND_ID = "krea2_moss"
GALLERY_TITLE = "Krea2+MOSS 极致双采画廊"
DEFAULT_PROJECT_ID = "default_gallery"
_CONTRACT = {"contract_version": "1.0.0", "plugin_id": PLUGIN_ID}
_REAL_STDOUT = sys.stdout
_ACTIONS = [
    {"id": "generate_image", "label": "立即生成 Krea2+MOSS 双采图片", "cost": "zero_token"},
    {"id": "delete_asset", "label": "删除画廊图片", "cost": "zero_token"},
    {"id": "start_comfyui", "label": "启动本机 ComfyUI", "cost": "zero_token"},
    {"id": "stop_comfyui", "label": "停止本机 ComfyUI", "cost": "zero_token"},
]

_GENERATION_DEFAULTS = {
    "prompt": "",
    "negative_prompt": "",
    "aspect": "16:9",
    "resolution": "1080p",
    "krea2_style": "krea2_turbo",
    "krea2_lora_preset": "dual_mj_cinema",
    "moss_style": "sft_base",
    "moss_lora_preset": "dual_film_dream",
    "moss_denoise": 0.36,
    "upscale_mode": "dual_pass",
    "seed": None,
}
_KREA2_EXTRA_PRESETS = {"dual_mj_cinema": "Krea2 MJ 电影柔光与风格滤镜", "none": "不使用 LoRA"}
_MOSS_EXTRA_PRESETS = {"dual_film_dream": "MOSS 狂热梦境与复古电影胶片", "none": "不使用 LoRA"}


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
    if all((cand / "image_backends" / f"{backend}.py").is_file() for backend in ("krea2", "moss")):
        return cand
    raise FileNotFoundError(f"Shared Krea2 and MOSS image backends not found under {cand}")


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
    film_scripts = _shared_film_scripts(comfy_root)
    if str(film_scripts) not in sys.path:
        sys.path.insert(sys.path.index(str(SCRIPTS_DIR)) + 1, str(film_scripts))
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
    def __init__(self, stream_name: str) -> None:
        self._stream_name = stream_name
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
        if line.strip():
            _emit_event({"event": "log", "stream": self._stream_name, "text": line.strip()})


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

@contextmanager
def _gallery_write_lock(manifest_path: Path):
    # Hold the lock across the manifest read and replacement in each CLI process.
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with manifest_path.with_suffix(".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


def cmd_preflight(args: argparse.Namespace) -> int:
    payload = {**_CONTRACT, "plugin_version": _plugin_version()}
    try:
        host, port, comfy_root, workspace_dir, output_root = _apply_env_overrides(args)
    except (OSError, ValueError) as exc:
        _emit_json({**payload, "status": "blocked", "checks": [
            {"id": "comfy_root", "label": "ComfyUI 根目录与 Krea2+MOSS 适配器", "status": "error",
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
    for check_id, label, directory, patterns in (
        ("krea2_models", "Krea2 主模型权重", "diffusion_models/Krea2", ("*.safetensors",)),
        ("krea2_loras", "Krea2 功能 LoRA", "loras/Krea2-功能", ("*.safetensors",)),
        ("moss_models", "MOSS 主模型权重", "diffusion_models/Moss_image", ("*.safetensors",)),
        ("moss_loras", "MOSS 风格 LoRA", "loras/Moss_image", ("*.safetensors",)),
        ("text_encoders", "Krea2 与 MOSS 文本编码器", "text_encoders", ("qwen3vl_4b*", "qwen3.5_9b*")),
        ("vae", "Krea2 与 MOSS VAE", "vae", ("qwen_image_vae*", "flux2-vae*")),
        ("seedvr2", "SeedVR2 放大模型", "SEEDVR2", ("ema_vae_fp16.safetensors", "seedvr2_ema_7b-Q8_K_M.gguf")),
    ):
        files, missing = [], []
        for pattern in patterns:
            matches = sorted(path.name for path in (models / directory).glob(pattern) if path.is_file())
            files.extend(matches)
            if not matches:
                missing.append(f"未检测到 {pattern}")
        checks.append({"id": check_id, "label": label, "status": "warn" if missing else "ok",
                       "required": False, "detail": ", ".join(files + missing),
                       "fix_hint": f"检查 ComfyUI/models/{directory}/。" if missing else ""})
    status = "blocked" if not runtime_ok else "warn" if any(c["status"] == "warn" for c in checks) else "ok"
    _emit_json({**payload, "status": status, "comfy_url": _active_comfy_url(host, port), "comfy_online": online,
                "workspace_dir": str(workspace_dir), "output_root": str(output_root), "checks": checks})
    return 0 if runtime_ok else 3



def _describe_choices(options: dict[str, Any], extras: dict[str, str] | None = None) -> list[dict[str, str]]:
    descriptions = {key: value.get("description", "") for key, value in options.items()}
    for key, description in (extras or {}).items():
        descriptions.setdefault(key, description)
    return [{"id": key, "description": description} for key, description in descriptions.items()]


def cmd_capabilities(args: argparse.Namespace) -> int:
    _apply_env_overrides(args)
    import dual_graph

    meta = _load_json(SKILL_DIR / "studio.plugin.json")
    _emit_json({
        **_CONTRACT, "plugin_version": _plugin_version(), "layout_mode": "workbench",
        "krea2_styles": _describe_choices(dual_graph.KREA2_STYLES, {"krea2_turbo": "Krea2 Turbo 八步采样"}),
        "krea2_lora_presets": _describe_choices(dual_graph.KREA2_LORA_PRESETS, _KREA2_EXTRA_PRESETS),
        "moss_styles": _describe_choices(dual_graph.MOSS_SPECTRUM_STYLES),
        "moss_lora_presets": _describe_choices(dual_graph.MOSS_LORA_PRESETS, _MOSS_EXTRA_PRESETS),
        "controls": meta.get("controls", []), "actions": _ACTIONS,
    })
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
                "summary": "Krea2+MOSS 双采工作台就绪" if online else "ComfyUI 未连接，暂不可出图"})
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

        params = {key: row.get(key, default) for key, default in _GENERATION_DEFAULTS.items()}
        seed = params["seed"]
        resolution = params["resolution"]
        displayed_resolution = str(row.get("actual_resolution") or resolution)
        if seed is not None and seed != "":
            displayed_resolution += f" · seed {seed}"
        gallery_items.append({
            "id": item_id, "title": title, "group": f"{params['krea2_style']} + {params['moss_style']}",
            "aspect": params["aspect"], "status": "ready", "path": fpath,
            "backend": f"{BACKEND_ID} ({resolution})", "resolution": displayed_resolution,
            "seed": seed, "prompt": params["prompt"],
            "actions": [
                {**generate, "params": params},
                {**delete, "params": {"item_id": item_id}},
            ],
        })
        shelf_exports.append({"kind": "image", "id": item_id, "title": f"Krea2+MOSS · {title}",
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
    mpath, _ = _read_gallery_manifest(workspace_dir, pid)
    if not mpath.is_file():
        return mpath
    with _gallery_write_lock(mpath):
        _, data = _read_gallery_manifest(workspace_dir, pid)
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


def _validate_generation_params(params: dict[str, Any]) -> dict[str, Any]:
    import dual_graph

    values = {**_GENERATION_DEFAULTS}
    for name in values.keys() & params.keys():
        values[name] = params[name]

    for name in ("prompt", "negative_prompt"):
        value = values[name]
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise ValueError(f"{name} must be a string")
        values[name] = value.strip()
    if not values["prompt"]:
        raise ValueError("prompt is required")

    for name, choices in (
        ("resolution", {"1080p", "2k"}),
        ("krea2_style", dual_graph.KREA2_STYLES.keys() | {"krea2_turbo"}),
        ("krea2_lora_preset", dual_graph.KREA2_LORA_PRESETS.keys() | _KREA2_EXTRA_PRESETS.keys()),
        ("moss_style", dual_graph.MOSS_SPECTRUM_STYLES.keys()),
        ("moss_lora_preset", dual_graph.MOSS_LORA_PRESETS.keys() | _MOSS_EXTRA_PRESETS.keys()),
        ("upscale_mode", {"dual_pass", "seedvr2_ttp"}),
    ):
        value = values[name]
        if isinstance(value, str):
            value = value.strip()
            if name == "resolution":
                value = value.lower()
        if not isinstance(value, str) or value not in choices:
            raise ValueError(f"Invalid {name}: {value!r}. Expected one of {', '.join(sorted(choices))}")
        values[name] = value

    aspect = values["aspect"]
    if not isinstance(aspect, str) or not re.fullmatch(r"[1-9][0-9]*:[1-9][0-9]*", aspect.strip()):
        raise ValueError("aspect must be a positive width:height ratio")
    values["aspect"] = aspect.strip()

    try:
        denoise = float(values["moss_denoise"])
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("moss_denoise must be a number between 0.15 and 0.65") from exc
    if not 0.15 <= denoise <= 0.65:
        raise ValueError("moss_denoise must be a number between 0.15 and 0.65")
    values["moss_denoise"] = denoise

    seed = values["seed"]
    if isinstance(seed, str):
        seed = seed.strip().lower()
        if re.fullmatch(r"[0-9]+", seed):
            seed = int(seed)
    if seed is None or seed == "" or seed == "random":
        seed = secrets.randbits(63)
    if type(seed) is not int or seed < 0:
        raise ValueError("seed must be a non-negative integer or random")
    values["seed"] = seed
    return values


def _generate_gallery_item(
    params: dict[str, Any], *, pid: str, host: str, port: int,
    workspace_dir: Path, output_root: Path,
) -> tuple[Path, dict[str, Any]]:
    import dual_graph
    from PIL import Image

    generation_params = _validate_generation_params(params)
    mpath, _ = _read_gallery_manifest(workspace_dir, pid)
    item_id = f"{BACKEND_ID}_{uuid4().hex}"
    title = str(params.get("title") or generation_params["prompt"][:80])
    graph, save_node_id, _ = dual_graph.compile_dual_pass_prompt(**generation_params, item_id=item_id)
    output_path = asyncio.run(dual_graph.execute_dual_pass(
        host=host, port=port, graph=graph, save_node_id=save_node_id,
        output_root=output_root, save_as=f"{item_id}.png", free_after=True,
    )).resolve()
    if not output_path.is_relative_to(output_root) or not output_path.is_file():
        raise FileNotFoundError(f"Krea2+MOSS output image is unavailable in the gallery: {output_path}")

    with Image.open(output_path) as image:
        actual_resolution = f"{image.width}×{image.height}"
    with _gallery_write_lock(mpath):
        mpath, data = _ensure_gallery_manifest(workspace_dir, pid)
        data["items"].append({
            **generation_params, "id": item_id, "title": title,
            "path": str(output_path), "actual_resolution": actual_resolution,
        })
        _atomic_write_json(mpath, data)
    return mpath, {"kind": "image", "id": item_id, "title": f"Krea2+MOSS · {title}",
                   "path": str(output_path), "source_plugin": PLUGIN_ID}


def cmd_run(args: argparse.Namespace) -> int:
    action = args.action
    pid = (args.project or "").strip() or DEFAULT_PROJECT_ID
    event_data = {"action": action, "project_id": pid}
    stdout = _JsonlLogStream("stdout")
    stderr = _JsonlLogStream("stderr")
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
                result.update(item_id=item_id, project_path=str(mpath))
                exit_code = 0
            else:
                mpath, artifact = _generate_gallery_item(
                    params, pid=pid, host=host, port=port,
                    workspace_dir=workspace_dir, output_root=output_root,
                )
                _emit_event({"event": "artifact", **event_data, **artifact})
                result.update(item_id=artifact["id"], output_path=artifact["path"], project_path=str(mpath))
                exit_code = 0
    except Exception as exc:
        exit_code = 1
        result["message"] = str(exc)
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
