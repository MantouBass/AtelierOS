#!/usr/bin/env python3
"""Studio Plugin Contract v1.0 adapter for ai-music-studio.

Exposes 6 standardized JSON/JSONL CLI subcommands for visual hosts (e.g. Script Toolbox):
  - preflight
  - capabilities
  - projects
  - validate
  - manifest
  - run
"""

from __future__ import annotations

import argparse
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

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _plugin_version() -> str:
    vf = SKILL_DIR / "VERSION"
    if vf.is_file():
        return vf.read_text(encoding="utf-8").strip() or "1.0.0"
    return "1.0.0"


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


def _apply_env_overrides(args: argparse.Namespace) -> tuple[str, int, Path | None]:
    comfy_root = getattr(args, "comfy_root", None) or os.environ.get("COMFYUI_ROOT", "").strip()
    if comfy_root:
        os.environ["COMFYUI_ROOT"] = str(Path(comfy_root).expanduser())

    comfy_url = getattr(args, "comfy_url", None) or os.environ.get("STUDIO_COMFY_URL", "").strip()
    base_url, host, port = _normalize_comfy_base_url(comfy_url)
    os.environ["STUDIO_COMFY_URL"] = base_url

    workspace_raw = getattr(args, "workspace_dir", None) or os.environ.get("STUDIO_WORKSPACE_DIR", "").strip()
    workspace_dir = Path(workspace_raw).expanduser().resolve() if workspace_raw else None
    return host, port, workspace_dir


def _active_comfy_url(host: str, port: int) -> str:
    env_url = os.environ.get("STUDIO_COMFY_URL", "").strip()
    if env_url:
        base, e_host, e_port = _normalize_comfy_base_url(env_url)
        if e_host == host and e_port == port:
            return base
    return f"http://{host}:{port}"


def _emit_json(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    sys.stdout.flush()


def _emit_event(event: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(event, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _iso_mtime(path: Path) -> str | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()
    except OSError:
        return None


def _check_comfy_http(host: str, port: int, timeout: float | None = None) -> tuple[bool, dict[str, Any] | str]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    url = f"{_active_comfy_url(host, port)}/system_stats"
    eff_timeout = timeout if timeout is not None else (0.6 if host in ("127.0.0.1", "localhost", "::1") else 2.5)
    try:
        with opener.open(url, timeout=eff_timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return True, data
    except Exception as exc:
        return False, str(exc)


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _load_music_config():
    import music_config  # type: ignore

    return music_config


def _project_search_dirs(workspace_dir: Path | None, mc) -> list[Path]:
    if workspace_dir is not None:
        return [workspace_dir]
    dirs: list[Path] = []
    for cand in (Path(mc.MUSIC_PROJECTS_DIR), Path(getattr(mc, "LEGACY_MUSIC_PROJECTS_DIR", mc.MUSIC_PROJECTS_DIR))):
        resolved = cand.resolve()
        if resolved not in dirs:
            dirs.append(resolved)
    return dirs


def _resolve_project_path(project_arg: str, projects_dirs: Path | list[Path]) -> Path:
    cand = Path(project_arg).expanduser()
    if cand.is_file():
        return cand.resolve()
    if cand.is_dir() and (cand / "project.json").is_file():
        return (cand / "project.json").resolve()
    roots = [projects_dirs] if isinstance(projects_dirs, Path) else list(projects_dirs)
    for root in roots:
        by_id = root / project_arg / "project.json"
        if by_id.is_file():
            return by_id.resolve()
    searched = ", ".join(str(r) for r in roots)
    raise FileNotFoundError(f"Music project not found: {project_arg} (searched direct path and {searched})")


def cmd_preflight(args: argparse.Namespace) -> int:
    host, port, workspace_dir = _apply_env_overrides(args)
    checks: list[dict[str, Any]] = []

    try:
        mc = _load_music_config()
    except Exception as exc:
        _emit_json(
            {
                "contract_version": "1.0.0",
                "plugin_id": "ai-music-studio",
                "plugin_version": _plugin_version(),
                "status": "blocked",
                "checks": [
                    {
                        "id": "comfy_root",
                        "label": "ComfyUI 根目录定位",
                        "status": "error",
                        "required": True,
                        "detail": str(exc),
                        "fix_hint": "请在算力配置中设置正确的 COMFYUI_ROOT 或切换到远程 ComfyUI 节点。",
                    }
                ],
            }
        )
        return 3

    comfy_online, stats_or_err = _check_comfy_http(host, port)
    gpu_info = ""
    if comfy_online and isinstance(stats_or_err, dict):
        devices = stats_or_err.get("devices") or []
        if devices:
            dev = devices[0]
            vram_gb = round(float(dev.get("vram_total", 0)) / (1024**3), 1)
            gpu_info = f"{dev.get('name', 'GPU')} ({vram_gb} GB VRAM)"
    checks.append(
        {
            "id": "comfyui_service",
            "label": f"ComfyUI 服务 ({host}:{port})",
            "status": "ok" if comfy_online else "warn",
            "required": False,
            "detail": f"在线 · {gpu_info}" if comfy_online else f"未连接 ({stats_or_err})",
            "fix_hint": "" if comfy_online else "点击界面「启动 ComfyUI」按钮或检查远程节点地址。",
        }
    )

    py_ok = Path(mc.PYTHON_EXE).is_file()
    checks.append(
        {
            "id": "python_runtime",
            "label": "Python 运行环境",
            "status": "ok" if py_ok else "error",
            "required": True,
            "detail": str(mc.PYTHON_EXE),
            "fix_hint": "" if py_ok else "未找到 ComfyUI 内置 python_embeded/python.exe。",
        }
    )

    ffmpeg_ok = Path(mc.FFMPEG_EXE).is_file() or bool(shutil.which(str(mc.FFMPEG_EXE)))
    checks.append(
        {
            "id": "ffmpeg",
            "label": "FFmpeg / FFprobe 母带封装工具",
            "status": "ok" if ffmpeg_ok else "error",
            "required": True,
            "detail": str(mc.FFMPEG_EXE) if ffmpeg_ok else "未找到 ffmpeg",
            "fix_hint": "" if ffmpeg_ok else "请安装 FFmpeg 或配置 music_paths.json 中的 ffmpeg_exe。",
        }
    )

    ckpts = sorted(Path(mc.CHECKPOINTS_DIR).glob("yue2_3b_*.safetensors")) if Path(mc.CHECKPOINTS_DIR).is_dir() else []
    checks.append(
        {
            "id": "yue2_checkpoint",
            "label": "YuE2 3B 主模型权重",
            "status": "ok" if ckpts else "warn",
            "required": False,
            "detail": ", ".join(p.name for p in ckpts) if ckpts else "未检测到 yue2_3b_*.safetensors（远程节点可忽略）",
            "fix_hint": "" if ckpts else "将 yue2_3b_bf16.safetensors 放入 ComfyUI/models/checkpoints/。",
        }
    )

    enc = sorted(Path(mc.AUDIO_ENCODERS_DIR).glob("sheetsage2_*.safetensors")) if Path(mc.AUDIO_ENCODERS_DIR).is_dir() else []
    checks.append(
        {
            "id": "sheetsage2_encoder",
            "label": "SheetSage2 翻唱扒谱编码器（可选）",
            "status": "ok" if enc else "warn",
            "required": False,
            "detail": ", ".join(p.name for p in enc) if enc else "未检测到 sheetsage2_*.safetensors（原创/纯音乐不受影响）",
            "fix_hint": "" if enc else "如需音频翻唱模式，放入 ComfyUI/models/audio_encoders/。",
        }
    )

    lora_count = len(list(Path(mc.YUE2_LORAS_DIR).glob("*.safetensors"))) if Path(mc.YUE2_LORAS_DIR).is_dir() else 0
    checks.append(
        {
            "id": "yue2_loras",
            "label": "YuE2 原生风格与滑块 LoRA",
            "status": "ok" if lora_count > 0 else "warn",
            "required": False,
            "detail": f"已安装 {lora_count} 个 LoRA",
            "fix_hint": "" if lora_count > 0 else "可选：放入 ComfyUI/models/loras/yue2/。",
        }
    )

    try:
        from voice_swap import validate_voxcpm2_models
        vox_path = validate_voxcpm2_models()
        vox_ready, vox_detail = True, str(vox_path)
    except (ImportError, OSError, RuntimeError) as exc:
        vox_ready, vox_detail = False, str(exc)
    checks.append({"id": "voxcpm2_ready", "label": "VoxCPM2 48kHz VoiceDesign（本地歌手定声）",
                   "status": "ok" if vox_ready else "warn", "required": False, "detail": vox_detail,
                   "fix_hint": "" if vox_ready else "检查 models/voxcpm/VoxCPM2 与内置 Python 的 voxcpm 包；也可绑定或跳过歌手。"})

    has_error = any(c["status"] == "error" and c["required"] for c in checks)
    has_warn = any(c["status"] == "warn" for c in checks)
    overall = "blocked" if has_error else ("warn" if has_warn else "ok")
    _emit_json(
        {
            "contract_version": "1.0.0",
            "plugin_id": "ai-music-studio",
            "plugin_version": _plugin_version(),
            "status": overall,
            "comfy_url": _active_comfy_url(host, port),
            "comfy_online": comfy_online,
            "workspace_dir": str(workspace_dir or mc.MUSIC_PROJECTS_DIR),
            "output_root": str(mc.MUSIC_OUTPUT_DIR),
            "legacy_workspace_dir": str(getattr(mc, "LEGACY_MUSIC_PROJECTS_DIR", mc.MUSIC_PROJECTS_DIR)),
            "checks": checks,
        }
    )
    return 3 if has_error else 0


def cmd_capabilities(args: argparse.Namespace) -> int:
    _apply_env_overrides(args)
    mc = _load_music_config()
    plugin_meta = _load_json(SKILL_DIR / "studio.plugin.json")

    loras_catalog: list[dict[str, Any]] = []
    cat_file = Path(mc.YUE2_LORAS_DIR) / "catalog.json"
    if cat_file.is_file():
        try:
            raw_cat = json.loads(cat_file.read_text(encoding="utf-8"))
        except Exception:
            raw_cat = []
        if isinstance(raw_cat, list):
            loras_catalog = raw_cat[:60]
        elif isinstance(raw_cat, dict):
            entries = raw_cat.get("loras") or raw_cat.get("items") or []
            if isinstance(entries, list):
                loras_catalog = entries[:60]
    elif Path(mc.YUE2_LORAS_DIR).is_dir():
        loras_catalog = [{"id": p.stem, "filename": p.name} for p in sorted(Path(mc.YUE2_LORAS_DIR).glob("*.safetensors"))]

    _emit_json(
        {
            "contract_version": "1.0.0",
            "plugin_id": "ai-music-studio",
            "plugin_version": _plugin_version(),
            "layout_mode": plugin_meta.get("layout_mode", "pipeline"),
            "modes": ["text_to_music", "cover", "instrumental"],
            "presets": ["standard", "creative", "wild_off"],
            "cover_backend_locked": "krea2",
            "cover_mode_locked": "two_pass",
            "loras": loras_catalog,
            "stages": plugin_meta.get("stages", []),
            "actions": [
                {
                    "id": "create_project",
                    "label": "新建音乐项目",
                    "cost": "zero_token",
                    "fields": [
                        {"id": "project_id", "label": "歌曲英文 ID（仅字母/数字/下划线/连字符）", "type": "text", "required": True},
                        {"id": "title", "label": "歌曲标题", "type": "text", "required": True},
                        {
                            "id": "mode",
                            "label": "创作模式",
                            "type": "segmented",
                            "default": "text_to_music",
                            "options": [
                                {"value": "text_to_music", "label": "原创写歌"},
                                {"value": "instrumental", "label": "纯音乐 / OST"},
                                {"value": "cover", "label": "参考曲扒谱翻唱"},
                            ],
                        },
                    ],
                },
                {"id": "save_document", "label": "保存音乐文档", "cost": "zero_token"},
                {"id": "bind_reference_audio", "label": "绑定翻唱参考音频", "cost": "zero_token"},
                {"id": "validate_project", "label": "运行 Linter 体检 (M1–M8)", "cost": "zero_token"},
                {"id": "generate_abc", "label": "仅生成可编辑 ABC 乐谱", "cost": "zero_token"},
                {"id": "render_music_and_cover", "label": "生成音乐多轨 + Krea2 封面", "cost": "zero_token"},
                {"id": "approve_gate", "label": "确认词曲与出曲参数", "cost": "zero_token"},
                {"id": "audition_singer", "label": "生成歌手试音池", "cost": "zero_token"},
                {"id": "select_singer_take", "label": "拍板锁定此声线", "cost": "zero_token"},
                {"id": "bind_singer_voice", "label": "绑定主唱参考人声", "cost": "zero_token"},
                {"id": "bind_co_singer_voice", "label": "绑定合唱搭档参考人声", "cost": "zero_token"},
                {"id": "bind_voice_ref", "label": "设置 L4 主目标参考", "cost": "zero_token"},
                {"id": "bind_co_voice_ref", "label": "设置 L4 搭档目标参考", "cost": "zero_token"},
                {"id": "skip_singer", "label": "跳过歌手定声", "cost": "zero_token"},
                {"id": "archive_singer", "label": "归档进公共声库", "cost": "zero_token"},
                {"id": "delete_asset", "label": "删除素材", "cost": "zero_token"},
                {"id": "render_cover", "label": "单独重出 Krea2 1:1 封面", "cost": "zero_token"},
                {"id": "select_take", "label": "选定主推音轨", "cost": "zero_token"},
                {"id": "master_audio", "label": "按选定 LUFS 封装母带 (FLAC+MP3)", "cost": "zero_token"},
                {"id": "swap_voice", "label": "L4 零样本唱歌人声替换", "cost": "zero_token"},
                {"id": "start_comfyui", "label": "手动启动本机 ComfyUI", "cost": "zero_token"},
                {"id": "stop_comfyui", "label": "手动停止本机 ComfyUI", "cost": "zero_token"},
            ],
        }
    )
    return 0


def _resolve_reference_audio_file(spec: dict[str, Any], project_dir: Path, output_dir: Path | None = None) -> str | None:
    raw = str(spec.get("reference_audio") or "").strip()
    if not raw:
        return None
    direct = Path(raw)
    if not direct.is_absolute():
        cand = (project_dir / direct).resolve()
        if cand.is_relative_to(project_dir.resolve()) and cand.is_file():
            return str(cand)
        if output_dir:
            cand2 = (output_dir / direct).resolve()
            if cand2.is_relative_to(output_dir.resolve()) and cand2.is_file():
                return str(cand2)
    return _resolve_portable_file(raw, project_dir, output_dir)


def _inspect_music_progress(spec: dict[str, Any], project_dir: Path) -> dict[str, Any]:
    from run_music_project import detect_vocal_mode

    vocal_mode = detect_vocal_mode(spec)
    brief_path = project_dir / "01_song_brief.md"
    brief_text = brief_path.read_text(encoding="utf-8", errors="replace") if brief_path.is_file() else ""
    is_starter_brief = "点击右侧「导演协助」" in brief_text or "纯音乐模式已自动挂载" in brief_text or "扒谱翻唱模式请在下方参数区" in brief_text
    has_style = bool(str(spec.get("style") or "").strip())
    has_brief = has_style or (
        bool(brief_text) and not is_starter_brief and len(re.sub(r"\s+", "", brief_text)) >= 120
    )
    mode = str(spec.get("mode") or "text_to_music").strip().lower()
    ref_audio_file = _resolve_reference_audio_file(spec, project_dir)
    has_manual_abc = bool(str(spec.get("abc") or "").strip()) or bool(
        spec.get("abc_file") and _resolve_portable_file(spec.get("abc_file"), project_dir)
    )
    mc = _load_music_config()
    out = Path(mc.MUSIC_OUTPUT_DIR) / str(spec.get("project_id") or project_dir.name)
    takes = [
        t for t in (spec.get("rendered_takes") or [])
        if isinstance(t, dict) and _resolve_portable_file(t.get("file"), project_dir, out)
    ]
    selected_take = str(spec.get("selected_take") or "").strip()
    has_selected_take = bool(_resolve_portable_file(selected_take, project_dir, out)) or len(takes) == 1
    master = spec.get("master_output") or {}
    has_master = any(_resolve_portable_file(m.get("master_flac"), project_dir, out)
                     for m in [master, *(spec.get("voice_swaps") or [])] if isinstance(m, dict))
    casting = spec.get("singer_casting") or {}
    locked_path = _locked_singer_path(casting, project_dir, out)
    co_cast = casting.get("co_singer") or {}
    co_locked_path = None if casting.get("skipped") else _locked_singer_path(co_cast, project_dir, out)
    approved = bool((spec.get("gate_approvals") or {}).get("gate1_brief_params"))
    gate1_done = bool(approved or takes or has_master or casting)
    # Legacy/direct renders bypass casting, without inventing a locked voice or rewriting old projects.
    legacy_or_direct = not casting and bool(takes or has_master)
    singer_done = bool(vocal_mode == "instrumental" or casting.get("skipped") or locked_path or
                       (vocal_mode == "duet" and co_locked_path) or legacy_or_direct)
    can_finish = bool((takes and singer_done) or has_master)
    statuses = {
        "gate1_brief_params": "completed" if gate1_done else ("in_progress" if has_brief else "ready"),
        "gate2_singer_audition": "completed" if singer_done else ("in_progress" if gate1_done else "pending"),
        "gate3_audition_master": "completed" if has_master else ("in_progress" if can_finish else "pending"),
    }
    if can_finish:
        current = "gate3_audition_master"
    elif gate1_done and mode != "instrumental":
        current = "gate2_singer_audition"  # also hosts render after locking/skipping
    else:
        current = "gate1_brief_params"  # instrumentals render here; casting never blocks them
    return {
        "current": current, "statuses": statuses, "mode": mode,
        "gate1_done": gate1_done, "singer_done": singer_done, "locked_path": locked_path,
        "vocal_mode": vocal_mode, "co_locked_path": co_locked_path,
        "has_auditions": bool(casting.get("takes") or (vocal_mode == "duet" and co_cast.get("takes"))),
        "has_brief": has_brief,
        "has_style": has_style,
        "has_reference_audio": bool(ref_audio_file),
        "has_manual_abc": has_manual_abc,
        "takes_count": len(takes),
        "has_selected_take": has_selected_take,
        "has_master": has_master,
    }


def _compute_music_workflow_gates(progress: dict[str, Any], effective_stage: str) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    has_takes = progress["takes_count"] > 0
    has_style = progress["has_style"]
    has_brief = progress["has_brief"]
    is_cover = progress.get("mode") == "cover"
    has_cover_source = bool(progress.get("has_reference_audio") or progress.get("has_manual_abc"))

    vocal = progress["mode"] != "instrumental"
    gate1_done = progress["gate1_done"]
    gate3_ready = (has_takes and progress["singer_done"]) or progress["has_master"]
    stage_gates = {
        "gate1_brief_params": {"unlocked": True, "reason": ""},
        "gate2_singer_audition": {"unlocked": gate1_done or not vocal,
                                 "reason": "" if gate1_done or not vocal else "请先确认词曲设定与出曲参数"},
        "gate3_audition_master": {"unlocked": gate3_ready, "reason": "" if gate3_ready else "请先完成定声（或跳过）并生成歌曲"},
    }
    action_states: dict[str, dict[str, Any]] = {"delete_asset": {"enabled": True, "reason": ""}}
    can_render = (has_style or has_brief) and (not is_cover or has_cover_source)
    if effective_stage in ("gate1_brief_params", "gate2_singer_audition"):
        waiting = not progress["singer_done"] and (effective_stage == "gate2_singer_audition" or progress["has_auditions"])
        action_states["render_music_and_cover"] = {
            "enabled": can_render and not waiting,
            "reason": ("请先锁定或跳过歌手" if waiting else ("" if can_render else "请先完善曲风；翻唱需参考音频或 ABC 乐谱")),
            "recommended": can_render and not waiting and not has_takes and (not vocal or progress["singer_done"]),
        }
    if effective_stage == "gate1_brief_params":
        can_abc = has_cover_source if is_cover else can_render
        action_states["generate_abc"] = {
            "enabled": can_abc,
            "reason": "" if can_abc else ("请先在下方参数区上传参考音频（MP3/WAV/FLAC）" if is_cover else "请先完善歌曲提示词/曲风（style）"),
            "recommended": False,
        }
        action_states["approve_gate"] = {"enabled": can_render, "reason": "" if can_render else "请先完善词曲或翻唱参考",
                                         "recommended": can_render and vocal and not gate1_done}
    elif effective_stage == "gate2_singer_audition":
        for action in ("audition_singer", "bind_singer_voice", "select_singer_take", "skip_singer"):
            enabled = vocal and gate1_done
            action_states[action] = {"enabled": enabled, "reason": "" if enabled else ("纯音乐自动跳过" if not vocal else "请先确认第一步参数")}
        duet = progress["vocal_mode"] == "duet"
        action_states["bind_co_singer_voice"] = {"enabled": duet and gate1_done,
                                                "reason": "" if duet and gate1_done else "请先确认双人合唱模式"}
        any_lock = bool(progress["locked_path"] or (duet and progress["co_locked_path"]))
        action_states["archive_singer"] = {"enabled": any_lock, "reason": "" if any_lock else "请先锁定歌手"}
    elif effective_stage == "gate3_audition_master":
        action_states["select_take"] = {
            "enabled": has_takes,
            "reason": "" if has_takes else "尚未生成可用试听音轨，请先回到第一步渲染歌曲",
            "recommended": has_takes and not progress["has_selected_take"],
        }
        can_master = gate3_ready and has_takes and progress["has_selected_take"]
        action_states["master_audio"] = {
            "enabled": can_master,
            "reason": "" if can_master else ("尚未生成可用试听音轨" if not has_takes else "请先在试听列表中「拍板选定」一条主轨"),
            "recommended": can_master and not progress["has_master"],
        }
        action_states["swap_voice"] = {
            "enabled": can_master and vocal,
            "reason": "纯音乐无需换声" if not vocal else ("" if can_master else "请先生成并选定主轨"),
            "recommended": False,
        }
        action_states["bind_voice_ref"] = {"enabled": vocal, "reason": "" if vocal else "纯音乐无需换声"}
        duet = progress["vocal_mode"] == "duet"
        action_states["bind_co_voice_ref"] = {"enabled": duet, "reason": "" if duet else "仅双人合唱使用"}
    return stage_gates, action_states


def _infer_stage_progress(spec: dict[str, Any], project_dir: Path) -> tuple[str, dict[str, str]]:
    info = _inspect_music_progress(spec, project_dir)
    return info["current"], info["statuses"]


def cmd_projects(args: argparse.Namespace) -> int:
    _, _, workspace_dir = _apply_env_overrides(args)
    mc = _load_music_config()
    search_dirs = _project_search_dirs(workspace_dir, mc)
    projects_dir = search_dirs[0]
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for root in search_dirs:
        if not root.is_dir():
            continue
        for pjson in root.glob("*/project.json"):
            pdir = pjson.parent
            spec = _load_json(pjson)
            pid_key = str(spec.get("project_id") or pdir.name)
            if pid_key in seen_ids:
                continue
            seen_ids.add(pid_key)
            current_stage, stage_statuses = _infer_stage_progress(spec, pdir)
            cover = spec.get("cover_art_output")
            cover_ok = bool(cover and Path(str(cover)).is_file())
            master = spec.get("master_output") or {}
            out = Path(mc.MUSIC_OUTPUT_DIR) / pid_key
            if not _resolve_portable_file(master.get("master_flac"), pdir, out):
                master = next((m for m in reversed(spec.get("voice_swaps") or [])
                               if _resolve_portable_file(m.get("master_flac"), pdir, out)), {})
            master_flac = _resolve_portable_file(master.get("master_flac"), pdir, out)
            has_master = bool(master_flac)
            items.append(
                {
                    "project_id": pid_key,
                    "title": str(spec.get("title") or pdir.name),
                    "mode": str(spec.get("mode") or "text_to_music"),
                    "project_path": str(pjson.resolve()),
                    "project_dir": str(pdir.resolve()),
                    "takes_count": len(spec.get("rendered_takes") or []),
                    "current_stage": current_stage,
                    "stages_completed": sum(1 for v in stage_statuses.values() if v == "completed"),
                    "stages_total": 3,
                    "has_master": has_master,
                    "master_flac": str(master_flac) if has_master else None,
                    "master_mp3": master.get("master_mp3"),
                    "thumbnail_path": str(cover) if cover_ok else None,
                    "updated_at": _iso_mtime(pjson),
                }
            )

    items.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
    _emit_json(
        {
            "contract_version": "1.0.0",
            "plugin_id": "ai-music-studio",
            "workspace_dir": str(projects_dir),
            "projects": items,
        }
    )
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    host, port, workspace_dir = _apply_env_overrides(args)
    mc = _load_music_config()
    project_path = _resolve_project_path(args.project, _project_search_dirs(workspace_dir, mc))

    cmd = [
        str(mc.PYTHON_EXE),
        "-X",
        "utf8",
        str(SCRIPTS_DIR / "run_music_project.py"),
        "--project",
        str(project_path),
        "--dry-run",
        "--host",
        host,
        "--port",
        str(port),
    ]
    proc = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW,
    )
    combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")

    errors: list[str] = []
    warnings: list[str] = []
    for line in combined.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith(("X ", "[ERROR]", "ERROR:")):
            errors.append(s)
        elif s.startswith(("! ", "[WARN]", "WARNING:")):
            warnings.append(s)

    passed = proc.returncode == 0
    if not passed and not errors:
        exc_lines = [
            line.strip()
            for line in combined.splitlines()
            if line.strip()
            and re.search(
                r"(?:ValueError|KeyError|TypeError|FileNotFoundError|RuntimeError|JSONDecodeError|AssertionError|OSError)\s*:",
                line,
            )
        ]
        if exc_lines:
            errors.extend(exc_lines[-5:])
        else:
            tail = [line.strip() for line in combined.splitlines() if line.strip()][-5:]
            errors.extend(tail or [f"Validation exited with code {proc.returncode}"])

    _emit_json(
        {
            "contract_version": "1.0.0",
            "plugin_id": "ai-music-studio",
            "project_path": str(project_path),
            "passed": passed,
            "exit_code": proc.returncode,
            "errors": errors,
            "warnings": warnings,
            "summary": "Linter M1–M8 全部通过" if passed else f"发现 {len(errors)} 项阻塞错误，{len(warnings)} 项提示",
            "raw_output": combined[-8000:],
        }
    )
    return 0 if passed else 2


_MUSIC_EDITABLE_DOCS = {
    "01_song_brief.md",
    "project.json",
    "score.abc",
}
_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,63}$")


def _resolve_portable_file(raw_path: Any, project_dir: Path, output_dir: Path | None = None) -> str | None:
    if not raw_path:
        return None
    raw_str = str(raw_path).strip()
    if not raw_str:
        return None
    p = Path(raw_str)
    proj_resolved = project_dir.resolve()
    out_resolved = output_dir.resolve() if output_dir else None

    if not p.is_absolute():
        for base in (proj_resolved, out_resolved):
            if base:
                relative = (base / p).resolve()
                if relative.is_relative_to(base) and relative.is_file():
                    return str(relative)
    if p.is_file():
        rp = p.resolve()
        if rp.is_relative_to(proj_resolved) or (out_resolved and rp.is_relative_to(out_resolved)):
            return str(rp)

    norm = raw_str.replace("\\", "/")
    pid = proj_resolved.name
    marker = f"/{pid}/"
    if marker in norm:
        rel = norm.split(marker, 1)[1].lstrip("/")
        for base in (proj_resolved, out_resolved):
            if base:
                cand = (base / rel).resolve()
                if cand.is_relative_to(base) and cand.is_file():
                    return str(cand)

    for sub in ("01_scores/", "02_takes_raw/", "03_cover_art/", "04_stems/", "05_voice_swap/", "06_master/"):
        idx = norm.rfind("/" + sub)
        if idx != -1:
            rel = norm[idx + 1 :]
            for base in (proj_resolved, out_resolved):
                if base:
                    cand = (base / rel).resolve()
                    if cand.is_relative_to(base) and cand.is_file():
                        return str(cand)

    return str(p.resolve()) if p.is_file() else None


def _safe_unlink(path_str: Any, project_dir: Path, output_dir: Path) -> bool:
    """Portable lookup is for display; destructive access must also pass resolved containment."""
    if not path_str:
        return False
    stored = Path(str(path_str))
    if ".." in stored.parts or (stored.anchor and not stored.is_absolute()):
        return False
    if stored.is_absolute() and stored.is_file():
        path = stored.resolve()  # Never substitute a local namesake for an existing archive.
    else:
        found = _resolve_portable_file(stored, project_dir, output_dir)
        if not found:
            return False
        path = Path(found).resolve()
    if any(root in path.parents for root in (project_dir.resolve(), output_dir.resolve())) and path.is_file():
        path.unlink()
        return True
    return False


_AUDIO_EXTENSIONS = {".wav", ".wave", ".mp3", ".flac", ".m4a", ".ogg", ".oga", ".aac", ".opus", ".aiff", ".aif", ".wma"}
_VOICE_BINDINGS = {
    "bind_singer_voice": ("lead", "singer_ref_path"),
    "bind_co_singer_voice": ("co_singer", "co_singer_ref_path"),
    "bind_voice_ref": ("lead", "voice_ref_path"),
    "bind_co_voice_ref": ("co_singer", "co_voice_ref_path"),
}


def _bound_audio(raw: Any, project_dir: Path, output_dir: Path) -> str | None:
    if not raw:
        return None
    path = Path(str(raw))
    if path.suffix.lower() not in _AUDIO_EXTENSIONS:
        return None
    if path.is_absolute():
        return _resolve_portable_file(path, project_dir, output_dir)
    for root in (project_dir, output_dir):
        resolved = (root / path).resolve()
        if resolved.is_relative_to(root.resolve()) and resolved.is_file():
            return str(resolved)
    return None


def _binding_value(path: str | None, project_dir: Path) -> str:
    if not path:
        return ""
    p = Path(path)
    return p.relative_to(project_dir).as_posix() if p.is_relative_to(project_dir) else str(p)


def _casting_defaults(cast: dict, slot: str) -> dict:
    return {"singer_voice_instruct": cast.get("instruct") or cast.get("singer_instruct") or "胸腔共鸣温暖，咬字清晰，尾音舒展",
            "singer_sample_text": cast.get("sample_text") or cast.get("voice_text") or "",
            "singer_name": cast.get("voice_name") or ("Singer" if slot == "lead" else "Partner"),
            "singer_audition_takes": cast.get("num_takes", 3)}


def _locked_singer_path(casting: dict, project_dir: Path, output_dir: Path) -> str | None:
    if casting.get("skipped"):
        return None
    locked = casting.get("locked_voice") or {}
    return (_bound_audio(locked.get("wav_path") or locked.get("path"), project_dir, output_dir)
            or _bound_audio(locked.get("source_path"), project_dir, output_dir))


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _load_run_params(args: argparse.Namespace) -> dict[str, Any]:
    pfile = getattr(args, "params_file", "") or ""
    if pfile:
        if pfile == "-":
            raw = sys.stdin.read()
        else:
            raw = Path(pfile).read_text(encoding="utf-8-sig")
        return json.loads(raw) if raw.strip() else {}
    return json.loads(args.params_json) if args.params_json else {}


def _delete_action(label: str, confirm: str, **params: Any) -> dict[str, Any]:
    return {"id": "delete_asset", "label": label, "variant": "danger", "confirm": confirm, "params": params}


def _audition_card(slot: str, cast: dict, locked_path: str | None, pid: str, project_dir: Path, output_dir: Path) -> dict:
    defaults = _casting_defaults(cast, slot)
    voice_id = pid if slot == "lead" else f"{pid}_co_singer"
    takes = []
    for t in cast.get("takes") or []:
        code = t["take"]
        t_path = _resolve_portable_file(t.get("wav_path"), project_dir, output_dir)
        takes.append({**t, "path": t_path,
                      "selected": bool(locked_path and cast.get("selected_take") == code),
                      "actions": [{"id": "select_singer_take", "label": "拍板锁定此声线",
                                   "params": {"take": code, "singer_slot": slot}}]})
        if t_path:
            takes[-1]["actions"].append(_delete_action("删除", f"确认删除试音轨 {code}？",
                                                      asset_type="singer_take", singer_slot=slot, take=code))
    return {"voice_id": voice_id, "slot": slot, "name": defaults["singer_name"], "role": "singer",
            "engine": cast.get("engine") or "VoxCPM2 48kHz VoiceDesign", "active_wav": locked_path,
            "selected_take": cast.get("selected_take"), "takes": takes,
            "actions": [{"id": "audition_singer", "label": "重出此声部试音池", "params": {**defaults, "singer_slot": slot}},
                        {"id": "archive_singer", "label": "归档此声部进公共声库", "params": {"singer_slot": slot},
                         "fields": [{"id": "archive_singer", "label": "归档标签", "type": "text", "required": True,
                                     "default": f"{voice_id}_{defaults['singer_name']}"}]}]}


def cmd_manifest(args: argparse.Namespace) -> int:
    host, port, workspace_dir = _apply_env_overrides(args)
    mc = _load_music_config()
    project_path = _resolve_project_path(args.project, _project_search_dirs(workspace_dir, mc))
    project_dir = project_path.parent
    spec = _load_json(project_path)
    project_id = str(spec.get("project_id") or project_dir.name)
    output_dir = Path(mc.MUSIC_OUTPUT_DIR) / project_id
    docs: list[dict[str, Any]] = []
    brief_path = project_dir / "01_song_brief.md"
    brief_exists = brief_path.is_file()
    brief_text = brief_path.read_text(encoding="utf-8", errors="replace") if brief_exists else ""
    brief_entry: dict[str, Any] = {
        "id": "01_song_brief.md",
        "title": "词曲策划与声线 4 维画像",
        "path": str(brief_path),
        "exists": brief_exists,
        "preview": brief_text[:32000],
        "save_action": {"id": "save_document", "label": "保存文档", "params": {"document_id": "01_song_brief.md"}},
    }
    if not brief_exists or len(brief_text.encode("utf-8")) <= 65536:
        brief_entry["body"] = brief_text
    docs.append(brief_entry)

    proj_exists = project_path.is_file()
    proj_text = project_path.read_text(encoding="utf-8", errors="replace") if proj_exists else ""
    proj_entry: dict[str, Any] = {
        "id": "project.json",
        "title": "曲目工程配置 (project.json)",
        "path": str(project_path),
        "exists": proj_exists,
        "preview": proj_text[:32000],
        "save_action": {"id": "save_document", "label": "保存文档", "params": {"document_id": "project.json"}},
    }
    if not proj_exists or len(proj_text.encode("utf-8")) <= 65536:
        proj_entry["body"] = proj_text
    docs.append(proj_entry)

    abc_file = _resolve_portable_file(spec.get("abc_file"), project_dir, output_dir) or (
        str(project_dir / "score.abc") if (project_dir / "score.abc").is_file() else None
    )
    if abc_file and Path(abc_file).is_file():
        ap = Path(abc_file)
        abc_text = ap.read_text(encoding="utf-8", errors="replace")
        abc_entry: dict[str, Any] = {
            "id": "score.abc",
            "title": "可编辑 ABC 乐谱",
            "path": str(ap),
            "exists": True,
            "preview": abc_text[:32000],
            "save_action": {"id": "save_document", "label": "保存文档", "params": {"document_id": "score.abc"}},
        }
        if len(abc_text.encode("utf-8")) <= 65536:
            abc_entry["body"] = abc_text
        docs.append(abc_entry)

    cover_path = _resolve_portable_file(spec.get("cover_art_output"), project_dir, output_dir)
    cover_exists = bool(cover_path)
    cover_cfg = spec.get("cover_art") or {}
    image_items = [
        {
            "id": "album_cover",
            "title": "1:1 专辑封面 (Krea2 二采)",
            "group": "cover_art",
            "aspect": "1:1",
            "status": "ready" if cover_exists else "pending",
            "path": str(cover_path) if cover_exists else None,
            "backend": "krea2",
            "resolution": str(cover_cfg.get("resolution") or "1080p"),
            "prompt": str(cover_cfg.get("prompt") or ""),
            "actions": [
                {"id": "render_cover", "label": "重出专辑封面", "params": {}},
            ],
        }
    ]

    if cover_exists:
        image_items[0]["actions"].append(_delete_action(
            "删除封面", "确认删除当前专辑封面？占位卡片保留，可随时点「重出专辑封面」。",
            asset_type="cover_art", asset_id="album_cover"))

    selected_take = str(spec.get("selected_take") or "")
    takes_out: list[dict[str, Any]] = []
    for idx, t in enumerate(spec.get("rendered_takes") or [], start=1):
        fpath = _resolve_portable_file(t.get("file"), project_dir, output_dir)
        label = str(t.get("filename") or f"take_{idx}")
        takes_out.append(
            {
                "index": idx,
                "take": f"Seed {t.get('seed_index', idx)}",
                "label": label,
                "path": fpath,
                "duration_sec": t.get("duration_sec"),
                "integrated_lufs": t.get("integrated_lufs"),
                "true_peak_dbtp": t.get("true_peak_dbtp"),
                "lra_lu": t.get("lra_lu"),
                "bpm_est": t.get("bpm_est"),
                "qa_status": t.get("status"),
                "warnings": t.get("warnings") or [],
                "lm_seed": t.get("lm_seed"),
                "abc_path": _resolve_portable_file(t.get("abc_path"), project_dir, output_dir),
                "selected": bool(selected_take and fpath and (selected_take == fpath or Path(selected_take).name == Path(fpath).name)),
                "actions": [
                    {"id": "select_take", "label": "选定此轨", "params": {"select": str(idx)}},
                    {"id": "master_audio", "label": "用此轨封装母带", "params": {"select": str(idx)}},
                ],
            }
        )

        if fpath:
            takes_out[-1]["actions"].append(_delete_action(
                "删除", f"确认删除音轨「{label}」？将同时删除本地音频文件。",
                asset_type="song_take", index=idx, filename=str(t.get("filename") or "")))

    master = spec.get("master_output") or {}
    master_tracks: list[dict[str, Any]] = []
    master_flac = _resolve_portable_file(master.get("master_flac"), project_dir, output_dir)
    if master_flac:
        qa = master.get("qa") or {}
        master_tracks.append(
            {
                "id": "master_flac",
                "label": "最终母带 FLAC",
                "path": master_flac,
                "mp3_path": _resolve_portable_file(master.get("master_mp3"), project_dir, output_dir),
                "actions": [_delete_action("删除", "确认删除此最终母带文件？", asset_type="master_output")],
                "cover_embedded": bool(master.get("cover_embedded")),
                "duration_sec": qa.get("duration_sec"),
                "integrated_lufs": qa.get("integrated_lufs"),
                "true_peak_dbtp": qa.get("true_peak_dbtp"),
                "qa_status": qa.get("status"),
            }
        )
    for idx, sw in enumerate(spec.get("voice_swaps") or [], start=1):
        sw_flac = _resolve_portable_file(sw.get("master_flac"), project_dir, output_dir)
        if sw_flac:
            qa = sw.get("qa") or {}
            master_tracks.append(
                {
                    "id": f"voice_swap_{idx}",
                    "label": f"L4 换声母带 #{idx}",
                    "actions": [_delete_action("删除", f"确认删除 L4 换声母带 #{idx}？",
                                               asset_type="voice_swap", index=idx)],
                    "path": sw_flac,
                    "mp3_path": _resolve_portable_file(sw.get("master_mp3"), project_dir, output_dir),
                    "duration_sec": qa.get("duration_sec"),
                    "integrated_lufs": qa.get("integrated_lufs"),
                    "qa_status": qa.get("status"),
                }
            )

    shelf_exports: list[dict[str, Any]] = []
    for mt in master_tracks:
        shelf_exports.append(
            {
                "kind": "audio",
                "id": f"{project_id}_{mt['id']}",
                "title": f"{spec.get('title') or project_id} ({mt['label']})",
                "path": mt["path"],
                "source_plugin": "ai-music-studio",
            }
        )
    if cover_exists:
        shelf_exports.append(
            {
                "kind": "image",
                "id": f"{project_id}_cover",
                "title": f"{spec.get('title') or project_id} 专辑封面",
                "path": str(cover_path),
                "source_plugin": "ai-music-studio",
            }
        )

    casting = spec.get("singer_casting") or {}
    co_cast = casting.get("co_singer") or {}
    music_progress = _inspect_music_progress(spec, project_dir)
    vocal_mode = music_progress["vocal_mode"]
    locked_path, co_locked_path = music_progress["locked_path"], music_progress["co_locked_path"]
    preview_paths = {"reference_audio": _resolve_reference_audio_file(spec, project_dir, output_dir)}
    for cast, locked, singer_key, voice_key, ident in (
        (casting, locked_path, "singer_ref_path", "voice_ref_path", "locked_singer"),
        (co_cast, co_locked_path, "co_singer_ref_path", "co_voice_ref_path", "co_locked_singer"),
    ):
        if locked:
            shelf_exports.append({"kind": "audio", "id": f"{project_id}_{ident}",
                                  "title": f"{cast.get('voice_name') or project_id} · 锁定歌手",
                                  "path": locked, "source_plugin": "ai-music-studio"})
        source = (cast.get("locked_voice") or {}).get("source_path")
        preview_paths[singer_key] = (_bound_audio(source, project_dir, output_dir) or locked) if locked else None
        # An absent override can preview the lock; an explicitly cleared upload must stay cleared.
        preview_paths[voice_key] = _bound_audio(spec[voice_key], project_dir, output_dir) if voice_key in spec else locked
    current_stage, stage_statuses = music_progress["current"], music_progress["statuses"]
    requested_stage = str(getattr(args, "stage", "") or "").strip()
    effective_stage = ("gate3_audition_master" if requested_stage == "gate2_audition_master"
                       else requested_stage or current_stage)
    stage_gates, action_states = _compute_music_workflow_gates(music_progress, effective_stage)

    if effective_stage == "gate2_singer_audition":
        auditions = [] if vocal_mode == "instrumental" else [
            _audition_card("lead", casting, locked_path, project_id, project_dir, output_dir)]
        if vocal_mode == "duet":
            auditions.append(_audition_card("co_singer", co_cast, co_locked_path, project_id, project_dir, output_dir))
    else:
        auditions = [{"voice_id": project_id, "name": str(spec.get("title") or project_id), "role": "song_takes",
                      "reference_image": cover_path, "selected_take": selected_take or None, "takes": takes_out}]

    audio_deck = {"auditions": auditions, "tracks": master_tracks}
    if effective_stage == "gate3_audition_master":
        scores_out: list[dict[str, Any]] = []
        seen: set[Path] = set()

        def add_score(score_id: str, label: str, path: Path) -> None:
            path = path.resolve()
            if path in seen or not path.is_file():
                return
            with path.open(encoding="utf-8", errors="replace") as stream:
                content = stream.read(65536)
            scores_out.append({"id": score_id, "label": label, "content": content, "path": str(path)})
            seen.add(path)

        custom_label = "自定义 / 规划 ABC 曲谱"
        manual = project_dir / "score.abc"
        if manual.is_file() or abc_file:
            add_score("custom_abc", custom_label, manual if manual.is_file() else Path(abc_file))
        if not scores_out and spec.get("abc"):
            scores_out.append({"id": "custom_abc", "label": custom_label,
                               "content": str(spec["abc"])[:65536], "path": None})
        for take in takes_out:
            if take["abc_path"]:
                path = Path(take["abc_path"])
                add_score(f"take_{take['index']}_abc", f"{take['take']} 曲谱 ({path.name})", path)
        if not scores_out:
            add_score("last_generated_abc", "最近生成曲谱 (last_generated.abc)",
                      output_dir / "01_scores" / "last_generated.abc")
        audio_deck.update({
            "auditions_heading": "① 生成曲目多 Seed 试听轨（点击「选定此轨」作为母带 / 换声源轨）",
            "auditions_count_label": "成曲",
            "tracks_heading": "② 已封装母带 / L4 换声成品（FLAC / MP3）",
            "tracks_count_label": "母带",
            "sheet_panel": {"title": str(spec.get("title") or project_id), "style": str(spec.get("style") or ""),
                            "lyrics": str(spec.get("lyrics") or ""), "scores": scores_out},
        })

    _emit_json(
        {
            "contract_version": "1.0.0",
            "plugin_id": "ai-music-studio",
            "plugin_version": _plugin_version(),
            "layout_mode": "pipeline",
            "comfy_url": _active_comfy_url(host, port),
            "project": {
                "project_id": project_id,
                "title": str(spec.get("title") or project_id),
                "mode": str(spec.get("mode") or "text_to_music"),
                "preset": str(spec.get("preset") or "standard"),
                "project_path": str(project_path),
                "project_dir": str(project_dir),
                "output_dir": str(mc.MUSIC_OUTPUT_DIR / project_id),
                "current_stage": current_stage,
                "vocal_mode": vocal_mode,
                "effective_stage": effective_stage,
                "stages_total": 3,
                "stages_status": stage_statuses,
                "stage_gates": stage_gates,
            },
            "effective_stage": effective_stage,
            "action_states": action_states,
            "surfaces": {
                "parameter_form": {
                    "defaults": {
                        "mode": str(spec.get("mode") or "text_to_music"),
                        "vocal_mode": vocal_mode, "singer_slot": "lead",
                        "swap_target": "duet_both" if vocal_mode == "duet" else "all",
                        **{key: _binding_value(path, project_dir) for key, path in preview_paths.items()},
                        "preset": str(spec.get("preset") or "standard"),
                        "num_seeds": int(spec.get("num_seeds", 2)),
                        "steps": int(spec.get("steps", 32)),
                        "render_cover": bool(cover_cfg.get("enabled", True)),
                        **_casting_defaults(casting, "lead"),
                        "vc_shift": "auto", "vc_reverb": "rock", "target_lufs": -14.0,
                    },
                    "file_previews": {key: {"name": Path(path).name, "path": path}
                                      for key, path in preview_paths.items() if path},
                },
                "document_workbench": {
                    "documents": docs,
                    "style_prompt": str(spec.get("style") or ""),
                    "lyrics": str(spec.get("lyrics") or ""),
                    "loras": spec.get("loras") or [],
                },
                "image_gallery": {
                    "groups": ["cover_art"],
                    "items": image_items,
                },
                "live_progress": {},
                "audio_deck": audio_deck,
                "artifact_shelf": {
                    "exports": shelf_exports,
                },
            },
        }
    )
    return 0


def _stream_subprocess(cmd: list[str], action: str, project_id: str) -> int:
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    proc = subprocess.Popen(
        cmd,
        creationflags=_NO_WINDOW,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    assert proc.stdout is not None
    step_re = re.compile(r"\[(?:Render|VoxCPM2)\s+(\d+)/(\d+)\]")
    for raw_line in proc.stdout:
        line = raw_line.rstrip("\r\n")
        if not line:
            continue
        _emit_event({"event": "log", "stream": "stdout", "text": line})
        m = step_re.search(line)
        if m:
            cur, total = int(m.group(1)), max(1, int(m.group(2)))
            pct = min(99, int(round(((cur - 1) / total) * 100)))
            _emit_event(
                {
                    "event": "progress",
                    "action": action,
                    "project_id": project_id,
                    "completed": cur - 1,
                    "total": total,
                    "percent": pct,
                    "message": line[:160],
                }
            )
    return proc.wait()


def _delete_music_asset(spec: dict, params: dict, project_dir: Path, output_dir: Path) -> str:
    kind = params.get("asset_type")
    removed = 0

    def unlink(record: dict, *keys: str) -> None:
        nonlocal removed
        for key in keys:
            removed += _safe_unlink(record.get(key), project_dir, output_dir)

    def index_in(rows: list) -> int:
        index = int(str(params.get("index") or "0"))
        if not 1 <= index <= len(rows):
            raise ValueError("素材序号无效")
        return index - 1

    if kind == "cover_art" and spec.get("cover_art_output"):
        unlink(spec, "cover_art_output")
        spec.pop("cover_art_output")
        label = "专辑封面（保留占位）"
    elif kind == "singer_take":
        slot = str(params.get("singer_slot") or "lead")
        if slot not in ("lead", "co_singer"):
            raise ValueError("无效的歌手声部")
        root = spec.get("singer_casting") or {}
        cast = root if slot == "lead" else root.get("co_singer") or {}
        code = str(params.get("take") or "").strip()
        takes = cast.get("takes") or []
        i = next((i for i, row in enumerate(takes) if code and str(row.get("take")) == code), None)
        if i is None:
            raise ValueError("找不到歌手试音轨")
        unlink(takes.pop(i), "wav_path")
        if str(cast.get("selected_take") or "") == code:
            lock = cast.pop("locked_voice", None) or {}
            # Only the owned lock copy, never source_path, archive_wav or archive_json.
            removed += _safe_unlink(lock.get("wav_path") or lock.get("path"), output_dir, output_dir)
            cast.pop("selected_take", None)
        label = f"歌手试音轨 {slot}/{code}"
    elif kind == "song_take":
        rows = spec.get("rendered_takes") or []
        filename = str(params.get("filename") or "")
        if filename:
            # A stale card must not delete another take that now occupies its index.
            i = next((i for i, row in enumerate(rows) if row.get("filename") == filename), None)
            if i is None:
                raise ValueError("找不到指定成曲")
        else:
            i = index_in(rows)
        row = rows.pop(i)
        selected = str(spec.get("selected_take") or "")
        if selected and Path(selected).name in (row.get("filename"), Path(str(row.get("file") or "")).name):
            spec.pop("selected_take", None)
        unlink(row, "file")  # ABC may be shared by other seeds; retain it.
        label = str(row.get("filename") or f"成曲 #{i + 1}")
    elif kind == "master_output" and spec.get("master_output"):
        unlink(spec.pop("master_output"), "master_flac", "master_mp3")
        label = "最终母带"
    elif kind == "voice_swap":
        rows = spec.get("voice_swaps") or []
        i = index_in(rows)
        unlink(rows.pop(i), "master_flac", "master_mp3", "raw_remix_wav", "vocals_vc_wav")
        label = f"L4 换声母带 #{i + 1}"
    else:
        raise ValueError("不支持或找不到要删除的素材")
    return f"已移除{label}，删除项目内文件 {removed} 个；外部文件不受影响。"


def cmd_run(args: argparse.Namespace) -> int:
    host, port, workspace_dir = _apply_env_overrides(args)
    mc = _load_music_config()
    params = _load_run_params(args)
    action = args.action

    if action in ("start_comfyui", "stop_comfyui"):
        shared_scripts = Path(mc.H3_SCRIPTS_DIR)
        script = shared_scripts / ("start_comfyui.py" if action == "start_comfyui" else "stop_comfyui.py")
        _emit_event({"event": "start", "action": action, "message": f"正在执行 {action}..."})
        rc = _stream_subprocess([str(mc.PYTHON_EXE), "-X", "utf8", str(script)], action, "system")
        _emit_event({"event": "result", "ok": rc == 0, "exit_code": rc, "refresh_manifest": False})
        return rc

    search_dirs = _project_search_dirs(workspace_dir, mc)
    projects_dir = search_dirs[0]

    if action == "create_project":
        pid = str(params.get("project_id") or "").strip()
        title = str(params.get("title") or pid).strip()
        mode = str(params.get("mode") or "text_to_music").strip()
        if mode not in ("text_to_music", "instrumental", "cover"):
            mode = "text_to_music"
        if not _PROJECT_ID_RE.match(pid):
            _emit_event({"event": "result", "action": action, "ok": False, "exit_code": 2, "summary": "歌曲 ID 仅支持 2–64 位字母、数字、下划线或连字符，且需以字母或数字开头"})
            return 2
        target_dir = (projects_dir / pid).resolve()
        if not target_dir.is_relative_to(projects_dir.resolve()):
            _emit_event({"event": "result", "action": action, "ok": False, "exit_code": 2, "summary": "非法项目路径"})
            return 2
        if (target_dir / "project.json").exists():
            _emit_event({"event": "result", "action": action, "ok": False, "exit_code": 2, "summary": f"项目 {pid} 已存在"})
            return 2
        _emit_event({"event": "start", "action": action, "project_id": pid, "message": f"正在创建音乐项目 {pid}..."})
        default_loras: list[dict[str, Any]] = []
        if mode == "instrumental":
            inst_lora, _ = mc.resolve_yue2_lora("yue2-instrumental")
            if inst_lora:
                default_loras.append({"name": "yue2-instrumental", "ar_scale": 0.85, "nar_scale": 0.0})
        starter_spec = {
            "project_id": pid,
            "title": title,
            "mode": mode,
            **({"vocal_mode": params["vocal_mode"]} if params.get("vocal_mode") in ("solo", "duet", "instrumental") else {}),
            **({"reference_audio": ""} if mode == "cover" else {}),
            "ckpt_name": "yue2_3b_bf16.safetensors",
            "preset": "standard",
            "num_seeds": 2,
            "batch_size": 1,
            "loras": default_loras,
            "abc_planning": True,
            "abc_mode": "full",
            "max_duration": 210.0,
            "steps": 32,
            "style": "",
            "lyrics": "[Intro]\n\n[Instrumental]\n\n[Outro]" if mode == "instrumental" else "[Intro]\n\n[Verse 1]\n\n[Chorus]\n\n[Outro]",
            "metadata": {"title": title, "artist": "YuE2 Music Studio", "album": title},
            "cover_art": {
                "enabled": True,
                "backend": "krea2",
                "krea2_mode": "two_pass",
                "style": "cinematic_director",
                "resolution": "1080p",
                "aspect": "1:1",
                "save_as": "album_cover.png",
                "prompt": "",
            },
        }
        brief_heading = (
            "## 纯音乐 / OST 编曲策划（无人声）"
            if mode == "instrumental"
            else ("## 参考曲扒谱翻唱策划" if mode == "cover" else "## 词曲策划与 4 维声线画像")
        )
        brief_hint = (
            "（纯音乐模式已自动挂载 `yue2-instrumental` LoRA：`lyrics` 保持 `[Intro]\\n\\n[Instrumental]\\n\\n[Outro]`，`style` 仅写配器/情绪/调式/BPM 与简短 `Instrumental, ..., no vocals`，切勿堆砌 `no singing/no choir/no humming/no chanting` 等人声负向词。）\n"
            if mode == "instrumental"
            else (
                "（扒谱翻唱模式请在下方参数区上传本地参考音频 MP3/WAV/FLAC，切勿只发给右侧 AI 聊天窗；再在右侧「导演协助」编写翻唱曲风、新歌词与封面提示词。）\n"
                if mode == "cover"
                else "（点击右侧「导演协助」即可按 `ai-music-studio` 规范撰写英文风格描述、结构化歌词与纯视觉无字封面提示词。）\n"
            )
        )
        starter_brief = (
            f"# {title}\n\n"
            f"- **歌曲 ID**: `{pid}`\n"
            f"- **模式**: `{mode}`\n"
            f"- **默认预设**: `standard` · `num_seeds=2` · `Krea2 two_pass 1:1 封面`\n\n"
            f"{brief_heading}\n\n"
            f"{brief_hint}"
        )
        _atomic_write_text(target_dir / "project.json", json.dumps(starter_spec, ensure_ascii=False, indent=2) + "\n")
        _atomic_write_text(target_dir / "01_song_brief.md", starter_brief)
        _emit_event(
            {
                "event": "result",
                "action": action,
                "project_id": pid,
                "ok": True,
                "exit_code": 0,
                "summary": f"已创建新音乐项目：{title} ({pid})",
                "refresh_projects": True,
                "refresh_manifest": True,
            }
        )
        return 0

    project_path = _resolve_project_path(args.project, search_dirs)
    project_id = project_path.parent.name

    if action == "delete_asset":
        try:
            spec = _load_json(project_path)
            pid = str(spec.get("project_id") or project_id)
            output_root = Path(mc.MUSIC_OUTPUT_DIR).resolve()
            output_dir = output_root / pid
            if pid in (".", "..") or Path(pid).name != pid or output_dir.resolve() != output_dir:
                raise ValueError("无效的项目输出目录")
            summary = _delete_music_asset(spec, params, project_path.parent, output_dir)
            _atomic_write_text(project_path, json.dumps(spec, ensure_ascii=False, indent=2) + "\n")
        except (OSError, ValueError) as exc:
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False,
                         "exit_code": 2, "summary": str(exc)})
            return 2
        _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": True,
                     "exit_code": 0, "summary": summary, "refresh_manifest": True, "refresh_projects": True})
        return 0

    if action == "save_document":
        doc_id = str(params.get("document_id") or "").strip()
        content = params.get("content")
        if doc_id not in _MUSIC_EDITABLE_DOCS or not isinstance(content, str):
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": f"不支持写入文档: {doc_id}"})
            return 2
        if doc_id == "project.json":
            try:
                parsed = json.loads(content)
                if not isinstance(parsed, dict):
                    raise ValueError("project.json 顶层必须是 JSON 对象")
            except Exception as exc:
                _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": f"project.json 格式错误: {exc}"})
                return 2
        _emit_event({"event": "start", "action": action, "project_id": project_id, "message": f"正在保存 {doc_id}..."})
        target_file = project_path.parent / doc_id
        _atomic_write_text(target_file, content)
        out_proj_dir = (Path(mc.MUSIC_OUTPUT_DIR) / project_id).resolve()
        if out_proj_dir != project_path.parent.resolve() and out_proj_dir.is_dir():
            try:
                _atomic_write_text(out_proj_dir / doc_id, content)
            except Exception:
                pass
        if doc_id == "score.abc":
            spec = _load_json(project_path)
            spec["abc_file"] = str(target_file.resolve())
            _atomic_write_text(project_path, json.dumps(spec, ensure_ascii=False, indent=2) + "\n")
        _emit_event(
            {
                "event": "result",
                "action": action,
                "project_id": project_id,
                "ok": True,
                "exit_code": 0,
                "summary": f"已保存 {doc_id}（{len(content)} 字符）",
                "refresh_manifest": True,
            }
        )
        return 0

    def _sync_cover_and_mode_into_project(spec_obj: dict[str, Any], raw_params: dict[str, Any], *, force_cover_on_ref: bool = False) -> tuple[bool, str | None]:
        changed = False
        req_mode = str(raw_params.get("mode") or "").strip().lower()
        if req_mode in ("text_to_music", "instrumental", "cover") and spec_obj.get("mode") != req_mode:
            spec_obj["mode"] = req_mode
            changed = True

        if "reference_audio" in raw_params:
            ref_raw = str(raw_params.get("reference_audio") or "").strip()
            if not ref_raw:
                if spec_obj.get("reference_audio"):
                    spec_obj["reference_audio"] = ""
                    changed = True
            else:
                cand = Path(ref_raw)
                resolved_ref: Path | None = None
                if not cand.is_absolute():
                    rel_cand = (project_path.parent / cand).resolve()
                    if rel_cand.is_relative_to(project_path.parent.resolve()) and rel_cand.is_file():
                        resolved_ref = rel_cand
                elif cand.is_file():
                    resolved_ref = cand.resolve()
                if resolved_ref is None:
                    return False, f"参考音频文件不存在或不可访问: {ref_raw}"
                try:
                    stored_val = resolved_ref.relative_to(project_path.parent.resolve()).as_posix()
                except ValueError:
                    stored_val = str(resolved_ref)
                if spec_obj.get("reference_audio") != stored_val:
                    spec_obj["reference_audio"] = stored_val
                    changed = True
                if force_cover_on_ref and spec_obj.get("mode") != "cover":
                    spec_obj["mode"] = "cover"
                    changed = True
        if changed:
            _atomic_write_text(project_path, json.dumps(spec_obj, ensure_ascii=False, indent=2) + "\n")
        return True, None

    def reject(message: str) -> int:
        _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False,
                     "exit_code": 2, "summary": message})
        return 2

    if action == "approve_gate":
        if (params.get("stage") or "gate1_brief_params") != "gate1_brief_params":
            return reject("此动作只确认第一闸门；歌手和成曲请在试听卡片拍板。")
        spec = _load_json(project_path)
        ok, err = _sync_cover_and_mode_into_project(spec, params)
        if not ok:
            return reject(err or "无效的模式或参考音频")
        prog = _inspect_music_progress(spec, project_path.parent)
        _, states = _compute_music_workflow_gates(prog, "gate1_brief_params")
        if not states["approve_gate"]["enabled"]:
            return reject(states["approve_gate"]["reason"])
        if "preset" in params:
            if params["preset"] not in ("standard", "creative", "wild_off"):
                return reject("未知的创造力预设")
            spec["preset"] = params["preset"]
        for key, allowed in (("num_seeds", (1, 2, 3)), ("steps", (32, 50))):
            if key in params:
                if str(params[key]) not in {str(x) for x in allowed}:
                    return reject(f"{key} 应选 {allowed}")
                spec[key] = int(params[key])
        if "render_cover" in params:
            spec.setdefault("cover_art", {})["enabled"] = bool(params["render_cover"])
        if params.get("vocal_mode") in ("solo", "duet", "instrumental"):
            spec["vocal_mode"] = params["vocal_mode"]
        spec.setdefault("gate_approvals", {})["gate1_brief_params"] = datetime.now(timezone.utc).isoformat()
        _atomic_write_text(project_path, json.dumps(spec, ensure_ascii=False, indent=2) + "\n")
        _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": True,
                     "exit_code": 0, "refresh_manifest": True,
                     "summary": "参数已确认。纯音乐直接出曲。" if prog["mode"] == "instrumental" else "参数已确认，下一步试听并锁定歌手。"})
        return 0

    if action == "bind_reference_audio":
        spec = _load_json(project_path)
        _emit_event({"event": "start", "action": action, "project_id": project_id, "message": "正在更新翻唱参考音频配置..."})
        ok, err_msg = _sync_cover_and_mode_into_project(spec, params, force_cover_on_ref=True)
        if not ok:
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": err_msg or "绑定参考音频失败"})
            return 2
        ref_val = str(spec.get("reference_audio") or "")
        _emit_event(
            {
                "event": "result",
                "action": action,
                "project_id": project_id,
                "ok": True,
                "exit_code": 0,
                "summary": f"已绑定参考音频：{Path(ref_val).name}" if ref_val else "已清除参考音频",
                "refresh_manifest": True,
            }
        )
        return 0

    binding = _VOICE_BINDINGS.get(action)
    bound_file = None
    if binding:
        slot, field = binding
        if not isinstance(params.get(field), str):
            return reject(f"缺少文件参数 {field}；清除时请传空字符串。")
        raw = params[field].strip()
        spec = _load_json(project_path)
        output_dir = Path(mc.MUSIC_OUTPUT_DIR) / str(spec.get("project_id") or project_id)
        if raw:
            bound_file = _bound_audio(raw, project_path.parent, output_dir)
            if not bound_file:
                return reject(f"参考人声不是可访问的音频文件：{raw}")
        is_cast = action in ("bind_singer_voice", "bind_co_singer_voice")
        if not raw or not is_cast:
            if is_cast:
                # Clear only the selected lock, retaining both pools, their metadata and the other lock.
                root = spec.get("singer_casting") or {}
                cast = root if slot == "lead" else root.get("co_singer") or {}
                cast.pop("locked_voice", None)
                cast.pop("selected_take", None)
            else:
                spec[field] = _binding_value(bound_file, project_path.parent)
            _atomic_write_text(project_path, json.dumps(spec, ensure_ascii=False, indent=2) + "\n")
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": True, "exit_code": 0,
                         "summary": f"已绑定 {Path(bound_file).name}" if bound_file else "已清除该声部的绑定",
                         "refresh_manifest": True})
            return 0

    base_cmd = [
        str(mc.PYTHON_EXE),
        "-X",
        "utf8",
        str(SCRIPTS_DIR / "run_music_project.py"),
        "--project",
        str(project_path),
        "--host",
        host,
        "--port",
        str(port),
    ]

    cmd = list(base_cmd)
    if action == "validate_project":
        cmd.append("--dry-run")
    elif action in ("audition_singer", "bind_singer_voice", "bind_co_singer_voice", "select_singer_take", "skip_singer", "archive_singer"):
        spec = _load_json(project_path)
        prog = _inspect_music_progress(spec, project_path.parent)
        if prog["mode"] == "instrumental" and action != "archive_singer":
            return reject("纯音乐已自动跳过歌手定声。")
        if not prog["gate1_done"]:
            return reject("请先确认第一步词曲设定与参数。")
        slot = binding[0] if binding else params.get("singer_slot") or "lead"
        if slot not in ("lead", "co_singer"):
            return reject("未知的歌手槽位。")
        if slot == "co_singer" and prog["vocal_mode"] != "duet" and action != "skip_singer":
            return reject("合唱搭档仅在双人合唱模式使用。")
        root = spec.get("singer_casting") or {}
        cast = root if slot == "lead" else root.get("co_singer") or {}
        defaults = _casting_defaults(cast, slot)
        cmd.extend(["--singer-slot", slot])
        if action == "audition_singer":
            instr = str(params.get("singer_voice_instruct", defaults["singer_voice_instruct"])).strip()
            if not instr:
                return reject("请填写正向声学描述。")
            cmd.extend(["--singer-audition", "--singer-instruct", instr, "--voice-name",
                        str(params.get("singer_name") or defaults["singer_name"]), "--audition-takes",
                        str(params.get("singer_audition_takes", cast.get("num_takes", 3))), "--voice-text",
                        str(params.get("singer_sample_text", defaults["singer_sample_text"]))])
            if params.get("voice_seed") is not None:
                cmd.extend(["--voice-seed", str(params["voice_seed"])])
        elif binding:
            cmd.extend(["--bind-singer", bound_file])
            if params.get("singer_name"):
                cmd.extend(["--voice-name", str(params["singer_name"])])
        elif action == "select_singer_take":
            code = str(params.get("take") or "").upper()
            if code not in {t.get("take") for t in cast.get("takes", [])}:
                return reject("请从当前试音池选择有效的 Take。")
            cmd.extend(["--select-singer-take", code])
            if params.get("archive_singer"):
                cmd.extend(["--archive-singer", str(params["archive_singer"])])
        elif action == "skip_singer":
            cmd.append("--skip-singer")
        else:
            if not prog["locked_path" if slot == "lead" else "co_locked_path"]:
                return reject("归档前请先锁定此声部的歌手。")
            prefix = project_id if slot == "lead" else f"{project_id}_co_singer"
            label = str(params.get("archive_singer") or params.get("label") or f"{prefix}_{defaults['singer_name']}")
            cmd.extend(["--archive-singer", label])
    elif action == "generate_abc":
        spec = _load_json(project_path)
        ok, err_msg = _sync_cover_and_mode_into_project(spec, params)
        if not ok:
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": err_msg})
            return 2
        prog = _inspect_music_progress(spec, project_path.parent)
        if prog["mode"] == "cover" and not (prog["has_reference_audio"] or prog["has_manual_abc"]):
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": "扒谱翻唱模式请先在左侧「参数」区上传参考音频（MP3/WAV/FLAC），再执行扒谱"})
            return 2
        cmd.append("--abc-only")
    elif action == "render_music_and_cover":
        spec = _load_json(project_path)
        ok, err_msg = _sync_cover_and_mode_into_project(spec, params)
        if not ok:
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": err_msg})
            return 2
        prog = _inspect_music_progress(spec, project_path.parent)
        if not (prog["has_style"] or prog["has_brief"]):
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": "请先在第一步完善曲风/歌词（style）并保存后再生成歌曲与封面"})
            return 2
        if prog["mode"] == "cover" and not (prog["has_reference_audio"] or prog["has_manual_abc"]):
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": "扒谱翻唱模式请先在左侧「参数」区上传参考音频（MP3/WAV/FLAC），再开始生成"})
            return 2
        if (spec.get("singer_casting") or params.get("stage") == "gate2_singer_audition") and not prog["singer_done"]:
            return reject("请先在第二步拍板锁定或跳过歌手。")
        cmd.append("--render")
        if params.get("render_cover", (spec.get("cover_art") or {}).get("enabled", True)):
            cmd.append("--cover-art")
        if params.get("preset"):
            cmd.extend(["--preset", str(params["preset"])])
        if params.get("num_seeds") is not None:
            cmd.extend(["--num-seeds", str(params["num_seeds"])])
        if params.get("steps") is not None:
            cmd.extend(["--steps", str(params["steps"])])
    elif action == "render_cover":
        cmd.append("--cover-art")
        if params.get("cover_style"):
            cmd.extend(["--cover-style", str(params["cover_style"])])
        if params.get("cover_res"):
            cmd.extend(["--cover-res", str(params["cover_res"])])
    elif action == "select_take":
        prog = _inspect_music_progress(_load_json(project_path), project_path.parent)
        if prog["takes_count"] == 0:
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": "尚未生成可用试听音轨，请先回到第一步执行歌曲渲染"})
            return 2
        sel = str(params.get("select") or "")
        if not sel:
            _emit_event({"event": "result", "ok": False, "exit_code": 2, "summary": "缺少 select 参数"})
            return 2
        cmd.extend(["--select", sel])
    elif action == "master_audio":
        prog = _inspect_music_progress(_load_json(project_path), project_path.parent)
        if prog["takes_count"] == 0:
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": "尚未生成可用试听音轨，禁止越序执行母带封装"})
            return 2
        if not prog["has_selected_take"] and not params.get("select"):
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": "存在多条候选音轨，请先拍板选定一条主轨后再执行母带封装"})
            return 2
        if params.get("select"):
            cmd.extend(["--select", str(params["select"])])
        cmd.append("--master")
        if params.get("target_lufs") is not None:
            cmd.extend(["--target-lufs", str(params["target_lufs"])])
        if params.get("trim_start") is not None:
            cmd.extend(["--trim-start", str(params["trim_start"])])
        if params.get("trim_end") is not None:
            cmd.extend(["--trim-end", str(params["trim_end"])])
        if params.get("fade_out") is not None:
            cmd.extend(["--fade-out", str(params["fade_out"])])
    elif action == "swap_voice":
        from run_music_project import _swap_reference

        spec = _load_json(project_path)
        prog = _inspect_music_progress(spec, project_path.parent)
        if prog["takes_count"] == 0:
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": "尚未生成可用试听音轨，禁止越序执行人声替换"})
            return 2
        if not prog["has_selected_take"] and not params.get("select"):
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": "存在多条候选音轨，请先拍板选定一条主轨后再执行人声替换"})
            return 2
        if prog["mode"] == "instrumental":
            return reject("纯音乐没有待替换的人声。")
        duet = prog["vocal_mode"] == "duet"
        target = (params.get("swap_target") or "duet_both") if duet else "all"
        if target not in ("all", "duet_both", "low_register", "high_register"):
            return reject("未知的换声范围。")
        ref = _swap_reference(spec, "lead", str(params.get("voice_ref_path") or params.get("swap_voice") or "auto"),
                              project_path.parent)
        co = None
        if target != "all":
            co = _swap_reference(spec, "co_singer", str(params.get("co_voice_ref_path") or params.get("co_swap_voice") or "auto"),
                                 project_path.parent)
        if target == "duet_both" and not (ref and co):
            return reject("同时换两部需要两份参考人声；也可选择仅换低音部或高音部。")
        if not ref and target in ("low_register", "high_register"):
            ref, co = co, None
        if not ref:
            return reject("请绑定参考人声或先锁定歌手。")
        if params.get("select"):
            cmd.extend(["--select", str(params["select"])])
        cmd.extend(["--swap-target", target])
        if co:
            cmd.extend(["--co-swap-voice", co])
        cmd.extend(["--swap-voice", ref])
        if params.get("target_lufs") is not None:
            cmd.extend(["--target-lufs", str(params["target_lufs"])])
        if params.get("vc_shift") is not None:
            cmd.extend(["--vc-shift", str(params["vc_shift"])])
        if params.get("vc_reverb"):
            cmd.extend(["--vc-reverb", str(params["vc_reverb"])])
    else:
        _emit_event({"event": "result", "ok": False, "exit_code": 2, "summary": f"未知动作: {action}"})
        return 2

    t0 = time.time()
    _emit_event({"event": "start", "action": action, "project_id": project_id, "message": f"开始执行 {action}..."})
    rc = _stream_subprocess(cmd, action, project_id)
    elapsed = round(time.time() - t0, 1)
    _emit_event(
        {
            "event": "result",
            "action": action,
            "project_id": project_id,
            "ok": rc == 0,
            "exit_code": rc,
            "elapsed_sec": elapsed,
            "summary": f"{action} 执行完成 ({elapsed}s)" if rc == 0 else f"{action} 退出码 {rc}",
            "refresh_manifest": True,
        }
    )
    return rc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Studio Plugin Contract v1.0 adapter for ai-music-studio")
    parser.add_argument("--comfy-url", default="", help="Override ComfyUI HTTP endpoint, e.g. http://127.0.0.1:8188")
    parser.add_argument("--comfy-root", default="", help="Override ComfyUI portable root directory")
    parser.add_argument("--workspace-dir", default="", help="Override yue2_projects workspace directory")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("preflight", help="Check local/remote ComfyUI, Python, FFmpeg, YuE2 and local VoxCPM2 readiness")
    sub.add_parser("capabilities", help="Return plugin visual capabilities and options")
    sub.add_parser("projects", help="List music projects in workspace")

    p_val = sub.add_parser("validate", help="Run read-only project Linter (M1-M8)")
    p_val.add_argument("--project", required=True, help="Project ID or path to project.json")

    p_man = sub.add_parser("manifest", help="Return visual View-Model JSON for all surfaces")
    p_man.add_argument("--project", required=True, help="Project ID or path to project.json")
    p_man.add_argument("--stage", default="", help="Optional stage filter")

    p_run = sub.add_parser("run", help="Execute a studio action with JSONL progress streaming")
    p_run.add_argument("--project", default="", help="Project ID or path to project.json")
    p_run.add_argument("--action", required=True, help="Action ID from capabilities")
    p_run.add_argument("--params-json", default="{}", help="JSON object of action parameters")
    p_run.add_argument("--params-file", default="", help="Path to UTF-8 JSON file of action parameters (avoids CLI length limits)")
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
    except FileNotFoundError as exc:
        _emit_json({"contract_version": "1.0.0", "plugin_id": "ai-music-studio", "ok": False, "error": str(exc)})
        return 2
    except Exception as exc:
        _emit_json({"contract_version": "1.0.0", "plugin_id": "ai-music-studio", "ok": False, "error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
