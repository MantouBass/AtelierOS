#!/usr/bin/env python3
"""Multi-sequence long-film orchestrator for Stage 3-7 (supports 5-minute+ films).

Handles:
- Mixed standalone single-shot clips (e.g. A=8s, B=12s, C=5s, latent_continue=False)
  AND latent-continued multi-segment blocks (e.g. D+E+F+G = 4x5s, latent_continue=True)
- Pluggable upstream T2I anchor image generation (--images-only / --only)
- Strict pre-flight validation (models, media tags, no-Hybrid check, segment <= 8 limit)
- Per-sequence checkpointing in render_manifest.json with --resume, --status & forced --only re-renders
- Split Stage 7 workflow: Stage 7.1 renders individual sequence clips (megapixels=1.0, no RTX VSR) without master MP4 assembly, Stage 7.2 lets user review/modify any sequence (--only) and then choose [1] TE-Speed-SeedVR2 upscale (--upscale-only) / [2] direct assemble (--assemble-only) / [3] end, and after SeedVR2 upscale choose [1] assemble (--assemble-only) / [2] end
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from run_h3_8shot import (
    STUDIO_BG_PATTERNS,
    compile_api_prompt,
    estimate_timeline,
    export_ui_workflow,
    lint_project_cinematography,
    normalize_and_validate,
    submit_and_watch_return_files,
)
from run_seedvr2_upscale import (
    SEEDVR2_PRESETS,
    compile_seedvr2_video_prompt,
    normalize_seedvr2_config,
    submit_seedvr2_and_watch,
    validate_seedvr2_models,
)
from image_backends import DEFAULT_BACKEND, IMAGE_RESOLUTION_PRESETS, KREA2_MODES
from run_t2i import (
    _PANEL_ETHNICITY_RE,
    _extract_storyboard_context,
    execute_image_jobs,
    execute_zit_repair,
    free_comfy_vram,
    prepare_image_jobs,
)
from run_tts_audio import (
    ACOUSTIC_SPACE_PRESETS,
    DEFAULT_LEAD_IN_SEC,
    DEFAULT_TAIL_PAD_SEC,
    H3_MAX_GRID_SECONDS,
    SUPPORTED_TTS_ENGINES,
    analyze_master_audio_qa,
    apply_master_bgm_mix,
    apply_narration_calibration,
    archive_voice_to_cast_library,
    execute_narration_jobs,
    execute_voice_jobs,
    mix_sequence_clip_audio,
    prepare_narration_jobs,
    prepare_voice_jobs,
    probe_audio_duration,
    select_voice_take,
)
from studio_config import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    FFMPEG_EXE,
    FFPROBE_EXE,
    INPUT_DIR,
    OUTPUT_DIR,
    STUDIO_OUTPUT_DIR,
    STUDIO_SUBDIRS,
    resolve_bgm_path,
    resolve_user_path,
    studio_output_path,
    studio_output_prefix,
)
from subtitle_and_jianying import (
    VALID_SUBTITLE_STYLES,
    VALID_TRANSITIONS,
    assemble_clips_with_transitions,
    build_timeline_subtitles,
    burn_ass_subtitles,
    export_jianying_delivery_package,
    probe_media_info,
    write_ass,
    write_delivery_readme,
    write_srt,
)


def resolve_sequence_id(seq: dict, seq_index: int) -> str:
    return str(seq.get("id") or f"seq_{seq_index:02d}").strip()


def _merge_sequence_spec(project: dict, seq: dict, seq_index: int) -> dict:
    defaults = copy.deepcopy(project.get("defaults") or {})
    project_id = str(project.get("project_id") or project.get("title") or "H3_Project").strip()
    seq_id = resolve_sequence_id(seq, seq_index)
    segments = seq.get("segments") or []

    mode = str(seq.get("mode") or "").strip().lower()
    if not mode:
        mode = "continuous" if len(segments) > 1 else "standalone"
    if mode not in {"standalone", "continuous"}:
        raise ValueError(f"Sequence '{seq_id}' has invalid mode '{mode}'. Use 'standalone' or 'continuous'.")
    if mode == "standalone" and len(segments) != 1:
        raise ValueError(
            f"Standalone sequence '{seq_id}' must contain exactly 1 segment (got {len(segments)}). "
            "Set mode='continuous' for 2-8 latent-continued segments, or split into separate sequences."
        )
    if mode == "continuous" and not (1 <= len(segments) <= 8):
        raise ValueError(
            f"Continuous sequence '{seq_id}' has {len(segments)} segments, exceeding LanxiH3LongVideo's "
            "8-segment limit. Split into multiple continuous sequences (each <= 8 segments)."
        )

    merged = dict(defaults)
    for k, v in seq.items():
        if k not in ("id", "mode", "title", "notes", "segments"):
            merged[k] = copy.deepcopy(v)

    merged["title"] = f"{project_id}_{seq_id}"
    merged["output_prefix"] = studio_output_prefix(project_id, "03_clips_raw", f"{project_id}_{seq_id}")
    merged["segments"] = copy.deepcopy(segments)
    merged["range"] = {"start": 1, "end": len(segments)}

    if mode == "standalone":
        merged["latent_continue"] = False
        merged["use_latent_cache"] = False
        merged.setdefault("context_noise", 0.0)
    else:
        merged["latent_continue"] = bool(seq.get("latent_continue", True))
        merged["use_latent_cache"] = bool(seq.get("use_latent_cache", False))
        merged.setdefault("context_noise", 0.08)
        merged.setdefault("drift_anchor", 0.35)
        merged.setdefault("drift_lock", True)

    if "seed" not in seq:
        base_seed = int(defaults.get("seed", 2026112500))
        merged["seed"] = base_seed + seq_index * 100

    return merged


def estimate_tts_speech_budget(
    text: str,
    *,
    lead_in_sec: float = DEFAULT_LEAD_IN_SEC,
    tail_pad_sec: float = DEFAULT_TAIL_PAD_SEC,
) -> dict:
    """Estimate realistic & minimum-fast speech duration for external TTS narration/dialogue_tts.

    Anchored on VoxCPM2 48kHz Mandarin pacing:
    - Documentary / narrative calm pace: ~3.5 CJK chars/s + 0.20s internal major clause pauses + lead/tail
    - Fast crisp dialogue physical floor: ~4.2 CJK chars/s + lead_in + 0.50s minimal breathing
    """
    import re

    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    cjk_chars = len(re.findall(r"[\u4e00-\u9fff]", clean))
    en_words = len(re.findall(r"[A-Za-z0-9']+", clean))
    trimmed = clean.rstrip("。.!！?？…—–- ")
    internal_major_pauses = len(re.findall(r"[。\.!！?？…]+", trimmed))
    normal_speech_sec = cjk_chars / 3.5 + en_words / 2.3 + internal_major_pauses * 0.20
    normal_needed_sec = round(normal_speech_sec + float(lead_in_sec) + float(tail_pad_sec), 2)
    fast_speech_sec = cjk_chars / 4.2 + en_words / 2.6
    fast_min_sec = round(fast_speech_sec + float(lead_in_sec) + 0.50, 2)
    return {
        "cjk_chars": cjk_chars,
        "en_words": en_words,
        "internal_major_pauses": internal_major_pauses,
        "est_speech_sec": round(normal_speech_sec, 2),
        "est_needed_sec": normal_needed_sec,
        "min_fast_sec": fast_min_sec,
    }


def validate_project(
    project: dict,
    only_seq_ids: set[str] | None = None,
    skip_images: bool = False,
    reuse_existing_images: bool = False,
    strict_inputs: bool = False,
    project_dir: Path | None = None,
    tts_engine_override: str | None = None,
) -> dict:
    image_jobs, image_skipped = [], []
    voice_jobs, voice_skipped = [], []
    narration_jobs: list[dict] = []
    planned_inputs: set[str] = set()

    input_root = INPUT_DIR.resolve()
    asset_id_map: dict[str, str] = {}
    project_id = str(project.get("project_id") or project.get("title") or "AI_Film_Project").strip()
    storyboard_sheet_names: set[str] = set()
    if project.get("image_assets"):
        t2i_spec = {
            "project_id": str(project.get("project_id") or project.get("title") or "AI_Film_Project").strip(),
            "image_backend": (project.get("defaults") or {}).get("image_backend", DEFAULT_BACKEND),
            "image_resolution": (project.get("defaults") or {}).get("image_resolution", "1080p"),
            "krea2_mode": (project.get("defaults") or {}).get("krea2_mode", "two_pass"),
            "aspect": (project.get("defaults") or {}).get("aspect", "16:9"),
            "image_assets": project["image_assets"],
        }
        sb_assets = [
            a for a in project["image_assets"]
            if isinstance(a, dict) and str(a.get("category") or "").strip().lower() == "storyboard"
        ]
        sb_multi_page = len(sb_assets) > 1
        for raw_a in project["image_assets"]:
            if not isinstance(raw_a, dict):
                continue
            aid = str(raw_a.get("id") or "").strip()
            asave = str(raw_a.get("save_as") or (f"{aid}.png" if aid else "")).strip()
            if asave and not Path(asave).suffix:
                asave = f"{asave}.png"
            if asave and (
                asave in {".", ".."}
                or Path(asave).anchor
                or ".." in Path(asave).parts
                or ":" in asave
                or not (INPUT_DIR / asave).resolve().is_relative_to(input_root)
            ):
                raise ValueError(f"Invalid image asset save_as {asave!r}: path must stay inside ComfyUI/input/.")
            if aid and asave:
                asset_id_map[aid] = asave
                asset_id_map[Path(asave).stem] = asave
            if str(raw_a.get("category") or "").strip().lower() == "storyboard":
                if asave:
                    storyboard_sheet_names.add(asave)
                if not strict_inputs and not skip_images and asave:
                    panels_val = raw_a.get("panels")
                    expected_n = len(panels_val) if isinstance(panels_val, list) else int(raw_a.get("panel_count") or 0)
                    crop_prefix = f"{Path(asave).stem}_shot" if sb_multi_page else "shot"
                    for c_idx in range(1, expected_n + 1):
                        planned_inputs.add(f"storyboard/{crop_prefix}_{c_idx:02d}.png")
        if not skip_images:
            image_jobs, image_skipped = prepare_image_jobs(
                t2i_spec, reuse_existing=reuse_existing_images, base_dir=project_dir
            )
            planned_inputs |= {j["save_as"] for j in image_jobs} | set(image_skipped)
            for j in image_jobs:
                jid = str(j.get("id") or "").strip()
                jsave = str(j.get("save_as") or "").strip()
                if jid and jsave:
                    asset_id_map[jid] = jsave
                    asset_id_map[Path(jsave).stem] = jsave

    if project.get("voice_assets") and project_dir is not None:
        voice_jobs, voice_skipped = prepare_voice_jobs(
            project, project_dir, reuse_existing=True, tts_engine_override=tts_engine_override
        )
        if not strict_inputs:
            planned_inputs |= {j["save_as"] for j in voice_jobs} | set(voice_skipped)

    if project_dir is not None:
        narration_jobs = prepare_narration_jobs(
            project,
            project_dir,
            only_seq_ids=only_seq_ids,
            strict_voice_files=False,
            tts_engine_override=tts_engine_override,
        )
        if not strict_inputs:
            for nj in narration_jobs:
                if nj.get("track_kind") == "dialogue_tts" and nj.get("drive_input_name"):
                    planned_inputs.add(str(nj["drive_input_name"]))

    raw_sequences = project.get("sequences") or []
    if not isinstance(raw_sequences, list) or not raw_sequences:
        raise ValueError("project['sequences'] must be a non-empty list of sequence dicts.")

    validated_seqs = []
    all_warnings: list[str] = []
    speech_budget_errors: list[str] = []
    seen_ids: set[str] = set()
    grand_frames = 0
    total_spoken_cjk = 0
    total_spoken_en = 0
    total_est_speech_sec = 0.0
    total_est_with_breathing_sec = 0.0
    narration_by_seq = {str(nj.get("seq_id") or ""): nj for nj in narration_jobs}

    # Lint image_assets: studio/solid backdrops are intentional for 'prop' (1:1 contrasting solid bg)
    # and 'character' (16:9 4-view turnaround sheets), but warn if a single-portrait scene/hero shot uses plain studio bg.
    import re
    for asset in project.get("image_assets") or []:
        if not isinstance(asset, dict):
            continue
        cat = str(asset.get("category") or "").strip().lower()
        if cat in ("prop", "character", "vehicle", "creature", "creature_sheet", "storyboard"):
            continue
        aprompt = str(asset.get("prompt") or "")
        asave = str(asset.get("save_as") or asset.get("id") or "asset")
        for pat in STUDIO_BG_PATTERNS:
            m = re.search(pat, aprompt, re.IGNORECASE)
            if m:
                all_warnings.append(
                    f"[T2I:{asave}] Non-prop/non-turnaround asset contains studio backdrop '{m.group(0)}'. "
                    "Set category='character' (for 16:9 4-view turnaround) or category='prop' (for 1:1 contrasting solid bg), "
                    "or use natural in-scene lighting for scene/keyframe anchors."
                )
                break

    if project.get("image_assets"):
        raw_img_assets = project["image_assets"]
        sb_list = [
            a for a in raw_img_assets
            if isinstance(a, dict) and str(a.get("category") or "").strip().lower() == "storyboard"
        ]
        if sb_list:
            sb_ctx = _extract_storyboard_context(raw_img_assets, project)
            if sb_ctx.get("region_kind") in {"east_asian_chinese", "japanese", "korean"}:
                missing_panels: list[str] = []
                for sb in sb_list:
                    for p_idx, p in enumerate(sb.get("panels") or [], 1):
                        if not isinstance(p, dict):
                            continue
                        vis = str(p.get("visual") or "").strip() or str(p.get("prompt") or "").strip()
                        if not _PANEL_ETHNICITY_RE.search(vis):
                            missing_panels.append(str(p.get("seq_id") or f"{sb.get('id') or 'sb'}[{p_idx}]"))
                if missing_panels:
                    all_warnings.append(
                        f"[0K-6] Storyboard panel(s) {', '.join(missing_panels)} omit explicit regional/ethnicity cues "
                        f"while project context is '{sb_ctx['region_kind']}'. run_t2i.py will auto-inject '{sb_ctx['panel_prefix'].strip()}' "
                        "and cast/setting references, and adding explicit ethnicity/wardrobe cues per panel further reduces drift."
                    )

    for idx, seq in enumerate(raw_sequences, 1):
        seq_id = resolve_sequence_id(seq, idx)
        if seq_id in seen_ids:
            raise ValueError(f"Duplicate sequence id '{seq_id}'.")
        seen_ids.add(seq_id)

        if only_seq_ids and seq_id not in only_seq_ids:
            continue

        seq_spec = _merge_sequence_spec(project, seq, idx)
        for seg in seq_spec.get("segments") or []:
            if not isinstance(seg, dict):
                continue
            if asset_id_map:
                for fk in ("first_frame", "last_frame"):
                    val = seg.get(fk)
                    if isinstance(val, str) and val.strip() in asset_id_map:
                        seg[fk] = asset_id_map[val.strip()]
            if isinstance(seg.get("images"), list):
                resolved_imgs = []
                for v in seg["images"]:
                    rv = asset_id_map[v.strip()] if (asset_id_map and isinstance(v, str) and v.strip() in asset_id_map) else v
                    if isinstance(rv, str):
                        norm_v = rv.strip().replace("\\", "/")
                        if norm_v.startswith("storyboard/"):
                            norm_path = Path(norm_v)
                            if (
                                norm_path.anchor
                                or ".." in norm_path.parts
                                or ":" in norm_v
                                or not (INPUT_DIR / norm_v).resolve().is_relative_to(input_root)
                            ):
                                raise ValueError(f"Invalid storyboard crop path {rv!r}: must stay inside ComfyUI/input/storyboard/.")
                            dst_crop = (INPUT_DIR / norm_v).resolve()
                            if strict_inputs or not dst_crop.is_file():
                                out_roots = [studio_output_path(project_id, "01_images")]
                                if project_dir is not None:
                                    out_roots.insert(0, project_dir / "01_images")
                                for root in out_roots:
                                    cand = (root / norm_v).resolve()
                                    if cand.is_relative_to(root.resolve()) and cand.is_file():
                                        if strict_inputs:
                                            if cand != dst_crop:
                                                dst_crop.parent.mkdir(parents=True, exist_ok=True)
                                                shutil.copy2(cand, dst_crop)
                                        else:
                                            planned_inputs.add(norm_v)
                                        break
                            rv = norm_v
                    resolved_imgs.append(rv)
                seg["images"] = resolved_imgs
        mode = str(seq.get("mode") or ("continuous" if len(seq_spec["segments"]) > 1 else "standalone"))
        cfg, warnings = normalize_and_validate(
            seq_spec,
            planned_inputs=None if strict_inputs else planned_inputs,
            storyboard_sheet_names=storyboard_sheet_names,
        )
        for seg_i, seg in enumerate(cfg["segments"], 1):
            if seg["duration"] > 15:
                warnings.append(
                    f"Sequence '{seq_id}' seg {seg_i} duration={seg['duration']}s exceeds H3's "
                    "4-15s sweet spot; consider splitting into a continuous sequence."
                )

        timeline = estimate_timeline(cfg)
        grand_frames += timeline["total_frames"]

        # 0E-TTS: Speech-rate & single-shot word-count ceiling guard for external narration / dialogue_tts
        seq_speech_meta: dict | None = None
        nj = narration_by_seq.get(seq_id)
        if nj and str(nj.get("text") or "").strip():
            lead_in = float(DEFAULT_LEAD_IN_SEC if nj.get("lead_in_sec") is None else nj["lead_in_sec"])
            tail_pad = float(DEFAULT_TAIL_PAD_SEC if nj.get("tail_pad_sec") is None else nj["tail_pad_sec"])
            sb = estimate_tts_speech_budget(str(nj["text"]), lead_in_sec=lead_in, tail_pad_sec=tail_pad)
            seq_speech_meta = sb
            measured_wav = Path(str(nj.get("output_wav") or ""))
            actual_audio_sec = probe_audio_duration(measured_wav) if measured_wav.is_file() else 0.0
            if sb["cjk_chars"] > 0 or sb["en_words"] > 0 or actual_audio_sec > 0.0:
                total_spoken_cjk += sb["cjk_chars"]
                total_spoken_en += sb["en_words"]
                total_est_speech_sec += sb["est_speech_sec"]
                total_est_with_breathing_sec += sb["est_needed_sec"]
                seq_grid_sec = float(timeline["total_seconds"])
                seg_count = len(cfg["segments"])
                track_label = str(nj.get("track_kind") or "narration")
                if actual_audio_sec > 0.0:
                    actual_min_sec = round(actual_audio_sec + lead_in, 2)
                    if seg_count == 1 and actual_min_sec > H3_MAX_GRID_SECONDS + 0.05:
                        speech_budget_errors.append(
                            f"[0E-TTS] [{seq_id}] standalone measured {track_label} ({actual_audio_sec:.2f}s + "
                            f"lead_in {lead_in:.2f}s = {actual_min_sec:.2f}s) exceeds H3's 15s single-shot ceiling "
                            f"({H3_MAX_GRID_SECONDS:.2f}s grid)! Split into 2+ standalone shots or switch to mode='continuous'."
                        )
                    elif seq_grid_sec + 0.05 < actual_min_sec:
                        speech_budget_errors.append(
                            f"[0E-TTS] [{seq_id}] planned duration ({seq_grid_sec:.2f}s H3 grid) is shorter than "
                            f"measured {track_label} ({actual_audio_sec:.2f}s + lead_in {lead_in:.2f}s = {actual_min_sec:.2f}s)! "
                            "Re-calibrate via --audio-only or increase sequence duration."
                        )
                elif seg_count == 1 and (sb["cjk_chars"] > 45 or sb["est_needed_sec"] > H3_MAX_GRID_SECONDS):
                    speech_budget_errors.append(
                        f"[0E-TTS] [{seq_id}] standalone single-shot {track_label} has {sb['cjk_chars']} CJK chars"
                        + (f" + {sb['en_words']} EN words" if sb["en_words"] else "")
                        + f" (est. {sb['est_needed_sec']:.1f}s incl. lead-in/tail at ~3.5 chars/s), "
                        f"exceeding H3's 15s single-shot ceiling ({H3_MAX_GRID_SECONDS:.2f}s grid)! "
                        "Split into 2+ standalone shots (each <= 38–42 CJK chars) or switch to mode='continuous' (2+ segments)."
                    )
                elif seq_grid_sec < sb["min_fast_sec"]:
                    rec_sec = int(-(-sb["est_needed_sec"] // 1))
                    speech_budget_errors.append(
                        f"[0E-TTS] [{seq_id}] planned duration ({seq_grid_sec:.2f}s H3 grid) severely underestimates "
                        f"{track_label} text ({sb['cjk_chars']} CJK chars"
                        + (f" + {sb['en_words']} EN words" if sb["en_words"] else "")
                        + f" -> est. {sb['est_needed_sec']:.1f}s normal / {sb['min_fast_sec']:.1f}s min)! "
                        f"Increase duration to >= {min(15, rec_sec)}s or split into multiple shots so runtime is accurate."
                    )
                else:
                    if seg_count == 1 and sb["cjk_chars"] > 42:
                        warnings.append(
                            f"[0E-TTS] standalone {track_label} has {sb['cjk_chars']} CJK chars "
                            f"(est. {sb['est_needed_sec']:.1f}s), very close to H3's 15.08s single-shot ceiling; "
                            "splitting into 2 shots (<= 38 chars each) is recommended for natural pacing."
                        )
                    if seq_grid_sec < sb["est_needed_sec"] - 1.2:
                        rec_sec = min(15, int(-(-sb["est_needed_sec"] // 1)))
                        warnings.append(
                            f"[0E-TTS] planned {seq_grid_sec:.2f}s is slightly tight for {sb['cjk_chars']} CJK chars "
                            f"(documentary/narrative est. {sb['est_needed_sec']:.1f}s; recommend ~{rec_sec}s; "
                            "Stage 6.5 ffprobe will auto-calibrate within <=15s)."
                        )

        for w in warnings:
            all_warnings.append(f"[{seq_id}] {w}")

        validated_seqs.append({
            "id": seq_id,
            "mode": mode,
            "label": str(seq.get("title") or seq_id),
            "cfg": cfg,
            "timeline": timeline,
            "speech_budget": seq_speech_meta,
        })

    if speech_budget_errors:
        raise ValueError(
            "Speech-rate & duration budget validation failed:\n  - "
            + "\n  - ".join(speech_budget_errors)
        )

    all_warnings.extend(lint_project_cinematography(validated_seqs))
    for vj in voice_jobs:
        for vw in vj.get("warnings") or []:
            all_warnings.append(vw)

    return {
        "project_id": str(project.get("project_id") or project.get("title") or "H3_Project"),
        "image_jobs": image_jobs,
        "image_skipped": image_skipped,
        "voice_jobs": voice_jobs,
        "voice_skipped": voice_skipped,
        "narration_jobs": narration_jobs,
        "sequences": validated_seqs,
        "warnings": all_warnings,
        "total_frames": grand_frames,
        "total_seconds": round(grand_frames / 24.0, 2),
        "spoken_budget": {
            "total_cjk_chars": total_spoken_cjk,
            "total_en_words": total_spoken_en,
            "est_speech_seconds": round(total_est_speech_sec, 1),
            "est_total_with_breathing_seconds": round(total_est_with_breathing_sec, 1),
        },
    }


def _load_manifest(manifest_path: Path) -> dict:
    if manifest_path.is_file():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("manifest root must be a JSON object")
            data.setdefault("images", {})
            data.setdefault("storyboard", {})
            data.setdefault("voices", {})
            data.setdefault("narrations", {})
            data.setdefault("sequences", {})
            data.setdefault("master_video", None)
            return data
        except Exception as exc:
            print(f"WARNING: Failed to parse {manifest_path} ({exc}); starting with empty manifest state.", file=sys.stderr, flush=True)
    return {"images": {}, "storyboard": {}, "voices": {}, "narrations": {}, "sequences": {}, "master_video": None}


def _record_image_results(manifest: dict, jobs: list[dict], results: list[dict]) -> None:
    """Index rendered pages by save_as without replacing crops from skipped/reused pages."""
    pages = {j["save_as"] for j in jobs if j.get("category") == "storyboard"}
    for item in results:
        name = item["save_as"]
        manifest.setdefault("images", {})[name] = item
        if name in pages:
            manifest.setdefault("storyboard", {})[name] = {
                "output_path": item["output_path"],
                "sheet_path": item.get("storyboard_sheet"),
                "crops": item.get("storyboard_crops") or [],
            }


def _save_manifest(manifest_path: Path, data: dict) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = manifest_path.with_name(f"{manifest_path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, manifest_path)


def assemble_master_video(clip_paths: list[Path], output_path: Path) -> Path:
    if not clip_paths:
        raise ValueError("No clip paths provided for assembly.")
    for p in clip_paths:
        if not p.is_file():
            raise FileNotFoundError(f"Missing sequence clip for assembly: {p}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="h3_concat_") as tmp:
        list_file = Path(tmp) / "concat_list.txt"
        lines = []
        for p in clip_paths:
            escaped = str(p.resolve()).replace("'", "'\\''")
            lines.append(f"file '{escaped}'")
        list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        # Try lossless stream copy first (instant)
        cmd_copy = [
            str(FFMPEG_EXE),
            "-hide_banner", "-loglevel", "error", "-y",
            "-f", "concat", "-safe", "0", "-i", str(list_file),
            "-c", "copy", "-movflags", "+faststart",
            str(output_path),
        ]
        res = subprocess.run(cmd_copy, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.returncode == 0 and output_path.is_file() and output_path.stat().st_size > 0:
            return output_path

        # Fallback: clean re-encode to guarantee uniform audio/video sync
        cmd_reencode = [
            str(FFMPEG_EXE),
            "-hide_banner", "-loglevel", "error", "-y",
            "-f", "concat", "-safe", "0", "-i", str(list_file),
            "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-r", "24",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart",
            str(output_path),
        ]
        res2 = subprocess.run(cmd_reencode, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res2.returncode != 0:
            raise RuntimeError(f"FFmpeg assembly failed:\n{res2.stderr}")
    return output_path


def _is_audition_or_voice_master_wav(path: Path) -> bool:
    import re as _re

    lower_parts = [p.lower() for p in path.parts]
    if "voices" in lower_parts or "auditions" in lower_parts:
        return True
    if "narration" in lower_parts:
        return bool(_re.search(r"_take[abc]\.wav$", path.name.lower()))
    name = path.name.lower()
    return bool(_re.search(r"(?:^voice_|_take[abc]\.wav$|_narrator\.wav$)", name))


def assemble_with_dual_track_audio(
    project: dict,
    manifest: dict,
    project_dir: Path,
    seq_clips: list[tuple[str, Path]],
    output_path: Path,
    enable_audio_mix: bool = True,
    bgm_spec: str | None = None,
    bgm_gain_db: float | None = None,
    bgm_duck_ratio: float | None = None,
    bgm_fade_in: float | None = None,
    bgm_fade_out: float | None = None,
    bgm_loop: bool = True,
    allow_audio_truncation: bool = False,
    transition: str = "none",
    subtitle_style: str = "cinema",
    burn_subtitles: bool = False,
) -> tuple[Path, dict]:
    """Assemble final master MP4 with two-pass -16 LUFS loudnorm, optional external OST/BGM ducking & EBU R128 QA."""
    if not seq_clips:
        raise ValueError("No sequence clips provided for assembly.")

    seq_map = {
        resolve_sequence_id(s, idx): s
        for idx, s in enumerate(project.get("sequences") or [], 1)
        if isinstance(s, dict)
    }
    narr_manifest = manifest.get("narrations") or {}
    defaults_nar = (project.get("defaults") or {}).get("narration") or {}
    mix_cfg = (project.get("defaults") or {}).get("audio_mix") or {}
    target_lufs = float(mix_cfg.get("target_lufs", -16.0))
    target_tp = float(mix_cfg.get("target_tp", -1.5))
    target_lra = float(mix_cfg.get("target_lra", 11.0))

    raw_bgm = bgm_spec if bgm_spec is not None else mix_cfg.get("bgm")
    resolved_bgm: Path | None = None
    if enable_audio_mix and raw_bgm and str(raw_bgm).strip():
        resolved_bgm = resolve_bgm_path(str(raw_bgm).strip(), base_dir=project_dir)

    resolved_plan: list[tuple[str, Path, Path | None, float, str, Path | None, float | None]] = []
    any_narration = False
    any_worldize = False
    clip_by_sid = {sid: p for sid, p in seq_clips}
    lock_source_sids = {
        resolve_sequence_id(s, idx)
        for idx, s in enumerate(project.get("sequences") or [], 1)
        if isinstance(s, dict)
        and (str(s.get("audio_mode") or "").lower() == "lock_source" or isinstance(s.get("dialogue_tts"), dict))
    }

    for pos, (sid, clip_path) in enumerate(seq_clips):
        seq_obj = seq_map.get(sid) or {}
        nar_wav: Path | None = None
        lead_in = float(defaults_nar.get("lead_in_sec", DEFAULT_LEAD_IN_SEC))
        seq_nar = seq_obj.get("narration")
        expects_external_nar = (
            isinstance(seq_nar, dict)
            and bool(str(seq_nar.get("text") or "").strip())
            and not isinstance(seq_obj.get("dialogue_tts"), dict)
        )
        if enable_audio_mix and expects_external_nar:
            m_entry = narr_manifest.get(sid) or {}
            cand = m_entry.get("output_wav") if m_entry.get("track_kind") != "dialogue_tts" else None
            if cand and Path(cand).is_file():
                nar_wav = Path(cand)
                lead_in = float(m_entry.get("lead_in_sec", lead_in))
            else:
                fallback = project_dir / "audio" / "narration" / f"{sid}.wav"
                if fallback.is_file():
                    nar_wav = fallback
                    lead_in = float(seq_nar.get("lead_in_sec", lead_in))
            if nar_wav is None:
                raise FileNotFoundError(
                    f"Sequence '{sid}' declares narration text in project.json, but its pre-synthesized WAV is missing. "
                    "Run --audio-only first so narration is never silently dropped from the master video."
                )
        if nar_wav is not None:
            if _is_audition_or_voice_master_wav(nar_wav):
                raise ValueError(
                    f"Refusing to mix Stage 4 casting audition/voice-master WAV '{nar_wav}' into master sequence '{sid}'. "
                    "Only pre-synthesized narration tracks under audio/narration/ may be mixed into the final master."
                )
            any_narration = True

        # Layer 4 ADR Physical Worldizing for lock_source / dialogue shots
        space_key = "none"
        bed_clip: Path | None = None
        bed_db: float | None = None
        if enable_audio_mix and nar_wav is None:
            raw_space = seq_obj.get("acoustic_space")
            if not raw_space and sid in lock_source_sids:
                raw_space = mix_cfg.get("default_dialogue_acoustic_space", "none")
            space_key = str(raw_space or "none").strip().lower()
            if space_key not in ACOUSTIC_SPACE_PRESETS:
                space_key = "none"
            if space_key != "none":
                any_worldize = True
                if seq_obj.get("ambience_bed_db") is not None:
                    bed_db = float(seq_obj["ambience_bed_db"])
                explicit_src = str(seq_obj.get("ambience_source_seq") or "").strip()
                if explicit_src and explicit_src in clip_by_sid:
                    bed_clip = clip_by_sid[explicit_src]
                else:
                    # Auto-borrow room-tone ambience from nearest non-lock_source H3 clip in the sequence list
                    best_dist = 999
                    for cand_pos, (cand_sid, cand_path) in enumerate(seq_clips):
                        if cand_sid == sid or cand_sid in lock_source_sids:
                            continue
                        d = abs(cand_pos - pos)
                        if d < best_dist:
                            best_dist = d
                            bed_clip = cand_path

        resolved_plan.append((sid, clip_path, nar_wav, lead_in, space_key, bed_clip, bed_db))

    if enable_audio_mix and any_narration:
        overflow_issues: list[str] = []
        for sid, clip_path, nar_wav, lead_in, _space_key, _bed_clip, _bed_db in resolved_plan:
            if nar_wav is None:
                continue
            wav_dur = probe_audio_duration(nar_wav)
            clip_dur = probe_audio_duration(clip_path)
            needed = wav_dur + lead_in
            if clip_dur > 0 and needed > (clip_dur + 0.25):
                overflow_issues.append(
                    f"{sid}: 旁白+前留白 {needed:.2f}s (WAV {wav_dur:.2f}s + {lead_in:.2f}s) > 视频 {clip_dur:.2f}s"
                )
        if overflow_issues:
            detail = "；".join(overflow_issues)
            if not allow_audio_truncation:
                raise RuntimeError(
                    "检测到分镜视频时长短于预合成旁白，继续封装会被 FFmpeg -shortest 截断尾音！\n"
                    f"  受影响分镜：{detail}\n"
                    "请先在第四步确认旁白时长正常（无超长异常轨），再回到第五步重新渲染上述分镜视频后再成片。"
                )
            print(f"  WARNING [Audio Truncation Allowed]: {detail}", flush=True)

    eff_transition = transition if transition in VALID_TRANSITIONS else "none"
    transition_sec = 0.4 if eff_transition in ("fade", "fadeblack") and len(seq_clips) > 1 else 0.0
    did_mix = bool(enable_audio_mix and (any_narration or any_worldize or resolved_bgm is not None))
    with tempfile.TemporaryDirectory(prefix="h3_dualmix_") as tmp:
        tmp_dir = Path(tmp)
        pre_bgm_target = (tmp_dir / "pre_bgm_master.mp4") if resolved_bgm is not None else output_path

        def _stitch_clips(paths_to_stitch: list[Path], dst: Path) -> None:
            if eff_transition in ("fade", "fadeblack") and len(paths_to_stitch) > 1:
                print(
                    f"=== Stage 7.4 FFmpeg Transition Stitch ({eff_transition}, {transition_sec:.1f}s xfade + acrossfade) ===",
                    flush=True,
                )
                assemble_clips_with_transitions(
                    paths_to_stitch,
                    dst,
                    transition=eff_transition,
                    transition_dur=transition_sec,
                )
            else:
                assemble_master_video(paths_to_stitch, dst)

        if not any_narration and not any_worldize:
            _stitch_clips([p for _, p in seq_clips], pre_bgm_target)
        else:
            print(
                "=== Stage 7.4 Dual-Track FFmpeg Audio Mix (Auto-Ducking + ADR Worldizing + Two-Pass -16 LUFS) ===",
                flush=True,
            )
            mixed_clips: list[Path] = []
            for idx, (sid, clip_path, nar_wav, lead_in, space_key, bed_clip, bed_db) in enumerate(resolved_plan, 1):
                mixed_out = tmp_dir / f"{idx:03d}_{sid}_mixed.mp4"
                if nar_wav:
                    tag = f"NARRATION+DUCK ({nar_wav.name}, +{lead_in:.2f}s, 2-pass loudnorm)"
                elif space_key != "none":
                    bed_note = f", bed={bed_clip.name}" if bed_clip else ""
                    tag = f"DIALOGUE+ADR ({space_key}{bed_note}, 2-pass loudnorm)"
                else:
                    tag = "NATIVE/DIALOGUE (2-pass loudnorm)"
                print(f"  [Mix {idx}/{len(resolved_plan)}] {sid:22s} -> {tag}", flush=True)
                mix_sequence_clip_audio(
                    clip_path,
                    mixed_out,
                    narration_wav=nar_wav,
                    lead_in_sec=lead_in,
                    ambience_gain_db=float(mix_cfg.get("ambience_gain_db", -3.0)),
                    duck_threshold=float(mix_cfg.get("duck_threshold", 0.025)),
                    duck_ratio=float(mix_cfg.get("duck_ratio", 6.0)),
                    target_lufs=target_lufs,
                    target_tp=target_tp,
                    target_lra=target_lra,
                    acoustic_space=space_key,
                    ambience_bed_clip=bed_clip,
                    ambience_bed_db=bed_db,
                    two_pass_loudnorm=bool(mix_cfg.get("two_pass_loudnorm", True)),
                )
                mixed_clips.append(mixed_out)
            _stitch_clips(mixed_clips, pre_bgm_target)

        if resolved_bgm is not None:
            eff_gain = float(bgm_gain_db if bgm_gain_db is not None else mix_cfg.get("bgm_gain_db", -18.0))
            eff_ratio = float(bgm_duck_ratio if bgm_duck_ratio is not None else mix_cfg.get("bgm_duck_ratio", 5.0))
            eff_fi = float(bgm_fade_in if bgm_fade_in is not None else mix_cfg.get("bgm_fade_in_sec", 1.0))
            eff_fo = float(bgm_fade_out if bgm_fade_out is not None else mix_cfg.get("bgm_fade_out_sec", 2.5))
            eff_loop = bool(bgm_loop and mix_cfg.get("bgm_loop", True))
            print(
                f"=== Stage 7.4 External OST/BGM Layer: {resolved_bgm.name} "
                f"(gain={eff_gain:+.1f}dB, duck={eff_ratio:.1f}:1, fade={eff_fi:.1f}s/{eff_fo:.1f}s, loop={eff_loop}) ===",
                flush=True,
            )
            apply_master_bgm_mix(
                pre_bgm_target,
                resolved_bgm,
                output_path,
                bgm_gain_db=eff_gain,
                duck_threshold=float(mix_cfg.get("bgm_duck_threshold", 0.025)),
                duck_ratio=eff_ratio,
                fade_in_sec=eff_fi,
                fade_out_sec=eff_fo,
                loop_bgm=eff_loop,
                target_lufs=target_lufs,
                target_tp=target_tp,
                target_lra=target_lra,
                two_pass_loudnorm=bool(mix_cfg.get("two_pass_loudnorm", True)),
            )

    # Always generate loadable companion ASS + SRT subtitles alongside master MP4
    master_info = probe_media_info(output_path)
    sub_w = int(master_info["width"] or 1920)
    sub_h = int(master_info["height"] or 1080)
    cues = build_timeline_subtitles(
        project,
        manifest,
        project_dir,
        seq_clips,
        width=sub_w,
        height=sub_h,
        transition_sec=transition_sec,
    )
    ass_path: Path | None = None
    srt_path: Path | None = None
    subtitled_mp4: Path | None = None
    if cues:
        eff_style = subtitle_style if subtitle_style in VALID_SUBTITLE_STYLES else "cinema"
        ass_path = write_ass(
            cues,
            output_path.with_suffix(".ass"),
            width=sub_w,
            height=sub_h,
            style=eff_style,
            title=str(project.get("title") or project.get("project_id") or output_path.stem),
        )
        srt_path = write_srt(cues, output_path.with_suffix(".srt"))
        print(
            f"[Subtitles] Generated loadable ASS ({eff_style}) + SRT ({len(cues)} cues) -> {ass_path.name}",
            flush=True,
        )
        if burn_subtitles:
            sub_out = output_path.with_name(f"{output_path.stem}_SUB.mp4")
            burn_ass_subtitles(output_path, ass_path, sub_out)
            subtitled_mp4 = sub_out
            print(f"[Subtitles] Burned hard-sub MP4 -> {subtitled_mp4}", flush=True)

    readme_path = write_delivery_readme(
        project,
        project_dir,
        delivery_mode="ffmpeg_master",
        clips_source="04_clips_upscaled" if "_SEEDVR2" in output_path.name else "03_clips_raw",
        subtitle_files=[p for p in (ass_path, srt_path) if p is not None],
        has_bgm=resolved_bgm is not None,
    )

    audio_qa = analyze_master_audio_qa(output_path, target_lufs=target_lufs)
    print(
        f"[Master Audio QA] status={audio_qa['status']} | dur={audio_qa['duration_sec']}s | "
        f"I={audio_qa['integrated_lufs']} LUFS (target {target_lufs:.1f}) | "
        f"LRA={audio_qa['lra_lu']} LU | TruePeak={audio_qa['true_peak_dbtp']} dBTP",
        flush=True,
    )
    for qw in audio_qa.get("warnings") or []:
        print(f"  WARNING [Audio QA]: {qw}", flush=True)

    return output_path, {
        "dual_track_mixed": did_mix,
        "bgm_path": str(resolved_bgm) if resolved_bgm else None,
        "audio_qa": audio_qa,
        "transition": eff_transition,
        "subtitle_style": subtitle_style if subtitle_style in VALID_SUBTITLE_STYLES else "cinema",
        "subtitle_ass": str(ass_path.resolve()) if ass_path else None,
        "subtitle_srt": str(srt_path.resolve()) if srt_path else None,
        "subtitled_video": str(subtitled_mp4.resolve()) if subtitled_mp4 else None,
        "subtitle_count": len(cues),
        "readme_path": str(readme_path.resolve()),
    }


def _probe_video(path: Path) -> dict:
    try:
        proc = subprocess.run(
            [
                str(FFPROBE_EXE), "-v", "error",
                "-show_entries", "format=duration,size",
                "-show_entries", "stream=codec_type,codec_name,width,height",
                "-of", "json", str(path),
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if proc.returncode == 0:
            return json.loads(proc.stdout)
    except Exception:
        pass
    return {}


def extract_qa_frames(video_path: Path, qa_dir: Path, seq_id: str) -> list[str]:
    """Extract start, middle, and tail (-2.0s & -0.3s) JPG frames for fast snap-back QC."""
    probe = _probe_video(video_path)
    try:
        dur = float((probe.get("format") or {}).get("duration") or 0.0)
    except (TypeError, ValueError):
        dur = 0.0
    if dur <= 0.5:
        return []
    qa_dir.mkdir(parents=True, exist_ok=True)
    # Clean stale QA frames for this sequence before extracting fresh ones (e.g., on re-render)
    for old_jpg in qa_dir.glob(f"{seq_id}_*.jpg"):
        try:
            old_jpg.unlink()
        except Exception:
            pass
    timestamps = [
        ("start", min(1.0, dur * 0.15)),
        ("mid", dur * 0.5),
        ("tail2s", max(0.0, dur - 2.0)),
        ("end", max(0.0, dur - 0.3)),
    ]
    extracted: list[str] = []
    for tag, ts in timestamps:
        out_jpg = qa_dir / f"{seq_id}_{tag}_{ts:05.1f}s.jpg"
        cmd = [
            str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{ts:.2f}", "-i", str(video_path),
            "-frames:v", "1", "-q:v", "3", str(out_jpg),
        ]
        res = subprocess.run(cmd, capture_output=True)
        if res.returncode == 0 and out_jpg.is_file():
            extracted.append(str(out_jpg.resolve()))
    return extracted


def print_review_summary(project: dict, manifest: dict, proj_path: Path) -> None:
    pid = str(project.get("project_id") or project.get("title") or "H3_Project")
    raw_sequences = project.get("sequences") or []
    rendered = 0
    upscaled = 0
    missing: list[str] = []
    print(f"\n=== Sequence Clips Review Checklist: {pid} ===")
    for idx, seq in enumerate(raw_sequences, 1):
        sid = str(seq.get("id") or f"seq_{idx:02d}").strip()
        label = str(seq.get("title") or sid)
        entry = manifest.get("sequences", {}).get(sid)
        clip = entry.get("output_file") if entry else None
        up_clip = entry.get("upscaled_file") if entry else None
        if clip and Path(clip).is_file():
            rendered += 1
            qa_list = entry.get("qa_frames") or []
            tail_hint = f" | QA frames: {len(qa_list)}" if qa_list else ""
            up_ok = bool(up_clip and Path(up_clip).is_file())
            if up_ok:
                upscaled += 1
            status_tag = "UPSCALED" if up_ok else "READY   "
            print(f"  [{idx:02d}] {status_tag} {sid:26s} | {label}")
            print(f"       raw clip:      {clip}{tail_hint}")
            if up_ok:
                up_qa = entry.get("upscaled_qa_frames") or []
                up_hint = f" | QA frames: {len(up_qa)}" if up_qa else ""
                print(f"       seedvr2 clip:  {up_clip}{up_hint}")
        else:
            missing.append(sid)
            print(f"  [{idx:02d}] MISSING  {sid:26s} | {label}")
    voice_assets = project.get("voice_assets") or []
    if voice_assets:
        v_ready = sum(
            1 for va in voice_assets
            if (manifest.get("voices", {}).get(str(va.get("id"))) or {}).get("project_wav")
            and Path(manifest["voices"][str(va.get("id"))]["project_wav"]).is_file()
        )
        print(f"Voices (OpenBMB/VoxCPM2 48kHz): {v_ready}/{len(voice_assets)} master(s) ready")
    nar_seqs = [
        str(s.get("id")) for s in raw_sequences
        if (isinstance(s.get("narration"), dict) and str(s["narration"].get("text") or "").strip())
        or (isinstance(s.get("dialogue_tts"), dict) and str(s["dialogue_tts"].get("text") or "").strip())
    ]
    if nar_seqs:
        n_ready = sum(
            1 for sid in nar_seqs
            if (manifest.get("narrations", {}).get(sid) or {}).get("output_wav")
            and Path(manifest["narrations"][sid]["output_wav"]).is_file()
        )
        print(f"Speech tracks (OpenBMB/VoxCPM2 48kHz): {n_ready}/{len(nar_seqs)} track(s) synthesized")
    master = manifest.get("master_video")
    master_ok = bool(master and Path(master).is_file())
    print(
        f"Summary: {rendered}/{len(raw_sequences)} raw clip(s) ready | "
        f"{upscaled}/{len(raw_sequences)} SeedVR2 upscaled | "
        f"Master MP4: {master if master_ok else 'NOT ASSEMBLED YET'}"
    )
    if missing:
        print(f"Pending sequences: {', '.join(missing)}")
    elif upscaled == len(raw_sequences) and len(raw_sequences) > 0:
        print("Next steps (Post-Upscale 2-Way Decision Gate):")
        print(f'  [1] Assemble final SeedVR2 MASTER MP4: run_project.py --project "{proj_path}" --assemble-only')
        print("  [2] End (keep upscaled clips; do NOT auto-stop ComfyUI)")
        print(f'  (*) Re-upscale a single sequence:      run_project.py --project "{proj_path}" --upscale-only --only <seq_id>')
    else:
        print("Next steps (Stage 7.2 Post-Review 2-Way Decision Gate):")
        print(f'  (*) Re-render a modified sequence:       run_project.py --project "{proj_path}" --videos-only --only <seq_id>')
        print(f'  [1] SeedVR2 Upscale (choose 1080p / 2k): run_project.py --project "{proj_path}" --upscale-only --resume --free-between-sequences --seedvr2-preset <1080p|2k>')
        print(f'  [2] Assemble raw MASTER MP4 directly:    run_project.py --project "{proj_path}" --assemble-only')
    print("  (-) Shut down ComfyUI (ONLY when user manually asks): stop_comfyui.cmd")


def main() -> int:
    parser = argparse.ArgumentParser(description="Multi-sequence 7-stage H3 Film Studio runner (supports 5-min+ films)")
    parser.add_argument("--project", required=True, help="Path to project.json")
    parser.add_argument("--status", action="store_true", help="Show rendered sequence clips, QA frames, and master MP4 status from render_manifest.json")
    parser.add_argument("--dry-run", "--plan", dest="dry_run", action="store_true", help="Validate full project plan and print timeline")
    parser.add_argument("--storyboard-only", action="store_true", help="Stage 5A: generate only storyboard pages and their clean shot crops")
    parser.add_argument("--images-only", action="store_true", help="Stage 5A: generate anchor images only (MOSS-Image-Spectrum or pluggable backend)")
    parser.add_argument("--image-res", default=None, choices=list(IMAGE_RESOLUTION_PRESETS.keys()), help="Stage 5A image resolution preset: 1080p (default), 2k, or 4k")
    parser.add_argument("--image-backend", default=None, help="Stage 5A hot-swap T2I backend: moss (default), krea2, qwen21, or custom_workflow")
    parser.add_argument("--krea2-mode", default=None, choices=list(KREA2_MODES), help="With --image-backend krea2: two_pass (default二采) or usd_upscale (可选USD放大)")
    parser.add_argument("--image-style", default=None, help="Override checkpoint style preset for Stage 5A T2I")
    parser.add_argument("--lora-preset", default=None, help="Override LoRA preset(s) (comma-separated) for Stage 5A T2I")
    parser.add_argument("--repair-image", default=None, help="Stage 5A on-demand ZIT local detail repair for an existing anchor image (e.g. char_shen_4view.png)")
    parser.add_argument("--bbox", default=None, help="With --repair-image: normalized (0..1) or pixel box 'x1,y1,x2,y2' (separate multiple with ';')")
    parser.add_argument("--mask", default=None, help="With --repair-image: path to external mask PNG (white=repair area)")
    parser.add_argument("--repair-prompt", default="", help="With --repair-image: optional extra prompt guidance for the repaired region")
    parser.add_argument("--denoise", type=float, default=0.5, help="With --repair-image: ZIT local repair denoise strength (default: 0.5)")
    parser.add_argument("--no-wd14", action="store_true", help="With --repair-image: disable automatic WD14 tagger prompt assist")
    parser.add_argument("--voices-only", action="store_true", help="Stage 5B: design project voice master WAVs (OpenBMB/VoxCPM2 48kHz)")
    parser.add_argument("--tts-engine", default=None, choices=SUPPORTED_TTS_ENGINES, help="Stage 5B and 6.5 use OpenBMB/VoxCPM2 48kHz")
    parser.add_argument("--audition-takes", type=int, default=1, choices=[1, 2, 3], help="With --voices-only: generate 1..3 casting audition takes (A/B/C) per voice for director 3-choose-1 selection")
    parser.add_argument("--select-take", default=None, help="Promote audition take(s) to active voice master, e.g. 'char_general=B,char_courier=A'")
    parser.add_argument("--archive-voice", default=None, help="Archive approved voice master(s) to ComfyUI/input/studio_voice_cast/, e.g. 'char_general:边关老将'")
    parser.add_argument("--assets-only", action="store_true", help="Stage 5/6: generate BOTH voice masters (--voices-only) and anchor images (--images-only)")
    parser.add_argument("--narration-only", "--audio-only", dest="narration_only", action="store_true", help="Stage 6.5: synthesize all narration & dialogue_tts WAVs (default: VoxCPM2 48kHz Controllable Clone), pad lock_source drive WAVs & calibrate H3 shot durations")
    parser.add_argument("--no-calibrate", action="store_true", help="With --narration-only: measure narration WAV durations without modifying project.json")
    parser.add_argument("--videos-only", action="store_true", help="Stage 7.1/7.2: render individual sequence video clips without master MP4 assembly (unless --assemble is also passed)")
    parser.add_argument("--upscale-only", action="store_true", help="Stage 7.3: upscale rendered sequence clips from render_manifest.json via TE-Speed-SeedVR2")
    parser.add_argument("--only", default=None, help="Comma-separated asset IDs/filenames (with --images-only/--voices-only) or sequence IDs (with --narration-only/--videos-only/--upscale-only)")
    parser.add_argument("--reuse-existing-images", action="store_true", help="Skip T2I anchors already in ComfyUI/input/")
    parser.add_argument("--reuse-existing-voices", action="store_true", help="Skip voice masters already in project audio/voices/ and ComfyUI/input/")
    parser.add_argument("--resume", action="store_true", help="Skip items already recorded with existing outputs in render_manifest.json (ignored for items explicitly named in --only)")
    parser.add_argument("--assemble", action="store_true", help="Optional: immediately concatenate rendered sequence clips into a master MP4 after rendering (standard Stage 7 uses --assemble-only after user review)")
    parser.add_argument("--assemble-only", action="store_true", help="Stage 7.4 (Delivery Mode A): mix dual-track narration/ADR (and optional --bgm OST), generate companion ASS/SRT subtitles & assemble final MASTER MP4")
    parser.add_argument("--export-jianying", action="store_true", help="Stage 7.4 (Delivery Mode B): export portable cross-PC JianyingPro multi-track draft package (06_jianying_draft/ + 一键导入剪映.cmd) for colleague post-editing")
    parser.add_argument("--subtitle-style", default="cinema", choices=list(VALID_SUBTITLE_STYLES), help="Subtitle ASS/JianyingPro style preset: cinema (default white/dark outline) or douyin (bold gold)")
    parser.add_argument("--burn-subtitles", action="store_true", help="With --assemble-only: also burn styled ASS subtitles into an extra *_SUB.mp4 via RTX h264_nvenc")
    parser.add_argument("--transition", default="none", choices=list(VALID_TRANSITIONS), help="With --assemble-only: inter-shot transition (none=lossless copy default, fade, fadeblack)")
    parser.add_argument("--no-audio-mix", action="store_true", help="With --assemble-only: skip dual-track narration/ADR/BGM mixing and concatenate video audio directly")
    parser.add_argument("--allow-audio-truncation", action="store_true", help="With --assemble-only: allow assembling even when narration WAV is longer than rendered video clip (not recommended)")
    parser.add_argument("--bgm", default=None, help="Optional Stage 7.4 external OST/BGM file path OR ai-music-studio project_id (auto-ducks under dialogue/narration)")
    parser.add_argument("--bgm-gain-db", type=float, default=None, help="Base BGM volume in dB before sidechain ducking (default: -18.0)")
    parser.add_argument("--bgm-duck-ratio", type=float, default=None, help="Sidechain compression ratio for BGM ducking under speech (default: 5.0)")
    parser.add_argument("--bgm-fade-in", type=float, default=None, help="BGM fade-in duration in seconds (default: 1.0)")
    parser.add_argument("--bgm-fade-out", type=float, default=None, help="BGM fade-out duration in seconds at film end (default: 2.5)")
    parser.add_argument("--no-bgm-loop", action="store_true", help="Do not loop BGM if shorter than film runtime")
    parser.add_argument("--use-raw", action="store_true", help="With --assemble-only: force assembling raw H3 clips even if SeedVR2 upscaled clips exist")
    parser.add_argument("--free-between-sequences", action="store_true", help="Call /free between sequences to keep VRAM/RAM fresh")
    parser.add_argument("--turbo-profile", default=None, choices=["pika_flex", "step600", "none"], help="H3 acceleration stack: pika_flex (default 6-step LCM + ManualSigmas), step600 (legacy 8-step), none (12-step)")
    parser.add_argument("--step600", action="store_true", help="Use legacy step600 turbo LoRA (8 steps, dual_clock_euler)")
    parser.add_argument("--no-step600", action="store_true", help="Disable turbo LoRA (switches default steps to 12)")
    parser.add_argument("--steps", type=int, default=None, help="Override LanxiH3LongVideo steps (default: 6 with pika_flex)")
    parser.add_argument("--megapixels", type=float, default=None, help="Override LanxiH3Studio megapixels (default: 1.0)")
    parser.add_argument("--drift-anchor", type=float, default=None, help="Override closed-loop latent drift correction strength (0.0-1.0, default 0.35)")
    parser.add_argument("--no-drift-lock", action="store_true", help="Use rolling EMA drift anchor instead of locking to segment 1")
    parser.add_argument("--attention-mode", default=None, choices=["sage_mem_eff", "pytorch"], help="Attention backend: sage_mem_eff (default) or pytorch")
    parser.add_argument("--seedvr2-preset", default=None, choices=["1080p", "2k"], help="TE-Speed-SeedVR2 resolution preset: 1080p (1920px, 10Mbps) or 2k (2560px, 16Mbps)")
    parser.add_argument("--seedvr2-max-long-edge", type=int, default=None, help="TE-Speed-SeedVR2 target long edge in px (default: 1920 = 1080p)")
    parser.add_argument("--seedvr2-steps", type=int, default=None, help="TE-Speed-SeedVR2 sampling steps (default: 1)")
    parser.add_argument("--seedvr2-cache-threshold", type=float, default=None, help="TE-Speed-SeedVR2 processing_control_value (default: 0.0; only effective when steps>1)")
    parser.add_argument("--seedvr2-mode", default=None, choices=["quality", "balanced", "speed"], help="TE-Speed-SeedVR2 cache mode (default: balanced)")
    parser.add_argument("--seedvr2-color", default=None, choices=["lab", "wavelet", "adain", "none"], help="TE-Speed-SeedVR2 color_correction_method (default: lab)")
    parser.add_argument("--seedvr2-attention", default=None, choices=["sage", "comfy_auto"], help="TE-Speed-SeedVR2 attention_backend (default: sage)")
    parser.add_argument("--seedvr2-temporal-overlap", type=int, default=None, help="TE-Speed-SeedVR2 temporal_overlap latent frames (default: 1)")
    parser.add_argument("--seedvr2-video-batch-size", type=int, default=None, help="TE-Speed-SeedVR2 video_batch_size frames per chunk (default: 0=auto)")
    parser.add_argument("--seedvr2-spatial-window-batch", type=int, default=None, help="TE-Speed-SeedVR2 spatial_window_batch (default: 5; 0=auto)")
    parser.add_argument("--seedvr2-bitrate", type=int, default=None, help="TE-Speed-SeedVR2 NVENC H.264 output bitrate in Mbps (default: 10)")
    parser.add_argument("--no-qa-frames", action="store_true", help="Disable automatic start/mid/tail QA frame extraction after each sequence")
    parser.add_argument("--export-ui-dir", default=None, help="Export synchronized ComfyUI UI workflow JSON per sequence")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    if args.storyboard_only and any((
        args.assets_only, args.voices_only, args.narration_only, args.videos_only,
        args.assemble_only, args.upscale_only, args.export_jianying,
        args.repair_image, args.select_take, args.archive_voice, args.status,
    )):
        parser.error("--storyboard-only cannot be combined with another pipeline stage")

    proj_path = resolve_user_path(args.project)
    project = json.loads(proj_path.read_text(encoding="utf-8"))
    defaults = project.setdefault("defaults", {})
    if args.turbo_profile:
        defaults["turbo_profile"] = args.turbo_profile
        for seq in project.get("sequences") or []:
            seq.pop("steps", None)
    elif args.no_step600:
        defaults["turbo_profile"] = "none"
        defaults["enable_step600_lora"] = False
        for seq in project.get("sequences") or []:
            seq.pop("steps", None)
    elif args.step600:
        defaults["turbo_profile"] = "step600"
        defaults["enable_step600_lora"] = True
    if args.steps is not None:
        defaults["steps"] = args.steps
        for seq in project.get("sequences") or []:
            if "steps" in seq:
                seq["steps"] = args.steps
    if args.megapixels is not None:
        defaults["megapixels"] = args.megapixels
        for seq in project.get("sequences") or []:
            if "megapixels" in seq:
                seq["megapixels"] = args.megapixels
    if args.drift_anchor is not None:
        defaults["drift_anchor"] = args.drift_anchor
    if args.no_drift_lock:
        defaults["drift_lock"] = False
    if args.attention_mode:
        defaults["attention_mode"] = args.attention_mode
    if args.image_res:
        defaults["image_resolution"] = args.image_res
    if args.image_backend:
        defaults["image_backend"] = args.image_backend
    if args.krea2_mode:
        defaults["krea2_mode"] = args.krea2_mode
    manifest_path = proj_path.parent / "render_manifest.json"
    manifest = _load_manifest(manifest_path)

    if args.status:
        print_review_summary(project, manifest, proj_path)
        return 0

    if args.select_take:
        promoted = []
        for pair in [x.strip() for x in args.select_take.split(",") if x.strip()]:
            if "=" not in pair:
                raise ValueError(f"Invalid --select-take spec '{pair}'. Expected format: voice_id=A|B|C")
            vid, tcode = pair.split("=", 1)
            rec = select_voice_take(project, proj_path.parent, manifest, vid.strip(), tcode.strip())
            promoted.append(rec)
            print(f"[Select Take] '{rec['voice_id']}' -> Take {rec['selected_take']} ({rec['duration_seconds']:.2f}s, F0={rec['f0_stats'].get('median_hz')}Hz) staged to {rec['staged_input_path']}", flush=True)
        _save_manifest(manifest_path, manifest)
        print(json.dumps({"status": "takes_selected", "promoted": promoted}, ensure_ascii=False, indent=2))
        return 0

    if args.archive_voice:
        archived = []
        for item in [x.strip() for x in args.archive_voice.split(",") if x.strip()]:
            vid, label = (item.split(":", 1) + [None])[:2] if ":" in item else (item, None)
            rec = archive_voice_to_cast_library(project, proj_path.parent, manifest, vid.strip(), label.strip() if label else None)
            archived.append(rec)
            print(f"[Cast Archive] '{vid.strip()}' archived -> {rec['wav_path']} (F0={rec['f0_stats'].get('median_hz')}Hz)", flush=True)
        print(json.dumps({"status": "voices_archived", "archived": archived}, ensure_ascii=False, indent=2))
        return 0

    if args.repair_image:
        pid = str(project.get("project_id") or project.get("title") or "AI_Film_Project").strip()
        rep_res = asyncio.run(
            execute_zit_repair(
                args.host,
                args.port,
                target_image=args.repair_image,
                project_id=pid,
                bbox=args.bbox,
                mask_path=args.mask,
                prompt=args.repair_prompt,
                denoise=args.denoise,
                use_wd14=(not args.no_wd14),
                base_dir=proj_path.parent,
                dry_run=args.dry_run,
                free_after=True,
            )
        )
        if not args.dry_run:
            img_rec = manifest.setdefault("images", {}).setdefault(rep_res["save_as"], {"save_as": rep_res["save_as"]})
            img_rec["output_path"] = rep_res["output_path"]
            img_rec["staged_input_path"] = rep_res["staged_input_path"]
            img_rec.setdefault("zit_repairs", []).append(rep_res)
            _save_manifest(manifest_path, manifest)
        print(json.dumps(rep_res, ensure_ascii=False, indent=2))
        return 0

    only_set = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None

    if args.upscale_only:
        raw_s2 = copy.deepcopy(defaults.get("seedvr2") or {})
        if args.seedvr2_preset:
            raw_s2.update(SEEDVR2_PRESETS[args.seedvr2_preset.lower()])
        cli_s2 = {
            "max_long_edge": args.seedvr2_max_long_edge,
            "steps": args.seedvr2_steps,
            "processing_control_value": args.seedvr2_cache_threshold,
            "mode": args.seedvr2_mode,
            "color_correction_method": args.seedvr2_color,
            "attention_backend": args.seedvr2_attention,
            "temporal_overlap": args.seedvr2_temporal_overlap,
            "video_batch_size": args.seedvr2_video_batch_size,
            "spatial_window_batch": args.seedvr2_spatial_window_batch,
            "bitrate": args.seedvr2_bitrate,
        }
        for k, v in cli_s2.items():
            if v is not None:
                raw_s2[k] = v
        s2_cfg = normalize_seedvr2_config(raw_s2)
        validate_seedvr2_models(s2_cfg)

        pid = str(project.get("project_id") or project.get("title") or "H3_Project")
        raw_sequences = project.get("sequences") or []
        targets = []
        stale_for_upscale: list[str] = []
        for idx, seq in enumerate(raw_sequences, 1):
            sid = resolve_sequence_id(seq, idx)
            if only_set and sid not in only_set:
                continue
            entry = manifest.get("sequences", {}).get(sid)
            if entry and entry.get("stale_for_audio") and not args.dry_run:
                stale_for_upscale.append(sid)
            raw_clip = entry.get("output_file") if entry else None
            if not raw_clip or not Path(raw_clip).is_file():
                if args.dry_run:
                    raw_clip = f"<pending:{sid}>"
                else:
                    raise FileNotFoundError(
                        f"Sequence '{sid}' has no rendered raw clip in {manifest_path}. "
                        "Run --videos-only first before --upscale-only."
                    )
            targets.append((idx, sid, raw_clip))
        if stale_for_upscale:
            raise RuntimeError(
                "检测到以下分镜已被标记为音频过期（stale_for_audio），禁止直接超分放大旧视频："
                f"{', '.join(stale_for_upscale)}。请先执行 --videos-only --resume 重渲后再放大。"
            )

        print(f"=== Stage 7.3 TE-Speed-SeedVR2 Video Upscale: {pid} ({len(targets)} clip(s)) ===")
        print(
            f"  SeedVR2 Config: dit={s2_cfg['dit_name']} | vae={s2_cfg['vae_name']} | "
            f"max_long_edge={s2_cfg['max_long_edge']} | steps={s2_cfg['steps']} | "
            f"mode={s2_cfg['mode']} | color={s2_cfg['color_correction_method']} | "
            f"attn={s2_cfg['attention_backend']} | temporal_overlap={s2_cfg['temporal_overlap']} | "
            f"video_batch={s2_cfg['video_batch_size']} | spatial_win={s2_cfg['spatial_window_batch']} | "
            f"bitrate={s2_cfg['bitrate']}Mbps"
        )
        if args.dry_run:
            print(json.dumps({
                "validation": "OK",
                "stage": "seedvr2_upscale",
                "project_id": pid,
                "target_sequences": [t[1] for t in targets],
                "seedvr2_config": s2_cfg,
            }, ensure_ascii=False, indent=2))
            return 0

        t_up_all = time.time()
        upscaled_any = False
        base_seed = int(defaults.get("seed", 2026112500))
        if only_set and args.resume:
            print(f"Note: --only specified ({', '.join(sorted(only_set))}); forcing fresh SeedVR2 upscale despite --resume.", flush=True)

        for pos, (seq_idx, sid, raw_clip) in enumerate(targets, 1):
            entry = manifest.setdefault("sequences", {}).setdefault(sid, {"id": sid, "output_file": raw_clip})
            existing_up = entry.get("upscaled_file")
            force_target = bool(only_set and sid in only_set)
            prev_up_params = entry.get("upscale_params") if isinstance(entry.get("upscale_params"), dict) else {}
            preset_changed = bool(prev_up_params and prev_up_params.get("max_long_edge") != s2_cfg["max_long_edge"])
            raw_newer = bool(
                existing_up
                and Path(existing_up).is_file()
                and Path(raw_clip).is_file()
                and Path(raw_clip).stat().st_mtime > Path(existing_up).stat().st_mtime + 0.5
            )
            if args.resume and not force_target and not preset_changed and not raw_newer and existing_up and Path(existing_up).is_file():
                print(f"[Upscale {pos}/{len(targets)}] Skipping '{sid}' (resumed: {existing_up})", flush=True)
                continue

            print(f"\n=== [Upscale {pos}/{len(targets)}] TE-Speed-SeedVR2 '{sid}' ({raw_clip}) ===", flush=True)
            prefix = studio_output_prefix(pid, "04_clips_upscaled", f"{pid}_{sid}_seedvr2")
            api_prompt = compile_seedvr2_video_prompt(
                Path(raw_clip),
                filename_prefix=prefix,
                cfg=s2_cfg,
                seed=base_seed + seq_idx * 1000,
            )
            t_seq = time.time()
            out_files = asyncio.run(submit_seedvr2_and_watch(args.host, args.port, api_prompt))
            if not out_files:
                raise RuntimeError(f"SeedVR2 upscale for '{sid}' produced no output video file.")
            up_qa_frames = []
            if not args.no_qa_frames:
                up_qa_frames = extract_qa_frames(
                    Path(out_files[0]),
                    proj_path.parent / "_qa_frames_upscaled",
                    sid,
                )
            entry["upscaled_file"] = out_files[0]
            entry["upscaled_all_files"] = out_files
            entry["upscaled_qa_frames"] = up_qa_frames
            entry["upscale_params"] = s2_cfg
            entry["upscale_elapsed_seconds"] = round(time.time() - t_seq, 1)
            entry["upscaled_probe"] = _probe_video(Path(out_files[0]))
            manifest["master_video"] = None
            upscaled_any = True
            _save_manifest(manifest_path, manifest)

            if args.free_between_sequences and pos < len(targets):
                try:
                    free_comfy_vram(args.host, args.port)
                except Exception:
                    pass

        print_review_summary(project, manifest, proj_path)
        print(json.dumps({
            "status": "upscaled_pending_decision",
            "project_id": pid,
            "upscaled_this_run": upscaled_any,
            "total_elapsed_seconds": round(time.time() - t_up_all, 1),
            "manifest": str(manifest_path),
            "sequences": manifest.get("sequences", {}),
        }, ensure_ascii=False, indent=2))
        return 0

    def _collect_delivery_clips() -> tuple[list[tuple[str, Path]], bool]:
        raw_seqs = project.get("sequences") or []
        seq_ids_ordered = [resolve_sequence_id(seq, idx) for idx, seq in enumerate(raw_seqs, 1)]
        stale_for_assemble = [
            sid for sid in seq_ids_ordered
            if (manifest.get("sequences", {}).get(sid) or {}).get("stale_for_audio")
        ]
        if stale_for_assemble and not args.allow_audio_truncation:
            raise RuntimeError(
                "检测到以下分镜已被标记为音频过期（stale_for_audio），禁止交付旧视频："
                f"{', '.join(stale_for_assemble)}。请先在第五步重渲后再交付。"
            )
        all_upscaled = (not args.use_raw) and bool(seq_ids_ordered) and all(
            bool(
                (manifest.get("sequences", {}).get(sid) or {}).get("upscaled_file")
                and Path(manifest["sequences"][sid]["upscaled_file"]).is_file()
            )
            for sid in seq_ids_ordered
        )
        clips_out: list[tuple[str, Path]] = []
        for sid in seq_ids_ordered:
            entry = manifest.get("sequences", {}).get(sid)
            chosen = (entry.get("upscaled_file") if all_upscaled else entry.get("output_file")) if entry else None
            if not chosen or not Path(chosen).is_file():
                raise FileNotFoundError(f"Sequence '{sid}' has no rendered clip in {manifest_path}")
            clips_out.append((sid, Path(chosen)))
        return clips_out, all_upscaled

    if args.assemble_only or args.export_jianying:
        seq_clips, all_upscaled = _collect_delivery_clips()
        pid = str(project.get("project_id") or project.get("title") or "H3_Project")
        delivery_report: dict[str, Any] = {
            "status": "delivered",
            "project_id": pid,
            "source": "seedvr2_upscaled" if all_upscaled else "raw_h3",
        }

        if args.assemble_only:
            suffix = "_MASTER_SEEDVR2.mp4" if all_upscaled else "_MASTER.mp4"
            master_out = studio_output_path(pid, "05_master", f"{pid}{suffix}")
            _, mix_meta = assemble_with_dual_track_audio(
                project,
                manifest,
                proj_path.parent,
                seq_clips,
                master_out,
                enable_audio_mix=(not args.no_audio_mix),
                bgm_spec=args.bgm,
                bgm_gain_db=args.bgm_gain_db,
                bgm_duck_ratio=args.bgm_duck_ratio,
                bgm_fade_in=args.bgm_fade_in,
                bgm_fade_out=args.bgm_fade_out,
                bgm_loop=(not args.no_bgm_loop),
                allow_audio_truncation=args.allow_audio_truncation,
                transition=args.transition,
                subtitle_style=args.subtitle_style,
                burn_subtitles=args.burn_subtitles,
            )
            manifest["master_video"] = str(master_out.resolve())
            manifest["master_source"] = "seedvr2_upscaled" if all_upscaled else "raw_h3"
            manifest["master_dual_track_mixed"] = mix_meta["dual_track_mixed"]
            manifest["master_bgm"] = mix_meta["bgm_path"]
            manifest["master_audio_qa"] = mix_meta["audio_qa"]
            manifest["master_transition"] = mix_meta["transition"]
            manifest["master_subtitle_style"] = mix_meta["subtitle_style"]
            manifest["master_subtitle_ass"] = mix_meta["subtitle_ass"]
            manifest["master_subtitle_srt"] = mix_meta["subtitle_srt"]
            manifest["master_video_subtitled"] = mix_meta["subtitled_video"]
            manifest["delivery_readme"] = mix_meta["readme_path"]
            delivery_report.update({
                "status": "assembled",
                "dual_track_audio_mixed": mix_meta["dual_track_mixed"],
                "bgm_path": mix_meta["bgm_path"],
                "master_video": str(master_out.resolve()),
                "subtitle_ass": mix_meta["subtitle_ass"],
                "subtitle_srt": mix_meta["subtitle_srt"],
                "subtitled_video": mix_meta["subtitled_video"],
                "transition": mix_meta["transition"],
                "audio_qa": mix_meta["audio_qa"],
                "probe": _probe_video(master_out),
            })

        if args.export_jianying:
            raw_bgm = args.bgm if args.bgm is not None else ((project.get("defaults") or {}).get("audio_mix") or {}).get("bgm")
            resolved_bgm = resolve_bgm_path(str(raw_bgm).strip(), base_dir=proj_path.parent) if raw_bgm and str(raw_bgm).strip() else None
            jy_meta = export_jianying_delivery_package(
                project,
                manifest,
                proj_path.parent,
                seq_clips,
                bgm_path=resolved_bgm,
                subtitle_style=args.subtitle_style,
                clips_source="04_clips_upscaled" if all_upscaled else "03_clips_raw",
            )
            manifest["jianying_draft"] = jy_meta
            manifest["delivery_readme"] = jy_meta["readme_path"]
            delivery_report["jianying_draft"] = jy_meta
            if not args.assemble_only:
                delivery_report["status"] = "jianying_exported"
            print(
                f"[JianyingPro] Exported portable draft package ({jy_meta['clip_count']} clips, "
                f"{jy_meta['narration_count']} narrations, {jy_meta['subtitle_count']} subtitles, "
                f"{jy_meta['duration_sec']}s) -> {jy_meta['draft_dir']}",
                flush=True,
            )

        _save_manifest(manifest_path, manifest)
        print(json.dumps(delivery_report, ensure_ascii=False, indent=2))
        return 0

    if args.voices_only or args.assets_only:
        v_jobs, v_skipped = prepare_voice_jobs(
            project,
            proj_path.parent,
            only_ids=only_set,
            reuse_existing=args.reuse_existing_voices,
            default_audition_takes=args.audition_takes,
            tts_engine_override=args.tts_engine,
        )
        print(f"Stage 5B VoiceDesign (OpenBMB/VoxCPM2 48kHz): {len(v_jobs)} voice master(s) to generate" + (f" ({len(v_skipped)} reused)" if v_skipped else ""))
        for j in v_jobs:
            tk = f", takes={j['audition_takes']}" if j.get("audition_takes", 1) > 1 else ""
            print(f"  - {j['id']:16s} [{j['role']:9s}] -> {j['save_as']} ({j['mode']}{tk})")
            for vw in j.get("warnings") or []:
                print(f"    WARNING: {vw}")
        if args.dry_run and not args.assets_only:
            print(json.dumps({"validation": "OK", "stage": "voices_only", "voice_jobs": len(v_jobs), "skipped": v_skipped}, ensure_ascii=False, indent=2))
            return 0
        if not args.dry_run and v_jobs:
            v_results = asyncio.run(execute_voice_jobs(args.host, args.port, v_jobs, free_after=True))
            for item in v_results:
                manifest.setdefault("voices", {})[item["id"]] = item
            _save_manifest(manifest_path, manifest)
            if not args.assets_only:
                print(json.dumps({"status": "voices_completed", "generated_voices": v_results, "manifest": str(manifest_path)}, ensure_ascii=False, indent=2))
                return 0
        elif not args.assets_only:
            print(json.dumps({"status": "voices_up_to_date", "skipped": v_skipped, "manifest": str(manifest_path)}, ensure_ascii=False, indent=2))
            return 0

    if args.images_only or args.assets_only or args.storyboard_only:
        stage = "storyboard" if args.storyboard_only else ("assets" if args.assets_only else "images")
        t2i_spec = {
            "project_id": str(project.get("project_id") or project.get("title") or "AI_Film_Project").strip(),
            "image_backend": (project.get("defaults") or {}).get("image_backend", DEFAULT_BACKEND),
            "image_resolution": (project.get("defaults") or {}).get("image_resolution", "1080p"),
            "krea2_mode": (project.get("defaults") or {}).get("krea2_mode", "two_pass"),
            "aspect": (project.get("defaults") or {}).get("aspect", "16:9"),
            "image_assets": project.get("image_assets") or [],
        }
        jobs, skipped = prepare_image_jobs(
            t2i_spec,
            only_ids=only_set,
            only_categories={"storyboard"} if args.storyboard_only else None,
            reuse_existing=args.reuse_existing_images,
            base_dir=proj_path.parent,
            resolution_override=args.image_res,
            backend_override=args.image_backend,
            krea2_mode_override=args.krea2_mode,
            style_override=args.image_style,
            lora_preset_override=args.lora_preset,
        )
        print(f"Stage 5A T2I: {len(jobs)} anchor(s) to generate" + (f" ({len(skipped)} reused)" if skipped else ""))
        for j in jobs:
            extra = f", mode={j['krea2_mode']}" if j.get("krea2_mode") else ""
            loras_n = len(j.get("loras") or [])
            lora_tag = f", loras={loras_n}" if loras_n else ""
            print(
                f"  - {j['save_as']} [{j['backend']}:{j['style']}{extra}{lora_tag}] "
                f"{j.get('resolution', 'custom')}:{j['width']}x{j['height']} ({j['steps']} steps)"
            )
        if args.dry_run:
            print(json.dumps({"validation": "OK", "stage": f"{stage}_only", "image_jobs": len(jobs), "skipped": skipped}, ensure_ascii=False, indent=2))
            return 0
        results = asyncio.run(execute_image_jobs(args.host, args.port, jobs, free_after=True))
        _record_image_results(manifest, jobs, results)
        _save_manifest(manifest_path, manifest)
        print(json.dumps({"status": f"{stage}_completed", "generated_images": results, "skipped": skipped, "manifest": str(manifest_path)}, ensure_ascii=False, indent=2))
        return 0

    if args.narration_only:
        n_jobs = prepare_narration_jobs(
            project,
            proj_path.parent,
            only_seq_ids=only_set,
            strict_voice_files=(not args.dry_run),
            tts_engine_override=args.tts_engine,
        )
        print(f"Stage 6.5 Speech Synthesis (OpenBMB/VoxCPM2 48kHz Controllable Clone): {len(n_jobs)} track(s)")
        for j in n_jobs:
            preview = j["text"][:32] + ("..." if len(j["text"]) > 32 else "")
            print(f"  - {j['key']:20s} [voxcpm2 voice={j['voice_id']}, cfg={j.get('cfg_value', 2.5)}, intensity={j.get('intensity', 'dramatic')}] {preview}")
        if args.dry_run:
            print(json.dumps({
                "validation": "OK",
                "stage": "narration_only",
                "narration_jobs": len(n_jobs),
                "targets": [j["key"] for j in n_jobs],
            }, ensure_ascii=False, indent=2))
            return 0
        n_results = asyncio.run(
            execute_narration_jobs(
                args.host,
                args.port,
                n_jobs,
                manifest.setdefault("narrations", {}),
                resume=args.resume,
                only_seq_ids=only_set,
                free_after=True,
            )
        )
        cal_report, cal_warnings = apply_narration_calibration(project, n_results)
        for item in n_results:
            manifest.setdefault("narrations", {})[item["key"]] = {
                "key": item["key"],
                "seq_id": item["seq_id"],
                "track_kind": item.get("track_kind", "narration"),
                "scope": item["scope"],
                "voice_id": item["voice_id"],
                "reference_audio": item["reference_audio"],
                "output_wav": item["output_wav"],
                "drive_staged_path": item.get("drive_staged_path"),
                "drive_audio_hash": item.get("drive_audio_hash"),
                "input_fingerprint": item.get("input_fingerprint"),
                "duration_seconds": item["duration_seconds"],
                "lead_in_sec": item["lead_in_sec"],
                "tail_pad_sec": item["tail_pad_sec"],
                "tts_engine": item.get("tts_engine", "voxcpm2"),
                "cfg_used": item.get("cfg_used"),
                "clone_prompt_used": item.get("clone_prompt_used"),
                "master_f0_hz": item.get("master_f0_hz"),
                "dialogue_f0_hz": item.get("dialogue_f0_hz"),
                "f0_drift_pct": item.get("f0_drift_pct"),
                "prosody_contour": item.get("prosody_contour"),
            }
        for c in cal_report:
            if c["key"] in manifest.get("narrations", {}):
                manifest["narrations"][c["key"]]["calibration"] = c
        # Invalidate stale master & flag rendered video clips whose duration can no longer hold the new audio
        manifest["master_video"] = None
        for item in n_results:
            sid = str(item.get("seq_id") or "")
            s_entry = (manifest.get("sequences") or {}).get(sid)
            if not isinstance(s_entry, dict):
                continue
            needed_sec = float(item.get("duration_seconds") or 0.0) + float(item.get("lead_in_sec") or 0.0)
            clip_path_str = s_entry.get("output_file")
            clip_dur = probe_audio_duration(Path(clip_path_str)) if (clip_path_str and Path(clip_path_str).is_file()) else 0.0
            is_dlg_changed = (
                item.get("track_kind") == "dialogue_tts"
                and (not item.get("resumed", False) or (item.get("drive_audio_hash") and s_entry.get("drive_audio_hash") != item.get("drive_audio_hash")))
            )
            if (clip_dur > 0 and needed_sec > (clip_dur + 0.15)) or is_dlg_changed:
                s_entry["stale_for_audio"] = True
                s_entry["upscaled_file"] = None
                s_entry["upscaled_all_files"] = []
                reason_txt = "dialogue_tts drive WAV updated" if is_dlg_changed else f"existing clip ({clip_dur:.2f}s) < audio+lead_in ({needed_sec:.2f}s)"
                print(
                    f"  [Stale Video Marked] '{sid}' ({reason_txt}) — will be re-rendered in Stage 5.",
                    flush=True,
                )
            elif s_entry.get("stale_for_audio") and clip_dur > 0 and needed_sec <= (clip_dur + 0.15):
                s_entry["stale_for_audio"] = False
                print(
                    f"  [Stale Video Cleared] '{sid}' now fits existing clip ({clip_dur:.2f}s >= {needed_sec:.2f}s).",
                    flush=True,
                )
        _save_manifest(manifest_path, manifest)

        if not args.no_calibrate and cal_report:
            proj_path.write_text(json.dumps(project, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"Updated calibrated H3 durations in {proj_path}", flush=True)
        for c in cal_report:
            if c["scope"] == "continuous_sequence":
                print(
                    f"  [Calibrated] {c['key']:20s} WAV={c['audio_seconds']:.2f}s -> segs {c['old_durations']} -> {c['new_durations']} "
                    f"(net {c['actual_net_seconds']:.2f}s, tail +{c['breathing_tail_sec']:.2f}s)"
                )
            else:
                print(
                    f"  [Calibrated] {c['key']:20s} WAV={c['audio_seconds']:.2f}s -> {c['old_duration']}s -> {c['new_duration']}s "
                    f"(H3 grid {c['actual_grid_seconds']:.2f}s, tail +{c['breathing_tail_sec']:.2f}s)"
                )
        for w in cal_warnings:
            print(f"  WARNING: {w}")
        print(json.dumps({
            "status": "narration_completed",
            "calibrated_project_json": (not args.no_calibrate and bool(cal_report)),
            "calibration": cal_report,
            "warnings": cal_warnings,
            "manifest": str(manifest_path),
        }, ensure_ascii=False, indent=2))
        return 0

    plan = validate_project(
        project,
        only_seq_ids=only_set,
        skip_images=args.videos_only,
        reuse_existing_images=args.reuse_existing_images,
        strict_inputs=args.videos_only and not args.dry_run,
        project_dir=proj_path.parent,
        tts_engine_override=args.tts_engine,
    )

    mins = int(plan["total_seconds"] // 60)
    secs = round(plan["total_seconds"] % 60, 1)
    print(f"=== Project Plan: {plan['project_id']} ===")
    print(f"  Anchor images pending: {len(plan['image_jobs'])} (cached: {len(plan['image_skipped'])})")
    if plan.get("voice_jobs") or plan.get("voice_skipped"):
        print(f"  Voice masters pending: {len(plan['voice_jobs'])} (cached: {len(plan['voice_skipped'])}, engine=OpenBMB/VoxCPM2 48kHz)")
    if plan.get("narration_jobs"):
        sb_sum = plan.get("spoken_budget") or {}
        print(f"  Speech tracks:         {len(plan['narration_jobs'])} (OpenBMB/VoxCPM2 48kHz)")
        if sb_sum.get("total_cjk_chars") or sb_sum.get("total_en_words"):
            print(
                f"  Speech Budget:         {sb_sum['total_cjk_chars']} CJK chars"
                + (f" / {sb_sum['total_en_words']} EN words" if sb_sum.get("total_en_words") else "")
                + f" | Est. Speech ~{sb_sum['est_speech_seconds']}s "
                f"(incl. breathing ~{sb_sum['est_total_with_breathing_seconds']}s) vs Planned H3 {plan['total_seconds']}s"
            )
    print(f"  Video sequences: {len(plan['sequences'])} | Total Est. Runtime: {mins}m {secs:04.1f}s ({plan['total_frames']} frames @ 24fps)")
    if plan["sequences"]:
        sample_cfg = plan["sequences"][0]["cfg"]
        lora_names = [f"{Path(l['name']).name}({l['strength_model']})" for l in sample_cfg["global_loras"]]
        print(
            f"  H3 Render Config: workflow=H3长视频最优工作流 | profile={sample_cfg['turbo_profile']} | "
            f"unet={sample_cfg['unet_name']} | megapixels={sample_cfg['megapixels']} | "
            f"steps={sample_cfg['steps']} | sampler={sample_cfg['sampler_name']} | "
            f"drift_anchor={sample_cfg['drift_anchor']} (lock={'ON' if sample_cfg['drift_lock'] else 'OFF'}) | "
            f"attn={sample_cfg['attention_mode']}"
        )
        print(f"  Active LoRAs: {', '.join(lora_names)}")
    for s in plan["sequences"]:
        tl = s["timeline"]
        tag = "STANDALONE" if s["mode"] == "standalone" else f"CONTINUOUS({len(s['cfg']['segments'])} segs)"
        sb = s.get("speech_budget") or {}
        sb_str = f" | {sb['cjk_chars']}字(~{sb['est_needed_sec']:.1f}s)" if sb.get("cjk_chars") else ""
        print(f"  - {s['id']:16s} [{tag:18s}] {tl['total_seconds']:5.2f}s ({tl['total_frames']:4d}f){sb_str} | {s['label']}")
    for w in plan["warnings"]:
        print(f"  WARNING: {w}")

    if args.export_ui_dir:
        ui_dir = resolve_user_path(args.export_ui_dir)
        for s in plan["sequences"]:
            out_wf = ui_dir / f"{plan['project_id']}_{s['id']}.json"
            export_ui_workflow(s["cfg"], out_wf)
        print(f"Exported {len(plan['sequences'])} UI workflows to {ui_dir}")

    if args.dry_run:
        print(json.dumps({
            "validation": "OK",
            "project_id": plan["project_id"],
            "image_jobs": len(plan["image_jobs"]),
            "sequence_count": len(plan["sequences"]),
            "total_frames": plan["total_frames"],
            "total_seconds": plan["total_seconds"],
            "spoken_budget": plan.get("spoken_budget"),
        }, ensure_ascii=False, indent=2))
        return 0

    # Phase 1: Generate any pending anchor images & free VRAM
    ran_images = False
    if not args.videos_only and plan["image_jobs"]:
        img_results = asyncio.run(execute_image_jobs(args.host, args.port, plan["image_jobs"], free_after=True))
        _record_image_results(manifest, plan["image_jobs"], img_results)
        _save_manifest(manifest_path, manifest)
        ran_images = True

    # Re-validate with strict physical input existence when images were just generated or skipped strict check earlier
    if ran_images or not args.videos_only:
        plan = validate_project(
            project,
            only_seq_ids=only_set,
            skip_images=True,
            strict_inputs=True,
            project_dir=proj_path.parent,
            tts_engine_override=args.tts_engine,
        )

    # Phase 2: Render video sequences one by one with manifest checkpointing
    t_all = time.time()
    rendered_any = False
    if only_set and args.resume:
        print(f"Note: --only specified ({', '.join(sorted(only_set))}); forcing fresh render for targeted sequence(s) despite --resume.", flush=True)

    for idx, s in enumerate(plan["sequences"], 1):
        sid = s["id"]
        existing = manifest.get("sequences", {}).get(sid)
        force_target = bool(only_set and sid in only_set)
        can_resume_seq = False
        stale_reason = ""
        if args.resume and not force_target and existing and existing.get("output_file") and Path(existing["output_file"]).is_file():
            clip_p = Path(existing["output_file"])
            clip_dur = probe_audio_duration(clip_p)
            planned_sec = float(s["timeline"]["total_seconds"])
            nar_entry = (manifest.get("narrations") or {}).get(sid) or {}
            nar_wav_str = nar_entry.get("output_wav")
            nar_needed = 0.0
            if nar_wav_str and Path(nar_wav_str).is_file() and nar_entry.get("track_kind") != "dialogue_tts":
                nar_needed = probe_audio_duration(Path(nar_wav_str)) + float(nar_entry.get("lead_in_sec", DEFAULT_LEAD_IN_SEC))
            dlg_hash = nar_entry.get("drive_audio_hash") if nar_entry.get("track_kind") == "dialogue_tts" else None
            dlg_hash_mismatch = bool(dlg_hash and existing.get("drive_audio_hash") != dlg_hash)
            if existing.get("stale_for_audio"):
                stale_reason = "flagged stale after audio calibration"
            elif dlg_hash_mismatch:
                stale_reason = "dialogue_tts drive audio hash changed"
            elif clip_dur > 0 and nar_needed > (clip_dur + 0.15):
                stale_reason = f"clip {clip_dur:.2f}s < narration+lead_in {nar_needed:.2f}s"
            elif clip_dur > 0 and abs(clip_dur - planned_sec) > 1.2:
                stale_reason = f"clip {clip_dur:.2f}s != calibrated plan {planned_sec:.2f}s"
            else:
                can_resume_seq = True
        if can_resume_seq:
            print(f"[Seq {idx}/{len(plan['sequences'])}] Skipping '{sid}' (resumed: {existing['output_file']})", flush=True)
            continue
        if stale_reason:
            print(f"[Seq {idx}/{len(plan['sequences'])}] Re-rendering '{sid}' ({stale_reason})", flush=True)

        print(f"\n=== [Seq {idx}/{len(plan['sequences'])}] Rendering '{sid}' ({s['mode']}, {s['timeline']['total_seconds']}s) ===", flush=True)
        api_prompt = compile_api_prompt(s["cfg"])
        t_seq = time.time()
        saved_files = asyncio.run(submit_and_watch_return_files(args.host, args.port, api_prompt))
        if not saved_files:
            raise RuntimeError(f"Sequence '{sid}' produced no output video file.")
        qa_frames = []
        if not args.no_qa_frames:
            qa_frames = extract_qa_frames(Path(saved_files[0]), proj_path.parent / "_qa_frames", sid)
        nar_entry_for_sid = (manifest.get("narrations") or {}).get(sid) or {}
        manifest.setdefault("sequences", {})[sid] = {
            "id": sid,
            "mode": s["mode"],
            "label": s["label"],
            "output_file": saved_files[0],
            "all_files": saved_files,
            "qa_frames": qa_frames,
            "elapsed_seconds": round(time.time() - t_seq, 1),
            "estimated_seconds": s["timeline"]["total_seconds"],
            "stale_for_audio": False,
            "drive_audio_hash": nar_entry_for_sid.get("drive_audio_hash") if nar_entry_for_sid.get("track_kind") == "dialogue_tts" else None,
        }
        # Any newly rendered or modified sequence invalidates any previously assembled master MP4
        manifest["master_video"] = None
        rendered_any = True
        _save_manifest(manifest_path, manifest)

        if args.free_between_sequences and idx < len(plan["sequences"]):
            try:
                free_comfy_vram(args.host, args.port)
            except Exception:
                pass

    master_path_str = None
    if args.assemble:
        seq_clips = []
        missing = []
        for idx_s, raw_seq in enumerate(project.get("sequences") or [], 1):
            sid = resolve_sequence_id(raw_seq, idx_s)
            entry = manifest.get("sequences", {}).get(sid)
            if entry and entry.get("output_file") and Path(entry["output_file"]).is_file():
                seq_clips.append((sid, Path(entry["output_file"])))
            else:
                missing.append(sid)
        if missing:
            print(f"Skipping master assembly; unrendered sequences remaining: {missing}")
        elif seq_clips:
            master_out = studio_output_path(plan["project_id"], "05_master", f"{plan['project_id']}_MASTER.mp4")
            _, mix_meta = assemble_with_dual_track_audio(
                project,
                manifest,
                proj_path.parent,
                seq_clips,
                master_out,
                enable_audio_mix=(not args.no_audio_mix),
                bgm_spec=args.bgm,
                bgm_gain_db=args.bgm_gain_db,
                bgm_duck_ratio=args.bgm_duck_ratio,
                bgm_fade_in=args.bgm_fade_in,
                bgm_fade_out=args.bgm_fade_out,
                bgm_loop=(not args.no_bgm_loop),
            )
            master_path_str = str(master_out.resolve())
            manifest["master_video"] = master_path_str
            manifest["master_dual_track_mixed"] = mix_meta["dual_track_mixed"]
            manifest["master_bgm"] = mix_meta["bgm_path"]
            manifest["master_audio_qa"] = mix_meta["audio_qa"]
            _save_manifest(manifest_path, manifest)
            print(
                f"Assembled master film: {master_path_str} "
                f"(dual_track_mixed={mix_meta['dual_track_mixed']}, bgm={mix_meta['bgm_path'] or 'none'})"
            )
    else:
        print_review_summary(project, manifest, proj_path)

    status_label = "completed" if master_path_str else "sequences_rendered_pending_review"
    print(json.dumps({
        "status": status_label,
        "project_id": plan["project_id"],
        "rendered_this_run": rendered_any,
        "total_elapsed_seconds": round(time.time() - t_all, 1),
        "manifest": str(manifest_path),
        "master_video": master_path_str,
        "sequences": manifest.get("sequences", {}),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
