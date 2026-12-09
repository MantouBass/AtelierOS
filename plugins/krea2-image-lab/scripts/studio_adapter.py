#!/usr/bin/env python3
"""Studio Plugin Contract v1.0 adapter for krea2-image-lab (standalone workbench mode).

Reuses the shared Krea2Backend & run_t2i execution engine from ai-film-studio without
duplicating ComfyUI workflow JSON logic, and isolates outputs under:
  ComfyUI/output/AI_Image_Lab/krea2/
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import os
import random
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
DEFAULT_PROJECT_ID = "default_gallery"


def _plugin_version() -> str:
    vf = SKILL_DIR / "VERSION"
    if vf.is_file():
        return vf.read_text(encoding="utf-8").strip() or "1.0.0"
    return "1.0.0"


def _detect_comfy_root(cli_root: str = "") -> Path:
    for candidate in (cli_root, os.environ.get("COMFYUI_ROOT", "").strip()):
        if candidate:
            p = Path(candidate).expanduser().resolve()
            if (p / "ComfyUI" / "main.py").is_file():
                return p
    for parent in SKILL_DIR.resolve().parents:
        if (parent / "ComfyUI" / "main.py").is_file():
            return parent
    cwd = Path.cwd().resolve()
    if (cwd / "ComfyUI" / "main.py").is_file():
        return cwd
    raise FileNotFoundError("Could not locate ComfyUI portable root. Set COMFYUI_ROOT or pass --comfy-root.")


def _shared_film_scripts(comfy_root: Path) -> Path:
    cand = comfy_root / ".agents" / "skills" / "ai-film-studio" / "scripts"
    if (cand / "image_backends" / "krea2.py").is_file():
        return cand
    raise FileNotFoundError(f"Shared Krea2 image backend not found under {cand}")


def _normalize_comfy_base_url(raw_url: str) -> tuple[str, str, int]:
    raw = str(raw_url or "").strip()
    if not raw:
        return "http://127.0.0.1:8188", "127.0.0.1", 8188
    parsed = urlsplit(raw if "://" in raw else f"http://{raw}")
    scheme = parsed.scheme.lower() if parsed.scheme.lower() in ("http", "https") else "http"
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if scheme == "https" else 80 if parsed.scheme else 8188)
    path = (parsed.path or "").rstrip("/")
    default_port = 443 if scheme == "https" else 80
    netloc = f"[{host}]" if ":" in host else host
    if parsed.port is not None or port != default_port:
        netloc = f"{netloc}:{port}"
    return f"{scheme}://{netloc}{path}", host, port


def _active_comfy_url(host: str, port: int) -> str:
    env_url = os.environ.get("STUDIO_COMFY_URL", "").strip()
    if env_url:
        base, e_host, e_port = _normalize_comfy_base_url(env_url)
        if e_host == host and e_port == port:
            return base
    return f"http://{host}:{port}"


def _apply_env_overrides(args: argparse.Namespace) -> tuple[str, int, Path, Path, Path]:
    comfy_root = _detect_comfy_root(getattr(args, "comfy_root", "") or "")
    os.environ["COMFYUI_ROOT"] = str(comfy_root)

    film_scripts = _shared_film_scripts(comfy_root)
    if str(film_scripts) not in sys.path:
        sys.path.insert(0, str(film_scripts))

    comfy_url = getattr(args, "comfy_url", None) or os.environ.get("STUDIO_COMFY_URL", "").strip()
    base_url, host, port = _normalize_comfy_base_url(comfy_url)
    os.environ["STUDIO_COMFY_URL"] = base_url

    ws_raw = getattr(args, "workspace_dir", None) or os.environ.get("STUDIO_WORKSPACE_DIR", "").strip()
    output_root = (comfy_root / "ComfyUI" / "output" / "AI_Image_Lab" / "krea2").resolve()
    workspace_dir = Path(ws_raw).expanduser().resolve() if ws_raw else output_root
    return host, port, comfy_root, workspace_dir, output_root


_REAL_STDOUT = sys.stdout


def _emit_json(payload: dict[str, Any]) -> None:
    _REAL_STDOUT.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    _REAL_STDOUT.flush()


def _emit_event(event: dict[str, Any]) -> None:
    _REAL_STDOUT.write(json.dumps(event, ensure_ascii=False) + "\n")
    _REAL_STDOUT.flush()


class _JsonlLogStream(io.TextIOBase):
    """Forward in-process print()/stderr output to JSONL log events without corrupting stdout."""

    def __init__(self, stream_name: str, *, action: str = "", project_id: str = "", current_item: str = "") -> None:
        self._stream_name = stream_name
        self._action = action
        self._project_id = project_id
        self._current_item = current_item
        self._buf = ""

    def write(self, s: str) -> int:
        if not s:
            return 0
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._emit_line(line)
        return len(s)

    def flush(self) -> None:
        if self._buf:
            self._emit_line(self._buf)
            self._buf = ""

    def _emit_line(self, raw_line: str) -> None:
        text = raw_line.rstrip("\r").strip()
        if not text:
            return
        _emit_event({"event": "log", "stream": self._stream_name, "text": text})
        if self._action == "generate_image" and self._stream_name == "stdout":
            if text.startswith("[T2I "):
                _emit_event(
                    {
                        "event": "progress",
                        "action": self._action,
                        "project_id": self._project_id,
                        "percent": 35,
                        "current_item": self._current_item,
                        "message": text,
                    }
                )
            elif text.startswith("-> Saved "):
                _emit_event(
                    {
                        "event": "progress",
                        "action": self._action,
                        "project_id": self._project_id,
                        "percent": 90,
                        "current_item": self._current_item,
                        "message": text,
                    }
                )


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"JSON root in {path} must be an object")
    return data


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _check_comfy_http(host: str, port: int, timeout: float | None = None) -> tuple[bool, dict[str, Any] | str]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    eff_timeout = timeout if timeout is not None else (0.6 if host in ("127.0.0.1", "localhost", "::1") else 2.5)
    try:
        with opener.open(f"{_active_comfy_url(host, port)}/system_stats", timeout=eff_timeout) as resp:
            return True, json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return False, str(exc)


def _load_run_params(args: argparse.Namespace) -> dict[str, Any]:
    pfile = getattr(args, "params_file", "") or ""
    if pfile:
        raw = sys.stdin.read() if pfile == "-" else Path(pfile).read_text(encoding="utf-8-sig")
        return json.loads(raw) if raw.strip() else {}
    return json.loads(args.params_json) if args.params_json else {}


def _resolve_portable_file(raw_path: Any, project_dir: Path, output_root: Path) -> str | None:
    if not raw_path:
        return None
    raw_str = str(raw_path).strip()
    if not raw_str:
        return None
    p = Path(raw_str)
    proj_r = project_dir.resolve()
    out_r = output_root.resolve()
    if p.is_absolute() and p.is_file():
        return str(p.resolve())  # Keep an external archive distinct from a same-named local file.
    if not p.anchor:
        for root in (proj_r, out_r):
            relative = (root / p).resolve()
            if relative.is_relative_to(root) and relative.is_file():
                return str(relative)
    cand = (out_r / p.name).resolve()
    if cand.is_relative_to(out_r) and cand.is_file():
        return str(cand)
    return str(p.resolve()) if p.is_file() else None


def _ensure_gallery_manifest(workspace_dir: Path, project_id: str = DEFAULT_PROJECT_ID) -> tuple[Path, dict[str, Any]]:
    pid = project_id or DEFAULT_PROJECT_ID
    pdir = (workspace_dir / pid).resolve()
    if not pdir.is_relative_to(workspace_dir.resolve()):
        raise ValueError("Invalid gallery project_id")
    mpath = pdir / "gallery_manifest.json"
    if not mpath.is_file():
        legacy_mpath = workspace_dir.parents[2] / "user" / "default" / "krea2_lab" / pid / "gallery_manifest.json" if len(workspace_dir.parents) >= 3 else None
        if legacy_mpath and legacy_mpath.is_file():
            data = _load_json(legacy_mpath)
            if not isinstance(data.get("items"), list):
                data["items"] = []
            _atomic_write_json(mpath, data)
            return mpath, data
        data = {"project_id": pid, "title": "Krea2 画廊", "items": []}
        _atomic_write_json(mpath, data)
        return mpath, data
    data = _load_json(mpath)
    if not isinstance(data.get("items"), list):
        data["items"] = []
    return mpath, data


def cmd_preflight(args: argparse.Namespace) -> int:
    try:
        host, port, comfy_root, workspace_dir, output_root = _apply_env_overrides(args)
    except Exception as exc:
        _emit_json(
            {
                "contract_version": "1.0.0",
                "plugin_id": "krea2-image-lab",
                "plugin_version": _plugin_version(),
                "status": "blocked",
                "checks": [
                    {
                        "id": "comfy_root",
                        "label": "ComfyUI 根目录与 Krea2 适配器",
                        "status": "error",
                        "required": True,
                        "detail": str(exc),
                        "fix_hint": "请在连接绑定中配置正确的 COMFYUI_ROOT。",
                    }
                ],
            }
        )
        return 3

    import studio_config as sc  # type: ignore

    checks: list[dict[str, Any]] = []
    online, stats_or_err = _check_comfy_http(host, port)
    gpu_info = ""
    if online and isinstance(stats_or_err, dict):
        devs = stats_or_err.get("devices") or []
        if devs:
            vram = round(float(devs[0].get("vram_total", 0)) / (1024**3), 1)
            gpu_info = f"{devs[0].get('name', 'GPU')} ({vram} GB VRAM)"
    checks.append(
        {
            "id": "comfyui_service",
            "label": f"ComfyUI 服务 ({host}:{port})",
            "status": "ok" if online else "warn",
            "required": False,
            "detail": f"在线 · {gpu_info}" if online else f"未连接 ({stats_or_err})",
            "fix_hint": "" if online else "点击界面「手动启动本机 ComfyUI」或检查远程节点。",
        }
    )

    py_ok = Path(sc.PYTHON_EXE).is_file()
    checks.append(
        {
            "id": "python_runtime",
            "label": "Python 运行环境",
            "status": "ok" if py_ok else "error",
            "required": True,
            "detail": str(sc.PYTHON_EXE),
            "fix_hint": "" if py_ok else "未找到 ComfyUI 内置 python_embeded/python.exe。",
        }
    )

    krea_dir = comfy_root / "ComfyUI" / "models" / "diffusion_models" / "Krea2"
    krea_ckpts = sorted(krea_dir.glob("*.safetensors")) if krea_dir.is_dir() else []
    checks.append(
        {
            "id": "krea2_models",
            "label": "Krea2 主模型权重",
            "status": "ok" if krea_ckpts else "warn",
            "required": False,
            "detail": f"已安装 {len(krea_ckpts)} 个 Krea2 主模型" if krea_ckpts else "未检测到本地 Krea2 权重（远程节点可忽略）",
            "fix_hint": "" if krea_ckpts else "将 Krea2 权重放入 ComfyUI/models/diffusion_models/Krea2/。",
        }
    )

    lora_dir = comfy_root / "ComfyUI" / "models" / "loras" / "Krea2-功能"
    lora_files = sorted(lora_dir.glob("*.safetensors")) if lora_dir.is_dir() else []
    checks.append(
        {
            "id": "krea2_loras",
            "label": "Krea2 功能与风格 LoRA",
            "status": "ok" if lora_files else "warn",
            "required": False,
            "detail": f"已安装 {len(lora_files)} 个 Krea2 LoRA" if lora_files else "未检测到本地 Krea2 LoRA（仍可用纯净主模型）",
            "fix_hint": "",
        }
    )

    has_err = any(c["status"] == "error" and c["required"] for c in checks)
    has_warn = any(c["status"] == "warn" for c in checks)
    _emit_json(
        {
            "contract_version": "1.0.0",
            "plugin_id": "krea2-image-lab",
            "plugin_version": _plugin_version(),
            "status": "blocked" if has_err else ("warn" if has_warn else "ok"),
            "comfy_url": _active_comfy_url(host, port),
            "comfy_online": online,
            "workspace_dir": str(workspace_dir),
            "output_root": str(output_root),
            "legacy_workspace_dir": str((comfy_root / "ComfyUI" / "user" / "default" / "krea2_lab").resolve()),
            "checks": checks,
        }
    )
    return 3 if has_err else 0


def cmd_capabilities(args: argparse.Namespace) -> int:
    _apply_env_overrides(args)
    from image_backends.krea2 import KREA2_LORA_PRESETS, KREA2_STYLES  # type: ignore

    meta = _load_json(SKILL_DIR / "studio.plugin.json")
    _emit_json(
        {
            "contract_version": "1.0.0",
            "plugin_id": "krea2-image-lab",
            "plugin_version": _plugin_version(),
            "layout_mode": "workbench",
            "styles": [{"id": k, "description": v.get("description", "")} for k, v in KREA2_STYLES.items()],
            "lora_presets": [{"id": k, "description": v.get("description", "")} for k, v in KREA2_LORA_PRESETS.items()],
            "controls": meta.get("controls", []),
            "actions": [
                {"id": "delete_asset", "label": "删除图片", "cost": "zero_token"},
                {"id": "generate_image", "label": "立即生成 Krea2 图片", "cost": "zero_token"},
                {"id": "start_comfyui", "label": "手动启动本机 ComfyUI", "cost": "zero_token"},
                {"id": "stop_comfyui", "label": "手动停止本机 ComfyUI", "cost": "zero_token"},
            ],
        }
    )
    return 0


def cmd_projects(args: argparse.Namespace) -> int:
    _, _, _, workspace_dir, output_root = _apply_env_overrides(args)
    workspace_dir.mkdir(parents=True, exist_ok=True)
    discovered: list[tuple[str, Path, dict[str, Any]]] = []
    for child in sorted(workspace_dir.iterdir()):
        if not child.is_dir():
            continue
        cand_manifest = child / "gallery_manifest.json"
        if not cand_manifest.is_file():
            continue
        data = _load_json(cand_manifest)
        if not isinstance(data, dict):
            continue
        discovered.append((child.name, cand_manifest, data))
    if not discovered:
        mpath, data = _ensure_gallery_manifest(workspace_dir, DEFAULT_PROJECT_ID)
        discovered.append((DEFAULT_PROJECT_ID, mpath, data))

    projects_out: list[dict[str, Any]] = []
    for pid, mpath, data in discovered:
        items = data.get("items") or []
        thumb = None
        for row in items:
            if not isinstance(row, dict):
                continue
            cand = _resolve_portable_file(row.get("path"), mpath.parent, output_root)
            if cand:
                thumb = cand
                break
        mtime = mpath.stat().st_mtime
        projects_out.append(
            {
                "project_id": pid,
                "title": str(data.get("title") or ("Krea2 画廊" if pid == DEFAULT_PROJECT_ID else pid)),
                "project_path": str(mpath),
                "image_count": len(items),
                "thumbnail_path": thumb,
                "updated_at": datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat(),
                "_mtime": mtime,
            }
        )
    projects_out.sort(key=lambda entry: entry.pop("_mtime", 0.0), reverse=True)
    _emit_json(
        {
            "contract_version": "1.0.0",
            "plugin_id": "krea2-image-lab",
            "workspace_dir": str(workspace_dir),
            "projects": projects_out,
        }
    )
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    host, port, _comfy_root, _workspace_dir, _output_root = _apply_env_overrides(args)
    online, err = _check_comfy_http(host, port)
    _emit_json(
        {
            "contract_version": "1.0.0",
            "plugin_id": "krea2-image-lab",
            "passed": bool(online),
            "exit_code": 0 if online else 2,
            "errors": [] if online else [f"ComfyUI ({_active_comfy_url(host, port)}) 未连接: {err}"],
            "warnings": [],
            "summary": "Krea2 独立工作台就绪" if online else "ComfyUI 未连接，暂不可出图",
        }
    )
    return 0 if online else 2


def cmd_manifest(args: argparse.Namespace) -> int:
    host, port, _, workspace_dir, output_root = _apply_env_overrides(args)
    pid = (getattr(args, "project", "") or DEFAULT_PROJECT_ID).strip() or DEFAULT_PROJECT_ID
    mpath, data = _ensure_gallery_manifest(workspace_dir, pid)
    pdir = mpath.parent

    gallery_items: list[dict[str, Any]] = []
    shelf_exports: list[dict[str, Any]] = []
    for row in data.get("items") or []:
        fpath = _resolve_portable_file(row.get("path"), pdir, output_root)
        if not fpath:
            continue
        item_id = str(row.get("id") or Path(fpath).stem)
        title = str(row.get("title") or item_id)
        style = str(row.get("style") or "cinematic_director")
        lora_preset = str(row.get("lora_preset") or "none")
        aspect = str(row.get("aspect") or "16:9")
        krea2_mode = str(row.get("krea2_mode") or "two_pass")
        prompt_text = str(row.get("prompt") or "")
        seed_val = row.get("seed")
        res_label = str(row.get("actual_resolution") or krea2_mode)
        if seed_val is not None and str(seed_val) != "":
            res_label = f"{res_label} · seed {seed_val}"
        gallery_items.append(
            {
                "id": item_id,
                "title": title,
                "group": style,
                "aspect": aspect,
                "status": "ready",
                "path": fpath,
                "backend": f"krea2 ({krea2_mode})",
                "resolution": res_label,
                "seed": seed_val,
                "prompt": prompt_text,
                "actions": [
                    {
                        "id": "generate_image",
                        "label": "同参数换种子再抽一张",
                        "params": {
                            "prompt": prompt_text,
                            "style": style,
                            "lora_preset": lora_preset,
                            "aspect": aspect,
                            "krea2_mode": krea2_mode,
                        },
                    },
                    {"id": "delete_asset", "label": "删除", "variant": "danger",
                     "confirm": f"确认删除图片「{title}」？将同时删除本地文件且不可恢复。",
                     "params": {"item_id": item_id}},
                ],
            }
        )
        shelf_exports.append(
            {
                "kind": "image",
                "id": item_id,
                "title": f"Krea2 · {title}",
                "path": fpath,
                "source_plugin": "krea2-image-lab",
            }
        )

    _emit_json(
        {
            "contract_version": "1.0.0",
            "plugin_id": "krea2-image-lab",
            "plugin_version": _plugin_version(),
            "layout_mode": "workbench",
            "comfy_url": _active_comfy_url(host, port),
            "project": {
                "project_id": pid,
                "title": str(data.get("title") or "Krea2 画廊"),
                "project_path": str(mpath),
                "project_dir": str(pdir),
                "output_dir": str(output_root),
            },
            "surfaces": {
                "image_gallery": {
                    "items": gallery_items,
                },
                "artifact_shelf": {
                    "exports": shelf_exports,
                },
            },
        }
    )
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    host, port, comfy_root, workspace_dir, output_root = _apply_env_overrides(args)
    import studio_config as sc  # type: ignore

    params = _load_run_params(args)
    action = args.action

    if action == "delete_asset":
        item_id = str(params.get("item_id") or "").strip()
        pid = (getattr(args, "project", "") or DEFAULT_PROJECT_ID).strip() or DEFAULT_PROJECT_ID
        try:
            mpath, data = _ensure_gallery_manifest(workspace_dir, pid)
            for i, row in enumerate(data["items"]):
                key = str(row.get("id") or Path(str(row.get("path") or "")).stem)
                if item_id and key == item_id:
                    break
            else:
                raise ValueError("缺少或找不到图片 item_id")
            raw = row.get("path")
            fpath = _resolve_portable_file(raw, mpath.parent, output_root)
            if fpath and ".." not in Path(str(raw)).parts:
                path = Path(fpath).resolve()
                if path.is_file() and any(root in path.parents for root in
                                          (output_root.resolve(), mpath.parent.resolve())):
                    path.unlink()
            title = str(row.get("title") or item_id)
            del data["items"][i]
            _atomic_write_json(mpath, data)
        except (OSError, ValueError) as exc:
            _emit_event({"event": "result", "action": action, "ok": False, "exit_code": 2, "summary": str(exc)})
            return 2
        _emit_event({"event": "result", "action": action, "ok": True, "exit_code": 0,
                     "summary": f"已删除图片：{title}", "refresh_manifest": True, "refresh_projects": True})
        return 0

    if action in ("start_comfyui", "stop_comfyui"):
        film_scripts = _shared_film_scripts(comfy_root)
        script = film_scripts / ("start_comfyui.py" if action == "start_comfyui" else "stop_comfyui.py")
        _emit_event({"event": "start", "action": action, "message": f"正在执行 {action}..."})
        proc = subprocess.run(
            [str(sc.PYTHON_EXE), "-X", "utf8", str(script)], capture_output=True, text=True,
            encoding="utf-8", errors="replace", creationflags=_NO_WINDOW,
        )
        for line in ((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines():
            if line.strip():
                _emit_event({"event": "log", "stream": "stdout", "text": line})
        _emit_event({"event": "result", "action": action, "ok": proc.returncode == 0, "exit_code": proc.returncode, "refresh_manifest": False})
        return proc.returncode

    if action != "generate_image":
        _emit_event({"event": "result", "action": action, "ok": False, "exit_code": 2, "summary": f"未知动作: {action}"})
        return 2

    prompt = str(params.get("prompt") or "").strip()
    if not prompt:
        _emit_event({"event": "result", "action": action, "ok": False, "exit_code": 2, "summary": "请填写画面提示词 (prompt)"})
        return 2

    online, err = _check_comfy_http(host, port)
    if not online:
        _emit_event({"event": "result", "action": action, "ok": False, "exit_code": 3, "summary": f"ComfyUI ({host}:{port}) 未连接: {err}"})
        return 3

    from run_t2i import execute_image_jobs, prepare_image_jobs  # type: ignore

    style = str(params.get("style") or "cinematic_director").strip()
    lora_preset = str(params.get("lora_preset") or "none").strip()
    aspect = str(params.get("aspect") or "16:9").strip()
    krea2_mode = str(params.get("krea2_mode") or "two_pass").strip()
    negative_prompt = str(params.get("negative_prompt") or "").strip()
    if krea2_mode not in ("two_pass", "usd_upscale"):
        _emit_event({"event": "result", "action": action, "ok": False, "exit_code": 2, "summary": f"无效的清晰度模式 krea2_mode='{krea2_mode}'"})
        return 2
    raw_seed = params.get("seed")
    if raw_seed is not None and str(raw_seed).strip() != "":
        try:
            seed = int(raw_seed)
            if isinstance(raw_seed, float) and not raw_seed.is_integer():
                raise ValueError("seed must be an integer")
            if seed < 0:
                raise ValueError("seed must be >= 0")
        except Exception:
            _emit_event({"event": "result", "action": action, "ok": False, "exit_code": 2, "summary": f"无效的随机种子 seed='{raw_seed}'（需为非负整数）"})
            return 2
    else:
        seed = random.randint(1, 2_147_483_647)

    pid = (getattr(args, "project", "") or DEFAULT_PROJECT_ID).strip() or DEFAULT_PROJECT_ID
    stamp = time.strftime("%Y%m%d_%H%M%S")
    item_id = f"krea2_{stamp}_{seed % 10000:04d}"
    save_as = f"{item_id}.png"

    spec = {
        "project_id": pid,
        "aspect": aspect,
        "image_backend": "krea2",
        "krea2_mode": krea2_mode,
        "image_assets": [
            {
                "id": item_id,
                "category": "keyframe",
                "save_as": save_as,
                "backend": "krea2",
                "krea2_mode": krea2_mode,
                "style": style,
                "lora_preset": "" if lora_preset == "none" else lora_preset,
                "aspect": aspect,
                "seed": seed,
                "prompt": prompt,
                "negative_prompt": negative_prompt,
                "filename_prefix": f"AI_Image_Lab/krea2/{item_id}",
            }
        ],
    }

    _emit_event({"event": "start", "action": action, "project_id": pid, "message": f"正在通过 Krea2 ({style} / {krea2_mode}) 生成图片..."})
    _emit_event({"event": "progress", "action": action, "project_id": pid, "percent": 15, "current_item": save_as, "message": "已提交 ComfyUI 任务队列"})

    t0 = time.time()
    out_stream = _JsonlLogStream("stdout", action=action, project_id=pid, current_item=save_as)
    err_stream = _JsonlLogStream("stderr", action=action, project_id=pid, current_item=save_as)
    try:
        with contextlib.redirect_stdout(out_stream), contextlib.redirect_stderr(err_stream):
            jobs, _ = prepare_image_jobs(spec, base_dir=workspace_dir)
            for j in jobs:
                j["filename_prefix"] = f"AI_Image_Lab/krea2/{item_id}"
            output_root.mkdir(parents=True, exist_ok=True)
            results = asyncio.run(execute_image_jobs(host=host, port=port, jobs=jobs, free_after=True))
    except Exception as exc:
        out_stream.flush()
        err_stream.flush()
        _emit_event({"event": "log", "stream": "stderr", "text": f"{type(exc).__name__}: {exc}"})
        _emit_event(
            {
                "event": "result",
                "action": action,
                "project_id": pid,
                "ok": False,
                "exit_code": 1,
                "summary": f"Krea2 出图失败: {exc}",
            }
        )
        return 1
    finally:
        out_stream.flush()
        err_stream.flush()
    elapsed = round(time.time() - t0, 1)

    if not results:
        _emit_event({"event": "result", "action": action, "project_id": pid, "ok": False, "exit_code": 1, "summary": "Krea2 未返回生成图片"})
        return 1

    rec = results[0]
    src_out = Path(str(rec.get("output_path") or ""))
    final_path = output_root / save_as
    if src_out.is_file():
        if src_out.resolve().parent == output_root.resolve():
            final_path = src_out.resolve()
        else:
            shutil.copy2(src_out, final_path)

    mpath, data = _ensure_gallery_manifest(workspace_dir, pid)
    items = data.get("items") or []
    items.insert(
        0,
        {
            "id": item_id,
            "title": f"{style} · {aspect} · {krea2_mode}",
            "path": str(final_path),
            "style": style,
            "lora_preset": lora_preset,
            "aspect": aspect,
            "actual_resolution": rec.get("resolution") or krea2_mode,
            "krea2_mode": krea2_mode,
            "seed": seed,
            "prompt": prompt,
            "elapsed_sec": elapsed,
            "created_at": datetime.now(tz=timezone.utc).isoformat(),
        },
    )
    data["items"] = items[:200]
    _atomic_write_json(mpath, data)

    _emit_event({"event": "artifact", "kind": "image", "item_id": item_id, "path": str(final_path)})
    _emit_event(
        {
            "event": "result",
            "action": action,
            "project_id": pid,
            "ok": True,
            "exit_code": 0,
            "elapsed_sec": elapsed,
            "summary": f"Krea2 出图完成 ({elapsed}s · seed={seed})",
            "refresh_manifest": True,
        }
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Studio Plugin Contract v1.0 adapter for krea2-image-lab")
    parser.add_argument("--comfy-url", default="", help="Override ComfyUI HTTP endpoint")
    parser.add_argument("--comfy-root", default="", help="Override ComfyUI portable root directory")
    parser.add_argument("--workspace-dir", default="", help="Override krea2_lab workspace directory")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("preflight", help="Check ComfyUI, Python, and Krea2 weights")
    sub.add_parser("capabilities", help="Return Krea2 styles, LoRAs, and controls")
    sub.add_parser("projects", help="Return default Krea2 gallery")

    p_val = sub.add_parser("validate", help="Validate Krea2 workbench readiness")
    p_val.add_argument("--project", default=DEFAULT_PROJECT_ID)

    p_man = sub.add_parser("manifest", help="Return visual View-Model JSON for Krea2 gallery")
    p_man.add_argument("--project", default=DEFAULT_PROJECT_ID)
    p_man.add_argument("--stage", default="")

    p_run = sub.add_parser("run", help="Execute Krea2 image generation with JSONL streaming")
    p_run.add_argument("--project", default=DEFAULT_PROJECT_ID)
    p_run.add_argument("--action", required=True)
    p_run.add_argument("--params-json", default="{}")
    p_run.add_argument("--params-file", default="")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        if args.command == "preflight":
            return cmd_preflight(args)
        if args.command == "capabilities":
            return cmd_capabilities(args)
        if args.command == "projects":
            return cmd_projects(args)
        if args.command == "validate":
            return cmd_validate(args)
        if args.command == "manifest":
            return cmd_manifest(args)
        if args.command == "run":
            return cmd_run(args)
        return 2
    except Exception as exc:
        if args.command == "run":
            _emit_event(
                {
                    "event": "result",
                    "action": getattr(args, "action", ""),
                    "ok": False,
                    "exit_code": 1,
                    "summary": f"Krea2 执行异常: {exc}",
                }
            )
        else:
            _emit_json({"contract_version": "1.0.0", "plugin_id": "krea2-image-lab", "ok": False, "error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
