#!/usr/bin/env python3
"""Studio Plugin Contract v1.0 adapter for ai-film-studio.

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
import urllib.error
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


def _require_comfy_online(host: str, port: int, action: str, project_id: str, action_label: str) -> bool:
    online, _stats = _check_comfy_http(host, port)
    if online:
        return True
    _emit_event({
        "event": "result",
        "action": action,
        "project_id": project_id,
        "ok": False,
        "exit_code": 2,
        "summary": f"本机 ComfyUI ({_active_comfy_url(host, port)}) 当前离线，无法执行「{action_label}」，请先启动本机 ComfyUI 后重试。",
    })
    return False


def _iso_mtime(path: Path) -> str | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()
    except OSError:
        return None


def _check_comfy_http(host: str, port: int, timeout: float | None = None) -> tuple[bool, dict[str, Any] | str]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base_url = _active_comfy_url(host, port)
    url = f"{base_url}/system_stats"
    eff_timeout = timeout if timeout is not None else (0.6 if host in ("127.0.0.1", "localhost", "::1") else 2.5)
    try:
        with opener.open(url, timeout=eff_timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return True, data
    except Exception as exc:
        return False, str(exc)


def _first_matching_file(roots: tuple[Path, ...], pattern: str) -> Path | None:
    import fnmatch

    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            for fname in filenames:
                if fnmatch.fnmatch(fname, pattern):
                    return Path(dirpath) / fname
    return None


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _project_search_dirs(workspace_dir: Path | None, sc) -> list[Path]:
    if workspace_dir is not None:
        return [workspace_dir]
    dirs: list[Path] = []
    for cand in (Path(sc.PROJECTS_DIR), Path(getattr(sc, "LEGACY_PROJECTS_DIR", sc.PROJECTS_DIR))):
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
    raise FileNotFoundError(f"Project not found: {project_arg} (searched direct path and {searched})")


def _load_studio_config():
    import studio_config  # type: ignore

    return studio_config


def cmd_preflight(args: argparse.Namespace) -> int:
    host, port, workspace_dir = _apply_env_overrides(args)
    checks: list[dict[str, Any]] = []

    try:
        sc = _load_studio_config()
    except Exception as exc:
        _emit_json(
            {
                "contract_version": "1.0.0",
                "plugin_id": "ai-film-studio",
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

    ffmpeg_ok = Path(sc.FFMPEG_EXE).is_file() or bool(shutil.which(str(sc.FFMPEG_EXE)))
    checks.append(
        {
            "id": "ffmpeg",
            "label": "FFmpeg / FFprobe 混音封装工具",
            "status": "ok" if ffmpeg_ok else "error",
            "required": True,
            "detail": str(sc.FFMPEG_EXE) if ffmpeg_ok else "未找到 ffmpeg",
            "fix_hint": "" if ffmpeg_ok else "请安装 FFmpeg 或配置 studio_paths.json 中的 ffmpeg_exe。",
        }
    )

    vox_dir = Path(sc.VOXCPM2_MODEL_DIR)
    vox_ok = (vox_dir / "model.safetensors").is_file() and (vox_dir / "audiovae.pth").is_file()
    checks.append(
        {
            "id": "voxcpm2_weights",
            "label": "VoxCPM2 48kHz 语音模型权重",
            "status": "ok" if vox_ok else "warn",
            "required": False,
            "detail": str(vox_dir) if vox_ok else f"未检测到权重 ({vox_dir})",
            "fix_hint": "" if vox_ok else "请检查本机 OpenBMB/VoxCPM2 目录：ComfyUI/models/voxcpm/VoxCPM2。",
        }
    )

    dm_root = Path(sc.COMFY_DIR) / "models" / "diffusion_models"
    unet_root = Path(sc.COMFY_DIR) / "models" / "unet"
    loras_root = Path(sc.COMFY_DIR) / "models" / "loras"
    h3_unet_hit = _first_matching_file((dm_root, unet_root), "*H3*Hybrid*.safetensors")
    h3_lora_hit = _first_matching_file((loras_root,), "pika_h3_flex*.safetensors") or _first_matching_file(
        (loras_root,), "minimax_h3_turbo_v4*.safetensors"
    )
    h3_ok = bool(h3_unet_hit) and bool(h3_lora_hit)
    checks.append(
        {
            "id": "h3_video_models",
            "label": "MiniMax H3 主模型与加速 LoRA (Pika Flex / Turbo v4)",
            "status": "ok" if h3_ok else "warn",
            "required": False,
            "detail": (
                f"{h3_unet_hit.name} + {h3_lora_hit.name}"
                if h3_ok and h3_unet_hit and h3_lora_hit
                else "缺少部分 H3 本地权重（远程节点模式可忽略）"
            ),
            "fix_hint": "" if h3_ok else "确认 ComfyUI/models/diffusion_models 与 loras 中的 H3 权重。",
        }
    )

    seedvr2_dir = Path(sc.COMFY_DIR) / "models" / "SEEDVR2"
    seedvr2_ok = seedvr2_dir.is_dir() and any(seedvr2_dir.glob("*.safetensors"))
    checks.append(
        {
            "id": "seedvr2_upscaler",
            "label": "SeedVR2 视频超分放大模型（可选）",
            "status": "ok" if seedvr2_ok else "warn",
            "required": False,
            "detail": "SeedVR2 权重已就绪" if seedvr2_ok else "未检测到 SeedVR2 权重（仍可使用原版直出封装）",
            "fix_hint": "" if seedvr2_ok else "如需 1080p/2K 超分，请在 ComfyUI/models/SEEDVR2 放入模型权重。",
        }
    )

    has_error = any(c["status"] == "error" and c["required"] for c in checks)
    has_warn = any(c["status"] == "warn" for c in checks)
    overall = "blocked" if has_error else ("warn" if has_warn else "ok")
    _emit_json(
        {
            "contract_version": "1.0.0",
            "plugin_id": "ai-film-studio",
            "plugin_version": sc.STUDIO_SKILL_VERSION,
            "status": overall,
            "comfy_url": _active_comfy_url(host, port),
            "comfy_online": comfy_online,
            "workspace_dir": str(workspace_dir or sc.PROJECTS_DIR),
            "output_root": str(sc.STUDIO_OUTPUT_DIR),
            "project_search_dirs": [str(path) for path in _project_search_dirs(workspace_dir, sc)],
            "checks": checks,
        }
    )
    return 3 if has_error else 0


def cmd_capabilities(args: argparse.Namespace) -> int:
    _apply_env_overrides(args)
    sc = _load_studio_config()
    plugin_meta = _load_json(SKILL_DIR / "studio.plugin.json")

    backends: list[dict[str, Any]] = []
    try:
        from image_backends import list_backends  # type: ignore

        for name, cls in list_backends().items():
            inst = cls()
            backends.append(
                {
                    "id": name,
                    "label": getattr(inst, "display_name", name),
                    "styles": sorted(list(getattr(inst, "styles", {}).keys())) if isinstance(getattr(inst, "styles", None), dict) else [],
                    "lora_presets": sorted(list(getattr(inst, "lora_presets", {}).keys())) if isinstance(getattr(inst, "lora_presets", None), dict) else [],
                }
            )
    except Exception:
        backends = [
            {"id": "moss", "label": "MOSS-Image-Spectrum", "styles": [], "lora_presets": []},
            {"id": "krea2", "label": "Krea 2", "styles": [], "lora_presets": []},
            {"id": "qwen21", "label": "Qwen-Image 2.1", "styles": [], "lora_presets": []},
        ]

    _emit_json(
        {
            "contract_version": "1.0.0",
            "plugin_id": "ai-film-studio",
            "plugin_version": sc.STUDIO_SKILL_VERSION,
            "layout_mode": plugin_meta.get("layout_mode", "pipeline"),
            "default_tts_engine": sc.DEFAULT_TTS_ENGINE,
            "tts_engines": [sc.DEFAULT_TTS_ENGINE],
            "image_backends": backends,
            "image_resolutions": ["1080p", "2k", "4k"],
            "krea2_modes": ["two_pass", "usd_upscale"],
            "seedvr2_presets": ["1080p", "2k"],
            "stages": plugin_meta.get("stages", []),
            "actions": [
                {
                    "id": "create_project",
                    "label": "新建影视项目",
                    "cost": "zero_token",
                    "fields": [
                        {"id": "project_id", "label": "项目英文 ID（仅字母/数字/下划线/连字符）", "type": "text", "required": True},
                        {"id": "title", "label": "项目标题", "type": "text", "required": True},
                        {
                            "id": "aspect",
                            "label": "画幅比例",
                            "type": "segmented",
                            "default": "16:9",
                            "options": [
                                {"value": "16:9", "label": "16:9 横屏电影"},
                                {"value": "9:16", "label": "9:16 竖屏短剧"},
                            ],
                        },
                    ],
                },
                {"id": "save_document", "label": "保存项目文档", "cost": "zero_token"},
                {"id": "validate_project", "label": "运行 Linter 体检 (0A–0K)", "cost": "zero_token"},
                {"id": "delete_asset", "label": "删除素材文件", "cost": "zero_token"},
                {"id": "generate_storyboard", "label": "生成手绘黑白分镜宫格 (MOSS)", "cost": "zero_token"},
                {"id": "generate_images", "label": "批量生成定妆锚点图", "cost": "zero_token"},
                {"id": "repair_image_zit", "label": "ZIT 局部修图", "cost": "zero_token"},
                {"id": "audition_voices", "label": "生成试音池 (A/B/C)", "cost": "zero_token"},
                {"id": "select_voice_take", "label": "拍板选用试音轨", "cost": "zero_token"},
                {"id": "archive_voice", "label": "归档声线到公共声库", "cost": "zero_token"},
                {"id": "synth_audio", "label": "预合成旁白与台词 WAV", "cost": "zero_token"},
                {"id": "render_videos", "label": "批量渲染 H3 分镜视频", "cost": "zero_token"},
                {"id": "finish_master", "label": "执行最终交付（成片 / 剪映包）", "cost": "zero_token"},
                {"id": "start_comfyui", "label": "手动启动本机 ComfyUI", "cost": "zero_token"},
                {"id": "stop_comfyui", "label": "手动停止本机 ComfyUI", "cost": "zero_token"},
            ],
        }
    )
    return 0


def _get_image_assets(spec: dict[str, Any]) -> list[dict[str, Any]]:
    return list(spec.get("image_assets") or spec.get("images") or [])


def _get_voice_assets(spec: dict[str, Any]) -> list[dict[str, Any]]:
    return list(spec.get("voice_assets") or spec.get("voices") or [])


def _get_aspect_ratio(spec: dict[str, Any]) -> str:
    defaults = spec.get("defaults") if isinstance(spec.get("defaults"), dict) else {}
    return str(defaults.get("aspect") or spec.get("aspect_ratio") or spec.get("aspect") or "16:9")


def _required_speech_keys(spec: dict[str, Any]) -> list[tuple[str, str, bool]]:
    """Return list of (key, seq_id, is_standalone) for all narration / dialogue_tts tracks in spec."""
    items: list[tuple[str, str, bool]] = []
    for seq_idx, seq in enumerate(spec.get("sequences") or [], 1):
        if not isinstance(seq, dict):
            continue
        sid = str(seq.get("id") or f"seq_{seq_idx:02d}").strip()
        segs = seq.get("segments") or []
        is_standalone = len(segs) <= 1 and str(seq.get("mode") or "standalone").strip().lower() != "continuous"
        seq_dlg = seq.get("dialogue_tts")
        if isinstance(seq_dlg, dict) and str(seq_dlg.get("text") or "").strip():
            items.append((sid, sid, is_standalone))
        else:
            seq_nar = seq.get("narration")
            if isinstance(seq_nar, dict) and str(seq_nar.get("text") or "").strip():
                items.append((sid, sid, is_standalone))
        for seg_idx, seg in enumerate(segs, 1):
            if not isinstance(seg, dict):
                continue
            seg_nar = seg.get("narration")
            if isinstance(seg_nar, dict) and str(seg_nar.get("text") or "").strip():
                items.append((f"{sid}_seg{seg_idx:02d}", sid, True))
    return items


def _clip_duration_from_manifest(srec: dict[str, Any]) -> float:
    for probe_key in ("upscaled_probe", "raw_probe", "probe"):
        probe = srec.get(probe_key)
        if isinstance(probe, dict):
            raw_dur = (probe.get("format") or {}).get("duration")
            try:
                val = float(raw_dur)
                if val > 0:
                    return val
            except (TypeError, ValueError):
                pass
    try:
        val = float(srec.get("estimated_seconds") or 0.0)
        if val > 0:
            return val
    except (TypeError, ValueError):
        pass
    return 0.0


def _inspect_project_progress(spec: dict[str, Any], manifest: dict[str, Any], project_dir: Path) -> dict[str, Any]:
    screenplay_path = project_dir / "01_screenplay.md"
    screenplay_text = screenplay_path.read_text(encoding="utf-8", errors="replace") if screenplay_path.is_file() else ""
    screenplay_non_ws = len(re.sub(r"\s+", "", screenplay_text))
    is_starter_screenplay = "点击右侧「导演协助」" in screenplay_text
    has_sequences = bool(spec.get("sequences"))
    has_screenplay = has_sequences or (bool(screenplay_text) and not is_starter_screenplay and screenplay_non_ws >= 200)

    prompts_path = project_dir / "02_storyboard_prompts.md"
    prompts_text = prompts_path.read_text(encoding="utf-8", errors="replace") if prompts_path.is_file() else ""
    is_starter_prompts = "待闸门 ① 剧本确认后生成" in prompts_text
    has_prompts = has_sequences or (bool(prompts_text) and not is_starter_prompts and len(prompts_text.strip()) >= 120)

    images_cfg = _get_image_assets(spec)
    images_done = manifest.get("images") or {}
    ready_images = 0
    storyboard_total = 0
    storyboard_ready = 0
    for idx, img in enumerate(images_cfg, start=1):
        save_as = _resolve_image_save_as(img, idx)
        rec = _lookup_image_manifest(images_done, img, save_as)
        cand = rec.get("output_path") or rec.get("staged_input_path")
        is_sb = str(img.get("category") or "").strip().lower() == "storyboard"
        if is_sb:
            storyboard_total += 1
        if cand and Path(str(cand)).is_file():
            ready_images += 1
            if is_sb:
                storyboard_ready += 1
    has_any_images = ready_images > 0 or bool(images_done)
    all_images_ready = (not images_cfg) or (ready_images >= len(images_cfg))
    has_compiled_project = has_sequences
    gate_approvals = manifest.get("gate_approvals") if isinstance(manifest.get("gate_approvals"), dict) else {}

    voices_cfg = _get_voice_assets(spec)
    voices_done = manifest.get("voices") or {}
    voices_auditioned = 0
    voices_locked = 0
    for v in voices_cfg:
        vid = str(v.get("id") or "").strip()
        vrec = voices_done.get(vid) or {}
        takes = vrec.get("audition_takes") or []
        active_wav = vrec.get("project_wav") or vrec.get("wav_path") or vrec.get("staged_input_path")
        has_active = bool(active_wav and Path(str(active_wav)).is_file())
        has_takes = any(
            bool((t.get("wav_path") or t.get("raw_output_path")) and Path(str(t.get("wav_path") or t.get("raw_output_path"))).is_file())
            for t in takes
            if isinstance(t, dict)
        )
        if has_takes or has_active:
            voices_auditioned += 1
        if has_active and (not takes or bool(vrec.get("selected_take"))):
            voices_locked += 1
    all_voices_auditioned = (not voices_cfg) or voices_auditioned >= len(voices_cfg)
    all_voices_locked = (not voices_cfg) or voices_locked >= len(voices_cfg)

    narration_done = manifest.get("narrations") or manifest.get("narration") or {}
    required_speech = _required_speech_keys(spec)
    speech_ready_count = 0
    overflow_speech_keys: list[str] = []
    for key, _sid, is_standalone in required_speech:
        nrec = narration_done.get(key) or {}
        wav = nrec.get("output_wav")
        if wav and Path(str(wav)).is_file():
            speech_ready_count += 1
            cal = nrec.get("calibration") if isinstance(nrec.get("calibration"), dict) else {}
            dur = float(nrec.get("duration_seconds") or 0.0)
            if is_standalone and (cal.get("exceeds_single_shot_limit") is True or dur > 15.0):
                overflow_speech_keys.append(key)
    all_speech_ready = (not required_speech) or (speech_ready_count >= len(required_speech) and not overflow_speech_keys)

    seq_cfg = spec.get("sequences") or []
    seq_done = manifest.get("sequences") or {}
    rendered_seq_count = 0
    stale_video_sids: list[str] = []
    for seq_idx, seq in enumerate(seq_cfg, 1):
        sid = str(seq.get("id") or f"seq_{seq_idx:02d}").strip()
        srec = seq_done.get(sid) or {}
        raw_mp4 = srec.get("output_file")
        if raw_mp4 and Path(str(raw_mp4)).is_file():
            rendered_seq_count += 1
            if srec.get("stale_for_audio"):
                stale_video_sids.append(sid)
                continue
            nrec = narration_done.get(sid) or {}
            if nrec and nrec.get("track_kind") != "dialogue_tts":
                nar_dur = float(nrec.get("duration_seconds") or 0.0)
                lead_in = float(nrec.get("lead_in_sec") if nrec.get("lead_in_sec") is not None else 0.35)
                clip_dur = _clip_duration_from_manifest(srec)
                if clip_dur > 0 and nar_dur > 0 and (nar_dur + lead_in) > (clip_dur + 0.25):
                    stale_video_sids.append(sid)

    all_videos_ready = bool(seq_cfg) and rendered_seq_count >= len(seq_cfg) and not stale_video_sids
    has_jianying = (project_dir / "06_jianying_draft" / "一键导入剪映.cmd").is_file() and (
        project_dir / "06_jianying_draft" / "draft_template" / "draft_content.json"
    ).is_file()
    has_master = (
        bool(manifest.get("master_video") and Path(str(manifest.get("master_video"))).is_file())
        or has_jianying
    ) and not stale_video_sids

    gate1_done = has_screenplay
    gate2_done = gate1_done and has_compiled_project and (all_images_ready or bool(gate_approvals.get("gate2_prompts")))
    gate3_done = gate2_done and all_images_ready and (
        bool(gate_approvals.get("gate3_anchors"))
        or bool(voices_done or narration_done or seq_done)
        or len(images_cfg) == 0
    )
    gate4_done = gate3_done and all_voices_locked and all_speech_ready
    gate5_done = gate4_done and all_videos_ready

    statuses = {
        "gate1_screenplay": "completed" if gate1_done else "ready",
        "gate2_prompts": (
            "completed"
            if gate2_done
            else ("in_progress" if (has_compiled_project or has_any_images) else ("ready" if gate1_done else "pending"))
        ),
        "gate3_anchors": (
            "completed"
            if gate3_done
            else ("in_progress" if has_any_images else ("ready" if (gate1_done and has_compiled_project) else "pending"))
        ),
        "gate4_voice_audio": (
            "completed"
            if gate4_done
            else (
                "in_progress"
                if (gate3_done and (voices_auditioned > 0 or speech_ready_count > 0))
                else ("ready" if gate3_done else "pending")
            )
        ),
        "gate5_video_render": (
            "completed"
            if gate5_done
            else (
                "in_progress"
                if (gate4_done and rendered_seq_count > 0)
                else ("ready" if gate4_done else "pending")
            )
        ),
        "gate6_review_master": (
            "completed"
            if (gate5_done and has_master)
            else ("ready" if gate5_done else "pending")
        ),
    }

    current = "gate1_screenplay"
    for gid in [
        "gate1_screenplay",
        "gate2_prompts",
        "gate3_anchors",
        "gate4_voice_audio",
        "gate5_video_render",
        "gate6_review_master",
    ]:
        if statuses[gid] != "completed":
            current = gid
            break
    else:
        current = "gate6_review_master"

    return {
        "current": current,
        "statuses": statuses,
        "has_screenplay": has_screenplay,
        "has_prompts": has_prompts,
        "has_compiled_project": has_compiled_project,
        "images_total": len(images_cfg),
        "ready_images": ready_images,
        "storyboard_total": storyboard_total,
        "storyboard_ready": storyboard_ready,
        "all_images_ready": all_images_ready,
        "voices_total": len(voices_cfg),
        "voices_auditioned": voices_auditioned,
        "voices_locked": voices_locked,
        "all_voices_auditioned": all_voices_auditioned,
        "all_voices_locked": all_voices_locked,
        "speech_total": len(required_speech),
        "speech_ready_count": speech_ready_count,
        "overflow_speech_keys": overflow_speech_keys,
        "all_speech_ready": all_speech_ready,
        "sequences_total": len(seq_cfg),
        "rendered_seq_count": rendered_seq_count,
        "stale_video_sids": stale_video_sids,
        "all_videos_ready": all_videos_ready,
        "has_master": has_master,
    }


def _compute_workflow_gates(progress: dict[str, Any], effective_stage: str) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    statuses = progress["statuses"]
    gate1_done = statuses["gate1_screenplay"] == "completed"
    gate2_done = statuses["gate2_prompts"] == "completed"
    gate3_done = statuses["gate3_anchors"] == "completed"
    gate4_done = statuses["gate4_voice_audio"] == "completed"
    gate5_done = statuses["gate5_video_render"] == "completed"

    overflow_keys = progress["overflow_speech_keys"]
    stale_sids = progress["stale_video_sids"]

    gate4_block_reason = "请先在第四步按顺序完成「生成试音池」→「预合成旁白与台词 WAV」"
    if overflow_keys:
        gate4_block_reason = f"存在异常超长配音轨（{', '.join(overflow_keys[:4])}），请先重新预合成或单句重配"
    elif not progress["all_voices_locked"]:
        gate4_block_reason = "请先完成「生成试音池 (A/B/C)」并拍板选定主轨"
    elif not progress["all_speech_ready"]:
        gate4_block_reason = f"请先点击「预合成旁白与台词 WAV」（当前已完成 {progress['speech_ready_count']}/{progress['speech_total']} 轨）"

    gate5_block_reason = "请先在第五步渲染全部 H3 分镜视频"
    if stale_sids:
        gate5_block_reason = f"以下分镜视频短于最新配音时长（会截断尾音），请点击「批量渲染 H3 分镜视频」重渲：{', '.join(stale_sids[:5])}"
    elif progress["sequences_total"] > 0 and progress["rendered_seq_count"] < progress["sequences_total"]:
        gate5_block_reason = f"请先渲染全部 H3 分镜视频（当前已完成 {progress['rendered_seq_count']}/{progress['sequences_total']} 个）"

    stage_gates: dict[str, dict[str, Any]] = {
        "gate1_screenplay": {"unlocked": True, "reason": ""},
        "gate2_prompts": {
            "unlocked": gate1_done,
            "reason": "" if gate1_done else "请先在第一步完成并保存剧本（01_screenplay.md）",
        },
        "gate3_anchors": {
            "unlocked": gate1_done and progress["has_compiled_project"],
            "reason": "" if (gate1_done and progress["has_compiled_project"]) else "请先在第二步编译配置生成合法的 project.json",
        },
        "gate4_voice_audio": {
            "unlocked": gate3_done,
            "reason": "" if gate3_done else f"请先完成第三步全部定妆锚点图生成与验收（{progress['ready_images']}/{progress['images_total']}）",
        },
        "gate5_video_render": {
            "unlocked": gate4_done,
            "reason": "" if gate4_done else gate4_block_reason,
        },
        "gate6_review_master": {
            "unlocked": gate5_done,
            "reason": "" if gate5_done else gate5_block_reason,
        },
    }

    action_states: dict[str, dict[str, Any]] = {}
    if effective_stage == "gate1_screenplay":
        action_states["approve_gate"] = {
            "enabled": gate1_done,
            "reason": "" if gate1_done else "请先编写并保存剧本正文（至少 200 字）后再进入下一步",
            "recommended": gate1_done,
        }
    elif effective_stage == "gate2_prompts":
        can_gen_sb = progress["has_compiled_project"] and progress["storyboard_total"] > 0
        action_states["generate_storyboard"] = {
            "enabled": can_gen_sb,
            "reason": "" if can_gen_sb else ("本项目未配置黑白分镜资产" if progress["has_compiled_project"] else "请先点击「编译为可执行配置」生成合法的 project.json"),
            "recommended": False,
        }
        can_gen_img = progress["has_compiled_project"] and progress["images_total"] > 0
        action_states["generate_images"] = {
            "enabled": can_gen_img,
            "reason": "" if can_gen_img else ("本项目无锚点图需求，可直接进入下一步" if progress["has_compiled_project"] else "请先点击「编译为可执行配置」生成合法的 project.json"),
            "recommended": can_gen_img and not progress["all_images_ready"],
        }
        action_states["approve_gate"] = {
            "enabled": gate1_done and progress["has_compiled_project"],
            "reason": "" if (gate1_done and progress["has_compiled_project"]) else "请先完成配置编译生成合法的 project.json",
            "recommended": gate1_done and progress["has_compiled_project"] and (progress["all_images_ready"] or progress["images_total"] == 0),
        }
    elif effective_stage == "gate3_anchors":
        can_gen_sb = progress["has_compiled_project"] and progress["storyboard_total"] > 0
        action_states["generate_storyboard"] = {
            "enabled": can_gen_sb,
            "reason": "" if can_gen_sb else ("本项目未配置黑白分镜资产" if progress["has_compiled_project"] else "请先完成第二步编译配置"),
            "recommended": False,
        }
        action_states["generate_images"] = {
            "enabled": progress["has_compiled_project"],
            "reason": "" if progress["has_compiled_project"] else "请先完成第二步编译配置",
            "recommended": not progress["all_images_ready"],
        }
        action_states["approve_gate"] = {
            "enabled": gate1_done and progress["has_compiled_project"] and progress["all_images_ready"],
            "reason": "" if (gate1_done and progress["has_compiled_project"] and progress["all_images_ready"]) else f"尚有定妆锚点图未生成完成（{progress['ready_images']}/{progress['images_total']}）",
            "recommended": progress["all_images_ready"] and not gate3_done,
        }
    elif effective_stage == "gate4_voice_audio":
        has_voices = progress["voices_total"] > 0
        has_speech = progress["speech_total"] > 0
        action_states["audition_voices"] = {
            "enabled": gate3_done and has_voices,
            "reason": "" if (gate3_done and has_voices) else ("本项目无配音角色，可直接进入下一步" if not has_voices else "请先完成第三步定妆图验收"),
            "recommended": gate3_done and has_voices and not progress["all_voices_locked"],
        }
        can_synth = gate3_done and progress["all_voices_locked"] and has_speech
        synth_reason = ""
        if not gate3_done:
            synth_reason = "请先完成第三步定妆图验收"
        elif not has_speech:
            synth_reason = "本项目无旁白或台词轨，可直接进入下一步"
        elif not progress["all_voices_locked"]:
            synth_reason = "请先第①步：点击「生成试音池 (A/B/C)」并拍板选定主轨"
        action_states["synth_audio"] = {
            "enabled": can_synth,
            "reason": synth_reason,
            "recommended": can_synth and not progress["all_speech_ready"],
        }
        action_states["approve_gate"] = {
            "enabled": gate4_done,
            "reason": "" if gate4_done else gate4_block_reason,
            "recommended": gate4_done,
        }
    elif effective_stage == "gate5_video_render":
        action_states["render_videos"] = {
            "enabled": gate4_done,
            "reason": "" if gate4_done else gate4_block_reason,
            "recommended": gate4_done and not gate5_done,
        }
        action_states["approve_gate"] = {
            "enabled": gate5_done,
            "reason": "" if gate5_done else gate5_block_reason,
            "recommended": gate5_done,
        }
    elif effective_stage == "gate6_review_master":
        action_states["finish_master"] = {
            "enabled": gate5_done,
            "reason": "" if gate5_done else gate5_block_reason,
            "recommended": gate5_done,
        }

    return stage_gates, action_states


def _stage_id(value: Any) -> str:
    stage = str(value or "").strip()
    return "gate4_voice_audio" if stage == "gate4_casting_audio" else stage


def _infer_stage_progress(spec: dict[str, Any], manifest: dict[str, Any], project_dir: Path) -> tuple[str, dict[str, str]]:
    info = _inspect_project_progress(spec, manifest, project_dir)
    return info["current"], info["statuses"]


def cmd_projects(args: argparse.Namespace) -> int:
    _, _, workspace_dir = _apply_env_overrides(args)
    sc = _load_studio_config()
    search_dirs = _project_search_dirs(workspace_dir, sc)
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
            manifest = _load_json(pdir / "render_manifest.json")
            current_stage, stage_statuses = _infer_stage_progress(spec, manifest, pdir)

            thumb = None
            for img_rec in (manifest.get("images") or {}).values():
                cand = img_rec.get("output_path") or img_rec.get("staged_input_path")
                if cand and Path(str(cand)).is_file():
                    thumb = str(cand)
                    break

            master_video = manifest.get("master_video")
            has_master = bool(master_video and Path(str(master_video)).is_file())
            items.append(
                {
                    "project_id": pid_key,
                    "title": str(spec.get("title") or pdir.name),
                    "project_path": str(pjson.resolve()),
                    "project_dir": str(pdir.resolve()),
                    "aspect_ratio": _get_aspect_ratio(spec),
                    "sequence_count": len(spec.get("sequences") or []),
                    "image_count": len(_get_image_assets(spec)),
                    "voice_count": len(_get_voice_assets(spec)),
                    "current_stage": current_stage,
                    "stages_completed": sum(1 for v in stage_statuses.values() if v == "completed"),
                    "stages_total": 6,
                    "has_master": has_master,
                    "master_video": str(master_video) if has_master else None,
                    "thumbnail_path": thumb,
                    "updated_at": _iso_mtime(pdir / "render_manifest.json") or _iso_mtime(pjson),
                }
            )

    items.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
    _emit_json(
        {
            "contract_version": "1.0.0",
            "plugin_id": "ai-film-studio",
            "workspace_dir": str(projects_dir),
            "projects": items,
        }
    )
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    _, _, workspace_dir = _apply_env_overrides(args)
    sc = _load_studio_config()
    project_path = _resolve_project_path(args.project, _project_search_dirs(workspace_dir, sc))

    cmd = [str(sc.PYTHON_EXE), "-X", "utf8", str(SCRIPTS_DIR / "run_project.py"), "--project", str(project_path), "--dry-run"]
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
        if s.startswith(("[ERROR]", "X ", "ERROR:", "[FAIL]")) or "LINTER ERROR" in s.upper():
            errors.append(s)
        elif s.startswith(("[WARN]", "! ", "WARNING:")):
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
            "plugin_id": "ai-film-studio",
            "project_path": str(project_path),
            "passed": passed,
            "exit_code": proc.returncode,
            "errors": errors,
            "warnings": warnings,
            "summary": "Linter 0A–0I 全部通过" if passed else f"发现 {len(errors)} 项阻塞错误，{len(warnings)} 项提示",
            "raw_output": combined[-8000:],
        }
    )
    return 0 if passed else 2


_FILM_EDITABLE_DOCS = {
    "01_screenplay.md",
    "02_storyboard_prompts.md",
    "project.json",
}
_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,63}$")


def _resolve_portable_file(raw_path: Any, project_dir: Path, output_dir: Path | None = None) -> str | None:
    """Resolve a recorded manifest path, rebasing into current project_dir/output_dir when relocated."""
    if not raw_path:
        return None
    raw_str = str(raw_path).strip()
    if not raw_str:
        return None
    p = Path(raw_str)
    proj_resolved = project_dir.resolve()
    out_resolved = output_dir.resolve() if output_dir else None

    if not p.anchor:
        for base in (proj_resolved, out_resolved):
            if base:
                relative = (base / p).resolve()
                if base in relative.parents and relative.is_file():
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

    for sub in ("audio/", "_qa_frames/", "_qa_frames_upscaled/", "01_images/", "02_audio/", "03_clips_raw/", "04_clips_upscaled/", "05_master/"):
        idx = norm.rfind("/" + sub)
        if idx != -1:
            rel = norm[idx + 1 :]
            for base in (proj_resolved, out_resolved):
                if base:
                    cand = (base / rel).resolve()
                    if cand.is_relative_to(base) and cand.is_file():
                        return str(cand)

    return str(p.resolve()) if p.is_file() else None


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


def _resolve_image_save_as(img: dict[str, Any], idx: int = 1) -> str:
    raw = str(img.get("save_as") or img.get("id") or f"asset_{idx:02d}").strip()
    if raw and not Path(raw).suffix:
        raw = f"{raw}.png"
    return raw


def _lookup_image_manifest(images_manifest: dict[str, Any], img: dict[str, Any], save_as: str) -> dict[str, Any]:
    if not isinstance(images_manifest, dict) or not images_manifest:
        return {}
    raw_save_as = str(img.get("save_as") or "").strip()
    raw_id = str(img.get("id") or "").strip()
    candidates = [
        save_as,
        raw_save_as,
        raw_id,
        f"{raw_id}.png" if raw_id else "",
    ]
    for key in candidates:
        if key and isinstance(images_manifest.get(key), dict):
            return images_manifest[key]
    target_stem = Path(save_as).stem.lower() if save_as else ""
    if target_stem:
        for key, rec in images_manifest.items():
            if isinstance(rec, dict) and Path(str(key)).stem.lower() == target_stem:
                return rec
    return {}


def _find_character_image(voice_id: str, spec: dict[str, Any], manifest: dict[str, Any], project_dir: Path, output_dir: Path) -> str | None:
    images_manifest = manifest.get("images") or {}
    norm = voice_id.lower().replace("voice_", "").replace("char_", "")
    for idx, img_spec in enumerate(_get_image_assets(spec), start=1):
        save_as = _resolve_image_save_as(img_spec, idx)
        if img_spec.get("category") == "character" and norm and norm in save_as.lower():
            rec = _lookup_image_manifest(images_manifest, img_spec, save_as)
            cand = _resolve_portable_file(rec.get("output_path"), project_dir, output_dir) or _resolve_portable_file(
                rec.get("staged_input_path"), project_dir, output_dir
            )
            if cand:
                return cand
    return None


def _delete_action(confirm: str, asset_type: str, asset_id: str, *, label: str = "删除", **params: str) -> dict:
    return {"id": "delete_asset", "label": label, "variant": "danger", "confirm": confirm,
            "params": {"asset_type": asset_type, "asset_id": asset_id, **params}}


def cmd_manifest(args: argparse.Namespace) -> int:
    host, port, workspace_dir = _apply_env_overrides(args)
    sc = _load_studio_config()
    project_path = _resolve_project_path(args.project, _project_search_dirs(workspace_dir, sc))
    project_dir = project_path.parent
    spec = _load_json(project_path)
    manifest = _load_json(project_dir / "render_manifest.json")
    project_id = str(spec.get("project_id") or project_dir.name)
    output_dir = Path(sc.STUDIO_OUTPUT_DIR) / project_id

    progress = _inspect_project_progress(spec, manifest, project_dir)
    current_stage, stage_statuses = progress["current"], progress["statuses"]
    requested_stage = _stage_id(getattr(args, "stage", ""))
    effective_stage = requested_stage or current_stage
    stage_gates, action_states = _compute_workflow_gates(progress, effective_stage)

    # Surface 1: Document Workbench (stage-scoped so Gate 1 never leaks Gate 2 project.json/compile buttons)
    docs: list[dict[str, Any]] = []
    if effective_stage == "gate1_screenplay":
        doc_specs: list[tuple[str, str, bool, bool]] = [
            ("01_screenplay.md", "剧本与中文台词表演谱", True, False),
        ]
    elif effective_stage == "gate2_prompts":
        doc_specs = [
            ("02_storyboard_prompts.md", "分镜与提示词全稿", True, False),
            ("01_screenplay.md", "剧本与中文台词表演谱", True, False),
            ("project.json", "工程结构配置 (project.json)", True, False),
            ("HANDOFF_TO_EXECUTOR.md", "多模型/执行端交接书", False, True),
        ]
    elif effective_stage == "gate4_voice_audio":
        # The audio stage has no document workbench; do not echo archived specs into its view.
        doc_specs = []
    else:
        doc_specs = [
            ("01_screenplay.md", "剧本与中文台词表演谱", True, False),
            ("02_storyboard_prompts.md", "分镜与提示词全稿", True, False),
            ("project.json", "工程结构配置 (project.json)", True, False),
            ("HANDOFF_TO_EXECUTOR.md", "多模型/执行端交接书", False, True),
        ]

    for doc_name, title, editable, only_if_exists in doc_specs:
        dp = project_dir / doc_name
        exists = dp.is_file()
        if only_if_exists and not exists:
            continue
        full_text = dp.read_text(encoding="utf-8", errors="replace") if exists else ""
        doc_entry: dict[str, Any] = {
            "id": doc_name,
            "title": title,
            "path": str(dp),
            "exists": exists,
            "preview": full_text[:32000],
        }
        if not exists or len(full_text.encode("utf-8")) <= 65536:
            doc_entry["body"] = full_text
        if editable:
            doc_entry["save_action"] = {
                "id": "save_document",
                "label": "保存文档",
                "params": {"document_id": doc_name},
            }
        docs.append(doc_entry)

    shot_cards: list[dict[str, Any]] = []
    if effective_stage != "gate1_screenplay":
        for seq in spec.get("sequences") or []:
            seq_id = str(seq.get("id") or "")
            narr = seq.get("narration") or {}
            dlg = seq.get("dialogue_tts") or {}
            audio_track = dlg if isinstance(dlg, dict) and dlg else (narr if isinstance(narr, dict) and narr else {})
            shot_cards.append(
                {
                    "id": seq_id,
                    "label": str(seq.get("label") or seq_id),
                    "mode": str(seq.get("mode") or "standalone"),
                    "duration_sec": seq.get("duration") or round(sum(float(s.get("duration") or 5) for s in (seq.get("segments") or [])), 2),
                    "audio_mode": "dialogue_tts" if dlg else ("narration" if narr else "native_or_silent"),
                    "voice_id": audio_track.get("voice_id") if isinstance(audio_track, dict) else None,
                    "spoken_text": audio_track.get("text") if isinstance(audio_track, dict) else "",
                    "prosody_instruct": audio_track.get("prosody_instruct") if isinstance(audio_track, dict) else "",
                    "intensity": audio_track.get("intensity") if isinstance(audio_track, dict) else "calm",
                    "acoustic_space": audio_track.get("acoustic_space") if isinstance(audio_track, dict) else "",
                }
            )

    creative_only_stage = requested_stage in ("gate1_screenplay", "gate2_prompts")

    # Surface 2: Image Gallery (grouped anchor cards)
    defaults = spec.get("defaults") if isinstance(spec.get("defaults"), dict) else {}
    images_manifest = manifest.get("images") or {}
    image_items: list[dict[str, Any]] = []
    for idx, img in enumerate([] if creative_only_stage else _get_image_assets(spec), start=1):
        save_as = _resolve_image_save_as(img, idx)
        rec = _lookup_image_manifest(images_manifest, img, save_as)
        cat_lower = str(img.get("category") or "other").strip().lower()
        sb_sheet = _resolve_portable_file(rec.get("storyboard_sheet"), project_dir, output_dir) if cat_lower == "storyboard" else None
        img_path = sb_sheet or _resolve_portable_file(rec.get("output_path"), project_dir, output_dir) or _resolve_portable_file(
            rec.get("staged_input_path"), project_dir, output_dir
        )
        exists = bool(img_path)
        moss_draft = img.get("moss_layout_draft") if isinstance(img.get("moss_layout_draft"), dict) else {}
        moss_summary = moss_draft.get("summary") if isinstance(moss_draft.get("summary"), dict) else {}
        prompt_text = str(img.get("prompt") or moss_summary.get("caption") or "")
        image_items.append(
            {
                "id": save_as,
                "title": str(img.get("label") or img.get("id") or save_as),
                "group": str(img.get("category") or "other"),
                "aspect": str(img.get("aspect") or _get_aspect_ratio(spec)),
                "status": "ready" if exists else "pending",
                "path": img_path,
                "staged_path": rec.get("staged_input_path"),
                "backend": rec.get("backend") or img.get("backend") or defaults.get("image_backend") or "moss",
                "resolution": (
                    rec.get("resolution")
                    or (
                        (img.get("krea2_mode") or defaults.get("krea2_mode") or "two_pass")
                        if str(rec.get("backend") or img.get("backend") or defaults.get("image_backend") or "").lower() == "krea2"
                        else (img.get("resolution") or defaults.get("image_resolution") or "1080p")
                    )
                ),
                "prompt": prompt_text,
                "actions": [
                    {"id": "generate_images", "label": "重出此图", "params": {"only": save_as}},
                    {
                        "id": "repair_image_zit",
                        "label": "ZIT 局部修图",
                        "params": {"repair_image": save_as},
                        "needs_modal": True,
                        "fields": [
                            {"id": "repair_prompt", "label": "局部修图说明", "type": "textarea", "required": True},
                            {"id": "bbox", "label": "局部框选坐标 (可选 x1,y1,x2,y2)", "type": "text"},
                            {"id": "denoise", "label": "重绘幅度 (0.1–0.9)", "type": "number", "default": 0.5, "min": 0.1, "max": 0.9, "step": 0.05},
                        ],
                    },
                ],
            }
        )

        if exists:
            title = image_items[-1]["title"]
            image_items[-1]["actions"].append(_delete_action(
                f"确认删除「{title}」的已生成图片？占位卡片保留，随时可点「重出此图」重新生成。", "image", save_as))

    # Surface 3: Audio Deck (Voice Casting Auditions + Pre-synth Narration/Dialogue Tracks)
    voices_manifest = manifest.get("voices") or {}
    audition_cards: list[dict[str, Any]] = []
    for v in ([] if creative_only_stage else _get_voice_assets(spec)):
        vid = str(v.get("id") or "")
        vrec = voices_manifest.get(vid) or {}
        takes_out: list[dict[str, Any]] = []
        for t in vrec.get("audition_takes") or []:
            twav = _resolve_portable_file(t.get("wav_path"), project_dir, output_dir) or _resolve_portable_file(
                t.get("raw_output_path"), project_dir, output_dir
            )
            f0 = t.get("f0_stats") or {}
            take_code = str(t.get("take") or "")
            takes_out.append(
                {
                    "take": take_code,
                    "label": str(t.get("label") or ""),
                    "path": twav,
                    "duration_sec": t.get("duration_seconds"),
                    "f0_median_hz": f0.get("median_hz"),
                    "centroid_hz": f0.get("centroid_hz"),
                    "score": t.get("score"),
                    "instruct_used": t.get("instruct_used") or "",
                    "selected": vrec.get("selected_take") == t.get("take"),
                    "actions": [
                        {"id": "select_voice_take", "label": "拍板此轨", "params": {"voice_id": vid, "take": take_code}},
                    ],
                }
            )
            if twav:
                takes_out[-1]["actions"].append(_delete_action(
                    f"确认删除试音轨 {take_code}？", "voice_take", vid, take=take_code))
        active_wav = (
            _resolve_portable_file(vrec.get("project_wav"), project_dir, output_dir)
            or _resolve_portable_file(vrec.get("wav_path"), project_dir, output_dir)
            or _resolve_portable_file(vrec.get("staged_input_path"), project_dir, output_dir)
        )
        audition_cards.append(
            {
                "voice_id": vid,
                "name": str(v.get("name") or vid),
                "role": str(v.get("role") or "character"),
                "save_as": str(v.get("save_as") or (f"Voice_{project_id}_{vid}.wav" if vid else "")),
                "reference_image": _find_character_image(vid, spec, manifest, project_dir, output_dir),
                "selected_take": vrec.get("selected_take"),
                "active_wav": active_wav,
                # Imported or archived WAVs without matching provenance are not VoxCPM2 renders.
                "engine": sc.DEFAULT_TTS_ENGINE if not active_wav or vrec.get("tts_engine") == sc.DEFAULT_TTS_ENGINE else None,
                "casting_profile": vrec.get("casting_profile") or v.get("casting_profile") or {},
                "takes": takes_out,
                "actions": [
                    {"id": "audition_voices", "label": "重出试音池", "params": {"only": vid, "audition_takes": 3}},
                    {
                        "id": "archive_voice",
                        "label": "归档进声库",
                        "params": {"voice_id": vid},
                        "fields": [
                            {"id": "archive_voice", "label": "归档标签 (格式: 角色ID:中文别名)", "type": "text", "default": f"{vid}:{v.get('name') or vid}", "required": True},
                        ],
                    },
                ],
            }
        )

    audio_tracks: list[dict[str, Any]] = []
    overflow_set = set(progress["overflow_speech_keys"])
    for key, nrec in ({} if creative_only_stage else (manifest.get("narrations") or manifest.get("narration") or {})).items():
        wav = _resolve_portable_file(nrec.get("output_wav"), project_dir, output_dir)
        cal = nrec.get("calibration") or {}
        qa_status = "异常超长(需重配)" if key in overflow_set else ""
        audio_tracks.append(
            {
                "id": key,
                "seq_id": nrec.get("seq_id") or key,
                "track_kind": nrec.get("track_kind") or "narration",
                "voice_id": nrec.get("voice_id"),
                "path": wav,
                "drive_wav": nrec.get("drive_staged_path"),
                "duration_sec": nrec.get("duration_seconds"),
                "calibrated_duration_sec": cal.get("actual_grid_seconds") or cal.get("new_duration"),
                "tts_engine": sc.DEFAULT_TTS_ENGINE if nrec.get("tts_engine") == sc.DEFAULT_TTS_ENGINE else None,
                "f0_drift_pct": nrec.get("f0_drift_pct"),
                "prosody_contour": nrec.get("prosody_contour"),
                "qa_status": qa_status,
                "actions": [
                    {"id": "synth_audio", "label": "单句重配", "params": {"only": nrec.get("seq_id") or key}},
                ],
            }
        )

        if wav:
            audio_tracks[-1]["actions"].append(_delete_action(
                f"确认删除「{key}」的配音文件？占位保留，随时可点「单句重配」。", "narration", key))

    # Surface 4: Video Storyboard Review & Master Deliverables
    seq_manifest = manifest.get("sequences") or {}
    video_items: list[dict[str, Any]] = []
    for seq in ([] if creative_only_stage else (spec.get("sequences") or [])):
        sid = str(seq.get("id") or "")
        srec = seq_manifest.get(sid) or {}
        raw_mp4 = _resolve_portable_file(srec.get("output_file"), project_dir, output_dir)
        up_mp4 = _resolve_portable_file(srec.get("upscaled_file"), project_dir, output_dir)
        qa_frames = [
            resolved
            for f in (srec.get("upscaled_qa_frames") or srec.get("qa_frames") or [])
            if (resolved := _resolve_portable_file(f, project_dir, output_dir))
        ]
        video_items.append(
            {
                "id": sid,
                "label": str(srec.get("label") or seq.get("label") or sid),
                "mode": str(srec.get("mode") or seq.get("mode") or "standalone"),
                "status": "upscaled" if up_mp4 else ("rendered" if raw_mp4 else "pending"),
                "raw_video": raw_mp4,
                "upscaled_video": up_mp4,
                "preview_video": up_mp4 or raw_mp4,
                "duration_sec": srec.get("estimated_seconds"),
                "elapsed_sec": srec.get("elapsed_seconds"),
                "qa_frames": qa_frames,
                "actions": [
                    {"id": "render_videos", "label": "重渲此分镜", "params": {"only": sid}},
                ],
            }
        )

        if raw_mp4 or up_mp4:
            video_items[-1]["actions"].append(_delete_action(
                f"确认删除分镜「{sid}」的视频文件？占位保留，随时可点「重渲此分镜」。", "video_clip", sid))

    master_video = _resolve_portable_file(manifest.get("master_video"), project_dir, output_dir)
    master_exists = bool(master_video and Path(str(master_video)).is_file())
    master_ass = _resolve_portable_file(manifest.get("master_subtitle_ass"), project_dir, output_dir)
    master_srt = _resolve_portable_file(manifest.get("master_subtitle_srt"), project_dir, output_dir)
    master_sub_video = _resolve_portable_file(manifest.get("master_video_subtitled"), project_dir, output_dir)
    jy_meta = manifest.get("jianying_draft") if isinstance(manifest.get("jianying_draft"), dict) else {}
    jy_dirs = (base / sc.STUDIO_SUBDIRS["jianying_draft"] for base in (project_dir, output_dir))
    jy_dir_cand = next((folder for folder in jy_dirs if (folder / "一键导入剪映.cmd").is_file()
                        and (folder / "draft_template" / "draft_content.json").is_file()), None)
    jy_ready = jy_dir_cand is not None

    def jy_subtitle(ext: str) -> str | None:
        if jy_dir_cand is not None:
            candidate = jy_dir_cand / f"{project_id}.{ext}"
            if candidate.is_file():
                return str(candidate)
        return _resolve_portable_file(jy_meta.get(f"subtitle_{ext}"), project_dir, output_dir)

    jy_ass = jy_subtitle("ass")
    jy_srt = jy_subtitle("srt")
    active_ass = master_ass or jy_ass
    active_srt = master_srt or jy_srt
    readme_file = _resolve_portable_file(manifest.get("delivery_readme"), project_dir, output_dir) or (
        str(project_dir / "00_交付说明.md") if (project_dir / "00_交付说明.md").is_file() else None
    )
    upscaled_count = sum(1 for item in video_items if item.get("upscaled_video"))
    rendered_count = sum(1 for item in video_items if item.get("preview_video"))
    delivery_mode_state = (
        "both" if (master_exists and jy_ready)
        else ("ffmpeg_master" if master_exists else ("jianying_draft" if jy_ready else "none"))
    )
    delivery_files: list[dict[str, Any]] = []
    if active_ass:
        delivery_files.append({"id": "subtitle_ass", "label": f"ASS 装载字幕 ({Path(active_ass).name})", "path": active_ass, "kind": "subtitle"})
    if active_srt:
        delivery_files.append({"id": "subtitle_srt", "label": f"SRT 字幕 ({Path(active_srt).name})", "path": active_srt, "kind": "subtitle"})
    if master_sub_video:
        delivery_files.append({"id": "subtitled_video", "label": f"硬字幕成片 ({Path(master_sub_video).name})", "path": master_sub_video, "kind": "video"})
    if readme_file:
        delivery_files.append({"id": "readme", "label": "交付说明 (00_交付说明.md)", "path": readme_file, "kind": "doc"})

    jy_summary = ""
    if jy_ready:
        c_cnt = jy_meta.get("clip_count") or rendered_count
        n_cnt = jy_meta.get("narration_count") or len(audio_tracks)
        s_cnt = jy_meta.get("subtitle_count") or 0
        jy_summary = f"跨电脑剪映草稿包已就绪（{c_cnt} 镜 · {n_cnt} 条配音 · {s_cnt} 条字幕）：发整个项目文件夹给同事，双击 06_jianying_draft\\一键导入剪映.cmd 即可零丢素材导入"

    delivery_payload = {
        "mode": delivery_mode_state,
        "jianying_ready": jy_ready,
        "jianying_summary": jy_summary,
        "checklist": [
            {"id": "docs", "label": "剧本与分镜文案", "ready": progress["has_screenplay"] or progress["has_prompts"], "detail": "01_screenplay.md / 02_storyboard_prompts.md"},
            {"id": "images", "label": "定妆锚点图", "ready": progress["ready_images"] > 0, "detail": f"{progress['ready_images']}/{progress['images_total']} 张"},
            {"id": "audio", "label": "48kHz 配音轨", "ready": progress["speech_ready_count"] > 0, "detail": f"{progress['speech_ready_count']}/{progress['speech_total']} 轨"},
            {"id": "clips", "label": "分镜视频", "ready": rendered_count > 0, "detail": f"{upscaled_count} 超分 / {rendered_count} 原片"},
            {"id": "subtitles", "label": "ASS 装载字幕", "ready": bool(active_ass), "detail": Path(active_ass).name if active_ass else "待生成"},
            {"id": "jianying", "label": "剪映交付包", "ready": jy_ready, "detail": "06_jianying_draft" if jy_ready else "未导出"},
        ],
        "files": delivery_files,
        "folders": [
            {"id": "root", "label": "打开整个项目文件夹（发同事整包）", "subdir": "", "ready": True},
            {"id": "master", "label": "打开 05_master 成片目录", "subdir": "05_master", "ready": (project_dir / "05_master").is_dir() or (output_dir / "05_master").is_dir()},
            {"id": "jianying", "label": "打开 06_jianying_draft 剪映包", "subdir": "06_jianying_draft", "ready": jy_ready},
        ],
    }

    shelf_exports: list[dict[str, Any]] = []
    for img in image_items:
        if img["path"]:
            shelf_exports.append({"kind": "image", "id": img["id"], "title": img["title"], "path": img["path"], "source_plugin": "ai-film-studio"})
    if master_exists:
        shelf_exports.append({"kind": "video", "id": f"{project_id}_master", "title": f"{spec.get('title') or project_id} 成片", "path": str(master_video), "source_plugin": "ai-film-studio"})

    parameter_form_data = _recommend_image_plan(spec, project_dir) if effective_stage == "gate2_prompts" else {}
    stage_auditions = [] if effective_stage == "gate5_video_render" else audition_cards

    _emit_json(
        {
            "contract_version": "1.0.0",
            "plugin_id": "ai-film-studio",
            "plugin_version": sc.STUDIO_SKILL_VERSION,
            "layout_mode": "pipeline",
            "comfy_url": _active_comfy_url(host, port),
            "project": {
                "project_id": project_id,
                "title": str(spec.get("title") or project_id),
                "project_path": str(project_path),
                "project_dir": str(project_dir),
                "output_dir": str(sc.STUDIO_OUTPUT_DIR / project_id),
                "aspect_ratio": _get_aspect_ratio(spec),
                "current_stage": current_stage,
                "stages_status": stage_statuses,
                "stage_gates": stage_gates,
            },
            "action_states": action_states,
            "surfaces": {
                "document_workbench": {
                    "documents": docs,
                    "shots": shot_cards,
                },
                "parameter_form": parameter_form_data,
                "image_gallery": {
                    "groups": ["storyboard", "character", "scene", "prop", "style_motif", "creature", "vehicle", "keyframe", "other"],
                    "items": image_items,
                },
                "audio_deck": {
                    "auditions": stage_auditions,
                    "tracks": audio_tracks,
                },
                "video_review": {
                    "clips": video_items,
                    "master": {
                        **({"actions": [_delete_action("确认删除已封装的成片 MP4？可随时重新执行最终交付。",
                                                       "master_video", "master", label="删除成片")]} if master_exists else {}),
                        "exists": master_exists,
                        "path": str(master_video) if master_exists else None,
                        "source": manifest.get("master_source"),
                        "bgm": manifest.get("master_bgm"),
                        "audio_qa": manifest.get("master_audio_qa"),
                        "subtitle_ass": master_ass,
                        "subtitle_srt": master_srt,
                        "subtitled_video": master_sub_video,
                    },
                    "delivery": delivery_payload,
                },
                "artifact_shelf": {
                    "exports": shelf_exports,
                },
            },
        }
    )
    return 0


_ENGINE_LABELS: dict[str, str] = {
    "moss": "MOSS-Image-Spectrum",
    "krea2": "Krea 2 双采极清",
    "qwen21": "Qwen-Image 2.1",
}

_STYLE_LABELS: dict[str, dict[str, str]] = {
    "moss": {
        "paxsinica_v3": "PaxSinica V3（默认全能·影视/国风/写实）",
        "sft_guanlan": "官方 SFT + 观澜（高布局服从·国风定妆）",
        "sft_base": "官方纯净 SFT（严守提示词·多主体构图）",
        "refined_realism": "绮真 RefinedRealism v3（真人写实人像）",
        "dirty_realism": "DirtyMoss V2（粗粝纪实摄影/街景）",
        "photographic": "自然光学摄影（外景建筑/自然光人像）",
        "moody_cinema": "暗调情绪电影 Moody V6（悬疑/雨夜大片）",
        "ray_art": "史诗概念艺术 RayArtshoot（宏大场景）",
        "anime_oneobsession": "OneObsession 2D 动漫（高精细二次元）",
        "turbo_8step": "Turbo 8步极速预览（快速试构图）",
    },
    "krea2": {
        "cinematic_director": "电影导演构图 serendipity_v30（默认全能）",
        "asian_portrait": "东亚写实人物 intorealismAsian（精准东亚面孔）",
        "raw_film_skin": "RAW 胶片毛孔质感 moodyKrea2Mix_v8",
        "natural_camera": "日常真实相机 Softrealism（现代都市写实）",
        "beauty_aesthetic": "真实唯美高清 AingmixKroma（古风/言情光影）",
        "landscape_art": "史诗风景概念艺术 rayArtshoot_v5",
        "minimal_realism": "纯粹极简写实 kWALUAN_v08（高 LoRA 兼容）",
        "photo_flex": "通用照片写实 intorealismKrea2_v40",
        "semi_anime": "半写实动漫 kALUAN_v03",
        "anime_genesis": "纯 2D 动漫插画 seeKrea2_genesis_v2",
    },
    "qwen21": {
        "turbo_8step": "官方 Turbo 8步（默认极速·复杂中文构图）",
        "asian_portrait": "东亚人物写实 Hina AsianMix v3",
        "realism_noctq": "深度写实质感 NoctQ v4 + 8步加速",
        "ray_art": "艺术电影概念 RayQwen21 + 8步加速",
        "anime_2d": "2D 动漫插画 Nick 2Anime",
    },
}

_LORA_LABELS: dict[str, dict[str, str]] = {
    "moss": {
        "none": "无（纯净主模型）",
        "guanlan": "国风观澜（古装/东方山水意境）",
        "retro_film": "复古电影胶片 TJFilm（年代剧/港风/文艺）",
        "canon_real": "佳能单反超写实 canon_moss（纪实人像风光）",
        "ultra_real": "超现实材质光影 ultra_real（皮肤布料细节）",
        "feverdream": "狂热梦境 feverdream（奇幻/梦境氛围）",
        "realism_slider": "写实感增强滑块 Realism Slider +1.5",
        "nice_portrait": "柔和清新人像 nicegirls_v2",
        "guanlan,retro_film": "组合：国风观澜 + 复古胶片",
        "canon_real,nice_portrait": "组合：佳能超写实 + 清新人像",
    },
    "krea2": {
        "none": "无（纯净主模型）",
        "quad_view": "角色四视图定妆 QuadView（强多角度一致）",
        "guofeng_classic": "古韵国风优化（古装/汉唐建筑/山河）",
        "epic_cinematic_light": "史诗电影柔光 MJ 影视柔光（大片氛围）",
        "mj_color_filter": "高级电影色彩滤镜 MJ 风格滤镜",
        "fantasy_realism": "真实幻想 0.55（仙侠/奇幻·不锁脸）",
        "asian_hina_portrait": "亚洲精细人像 Hina v4（清透东方神态）",
        "charm_style": "风情唯美氛围（古风/民国/都市女主）",
        "ins_portrait": "现代时尚人像 Ins风（自然姿态）",
        "anime_illustration": "二次元精细插画 GPT Image 2 Anime",
        "guofeng_classic,epic_cinematic_light": "组合：古韵国风 + 史诗柔光",
        "quad_view,guofeng_classic": "组合：四视图 + 古韵国风",
        "quad_view,asian_hina_portrait": "组合：四视图 + 亚洲精细人像",
    },
    "qwen21": {
        "none": "内置预设（无需额外 LoRA）",
    },
}

_AESTHETIC_RECIPES: dict[str, dict[str, Any]] = {
    "guofeng_classical": {
        "recommended_backend": "moss",
        "reason": "剧本偏古装/国风/历史东方质感，MOSS-Image-Spectrum 在汉唐宋明古风与四视图精准布局服从度上最稳，Krea 2 亦可切换获取更柔美的电影胶片肤质。",
        "engine_presets": {
            "moss": {"style": "sft_guanlan", "lora_preset": "guanlan", "note": "国风古装与四视图定妆最稳，东方山水建筑层次佳"},
            "krea2": {"style": "asian_portrait", "lora_preset": "quad_view,guofeng_classic", "note": "古装东亚面部精致、四视图一致性强"},
            "qwen21": {"style": "asian_portrait", "lora_preset": "none", "note": "8 步极速出图，适合快速批量国风角色定妆"},
        },
    },
    "xianxia_fantasy": {
        "recommended_backend": "krea2",
        "reason": "剧本偏仙侠/奇幻/梦境光影氛围，Krea 2 双采极清配合「真实幻想」LoRA 能兼顾真实人物肤质与瑰丽奇幻光影。",
        "engine_presets": {
            "moss": {"style": "ray_art", "lora_preset": "feverdream", "note": "强奇幻概念美术与梦境意境大场景"},
            "krea2": {"style": "beauty_aesthetic", "lora_preset": "fantasy_realism", "note": "唯美光影 + 真实幻想 0.55 不锁脸，仙侠奇幻首选"},
            "qwen21": {"style": "ray_art", "lora_preset": "none", "note": "8 步极速艺术电影概念氛围"},
        },
    },
    "anime_2d": {
        "recommended_backend": "qwen21",
        "reason": "剧本偏 2D 动漫/国漫/二次元插画风格，Qwen 2.1（8 步 Turbo + 动漫预设）兼具高语义服从度与极速批量定妆效率。",
        "engine_presets": {
            "moss": {"style": "anime_oneobsession", "lora_preset": "none", "note": "高精细 2D 番剧与角色立绘定妆"},
            "krea2": {"style": "anime_genesis", "lora_preset": "anime_illustration", "note": "二次元细腻插画笔触与双采清晰度"},
            "qwen21": {"style": "anime_2d", "lora_preset": "none", "note": "8 步 Turbo 2D 动漫直出，复杂中文提示词理解极强"},
        },
    },
    "retro_film": {
        "recommended_backend": "krea2",
        "reason": "剧本偏年代剧/民国/港风/悬疑暗调电影胶片质感，Krea 2 RAW 胶片毛孔质感与电影色彩滤镜能呈现最逼真的银幕颗粒与肤质。",
        "engine_presets": {
            "moss": {"style": "moody_cinema", "lora_preset": "retro_film", "note": "暗调悬疑雨夜大片 + 复古胶片暖调颗粒"},
            "krea2": {"style": "raw_film_skin", "lora_preset": "mj_color_filter", "note": "RAW 胶片毛孔发丝细节 + 高级电影色彩滤镜"},
            "qwen21": {"style": "realism_noctq", "lora_preset": "none", "note": "8 步深度写实光影与真实皮肤质感"},
        },
    },
    "modern_portrait": {
        "recommended_backend": "krea2",
        "reason": "剧本以现代/都市写实人物剧情为主，Krea 2 东亚写实人物模型配合 Hina 精细人像 LoRA 能稳定保住面部辨识度与真实皮肤纹理。",
        "engine_presets": {
            "moss": {"style": "refined_realism", "lora_preset": "canon_real", "note": "真人影视写实人像 + 佳能单反相机真实质感"},
            "krea2": {"style": "asian_portrait", "lora_preset": "quad_view,asian_hina_portrait", "note": "东亚面孔精准辨识 + 四视图定妆一致性高"},
            "qwen21": {"style": "asian_portrait", "lora_preset": "none", "note": "8 步极速现代东亚写实人像"},
        },
    },
    "nature_documentary": {
        "recommended_backend": "moss",
        "reason": "剧本偏自然风光/建筑外景/写实纪实镜头，MOSS 自然光学摄影与佳能单反超写实 LoRA 对空间结构与自然光还原度最高。",
        "engine_presets": {
            "moss": {"style": "photographic", "lora_preset": "canon_real", "note": "自然光学摄影 + 佳能单反纪实风光与建筑细节"},
            "krea2": {"style": "landscape_art", "lora_preset": "epic_cinematic_light", "note": "史诗风景构图 + MJ 影视柔光大片氛围"},
            "qwen21": {"style": "turbo_8step", "lora_preset": "none", "note": "8 步极速直出干净外景与空间构图"},
        },
    },
}

_AESTHETIC_KEYWORDS: dict[str, tuple[str, ...]] = {
    "anime_2d": ("动漫", "二次元", "番剧", "国漫", "漫画", "动画", "赛璐璐", "anime", "cel-shaded", "manga", "2d illustration"),
    "xianxia_fantasy": ("仙侠", "修仙", "玄幻", "奇幻", "魔幻", "梦境", "神兽", "飞剑", "秘境", "灵气", "法术", "妖界", "fantasy", "ethereal", "magical"),
    "guofeng_classical": ("古风", "古装", "大唐", "汉唐", "宋代", "明朝", "清代", "书房", "客栈", "茶肆", "江湖", "武侠", "侠客", "宫廷", "书生", "将军", "边关", "长安", "竹林", "水墨", "寒冬", "雪夜", "古刹", "道观", "汉服", "guofeng", "wuxia", "hanfu", "ancient china", "dynasty"),
    "retro_film": ("民国", "港风", "年代剧", "复古", "胶片", "八十年代", "九十年代", "霓虹", "雨夜", "悬疑", "侦探", "谍战", "noir", "1980s", "1990s", "retro film", "hong kong"),
    "nature_documentary": ("纪录片", "自然风光", "航拍", "雪山", "荒野", "海岛", "草原", "古建筑", "城市空镜", "documentary", "landscape", "architecture"),
    "modern_portrait": ("现代", "都市", "职场", "校园", "公寓", "咖啡馆", "写字楼", "医院", "地铁", "街头", "modern", "urban", "contemporary"),
}


def _valid_lora_for_engine(engine: str, raw_lora: Any) -> str:
    text = str(raw_lora or "").strip()
    if not text:
        return ""
    if text.lower() == "none":
        return "none"
    if engine == "qwen21":
        return "none"
    allowed_map = _LORA_LABELS.get(engine, {})
    if text in allowed_map:
        return text
    parts = [p.strip() for p in text.split(",") if p.strip() and p.strip().lower() != "none"]
    if parts and all(p in allowed_map for p in parts):
        joined = ",".join(parts)
        return joined if joined in allowed_map else parts[0]
    return ""


def _format_lora_label(engine: str, lora_key: str) -> str:
    table = _LORA_LABELS.get(engine, {})
    if lora_key in table:
        return table[lora_key]
    parts = [p.strip() for p in lora_key.split(",") if p.strip()]
    if parts:
        return " + ".join(table.get(p, p) for p in parts)
    return table.get("none", "无")


def _recommend_image_plan(spec: dict[str, Any], project_dir: Path) -> dict[str, Any]:
    """Build Gate 2 parameter_form defaults and 3-engine style/LoRA recommendations."""
    corpus_parts: list[str] = [str(spec.get("title") or "")]
    screenplay_path = project_dir / "01_screenplay.md"
    if screenplay_path.is_file():
        try:
            corpus_parts.append(screenplay_path.read_text(encoding="utf-8-sig", errors="replace")[:6000])
        except Exception:
            pass
    for asset in spec.get("image_assets") or []:
        if not isinstance(asset, dict):
            continue
        corpus_parts.append(str(asset.get("category") or ""))
        corpus_parts.append(str(asset.get("prompt") or "")[:400])
        corpus_parts.append(str(asset.get("description") or "")[:200])
    corpus = "\n".join(corpus_parts).lower()

    scores: dict[str, int] = {}
    for bucket, keywords in _AESTHETIC_KEYWORDS.items():
        scores[bucket] = sum(corpus.count(kw.lower()) for kw in keywords)

    best_bucket = max(scores, key=lambda k: scores[k]) if scores else "guofeng_classical"
    if scores.get(best_bucket, 0) == 0:
        best_bucket = "guofeng_classical"
    base_recipe = _AESTHETIC_RECIPES[best_bucket]

    defaults_block = spec.get("defaults") if isinstance(spec.get("defaults"), dict) else {}
    ai_rec = defaults_block.get("image_recommendation") if isinstance(defaults_block.get("image_recommendation"), dict) else {}

    rec_backend = str(ai_rec.get("recommended_backend") or defaults_block.get("image_backend") or base_recipe["recommended_backend"]).strip().lower()
    if rec_backend not in ("moss", "krea2", "qwen21"):
        rec_backend = base_recipe["recommended_backend"]
    reason = str(ai_rec.get("reason") or "").strip() or base_recipe["reason"]

    ai_presets = ai_rec.get("engine_presets") if isinstance(ai_rec.get("engine_presets"), dict) else {}
    resolved_presets: dict[str, dict[str, str]] = {}
    for eng in ("moss", "krea2", "qwen21"):
        fallback = base_recipe["engine_presets"][eng]
        ai_entry = ai_presets.get(eng) if isinstance(ai_presets.get(eng), dict) else {}
        cand_style = str(ai_entry.get("style") or "").strip()
        if eng == rec_backend and not cand_style:
            cand_style = str(defaults_block.get("image_style") or "").strip()
        style = cand_style if cand_style in _STYLE_LABELS[eng] else fallback["style"]

        cand_lora = _valid_lora_for_engine(eng, ai_entry.get("lora_preset"))
        if eng == rec_backend and not cand_lora and defaults_block.get("lora_preset"):
            cand_lora = _valid_lora_for_engine(eng, defaults_block.get("lora_preset"))
        lora = cand_lora if cand_lora else fallback["lora_preset"]
        note = str(ai_entry.get("note") or "").strip() or fallback["note"]
        resolved_presets[eng] = {"style": style, "lora_preset": lora, "note": note}

    krea2_mode = str(defaults_block.get("krea2_mode") or "two_pass").strip().lower()
    if krea2_mode not in ("two_pass", "usd_upscale"):
        krea2_mode = "two_pass"
    image_res = str(defaults_block.get("image_res") or defaults_block.get("image_resolution") or "1080p").strip().lower()
    if image_res not in ("1080p", "2k", "4k"):
        image_res = "1080p"

    items = []
    for eng in ("moss", "krea2", "qwen21"):
        preset = resolved_presets[eng]
        items.append(
            {
                "engine": eng,
                "label": _ENGINE_LABELS[eng],
                "style": preset["style"],
                "style_label": _STYLE_LABELS[eng].get(preset["style"], preset["style"]),
                "lora_preset": preset["lora_preset"],
                "lora_label": _format_lora_label(eng, preset["lora_preset"]),
                "note": preset["note"],
                "recommended": eng == rec_backend,
            }
        )

    return {
        "defaults": {
            "image_backend": rec_backend,
            "krea2_mode": krea2_mode,
            "image_res": image_res,
            "moss_style": resolved_presets["moss"]["style"],
            "moss_lora": resolved_presets["moss"]["lora_preset"],
            "krea2_style": resolved_presets["krea2"]["style"],
            "krea2_lora": resolved_presets["krea2"]["lora_preset"],
            "qwen21_style": resolved_presets["qwen21"]["style"],
        },
        "recommendation": {
            "recommended_backend": rec_backend,
            "reason": reason,
            "items": items,
        },
    }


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
    step_re = re.compile(r"\[(\d+)/(\d+)\]")
    for raw_line in proc.stdout:
        line = raw_line.rstrip("\r\n")
        if not line:
            continue
        _emit_event({"event": "log", "stream": "stdout", "text": line})
        m = step_re.search(line)
        if m:
            cur, total = int(m.group(1)), max(1, int(m.group(2)))
            pct = min(99, int(round((cur / total) * 100)))
            _emit_event(
                {
                    "event": "progress",
                    "action": action,
                    "project_id": project_id,
                    "completed": cur,
                    "total": total,
                    "percent": pct,
                    "message": line[:160],
                }
            )
    return proc.wait()


def _render_storyboard_prompts_md(spec: dict[str, Any], project_id: str) -> str:
    """Compile a structured, human-readable 02_storyboard_prompts.md from project.json."""
    title = str(spec.get("title") or spec.get("project_id") or project_id).strip() or project_id
    defaults = spec.get("defaults") if isinstance(spec.get("defaults"), dict) else {}
    rec = defaults.get("image_recommendation") if isinstance(defaults.get("image_recommendation"), dict) else {}
    backend = str(defaults.get("image_backend") or rec.get("recommended_backend") or "moss").strip()
    aspect = str(defaults.get("aspect") or _get_aspect_ratio(spec) or "16:9")

    lines: list[str] = [
        f"# {title} — 分镜与提示词全稿",
        "",
        f"> 本文档由 `project.json` 自动同步编译 · 画幅 `{aspect}` · 推荐主生图引擎 `{_ENGINE_LABELS.get(backend, backend)}`",
        "",
    ]
    if rec.get("reason"):
        lines.append(f"- 推荐理由：{str(rec['reason']).strip()}")
    presets = rec.get("engine_presets") if isinstance(rec.get("engine_presets"), dict) else {}
    if presets:
        lines.extend(["", "| 引擎 | 推荐风格 | LoRA 配方 | 说明 |", "| --- | --- | --- | --- |"])
        for eng in ("moss", "krea2", "qwen21"):
            entry = presets.get(eng) if isinstance(presets.get(eng), dict) else {}
            if not entry:
                continue
            lines.append(
                f"| {_ENGINE_LABELS.get(eng, eng)} | `{entry.get('style') or '-'}` | `{entry.get('lora_preset') or 'none'}` | {str(entry.get('note') or '').replace('|', '/')} |"
            )

    images = _get_image_assets(spec)
    lines.extend(["", "## 1. 定妆锚点与黑白分镜预演", ""])
    if not images:
        lines.append("（本项目未定义 AI 定妆锚点资产。）")
    else:
        for idx, img in enumerate(images, start=1):
            aid = str(img.get("id") or img.get("save_as") or f"asset_{idx}")
            cat = str(img.get("category") or "other")
            save_as = _resolve_image_save_as(img, idx)
            img_aspect = str(img.get("aspect") or aspect)
            lines.append(f"### {idx}. `{aid}`（`{cat}` · `{img_aspect}` · `{save_as}`）")
            panels = img.get("panels") if isinstance(img.get("panels"), list) else []
            if panels:
                for p in panels:
                    if isinstance(p, dict):
                        lines.append(f"- **{p.get('seq_id') or '-'}** {p.get('label') or ''}: {p.get('visual') or ''}")
            else:
                prompt_txt = str(img.get("prompt") or "").strip()
                if not prompt_txt and isinstance(img.get("moss_layout_draft"), dict):
                    prompt_txt = str((img["moss_layout_draft"].get("summary") or {}).get("caption") or "").strip()
                lines.append(prompt_txt or "（无正文提示词）")
            lines.append("")

    voices = _get_voice_assets(spec)
    lines.extend(["## 2. 声音人设与试音卡", ""])
    if not voices:
        lines.append("（无预设声音人设。）")
    else:
        lines.extend(["| 角色 ID | 声源定位 | 试听样本 | 声学描述 |", "| --- | --- | --- | --- |"])
        for v in voices:
            vid = str(v.get("id") or "-")
            role = str(v.get("role") or v.get("label") or "-")
            sample = str(v.get("sample_text") or "").replace("\n", " ").replace("|", "/")
            instruct = str(v.get("instruct") or ("复用 " + str(v.get("reuse_from")) if v.get("reuse_from") else "")).replace("\n", " ").replace("|", "/")
            lines.append(f"| `{vid}` | {role} | {sample} | {instruct} |")

    sequences = spec.get("sequences") if isinstance(spec.get("sequences"), list) else []
    lines.extend(["", "## 3. 分镜序列与视听提示词", ""])
    if not sequences:
        lines.append("（暂无分镜序列。）")
    else:
        for idx, seq in enumerate(sequences, start=1):
            if not isinstance(seq, dict):
                continue
            sid = str(seq.get("id") or f"seq_{idx:02d}")
            mode = str(seq.get("mode") or "standalone")
            label = str(seq.get("label") or sid)
            dur = seq.get("duration") or sum(float(s.get("duration") or 5) for s in (seq.get("segments") or []) if isinstance(s, dict))
            lines.append(f"### {sid} · {label}（`{mode}` · `{dur}s`）")
            audio = seq.get("dialogue_tts") if isinstance(seq.get("dialogue_tts"), dict) and seq.get("dialogue_tts") else (
                seq.get("narration") if isinstance(seq.get("narration"), dict) and seq.get("narration") else None
            )
            if audio:
                kind_lbl = "对白 TTS" if seq.get("dialogue_tts") else "旁白"
                lines.append(
                    f"- **{kind_lbl}**（`{audio.get('voice_id') or '-'}` · `{audio.get('intensity') or 'calm'}` · `{audio.get('acoustic_space') or '-'}`）：{str(audio.get('text') or '').strip()}"
                )
                if audio.get("prosody_instruct"):
                    lines.append(f"- **韵律指令**：{audio.get('prosody_instruct')}")
            segs = seq.get("segments") if isinstance(seq.get("segments"), list) and seq.get("segments") else [seq]
            for s_idx, seg in enumerate(segs, start=1):
                if not isinstance(seg, dict):
                    continue
                prefix = f"- **Segment {s_idx}**（{seg.get('duration') or dur}s）：" if len(segs) > 1 else "- **H3 视觉/运动提示词**："
                desc = seg.get("prompt")
                if isinstance(desc, dict):
                    desc_txt = str(desc.get("integrated_multimodal_description") or desc.get("detailed_description") or json.dumps(desc, ensure_ascii=False))
                else:
                    desc_txt = str(desc or seg.get("detailed_description") or seg.get("integrated_multimodal_description") or "").strip()
                lines.append(prefix + (desc_txt or "（空）"))
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _delete_film_asset(spec: dict, manifest: dict, params: dict, project_dir: Path, output_dir: Path) -> str:
    """Remove generated media, not storyboard/voice plans. Check every target before unlinking."""
    kind = params.get("asset_type")
    key = str(params.get("asset_id") or "").strip()
    roots = project_dir.resolve(), output_dir.resolve()
    paths: set[Path] = set()
    if not key:
        raise ValueError("缺少素材标识")

    def queue(raw: Any, *, auxiliary: bool = False) -> None:
        if not raw:
            return
        stored = Path(str(raw))
        if ".." in stored.parts or (stored.anchor and not stored.is_absolute()):
            raise ValueError("拒绝不安全的素材路径")
        found = (str(stored) if stored.is_absolute() and stored.is_file() else
                 _resolve_portable_file(stored, project_dir, output_dir))
        if found:
            path = Path(found).resolve()
            if not any(root in path.parents for root in roots):
                if auxiliary:  # Staging and cast-library copies can live outside both owned roots.
                    return
                raise ValueError("拒绝删除项目及其输出目录之外的文件")
            if path.is_file():
                paths.add(path)

    if kind == "image":
        images = manifest.get("images") or {}
        img = next((img for i, img in enumerate(_get_image_assets(spec), 1)
                    if _resolve_image_save_as(img, i) == key), {})
        rec = _lookup_image_manifest(images, img, key)
        if not rec:
            raise ValueError("找不到已生成的图片")
        queue(rec.get("output_path") or rec.get("staged_input_path"))
        queue(rec.get("staged_input_path"), auxiliary=True)
        queue(rec.get("storyboard_sheet"))
        for crop in rec.get("storyboard_crops") or []:
            if isinstance(crop, dict):
                queue(crop.get("path"))
        sb_map = manifest.get("storyboard")
        if isinstance(sb_map, dict):
            alias = next(alias for alias, row in images.items() if row is rec)
            for sb_key in dict.fromkeys(k for k in (key, rec.get("save_as"), alias) if k):
                sb_rec = sb_map.pop(sb_key, None)
                if isinstance(sb_rec, dict):
                    queue(sb_rec.get("output_path"))
                    queue(sb_rec.get("sheet_path"))
                    for crop in sb_rec.get("crops") or []:
                        if isinstance(crop, dict):
                            queue(crop.get("path"))
        del images[next(alias for alias, row in images.items() if row is rec)]
    elif kind == "voice_take":
        voice = (manifest.get("voices") or {}).get(key) or {}
        code = str(params.get("take") or "").strip()
        takes = voice.get("audition_takes") or []
        index = next((i for i, row in enumerate(takes) if code and str(row.get("take")) == code), None)
        if index is None:
            raise ValueError("找不到试音轨")
        take = takes.pop(index)
        queue(take.get("wav_path") or take.get("raw_output_path"))
        queue(take.get("raw_output_path"), auxiliary=True)
        if str(voice.get("selected_take") or "") == code:
            voice.pop("selected_take")
            for field in ("project_wav", "wav_path", "staged_input_path"):
                queue(voice.pop(field, None), auxiliary=True)
    elif kind == "narration":
        rec = (manifest.get("narrations") or manifest.get("narration") or {}).get(key) or {}
        if not rec.get("output_wav"):
            raise ValueError("找不到已生成的配音")
        queue(rec.pop("output_wav"))
        queue(rec.pop("drive_staged_path", None), auxiliary=True)
    elif kind == "video_clip":
        rec = (manifest.get("sequences") or {}).get(key) or {}
        if not (rec.get("output_file") or rec.get("upscaled_file")):
            raise ValueError("找不到已生成的分镜视频")
        queue(rec.get("output_file"))
        queue(rec.get("upscaled_file"))
        del manifest["sequences"][key]
    elif kind == "master_video" and key == "master" and (manifest.get("master_video") or manifest.get("master_video_subtitled")):
        queue(manifest.pop("master_video", None))
        queue(manifest.pop("master_video_subtitled", None))
    else:
        raise ValueError("不支持或找不到要删除的素材")

    for path in paths:
        if not any(root in path.resolve().parents for root in roots):
            raise ValueError("素材路径已变更，拒绝删除")
        path.unlink(missing_ok=True)
    return f"已移除素材文件：{key}；工程配置与占位保留。"


def cmd_run(args: argparse.Namespace) -> int:
    host, port, workspace_dir = _apply_env_overrides(args)
    sc = _load_studio_config()
    params = _load_run_params(args)
    action = args.action

    # Manual ComfyUI lifecycle actions (ONLY when explicitly requested by user button)
    if action in ("start_comfyui", "stop_comfyui"):
        script = SCRIPTS_DIR / ("start_comfyui.py" if action == "start_comfyui" else "stop_comfyui.py")
        _emit_event({"event": "start", "action": action, "message": f"正在执行 {action}..."})
        rc = _stream_subprocess([str(sc.PYTHON_EXE), "-X", "utf8", str(script)], action, "system")
        _emit_event({"event": "result", "ok": rc == 0, "exit_code": rc, "refresh_manifest": False})
        return rc

    search_dirs = _project_search_dirs(workspace_dir, sc)
    projects_dir = search_dirs[0]

    # Built-in project creation (does not require an existing --project)
    if action == "create_project":
        pid = str(params.get("project_id") or "").strip()
        title = str(params.get("title") or pid).strip()
        aspect = str(params.get("aspect") or "16:9").strip()
        if aspect not in ("16:9", "9:16"):
            aspect = "16:9"
        if not _PROJECT_ID_RE.match(pid):
            _emit_event({"event": "result", "action": action, "ok": False, "exit_code": 2, "summary": "项目 ID 仅支持 2–64 位字母、数字、下划线或连字符，且需以字母或数字开头"})
            return 2
        target_dir = (projects_dir / pid).resolve()
        if not target_dir.is_relative_to(projects_dir.resolve()):
            _emit_event({"event": "result", "action": action, "ok": False, "exit_code": 2, "summary": "非法项目路径"})
            return 2
        if (target_dir / "project.json").exists():
            _emit_event({"event": "result", "action": action, "ok": False, "exit_code": 2, "summary": f"项目 {pid} 已存在"})
            return 2
        _emit_event({"event": "start", "action": action, "project_id": pid, "message": f"正在创建影视项目 {pid}..."})
        starter_spec = {
            "project_id": pid,
            "title": title,
            "defaults": {
                "aspect": aspect,
                "image_backend": "moss",
                "krea2_mode": "two_pass",
                "image_resolution": "1080p",
                "megapixels": 1.0,
                "turbo_profile": "pika_flex",
                "steps": 6,
                "drift_anchor": 0.35,
                "drift_lock": True,
                "tts_engine": sc.DEFAULT_TTS_ENGINE,
                "audio_mix": {"target_lufs": -16.0},
            },
            "voice_assets": [],
            "image_assets": [],
            "sequences": [],
        }
        starter_md = (
            f"# {title}\n\n"
            f"- **项目 ID**: `{pid}`\n"
            f"- **画幅**: `{aspect}`\n"
            f"- **配音**: `VoxCPM2 48kHz`\n\n"
            "## 一、故事大纲与声音人设卡\n\n"
            "（点击右侧「导演协助」即可让强创意模型按 `ai-film-studio` 规范生成剧本、中文台词表演导演谱与动态分镜表。）\n"
        )
        _atomic_write_text(target_dir / "project.json", json.dumps(starter_spec, ensure_ascii=False, indent=2) + "\n")
        _atomic_write_text(target_dir / "01_screenplay.md", starter_md)
        _atomic_write_text(target_dir / "02_storyboard_prompts.md", f"# {title} — 分镜与提示词全稿\n\n（待闸门 ① 剧本确认后生成。）\n")
        _emit_event(
            {
                "event": "result",
                "action": action,
                "project_id": pid,
                "ok": True,
                "exit_code": 0,
                "summary": f"已创建新影视项目：{title} ({pid})",
                "refresh_projects": True,
                "refresh_manifest": True,
            }
        )
        return 0

    project_path = _resolve_project_path(args.project, search_dirs)
    project_id = project_path.parent.name

    if action == "delete_asset":
        try:
            project_dir = project_path.parent
            spec = _load_json(project_path)
            pid = str(spec.get("project_id") or project_id)
            output_dir = Path(sc.STUDIO_OUTPUT_DIR).resolve() / pid
            if pid in (".", "..") or Path(pid).name != pid or output_dir.resolve() != output_dir:
                raise ValueError("无效的项目输出目录")
            mpath = project_dir / "render_manifest.json"
            manifest = _load_json(mpath)
            summary = _delete_film_asset(spec, manifest, params, project_dir, output_dir)
            _atomic_write_text(mpath, json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        except (OSError, ValueError) as exc:
            _emit_event({"event": "result", "action": action, "project_id": project_id,
                         "ok": False, "exit_code": 2, "summary": str(exc)})
            return 2
        _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": True,
                     "exit_code": 0, "summary": summary, "refresh_manifest": True, "refresh_projects": True})
        return 0

    # Built-in whitelisted document write-back
    if action == "save_document":
        doc_id = str(params.get("document_id") or "").strip()
        content = params.get("content")
        if doc_id not in _FILM_EDITABLE_DOCS or not isinstance(content, str):
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": f"不支持写入文档: {doc_id}"})
            return 2
        parsed_project: dict[str, Any] | None = None
        if doc_id == "project.json":
            try:
                parsed = json.loads(content)
                if not isinstance(parsed, dict):
                    raise ValueError("project.json 顶层必须是 JSON 对象")
                parsed_project = parsed
            except Exception as exc:
                _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": f"project.json 格式错误: {exc}"})
                return 2
        _emit_event({"event": "start", "action": action, "project_id": project_id, "message": f"正在保存 {doc_id}..."})
        target_file = project_path.parent / doc_id
        if target_file.is_file():
            try:
                existing_text = target_file.read_text(encoding="utf-8", errors="ignore")
                if existing_text.strip() and existing_text != content:
                    backup_dir = project_path.parent / ".backups"
                    backup_dir.mkdir(parents=True, exist_ok=True)
                    ts = time.strftime("%Y%m%d_%H%M%S")
                    _atomic_write_text(backup_dir / f"{doc_id}.latest.bak", existing_text)
                    _atomic_write_text(backup_dir / f"{doc_id}.{ts}.bak", existing_text)
                    old_baks = sorted(
                        (p for p in backup_dir.glob(f"{doc_id}.*.bak") if p.name != f"{doc_id}.latest.bak"),
                        key=lambda p: p.stat().st_mtime,
                        reverse=True,
                    )
                    for stale in old_baks[10:]:
                        stale.unlink(missing_ok=True)
            except Exception:
                pass
        _atomic_write_text(target_file, content)
        out_proj_dir = (Path(sc.STUDIO_OUTPUT_DIR) / project_id).resolve()
        if out_proj_dir != project_path.parent.resolve() and out_proj_dir.is_dir():
            try:
                _atomic_write_text(out_proj_dir / doc_id, content)
            except Exception:
                pass
        synced_docs: list[str] = []
        if doc_id == "project.json" and parsed_project is not None and (parsed_project.get("sequences") or parsed_project.get("image_assets")):
            sb_path = project_path.parent / "02_storyboard_prompts.md"
            sb_existing = sb_path.read_text(encoding="utf-8", errors="replace") if sb_path.is_file() else ""
            if (not sb_existing.strip()) or ("待闸门 ① 剧本确认后生成" in sb_existing) or ("由 `project.json` 自动同步编译" in sb_existing):
                sb_md = _render_storyboard_prompts_md(parsed_project, project_id)
                _atomic_write_text(sb_path, sb_md)
                if out_proj_dir != project_path.parent.resolve() and out_proj_dir.is_dir():
                    try:
                        _atomic_write_text(out_proj_dir / "02_storyboard_prompts.md", sb_md)
                    except Exception:
                        pass
                synced_docs.append("02_storyboard_prompts.md")
        summary_msg = f"已保存 {doc_id}（{len(content)} 字符）"
        if synced_docs:
            summary_msg += f"，并自动同步生成 {'、'.join(synced_docs)}"
        _emit_event(
            {
                "event": "result",
                "action": action,
                "project_id": project_id,
                "ok": True,
                "exit_code": 0,
                "summary": summary_msg,
                "synced_documents": synced_docs,
                "refresh_manifest": True,
            }
        )
        return 0
    base_cmd = [
        str(sc.PYTHON_EXE),
        "-X",
        "utf8",
        str(SCRIPTS_DIR / "run_project.py"),
        "--project",
        str(project_path),
        "--host",
        host,
        "--port",
        str(port),
    ]

    cmd_queue: list[list[str]] = []
    if action == "approve_gate":
        spec_check = _load_json(project_path)
        manifest_path = project_path.parent / "render_manifest.json"
        manifest_check = _load_json(manifest_path)
        prog_check = _inspect_project_progress(spec_check, manifest_check, project_path.parent)
        target_gate = _stage_id(params.get("stage") or prog_check["current"])
        _, acts = _compute_workflow_gates(prog_check, target_gate)
        gate_act = acts.get("approve_gate")
        if gate_act and not gate_act.get("enabled"):
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": str(gate_act.get("reason") or "当前阶段尚未满足放行条件")})
            return 2
        approvals = manifest_check.setdefault("gate_approvals", {})
        approvals[target_gate] = {
            "approved_at": datetime.now(timezone.utc).isoformat(),
            "status": prog_check["statuses"].get(target_gate, "completed"),
        }
        _atomic_write_text(manifest_path, json.dumps(manifest_check, ensure_ascii=False, indent=2) + "\n")
        _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": True, "exit_code": 0, "summary": f"已确认闸口 {target_gate}", "refresh_manifest": True})
        return 0
    if action == "validate_project":
        cmd = [*base_cmd, "--dry-run"]
        cmd_queue.append(cmd)
    elif action == "generate_storyboard":
        if not _require_comfy_online(host, port, action, project_id, "生成黑白分镜宫格"):
            return 2
        cmd = [*base_cmd, "--storyboard-only"]
        if params.get("only"):
            cmd.extend(["--only", str(params["only"])])
        if params.get("reuse_existing_images"):
            cmd.append("--reuse-existing-images")
        cmd_queue.append(cmd)
    elif action == "generate_images":
        if not _require_comfy_online(host, port, action, project_id, "批量生成定妆锚点图"):
            return 2
        cmd = [*base_cmd, "--images-only"]
        spec_for_img = _load_json(project_path)
        default_backend = str(((spec_for_img.get("defaults") or {}).get("image_backend")) or "moss").strip().lower()
        req_backend = str(params.get("image_backend") or "").strip().lower()
        if req_backend:
            cmd.extend(["--image-backend", req_backend])
        effective_backend = req_backend or default_backend or "moss"
        if effective_backend == "krea2":
            if params.get("krea2_mode"):
                cmd.extend(["--krea2-mode", str(params["krea2_mode"])])
            req_style = str(params.get("krea2_style") or params.get("image_style") or "").strip()
            req_lora = str(params.get("krea2_lora") or params.get("lora_preset") or "").strip()
        elif effective_backend == "qwen21":
            if params.get("image_res"):
                cmd.extend(["--image-res", str(params["image_res"])])
            req_style = str(params.get("qwen21_style") or params.get("image_style") or "").strip()
            req_lora = str(params.get("lora_preset") or "").strip()
        else:
            if params.get("image_res"):
                cmd.extend(["--image-res", str(params["image_res"])])
            elif not req_backend and params.get("krea2_mode"):
                cmd.extend(["--krea2-mode", str(params["krea2_mode"])])
            req_style = str(params.get("moss_style") or params.get("image_style") or "").strip()
            req_lora = str(params.get("moss_lora") or params.get("lora_preset") or "").strip()
        if req_style:
            cmd.extend(["--image-style", req_style])
        if req_lora and req_lora.lower() != "none":
            cmd.extend(["--lora-preset", req_lora])
        if params.get("only"):
            cmd.extend(["--only", str(params["only"])])
        if params.get("reuse_existing_images"):
            cmd.append("--reuse-existing-images")
        cmd_queue.append(cmd)
    elif action == "repair_image_zit":
        target = str(params.get("repair_image") or "")
        if not target:
            _emit_event({"event": "result", "ok": False, "exit_code": 2, "summary": "缺少 repair_image 文件名"})
            return 2
        if not _require_comfy_online(host, port, action, project_id, "ZIT 局部修图"):
            return 2
        cmd = [*base_cmd, "--repair-image", target]
        if params.get("bbox"):
            cmd.extend(["--bbox", str(params["bbox"])])
        if params.get("mask"):
            cmd.extend(["--mask", str(params["mask"])])
        if params.get("repair_prompt"):
            cmd.extend(["--repair-prompt", str(params["repair_prompt"])])
        if params.get("denoise") is not None:
            cmd.extend(["--denoise", str(params["denoise"])])
        cmd_queue.append(cmd)
    elif action == "audition_voices":
        if not _require_comfy_online(host, port, action, project_id, "生成试音池"):
            return 2
        cmd = [*base_cmd, "--voices-only", "--audition-takes", str(params.get("audition_takes", 3))]
        if params.get("only"):
            cmd.extend(["--only", str(params["only"])])
        cmd_queue.append(cmd)
    elif action == "select_voice_take":
        sel = str(params.get("select_take") or "")
        if not sel and params.get("voice_id") and params.get("take"):
            sel = f"{params['voice_id']}={params['take']}"
        if not sel:
            _emit_event({"event": "result", "ok": False, "exit_code": 2, "summary": "缺少 select_take 参数（如 char_hero=B）"})
            return 2
        cmd = [*base_cmd, "--select-take", sel]
        if params.get("archive_voice"):
            cmd.extend(["--archive-voice", str(params["archive_voice"])])
        cmd_queue.append(cmd)
    elif action == "archive_voice":
        arch = str(params.get("archive_voice") or "")
        if not arch:
            _emit_event({"event": "result", "ok": False, "exit_code": 2, "summary": "缺少 archive_voice 参数（如 char_hero:边关老将）"})
            return 2
        cmd_queue.append([*base_cmd, "--archive-voice", arch])
    elif action == "synth_audio":
        spec_check = _load_json(project_path)
        manifest_check = _load_json(project_path.parent / "render_manifest.json")
        prog_check = _inspect_project_progress(spec_check, manifest_check, project_path.parent)
        if not prog_check["all_voices_locked"]:
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": "请先在第四步完成「生成试音池 (A/B/C)」并拍板选定主轨，再执行预合成旁白与台词 WAV"})
            return 2
        if not _require_comfy_online(host, port, action, project_id, "预合成旁白与台词 WAV"):
            return 2
        cmd = [*base_cmd, "--audio-only"]
        if params.get("only"):
            cmd.extend(["--only", str(params["only"])])
        if params.get("resume", True) and not params.get("only"):
            cmd.append("--resume")
        cmd_queue.append(cmd)
    elif action == "render_videos":
        spec_check = _load_json(project_path)
        manifest_check = _load_json(project_path.parent / "render_manifest.json")
        prog_check = _inspect_project_progress(spec_check, manifest_check, project_path.parent)
        only_raw = str(params.get("only") or "").strip()
        if not only_raw and prog_check["statuses"]["gate4_voice_audio"] != "completed":
            gates_check, _ = _compute_workflow_gates(prog_check, "gate5_video_render")
            reason = gates_check["gate5_video_render"]["reason"] or "请先完成第四步试音选角与配音预合成"
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": reason})
            return 2
        if only_raw and not prog_check["all_images_ready"]:
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": "请先完成第三步定妆锚点图生成后再单镜重渲"})
            return 2
        if not _require_comfy_online(host, port, action, project_id, "批量渲染 H3 分镜视频"):
            return 2
        cmd = [*base_cmd, "--videos-only", "--free-between-sequences"]
        if params.get("megapixels") is not None:
            cmd.extend(["--megapixels", str(params["megapixels"])])
        if params.get("only"):
            cmd.extend(["--only", str(params["only"])])
        elif params.get("resume", True):
            cmd.append("--resume")
        cmd_queue.append(cmd)
    elif action == "finish_master":
        spec_check = _load_json(project_path)
        manifest_check = _load_json(project_path.parent / "render_manifest.json")
        prog_check = _inspect_project_progress(spec_check, manifest_check, project_path.parent)
        if prog_check["statuses"]["gate5_video_render"] != "completed":
            gates_check, _ = _compute_workflow_gates(prog_check, "gate6_review_master")
            reason = gates_check["gate6_review_master"]["reason"] or "请先完成第五步全部分镜渲染且确认视频时长与配音一致"
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": reason})
            return 2

        # Also accept finish_mode for clients predating the two-part delivery selection
        delivery_mode = str(params.get("delivery_mode") or "").strip().lower()
        upscale_preset = str(params.get("upscale_preset") or "").strip().lower()
        finish_mode = str(params.get("finish_mode") or "").strip().lower()
        if not delivery_mode:
            delivery_mode = "ffmpeg_master"
        if not upscale_preset:
            if finish_mode == "seedvr2_2k_master":
                upscale_preset = "2k"
            elif finish_mode == "direct_master":
                upscale_preset = "none"
            else:
                upscale_preset = "1080p"

        if delivery_mode not in ("ffmpeg_master", "jianying_draft"):
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": f"不支持的交付模式 delivery_mode='{delivery_mode}'"})
            return 2
        if upscale_preset not in ("1080p", "2k", "none"):
            _emit_event({"event": "result", "action": action, "project_id": project_id, "ok": False, "exit_code": 2, "summary": f"不支持的放大预设 upscale_preset='{upscale_preset}'"})
            return 2

        bgm = str(params.get("bgm_path") or "").strip()
        subtitle_style = str(params.get("subtitle_style") or "cinema").strip().lower()
        if subtitle_style not in ("cinema", "douyin"):
            subtitle_style = "cinema"
        transition = str(params.get("transition") or "none").strip().lower()
        if transition not in ("none", "fade", "fadeblack"):
            transition = "none"
        burn_subtitles = bool(params.get("burn_subtitles", False))

        if upscale_preset in ("1080p", "2k"):
            if not _require_comfy_online(host, port, action, project_id, "SeedVR2 视频超分"):
                return 2
            cmd_queue.append([*base_cmd, "--upscale-only", "--resume", "--seedvr2-preset", upscale_preset])

        if delivery_mode == "jianying_draft":
            deliver_cmd = [*base_cmd, "--export-jianying", "--subtitle-style", subtitle_style]
            if upscale_preset == "none":
                deliver_cmd.append("--use-raw")
            if bgm:
                deliver_cmd.extend(["--bgm", bgm])
            cmd_queue.append(deliver_cmd)
        else:
            asm_cmd = [*base_cmd, "--assemble-only", "--subtitle-style", subtitle_style, "--transition", transition]
            if upscale_preset == "none":
                asm_cmd.append("--use-raw")
            if burn_subtitles:
                asm_cmd.append("--burn-subtitles")
            if bgm:
                asm_cmd.extend(["--bgm", bgm])
            cmd_queue.append(asm_cmd)
    else:
        _emit_event({"event": "result", "ok": False, "exit_code": 2, "summary": f"未知动作: {action}"})
        return 2

    t0 = time.time()
    _emit_event({"event": "start", "action": action, "project_id": project_id, "message": f"开始执行 {action}..."})
    final_rc = 0
    for idx, cmd in enumerate(cmd_queue, start=1):
        if len(cmd_queue) > 1:
            _emit_event({"event": "progress", "action": action, "project_id": project_id, "percent": int((idx - 1) * 100 / len(cmd_queue)), "message": f"阶段 {idx}/{len(cmd_queue)}"})
        rc = _stream_subprocess(cmd, action, project_id)
        if rc != 0:
            final_rc = rc
            break

    elapsed = round(time.time() - t0, 1)
    _emit_event(
        {
            "event": "result",
            "action": action,
            "project_id": project_id,
            "ok": final_rc == 0,
            "exit_code": final_rc,
            "elapsed_sec": elapsed,
            "summary": f"{action} 执行完成 ({elapsed}s)" if final_rc == 0 else f"{action} 退出码 {final_rc}",
            "refresh_manifest": True,
        }
    )
    return final_rc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Studio Plugin Contract v1.0 adapter for ai-film-studio")
    parser.add_argument("--comfy-url", default="", help="Override ComfyUI HTTP endpoint, e.g. http://127.0.0.1:8188")
    parser.add_argument("--comfy-root", default="", help="Override ComfyUI portable root directory")
    parser.add_argument("--workspace-dir", default="", help="Override h3_projects workspace directory")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("preflight", help="Check local/remote ComfyUI, Python, FFmpeg, and model weights")
    sub.add_parser("capabilities", help="Return plugin visual capabilities and options")
    sub.add_parser("projects", help="List projects in workspace")

    p_val = sub.add_parser("validate", help="Run read-only project Linter (0A-0I)")
    p_val.add_argument("--project", required=True, help="Project ID or path to project.json")
    p_val.add_argument("--tts-engine", help=argparse.SUPPRESS)  # Ignored; older ST clients may still pass it.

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
        if args.command == "run":
            _emit_event({"event": "result", "action": getattr(args, "action", ""), "ok": False, "exit_code": 2, "summary": str(exc)})
        else:
            _emit_json({"contract_version": "1.0.0", "plugin_id": "ai-film-studio", "ok": False, "error": str(exc)})
        return 2
    except Exception as exc:
        if args.command == "run":
            _emit_event({"event": "result", "action": getattr(args, "action", ""), "ok": False, "exit_code": 1, "summary": str(exc)})
        else:
            _emit_json({"contract_version": "1.0.0", "plugin_id": "ai-film-studio", "ok": False, "error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
