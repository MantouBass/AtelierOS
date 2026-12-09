#!/usr/bin/env python3
"""End-to-end orchestrator & --dry-run Linter for ComfyUI-native YuE2 Music Studio.

Stages (Human-in-the-Loop):
  --list-backends  Inspect installed YuE2 models & pluggable T2I cover-art backends
  --dry-run        Run M1-M7 Linter (model presence, style, lyrics/duration, ABC, cover art)
  --abc-only       Generate or transcribe editable ABC score without diffusion
  --singer-audition  Design a local 48kHz singer pool before rendering; select, bind or skip
  --swap-voice     Apply L4 to a selected song using a locked singer or a reference file
  --render         Render YuE2 music takes via ComfyUI + auto librosa/ffprobe QA
  --cover-art      Generate 1:1 album cover via pluggable ComfyUI T2I backend
  --select <take>  Select winning take in project.json
  --master         Two-pass -14 LUFS mastering -> FLAC + 320k MP3 with cover & lyrics tags

NOTE: Never auto-stops ComfyUI. Use start_comfyui.cmd / stop_comfyui.cmd manually.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from subprocess import SubprocessError
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from audio_qa import analyze_audio, master_audio  # noqa: E402
from cover_art import (  # noqa: E402
    generate_cover_art,
    list_cover_backends,
    validate_cover_art_config,
)
from music_config import (  # noqa: E402
    AUDIO_ENCODERS_DIR,
    CHECKPOINTS_DIR,
    DEFAULT_HOST,
    DEFAULT_PORT,
    MUSIC_OUTPUT_DIR,
    MUSIC_SUBDIRS,
    SHEETSAGE_URL,
    YUE2_CKPT_BF16_URL,
    YUE2_CKPT_URL,
    YUE2_LORAS_DIR,
    check_comfy_online,
    ensure_music_output_dirs,
    list_sheetsage_encoders,
    list_yue2_checkpoints,
    load_lora_catalog,
    music_output_dir,
    music_output_path,
    resolve_sheetsage_encoder,
    resolve_user_path,
    resolve_yue2_checkpoint,
    resolve_yue2_lora,
)
from run_yue2_comfy import (  # noqa: E402
    CREATIVITY_PRESETS,
    VALID_SAMPLERS,
    VALID_SCHEDULERS,
    apply_creativity_preset,
    execute_abc_only,
    execute_transcribe_only,
    execute_yue2_render,
)
from music_config import free_comfy_vram  # noqa: E402

SECTION_TAG_RE = re.compile(
    r"^\[(Intro|Verse(?:\s*\d*)?|Pre-Chorus|Chorus|Post-Chorus|Bridge|Instrumental(?:\s+Break|\s+Solo)?|Solo|Interlude|Outro|Hook|Rap)\]$",
    re.IGNORECASE,
)
COVER_TEXT_TRAP_RE = re.compile(
    r"(?i)(?:title\s+text|song\s+title\s+written|artist\s+name\s+printed|typography|lettering\s+saying|subtitle|watermark\s+text|写上歌名|加上标题文字|艺术字)"
)
_COVER_NEGATION_RE = re.compile(
    r"(?i)(?:\b(?:no|without|zero|never|avoid(?:ing)?|free\s+of|devoid\s+of|excluding|omit(?:ting)?)\b|不要|禁止|无任何|不含|避免)"
)
_COVER_POSITIVE_OVERRIDE_RE = re.compile(
    r"(?i)\b(?:but\s+with|except\s+for|with\s+(?:a|an|bold|large|clean|minimal)?|featuring|displaying|showing|including)\b"
)


def _find_cover_text_trap(prompt: str) -> str | None:
    """Return the first non-negated text/typography request in cover_art.prompt, or None."""
    if not prompt:
        return None
    for m in COVER_TEXT_TRAP_RE.finditer(prompt):
        # Inspect the current sentence/clause before the match so negated guards like
        # "no text, no title, no typography, no watermark" are NOT false-flagged.
        clause_start = max(
            prompt.rfind(".", 0, m.start()),
            prompt.rfind(";", 0, m.start()),
            prompt.rfind("!", 0, m.start()),
            prompt.rfind("?", 0, m.start()),
            prompt.rfind("。", 0, m.start()),
            prompt.rfind("\n", 0, m.start()),
        )
        prefix = prompt[clause_start + 1 : m.start()]
        neg_matches = list(_COVER_NEGATION_RE.finditer(prefix))
        if neg_matches:
            tail_after_neg = prefix[neg_matches[-1].end() :]
            if not _COVER_POSITIVE_OVERRIDE_RE.search(tail_after_neg):
                continue
        return m.group(0)
    return None
VOCAL_TIMBRE_ANCHOR_RE = re.compile(
    r"(?i)\b(?:baritone|bass|tenor|contralto|alto|mezzo|soprano|falsetto|raspy|gravelly|hoarse|smoky|husky|breathy|airy|crystalline|gritty|throaty|whispery|operatic|barked|staccato|vibrato|growl|scream|belted|belting|nasal|chesty|chest\s+voice)\b"
)
INSTRUMENTAL_VOCAL_POISON_RE = re.compile(
    r"(?i)\b(?:singing|choir|chanting|humming|spoken\s+words?|vocal\s+pads?|vocal\s+samples?|voice-like|breath\s+effects?|vocal\s+language)\b"
)
_INSTRUMENTAL_NEG_ITEM = (
    r"(?:vocal\s+samples?|vocal\s+pads?|vocal\s+tracks?|vocal\s+harmonies|"
    r"spoken\s+words?|breath\s+effects?|voice-like[^.;,]*|"
    r"vocals?|singing|choir|chanting|humming|lyrics?)"
)
_INSTRUMENTAL_NEG_LIST_SENTENCE_RE = re.compile(
    rf"(?i)(?:no\s+vocal\s+language\s*[:\-]\s*)?"
    rf"(?:no|without|zero)\s+{_INSTRUMENTAL_NEG_ITEM}"
    rf"(?:(?:\s*,\s*(?:and\s+|or\s+)?|\s+and\s+|\s+or\s+)(?:no\s+|without\s+|zero\s+)?{_INSTRUMENTAL_NEG_ITEM})*"
)


def _sanitize_instrumental_style(style: str) -> str:
    """Collapse verbose negative vocal laundry lists ('no singing, no choir, no humming...')
    into concise 'no vocals' so YuE2's attention heads do not hallucinate vocals."""
    if not style or not INSTRUMENTAL_VOCAL_POISON_RE.search(style):
        return style
    cleaned = _INSTRUMENTAL_NEG_LIST_SENTENCE_RE.sub("No vocals", style)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    cleaned = re.sub(r"(?i)(?:no\s+vocals\s*[,.;]\s*){2,}", "No vocals. ", cleaned)
    return cleaned


def _count_lyric_units(lyrics: str) -> tuple[int, int]:
    """Return (cjk_chars, latin_words) excluding [Section] headers."""
    lines = [ln.strip() for ln in lyrics.splitlines() if ln.strip() and not ln.strip().startswith("[")]
    body = " ".join(lines)
    cjk = len(re.findall(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]", body))
    latin = len(re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", body))
    return cjk, latin


def check_abc_singability(abc_text: str) -> list[str]:
    """Detect collapsed/unsingable vocal melody lines in generated ABC scores.

    High abc_temperature or abc_repetition_penalty can make YuE2GenerateABC emit
    extreme 4-octave leaps (e.g. D,, / c'') or sparse whole-bar drones on V: Vocal,
    which directly causes slurred/unintelligible Mandarin lyrics.
    """
    if not abc_text or not abc_text.strip():
        return []
    vocal_lines: list[str] = []
    in_vocal = False
    for raw in abc_text.splitlines():
        ln = raw.strip()
        if not ln or ln.startswith("%"):
            continue
        if ln.startswith("V:"):
            in_vocal = "vocal" in ln.lower()
            continue
        if in_vocal and not re.match(r"^[A-Za-z]:", ln):
            vocal_lines.append(ln)
    if not vocal_lines:
        return []
    body = " ".join(vocal_lines)
    cleaned = re.sub(r'"[^"]*"', " ", body)
    warns: list[str] = []
    extreme_low = re.findall(r"[A-G],,", cleaned)
    extreme_high = re.findall(r"[a-g]''", cleaned)
    if len(extreme_low) + len(extreme_high) >= 2:
        warns.append(
            f"ABC Vocal track has extreme unsingable octaves ({len(extreme_low)} low ',,' / "
            f"{len(extreme_high)} high \"''\") — high risk of slurred/mispronounced lyrics; lower abc_temp/rep"
        )
    bars = [b.strip() for b in cleaned.split("|") if b.strip()]
    if len(bars) >= 12:
        sparse_bars = sum(1 for b in bars if re.fullmatch(r"(?:[Zz]\d*|[A-Ga-g][,']*\d*-?)", b))
        if sparse_bars / len(bars) > 0.72:
            warns.append(
                f"ABC Vocal track is overly sparse ({sparse_bars}/{len(bars)} whole-bar rests/drones) — "
                "lyrics may crowd or blur"
            )
    return warns


def _load_project(project_path: Path) -> dict[str, Any]:
    if not project_path.is_file():
        raise FileNotFoundError(f"Project JSON not found: {project_path}")
    return json.loads(project_path.read_text(encoding="utf-8"))


def _save_project(project_path: Path, data: dict[str, Any]) -> None:
    project_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = project_path.with_name(f"{project_path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, project_path)


def _resolve_abc_text(
    spec: dict[str, Any],
    project_dir: Path,
    override_abc_file: str | None = None,
    project_id: str | None = None,
) -> str:
    pid = project_id or str(spec.get("project_id") or project_dir.name)
    scores_dir = music_output_dir(pid, MUSIC_SUBDIRS["scores"])
    if override_abc_file:
        p = resolve_user_path(override_abc_file, base_dir=project_dir)
        if not p.is_file() and (scores_dir / override_abc_file).is_file():
            p = (scores_dir / override_abc_file).resolve()
        if not p.is_file():
            raise FileNotFoundError(f"ABC score file not found: {p}")
        return p.read_text(encoding="utf-8").strip()
    if spec.get("abc_file"):
        p = resolve_user_path(str(spec["abc_file"]), base_dir=project_dir)
        if not p.is_file() and (scores_dir / str(spec["abc_file"])).is_file():
            p = (scores_dir / str(spec["abc_file"])).resolve()
        if p.is_file():
            return p.read_text(encoding="utf-8").strip()
    return str(spec.get("abc") or "").strip()


def _parse_cli_lora(raw: str) -> dict[str, Any]:
    """Parse --lora id[:ar[:nar]] into a LoRA dict."""
    parts = [p.strip() for p in raw.split(":")]
    item: dict[str, Any] = {"name": parts[0]}
    if len(parts) >= 2 and parts[1] != "":
        item["ar_scale"] = float(parts[1])
    if len(parts) >= 3 and parts[2] != "":
        item["nar_scale"] = float(parts[2])
    return item


def lint_project(
    spec: dict[str, Any],
    project_dir: Path,
    override_abc_file: str | None = None,
    override_cover_backend: str | None = None,
    extra_loras: list[dict[str, Any]] | None = None,
    allow_boundary_lyrics: bool = False,
) -> tuple[list[str], list[str], dict[str, Any]]:
    """Run M1-M7 YuE2 Music Studio Linter. Returns (errors, warnings, resolved_info)."""
    errors: list[str] = []
    warnings: list[str] = []

    mode = str(spec.get("mode") or "text_to_music").strip().lower()
    if mode not in ("text_to_music", "cover", "instrumental"):
        errors.append(f"[M0] Invalid mode '{mode}'. Use 'text_to_music', 'cover', or 'instrumental'.")

    # M1: Model readiness in ComfyUI
    ckpt_name, ckpt_path = resolve_yue2_checkpoint(spec.get("ckpt_name"))
    if ckpt_path is None:
        errors.append(
            f"[M1] YuE2 checkpoint '{ckpt_name}' not found in {CHECKPOINTS_DIR}.\n"
            f"     Download INT8 (recommended for 16GB VRAM): {YUE2_CKPT_URL}\n"
            f"     Or BF16: {YUE2_CKPT_BF16_URL}"
        )

    enc_name, enc_path = resolve_sheetsage_encoder(spec.get("audio_encoder_name"))
    manual_abc = ""
    try:
        manual_abc = _resolve_abc_text(spec, project_dir, override_abc_file)
    except Exception as exc:
        errors.append(f"[M4] {exc}")

    if mode == "cover" and not manual_abc:
        if enc_path is None:
            errors.append(
                f"[M1] SheetSage2 audio encoder '{enc_name}' not found in {AUDIO_ENCODERS_DIR}.\n"
                f"     Download: {SHEETSAGE_URL}"
            )

    # M2: Style prompt quality
    style = str(spec.get("style") or "").strip()
    if not style:
        errors.append("[M2] 'style' is empty. Provide an English musical style/arrangement prompt.")
    else:
        cjk_in_style = len(re.findall(r"[\u4e00-\u9fff]", style))
        if cjk_in_style > 0:
            warnings.append(
                "[M2] 'style' contains Chinese characters; YuE2 responds best to rich English arrangement tags "
                "(e.g. 'Mandarin poetic folk-rock, warm male vocal, guqin, 76 BPM, G minor')."
            )
        if not re.search(r"\bbpm\b|\btempo\b", style, re.IGNORECASE):
            warnings.append("[M2] 'style' has no BPM/tempo hint (e.g. '92 BPM'). Adding BPM stabilizes pacing.")
        if mode == "instrumental":
            if not re.search(r"\binstrumental\b|no\s+vocals?", style, re.IGNORECASE):
                warnings.append("[M2] Instrumental mode should explicitly state 'instrumental, no vocals' in 'style'.")
            if INSTRUMENTAL_VOCAL_POISON_RE.search(style):
                warnings.append(
                    "[M2] Instrumental 'style' repeats vocal words (singing/choir/humming/chanting/voice-like), "
                    "which can trigger vocal hallucination in YuE2 (auto-cleaned to concise 'no vocals' on render)."
                )
        elif mode != "instrumental" and not VOCAL_TIMBRE_ANCHOR_RE.search(style):
            warnings.append(
                "[M2] 'style' lacks specific vocal register/timbre anchors (e.g. baritone, tenor, contralto, raspy, smoky, breathy, operatic). "
                "Generic 'male/female vocal' tends to collapse to the same default YuE2 voice."
            )

    # M3: Lyrics structure & duration budget
    lyrics = str(spec.get("lyrics") or "").strip()
    max_duration = float(spec.get("max_duration") or 240.0)
    cjk_cnt, latin_cnt = _count_lyric_units(lyrics)
    if mode == "instrumental":
        if cjk_cnt + latin_cnt > 0:
            errors.append(
                "[M3] Instrumental mode must NOT contain sung lyrics (keep only section markers like "
                "[Intro], [Instrumental], [Outro], or leave lyrics empty)."
            )
    else:
        if not lyrics:
            errors.append("[M3] Vocal song has empty 'lyrics'. Provide structured lyrics or switch mode='instrumental'.")
        else:
            raw_tags = [ln.strip() for ln in lyrics.splitlines() if ln.strip().startswith("[") and ln.strip().endswith("]")]
            if not raw_tags:
                warnings.append(
                    "[M3] Lyrics have no section markers ([Intro], [Verse 1], [Chorus], [Outro]). "
                    "Structured markers dramatically improve YuE2 song form."
                )
            else:
                unknown_tags = [t for t in raw_tags if not SECTION_TAG_RE.match(t)]
                if unknown_tags:
                    warnings.append(f"[M3] Non-standard lyric section tags: {unknown_tags}")
            # Guard against sung lines inside [Intro]/[Outro] which cause boundary drift & extra improvised words
            sec_blocks: dict[str, list[str]] = {}
            cur_sec = ""
            for raw_ln in lyrics.splitlines():
                s_ln = raw_ln.strip()
                if not s_ln:
                    continue
                if s_ln.startswith("[") and s_ln.endswith("]"):
                    cur_sec = s_ln[1:-1].strip().lower()
                    sec_blocks.setdefault(cur_sec, [])
                elif cur_sec:
                    sec_blocks.setdefault(cur_sec, []).append(s_ln)
            allow_bl = bool(allow_boundary_lyrics or spec.get("allow_boundary_lyrics", False))
            for boundary_tag in ("intro", "outro"):
                if sec_blocks.get(boundary_tag):
                    msg = (
                        f"[M3] [{boundary_tag.title()}] contains sung lyrics — YuE2 frequently misaligns or improvises "
                        f"extra filler words at song boundaries. Keep [{boundary_tag.title()}] pure instrumental "
                        "and place all sung lines inside [Verse]/[Pre-Chorus]/[Chorus]/[Bridge] "
                        "(or explicitly set allow_boundary_lyrics=true / --allow-boundary-lyrics to override)."
                    )
                    if allow_bl:
                        warnings.append(msg)
                    else:
                        errors.append(msg)
            # Rough natural duration estimate: ~2.6 CJK chars/sec or ~2.2 English words/sec + 25s intro/breaks
            est_sec = (cjk_cnt / 2.6) + (latin_cnt / 2.2) + 25.0
            if est_sec > max_duration * 0.95:
                warnings.append(
                    f"[M3] Lyrics ({cjk_cnt} CJK / {latin_cnt} words -> est. ~{est_sec:.0f}s) may exceed "
                    f"max_duration={max_duration:.0f}s and get cut off! Raise max_duration or trim verses."
                )

    # M4: ABC score validation
    if manual_abc:
        if "X:" not in manual_abc or "K:" not in manual_abc:
            errors.append("[M4] Manual/file ABC score is missing required ABC headers ('X:' and 'K:').")

    # M5: Reference audio for cover mode
    ref_audio_path: Path | None = None
    if mode == "cover" and not manual_abc:
        ref_raw = str(spec.get("reference_audio") or "").strip()
        if not ref_raw:
            errors.append("[M5] Cover mode requires 'reference_audio' path (or pre-transcribed 'abc' / 'abc_file').")
        else:
            ref_audio_path = resolve_user_path(ref_raw, base_dir=project_dir)
            if not ref_audio_path.is_file():
                errors.append(f"[M5] Reference audio file not found: {ref_audio_path}")

    # M6: Cover art pluggable backend & anti-text guard
    cover_cfg = dict(spec.get("cover_art") or {})
    if override_cover_backend:
        cover_cfg["backend"] = override_cover_backend
    cover_enabled = bool(cover_cfg.get("enabled", bool(cover_cfg.get("prompt"))))
    if cover_enabled:
        cprompt = str(cover_cfg.get("prompt") or "")
        trap_hit = _find_cover_text_trap(cprompt)
        if trap_hit:
            errors.append(
                f"[M6] cover_art.prompt asks for text/title/typography/watermark (matched '{trap_hit}'). "
                "Keep album covers 100% clean unobstructed artwork with ZERO text."
            )
        _, c_errs = validate_cover_art_config(cover_cfg, base_dir=project_dir)
        for ce in c_errs:
            errors.append(f"[M6] {ce}")

    # M7: Sampler, preset & batch/multi-seed sanity + Mandarin clarity hard guard
    preset_name = str(spec.get("preset") or spec.get("creativity_preset") or "standard").strip().lower()
    if preset_name not in CREATIVITY_PRESETS:
        errors.append(f"[M7] Invalid preset '{preset_name}'. Valid: {list(CREATIVITY_PRESETS.keys())}")
    if mode != "instrumental":
        eff_abc_temp = spec.get("abc_temperature")
        eff_abc_rep = spec.get("abc_repetition_penalty")
        eff_cfg = spec.get("cfg_scale")
        if eff_abc_temp is not None and float(eff_abc_temp) > 0.88:
            errors.append(
                f"[M7] abc_temperature={eff_abc_temp} exceeds Mandarin clarity ceiling (<=0.88; standard=0.70, creative=0.82). "
                "Higher values corrupt V: Vocal octaves and blur lyrics."
            )
        if eff_abc_rep is not None and float(eff_abc_rep) > 1.015:
            errors.append(
                f"[M7] abc_repetition_penalty={eff_abc_rep} exceeds clarity ceiling (<=1.015; standard=1.005, creative=1.01). "
                "Higher values cause sparse whole-bar vocal collapses."
            )
        if eff_cfg is not None and float(eff_cfg) > 1.05:
            errors.append(
                f"[M7] cfg_scale={eff_cfg} exceeds YuE2 clarity ceiling (<=1.05; official ABC=1.0, off=1.01-1.02). "
                "Higher CFG distorts vocal phonemes."
            )
        # Also validate per-seed vocal_variants overrides against Mandarin clarity ceilings
        for v_idx, var in enumerate(spec.get("vocal_variants") or [], 1):
            if not isinstance(var, dict):
                continue
            v_cfg = var.get("cfg_scale")
            v_at = var.get("abc_temperature")
            v_rep = var.get("abc_repetition_penalty")
            if v_cfg is not None and float(v_cfg) > 1.05:
                errors.append(
                    f"[M7] vocal_variants[{v_idx}].cfg_scale={v_cfg} exceeds clarity ceiling (<=1.05)."
                )
            if v_at is not None and float(v_at) > 0.88:
                errors.append(
                    f"[M7] vocal_variants[{v_idx}].abc_temperature={v_at} exceeds clarity ceiling (<=0.88)."
                )
            if v_rep is not None and float(v_rep) > 1.015:
                errors.append(
                    f"[M7] vocal_variants[{v_idx}].abc_repetition_penalty={v_rep} exceeds clarity ceiling (<=1.015)."
                )
    num_seeds = int(spec.get("num_seeds", 1))
    batch_size = int(spec.get("batch_size", 1 if num_seeds > 1 else 2))
    steps = int(spec.get("steps", 32))
    sampler_name = str(spec.get("sampler_name") or "dpm_2")
    scheduler = str(spec.get("scheduler") or "sgm_uniform")
    if num_seeds < 1 or num_seeds > 6:
        warnings.append(f"[M7] num_seeds={num_seeds} is outside recommended 1–4 range.")
    if batch_size < 1 or batch_size > 4:
        warnings.append(f"[M7] batch_size={batch_size} is unusual (recommended 1–2 on 16GB VRAM).")
    if num_seeds == 1 and batch_size >= 2:
        warnings.append(
            "[M7] Tip: batch_size>=2 with num_seeds=1 shares the same AR melody/vocal seed. "
            "Use --num-seeds 2 --batch-size 1 for genuinely distinct melodies & vocal performances!"
        )
    if steps < 12 or steps > 80:
        warnings.append(f"[M7] steps={steps} is outside typical YuE2 range (24–50; default 32).")
    if sampler_name not in VALID_SAMPLERS:
        warnings.append(f"[M7] sampler_name '{sampler_name}' is non-standard (official blueprint uses 'dpm_2').")
    if scheduler not in VALID_SCHEDULERS:
        warnings.append(f"[M7] scheduler '{scheduler}' is non-standard (official blueprint uses 'sgm_uniform').")

    # M8: Native ComfyUI LoRA chain resolution & scale bounds
    raw_loras = list(spec.get("loras") or [])
    if extra_loras:
        raw_loras.extend(extra_loras)
    resolved_loras: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_loras):
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict) or not item.get("name"):
            errors.append(f"[M8] loras[{idx}] must be a LoRA ID string or dict with 'name'.")
            continue
        lora_name, cat_entry = resolve_yue2_lora(str(item["name"]))
        if not lora_name:
            errors.append(
                f"[M8] LoRA '{item['name']}' not found in {YUE2_LORAS_DIR}. "
                "Run --list-backends to view installed YuE2 LoRAs."
            )
            continue
        default_ar = float(cat_entry.get("recommended_ar_scale", 1.0)) if cat_entry else 1.0
        default_nar = float(cat_entry.get("recommended_nar_scale", 0.0)) if cat_entry else 0.0
        ar_scale = float(item.get("ar_scale", item.get("strength_clip", default_ar)))
        nar_scale = float(item.get("nar_scale", item.get("strength_model", default_nar)))
        if not (-2.0 <= ar_scale <= 2.0) or not (-2.0 <= nar_scale <= 2.0):
            warnings.append(
                f"[M8] LoRA '{item['name']}' scales (ar={ar_scale}, nar={nar_scale}) outside [-2.0, 2.0]."
            )
        lid = str(cat_entry.get("id") if cat_entry else Path(lora_name).stem)
        if lid in ("yue2-slider-male", "yue2-slider-female") and ar_scale > 0.45:
            warnings.append(
                f"[M8] '{lid}' at ar_scale={ar_scale} pulls toward generic average timbre; "
                "prefer <=0.35 or rely on 4-dim vocal descriptors (keep cfg_scale within <=1.05 clarity ceiling)."
            )
        resolved_loras.append(
            {
                "id": lid,
                "lora_name": lora_name,
                "ar_scale": ar_scale,
                "nar_scale": nar_scale,
            }
        )

    # Auto-attach official yue2-instrumental AR LoRA in instrumental mode unless disabled
    if mode == "instrumental" and bool(spec.get("auto_instrumental_lora", True)):
        has_inst_lora = any(
            str(lr.get("id") or "").lower() == "yue2-instrumental"
            or "instrumental" in str(lr.get("lora_name") or "").lower()
            for lr in resolved_loras
        )
        if not has_inst_lora:
            inst_name, _ = resolve_yue2_lora("yue2-instrumental")
            if inst_name:
                resolved_loras.insert(
                    0,
                    {
                        "id": "yue2-instrumental",
                        "lora_name": inst_name,
                        "ar_scale": 0.85,
                        "nar_scale": 0.0,
                        "auto_attached": True,
                    },
                )

    resolved = {
        "mode": mode,
        "preset": preset_name,
        "num_seeds": num_seeds,
        "batch_size": batch_size,
        "ckpt_name": ckpt_name,
        "ckpt_path": str(ckpt_path) if ckpt_path else None,
        "audio_encoder_name": enc_name,
        "audio_encoder_path": str(enc_path) if enc_path else None,
        "reference_audio_path": str(ref_audio_path) if ref_audio_path else None,
        "manual_abc_len": len(manual_abc),
        "cover_enabled": cover_enabled,
        "cover_backend": str(cover_cfg.get("backend") or ""),
        "cjk_chars": cjk_cnt,
        "latin_words": latin_cnt,
        "resolved_loras": resolved_loras,
    }
    return errors, warnings, resolved


def _print_backends_report() -> None:
    print("=== ComfyUI Native YuE2 Models ===")
    ckpts = list_yue2_checkpoints()
    encs = list_sheetsage_encoders()
    print(f"  Checkpoints dir   : {CHECKPOINTS_DIR}")
    print(f"  Installed YuE2    : {ckpts if ckpts else '(none yet — download yue2_3b_int8_convrot.safetensors)'}")
    print(f"  Audio encoders dir: {AUDIO_ENCODERS_DIR}")
    print(f"  Installed Cover   : {encs if encs else '(none yet — optional sheetsage2_bf16.safetensors)'}")
    print("\n=== Dedicated Output Directory (AI_Music_Studio) ===")
    print(f"  Output root       : {MUSIC_OUTPUT_DIR}")
    print(f"  Typed subfolders  : {', '.join(MUSIC_SUBDIRS.values())}")
    print("\n=== Installed Native ComfyUI YuE2 LoRAs ===")
    catalog = load_lora_catalog()
    print(f"  LoRAs dir         : {YUE2_LORAS_DIR} ({len(catalog)} installed)")
    for kind in ("style", "slider", "companion"):
        group = [c for c in catalog if c.get("kind") == kind]
        if not group:
            continue
        print(f"  [{kind.upper()} ({len(group)})]")
        for c in group:
            trig = f" | trigger: {c['trigger']}" if c.get("trigger") else ""
            print(
                f"    - {c['id']:30s} ({c.get('name_zh', '')}) "
                f"[ar={c.get('recommended_ar_scale', 1.0)}, nar={c.get('recommended_nar_scale', 0.0)}]{trig}"
            )
    print("\n=== Creativity Presets (--preset) ===")
    for pname, pcfg in CREATIVITY_PRESETS.items():
        print(
            f"  - {pname:10s}: {pcfg['description']} "
            f"[abc_planning={pcfg['abc_planning']}, abc_temp={pcfg['abc_temperature']}, "
            f"abc_top_k={pcfg['abc_top_k']}, cfg={pcfg['cfg_scale']}]"
        )
    print("\n=== Album Cover-Art Backend (Locked: Krea2 two_pass only) ===")
    for b in list_cover_backends():
        print(f"  - {b['backend_id']}: {b['display_name']} [{b['workflow_filename']}]")
        if b.get("strengths"):
            print(f"      {b['strengths']}")
        styles = b.get("styles") or {}
        if styles:
            style_keys = [k for k in styles.keys() if not k.startswith("_")]
            print(f"      styles       : {', '.join(style_keys)}")
            if styles.get("_lora_presets"):
                print(f"      lora_presets : {styles['_lora_presets']}")
    try:
        from voice_swap import check_l4_status
        l4 = check_l4_status()
        print("\n=== L4 Singing Voice-Swap & Custom Timbre (UVR-MDX-NET + Seed-VC 44k + VoxCPM2) ===")
        print(f"  MDX Vocal-Sep      : {'OK' if l4['audio_separator_vendor'] else 'MISSING'} ({l4.get('separator_model', 'UVR-MDX-NET-Voc_FT.onnx')}, cached: {l4['bs_roformer_cached']})")
        print(f"  Seed-VC 44k vendor : {'OK' if l4['seed_vc_vendor'] else 'MISSING'} (ckpt cached: {l4['seed_vc_cached']})")
        print(f"  VoxCPM2 48kHz VoiceDesign: {'READY (--singer-audition)' if l4['voxcpm2_ready'] else 'MISSING'}")
        voices = l4["available_studio_voices"]
        print(f"  Studio Voices ({len(voices)}) : {', '.join(voices[:12]) if voices else '(none in ComfyUI/input)'}")
    except Exception as exc:
        print(f"\n=== L4 Singing Voice-Swap ===\n  (unavailable: {exc})")


def _build_render_cfg(
    spec: dict[str, Any],
    resolved: dict[str, Any],
    abc_text: str,
    args: argparse.Namespace,
) -> dict[str, Any]:
    cfg = dict(spec)
    cfg["ckpt_name"] = resolved["ckpt_name"]
    cfg["audio_encoder_name"] = resolved["audio_encoder_name"]
    cfg["abc"] = abc_text
    cfg["resolved_loras"] = resolved.get("resolved_loras") or []
    preset_override = args.preset or cfg.get("preset") or cfg.get("creativity_preset") or "standard"
    # If CLI --preset explicitly set, clear inherited preset fields so CLI preset takes effect cleanly
    if args.preset:
        for k in ("abc_planning", "abc_temperature", "abc_top_p", "abc_top_k", "abc_repetition_penalty", "cfg_scale"):
            cfg.pop(k, None)
    cfg = apply_creativity_preset(cfg, preset_name=preset_override)
    if args.abc_temp is not None:
        cfg["abc_temperature"] = args.abc_temp
    if args.abc_rep_penalty is not None:
        cfg["abc_repetition_penalty"] = args.abc_rep_penalty
    if args.cfg_scale is not None:
        cfg["cfg_scale"] = args.cfg_scale
    if args.no_abc:
        cfg["abc_planning"] = False
    if args.batch_size is not None:
        cfg["batch_size"] = args.batch_size
    elif args.num_seeds is not None and args.num_seeds > 1 and "batch_size" not in spec:
        cfg["batch_size"] = 1
    if args.steps is not None:
        cfg["steps"] = args.steps
    if args.seed is not None:
        cfg["seed"] = args.seed
        if cfg.get("lm_seed") is None:
            cfg["lm_seed"] = args.seed
    if args.lm_seed is not None:
        cfg["lm_seed"] = args.lm_seed

    # Instrumental mode runtime hardening:
    # 1) Strip vocal-word laundry lists ('no singing, no choir, no humming...') that trigger vocal leakage
    # 2) Ensure structural [Intro]/[Instrumental]/[Outro] markers so ABC terminates cleanly
    # 3) Use safe repetition_penalty=1.04 & max_abc_tokens=3072 to prevent yue2-instrumental LoRA ABC looping
    if str(cfg.get("mode") or "").strip().lower() == "instrumental":
        orig_style = str(cfg.get("style") or "")
        clean_style = _sanitize_instrumental_style(orig_style)
        if clean_style != orig_style:
            print("[YuE2-Instrumental] Sanitized negative vocal word list in 'style' -> concise 'no vocals'.", flush=True)
            cfg["style"] = clean_style
        if not str(cfg.get("lyrics") or "").strip():
            cfg["lyrics"] = "[Intro]\n\n[Instrumental]\n\n[Outro]"
        if "abc_repetition_penalty" not in spec:
            cfg["abc_repetition_penalty"] = max(float(cfg.get("abc_repetition_penalty", 1.005)), 1.04)
        if "max_abc_tokens" not in spec:
            cfg["max_abc_tokens"] = 3072

    return cfg


_DUET_RE = re.compile(r"duet|dual[\s_-]+vocals?|(?:male\s*(?:[+&/]|and|with)\s*female|"
                      r"female\s*(?:[+&/]|and|with)\s*male)|男女|合唱|对唱", re.I)


def detect_vocal_mode(spec: dict) -> str:
    if str(spec.get("mode") or "").strip().lower() == "instrumental":
        return "instrumental"
    if spec.get("vocal_mode") in ("solo", "duet"):
        return spec["vocal_mode"]
    return "duet" if any(_DUET_RE.search(str(spec.get(k) or "")) for k in ("style", "lyrics")) else "solo"


def _swap_reference(spec: dict, slot: str, request: str, project_dir: Path) -> str | None:
    """Resolve project-relative uploads first. Bare cast-library names remain valid CLI inputs."""
    root = spec.get("singer_casting") or {}
    cast = root if slot == "lead" else root.get("co_singer") or {}
    lock = {} if root.get("skipped") or cast.get("skipped") else cast.get("locked_voice") or {}
    locked = lock.get("wav_path") or lock.get("path") or lock.get("source_path")
    override = spec.get("voice_ref_path" if slot == "lead" else "co_voice_ref_path")
    if request.lower() == "locked":
        request = locked or override
    elif request.lower() == "auto":
        request = override or locked
    if not request:
        return None
    path = resolve_user_path(request, base_dir=project_dir)
    return str(path) if path.is_file() else str(request)


def _align_singer_register(run_cfg: dict, spec: dict) -> None:
    casting = spec.get("singer_casting") or {}
    mode = detect_vocal_mode(spec)
    style = str(run_cfg.get("style") or "")
    if mode == "instrumental" or casting.get("skipped"):
        return
    hint = str((casting.get("locked_voice") or {}).get("english_vocal_hint") or "").strip()
    if mode == "duet":
        # Never inject a solo profile. Keep an existing duet direction verbatim.
        partner = casting.get("co_singer") or {}
        other = str((partner.get("locked_voice") or {}).get("english_vocal_hint") or "").strip()
        if (hint and other and not partner.get("skipped") and not _DUET_RE.search(style)
                and not re.search(r"baritone|bass vocal|tenor|alto|soprano|男声|女声", style, re.I)):
            run_cfg["style"] = f"{style.rstrip(' .,;')}, duet registers: {hint} and {other}".strip(" ,")
        return
    if hint and hint.casefold() not in style.casefold():
        run_cfg["style"] = f"{style.rstrip(' .,;')}, {hint}".strip(" ,")


def _apply_singer_casting(args, spec: dict, project_id: str, project_dir: Path) -> None:
    from voice_swap import (archive_singer_to_cast_library, design_singer_auditions_voxcpm2,
                            materialize_voice_wav, probe_voice_profile, resolve_reference_voice, singer_file_stem)

    lead = dict(spec.get("singer_casting") or {})
    co = lead.pop("co_singer", None) or {}
    is_co = args.singer_slot == "co_singer"
    casting = dict(co if is_co else lead)
    out = music_output_dir(project_id, MUSIC_SUBDIRS["voice_swap"])
    if is_co:
        out /= "co_singer"  # identical take codes or singer names must not overwrite lead WAVs
    if args.skip_singer:
        lead.update(skipped=True, locked_voice=None, selected_take=None)
        if co:
            lead["co_singer"] = dict(co, locked_voice=None, selected_take=None)
        spec["singer_casting"] = lead
        print("[Casting] 已跳过歌手定声。")
        return
    if args.singer_audition:
        casting = design_singer_auditions_voxcpm2(
            instruct=args.singer_instruct or casting.get("instruct") or casting.get("singer_instruct") or "",
            voice_name=args.voice_name or casting.get("voice_name") or ("Partner" if is_co else "Singer"),
            project_id=project_id, out_dir=out,
            sample_text=args.voice_text or casting.get("sample_text") or casting.get("voice_text") or "",
            num_takes=args.audition_takes,
            seed=args.voice_seed, host=args.host, port=args.port)
        for t in casting["takes"]:
            print(f"[Casting] {t['take']} {t['label']} · {t['register_hint']} · F0={t['f0_median_hz']} Hz · "
                  f"centroid={t['centroid_hz']} Hz · score={t['score']} · {t['wav_path']}")
    elif args.select_singer_take or args.bind_singer:
        take = args.select_singer_take
        if take:
            entry = next((t for t in casting.get("takes", []) if t.get("take") == take), None)
            if not entry:
                raise ValueError(f"当前试音池没有 Take {take}，请先 --singer-audition。")
            src = resolve_user_path(entry["wav_path"], base_dir=project_dir)
            name = singer_file_stem(casting.get("voice_name") or "Singer")
        else:
            src = resolve_reference_voice(args.bind_singer, base_dir=project_dir)
            name = singer_file_stem(args.voice_name or src.stem)
            casting.update(voice_name=name, takes=[], engine="reference")
        profile = probe_voice_profile(src)
        wav = materialize_voice_wav(src, out / f"{name}_LOCKED.wav")
        casting.update(selected_take=take, skipped=False, locked_voice={
            "voice_name": name, "take": take, "wav_path": str(wav), "source_path": str(src), **profile})
        print(f"[Casting] 已锁定 {wav} · {profile['register_hint']} · F0={profile['f0_median_hz']} Hz")

    if args.archive_singer or args.select_singer_take:
        locked = casting.get("locked_voice") or {}
        if not locked.get("wav_path") or casting.get("skipped"):
            raise ValueError("归档前请先锁定歌手。")
        prefix = project_id + ("_co_singer" if is_co else "")
        label = args.archive_singer or f"{prefix}_{locked['voice_name']}"
        rec = archive_singer_to_cast_library(resolve_user_path(locked["wav_path"], base_dir=project_dir), label,
            {**{k: v for k, v in locked.items() if k not in ("archive_wav", "archive_json")},
             "source_project": project_id, "singer_slot": args.singer_slot,
             "instruct": casting.get("instruct") or casting.get("singer_instruct") or "",
             "sample_text": casting.get("sample_text") or casting.get("voice_text") or "", "engine": casting.get("engine")})
        locked.update(archive_wav=rec["wav_path"], archive_json=rec["metadata_path"])
        print(f"[Cast] {rec['wav_path']}")
    if is_co:
        lead.update(co_singer=casting, skipped=False)
    else:
        lead = casting
        if co:
            lead["co_singer"] = co
    spec["singer_casting"] = lead


def main() -> int:
    parser = argparse.ArgumentParser(description="ComfyUI-native YuE2 Music Studio orchestrator")
    parser.add_argument("--project", help="Path to project.json")
    parser.add_argument("--list-backends", action="store_true", help="List YuE2 models & pluggable T2I cover backends")
    parser.add_argument("--dry-run", action="store_true", help="Run M1-M7 Linter without touching GPU")
    parser.add_argument("--abc-only", action="store_true", help="Generate or transcribe editable ABC score only")
    parser.add_argument("--render", action="store_true", help="Render YuE2 music takes + auto QA")
    parser.add_argument("--cover-art", action="store_true", help="Generate album cover via pluggable T2I backend")
    parser.add_argument("--select", help="Select winning take filename or 1-based take index")
    parser.add_argument("--master", action="store_true", help="Master selected take (-14 LUFS FLAC + 320k MP3 + cover/lyrics)")
    parser.add_argument("--swap-voice", nargs="?", const="locked", metavar="locked|auto|PATH",
                        help="L4 after take selection; omit path to use the locked singer")
    parser.add_argument("--singer-slot", choices=("lead", "co_singer"), default="lead")
    parser.add_argument("--co-swap-voice", nargs="?", const="locked", metavar="locked|auto|PATH")
    parser.add_argument("--swap-target", choices=("all", "duet_both", "low_register", "high_register"), default="all")
    casting = parser.add_mutually_exclusive_group()
    casting.add_argument("--singer-audition", action="store_true", help="Create a local VoxCPM2 48kHz singer audition pool")
    casting.add_argument("--select-singer-take", type=str.upper, choices=("A", "B", "C"))
    casting.add_argument("--bind-singer", metavar="PATH", help="Lock a local or shelf reference instead of designing a voice")
    casting.add_argument("--skip-singer", action="store_true", help="Continue without a locked singer")
    parser.add_argument("--singer-instruct", default="", help="Positive acoustic description for VoiceDesign")
    parser.add_argument("--voice-name", help="Singer filename stem (default: Singer, or bound audio stem)")
    parser.add_argument("--audition-takes", type=int, choices=(1, 2, 3), default=3)
    parser.add_argument("--voice-text", default="", help="Custom audition text (default: lyrical Mandarin reading)")
    parser.add_argument("--voice-seed", type=int, help="Reproducible first audition seed")
    parser.add_argument("--archive-singer", metavar="LABEL", help="Archive the locked singer, optionally while selecting or binding")
    parser.add_argument("--vc-source", help="Optional override source audio for --swap-voice (defaults to selected_take or master_flac)")
    parser.add_argument("--vc-steps", type=int, default=45, help="Seed-VC diffusion steps (default 45 for crisp Mandarin consonants)")
    parser.add_argument("--vc-cfg", type=float, default=0.7, help="Seed-VC inference CFG rate (default 0.7)")
    parser.add_argument("--vc-shift", choices=("auto", "0", "12", "-12"), default="auto", help="F0-aware octave shift, or a fixed integer")
    parser.add_argument("--vc-gain-db", type=float, default=0.5, help="Vocal loudness offset dB relative to original stem (default +0.5)")
    parser.add_argument("--vc-reverb", default="rock", choices=["dry", "rock", "epic", "hall"], help="Studio vocal glue space (default rock)")
    parser.add_argument("--use-abc", help="Path to an edited .abc file to lock melody/chords during --render")
    parser.add_argument(
        "--preset",
        choices=list(CREATIVITY_PRESETS.keys()),
        help="Creativity preset: standard (default, crispest Mandarin) | creative (safe harmony boost) | wild_off (free improv)",
    )
    parser.add_argument("--num-seeds", type=int, help="Run N distinct lm_seeds for truly different melodies & vocal deliveries")
    parser.add_argument("--abc-temp", type=float, help="Override YuE2GenerateABC temperature (clarity ceiling <=0.88, e.g. 0.82)")
    parser.add_argument("--abc-rep-penalty", type=float, help="Override YuE2GenerateABC repetition_penalty (clarity ceiling <=1.015, e.g. 1.005)")
    parser.add_argument("--cfg-scale", type=float, help="Override YuE2GenerateMusic cfg_scale (clarity ceiling <=1.05, e.g. 1.02)")
    parser.add_argument("--allow-boundary-lyrics", action="store_true", help="Downgrade M3 [Intro]/[Outro] sung-lyrics hard error to warning")
    parser.add_argument("--no-abc", action="store_true", help="Disable ABC planning (cot='off' free improvisation)")
    parser.add_argument("--batch-size", type=int, help="Override NAR batch_size per lm_seed")
    parser.add_argument("--steps", type=int, help="Override KSampler diffusion steps (default 32)")
    parser.add_argument("--seed", type=int, help="Override sampler seed (and lm_seed if unset)")
    parser.add_argument("--lm-seed", type=int, help="Override AR melody/semantic lm_seed")
    parser.add_argument("--lora", action="append", default=[], help="Attach YuE2 LoRA: id[:ar_scale[:nar_scale]] (repeatable)")
    parser.add_argument("--cover-backend", help="Cover backend (locked to krea2 two_pass; alias kera2 accepted)")
    parser.add_argument("--cover-style", help="Override Krea2 cover_art.style (e.g. landscape_art, cinematic_director, raw_film_skin, anime_genesis)")
    parser.add_argument("--cover-lora-preset", help="Override Krea2 cover_art.lora_preset (comma-separated, e.g. guofeng_classic,epic_cinematic_light)")
    parser.add_argument("--cover-res", choices=["1080p", "2k", "4k"], help="Override cover_art.resolution preset (default 1080p 1:1)")
    parser.add_argument("--cover-seed", type=int, help="Override cover_art.seed")
    parser.add_argument("--target-lufs", type=float, default=-14.0, help="Master target integrated loudness (default -14.0)")
    parser.add_argument("--trim-start", type=float, default=None, help="Surgical start trim seconds before mastering / voice-swap master")
    parser.add_argument("--trim-end", type=float, default=None, help="Surgical end trim seconds (e.g. 272.0 to cleanly cut improvised outro)")
    parser.add_argument("--fade-out", type=float, default=0.0, help="Optional master fade-out seconds (default 0.0)")
    parser.add_argument("--no-trim-tail", action="store_true", help="Disable gentle tail-silence cleanup on --master")
    parser.add_argument("--no-free", action="store_true", help="Skip /free VRAM unload after ComfyUI execution")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()

    if args.co_swap_voice and not args.swap_voice:
        if args.swap_target == "all":
            parser.error("--co-swap-voice requires a register --swap-target")
        args.swap_voice = "auto"

    if args.list_backends:
        _print_backends_report()
        return 0

    if not args.project:
        parser.error("--project is required (unless using --list-backends).")

    project_path = resolve_user_path(args.project)
    project_dir = project_path.parent
    spec = _load_project(project_path)
    project_id = str(spec.get("project_id") or project_dir.name)
    out_root = music_output_dir(project_id)
    free_after = not args.no_free

    casting_action = bool(args.singer_audition or args.select_singer_take or args.bind_singer or args.skip_singer or args.archive_singer)
    if casting_action:
        if args.dry_run:
            parser.error("--dry-run is read-only; run casting actions separately.")
        if args.archive_singer and (args.singer_audition or args.skip_singer):
            parser.error("--archive-singer requires a locked voice, not an unselected or skipped pool.")
        if spec.get("mode") == "instrumental" and (args.singer_audition or args.select_singer_take or args.bind_singer):
            parser.error("纯音乐项目自动跳过定声。")
        try:
            _apply_singer_casting(args, spec, project_id, project_dir)
        except (ValueError, OSError, RuntimeError, SubprocessError) as exc:
            print(f"[Casting] {exc}", file=sys.stderr)
            return 2
        _save_project(project_path, spec)
        if not any((args.select, args.render, args.cover_art, args.abc_only, args.swap_voice, args.master)):
            return 0

    # Handle --select immediately (no ComfyUI needed)
    if args.select:
        takes_meta = spec.get("rendered_takes") or []
        chosen: str | None = None
        if args.select.isdigit():
            idx = int(args.select) - 1
            if 0 <= idx < len(takes_meta):
                chosen = takes_meta[idx]["file"]
        else:
            for t in takes_meta:
                if Path(t["file"]).name == args.select or t["file"] == args.select:
                    chosen = t["file"]
                    break
            if chosen is None:
                for base_try in (music_output_dir(project_id, MUSIC_SUBDIRS["takes_raw"]), project_dir):
                    cand = resolve_user_path(args.select, base_dir=base_try)
                    if cand.is_file():
                        chosen = str(cand)
                        break
        if not chosen:
            print(f"[ERROR] Could not resolve take '{args.select}'.", file=sys.stderr)
            return 1
        spec["selected_take"] = chosen
        _save_project(project_path, spec)
        print(f"[Select] Selected take locked in project.json: {chosen}")
        if not (args.master or args.cover_art or args.render or args.abc_only or args.dry_run or args.swap_voice):
            return 0

    extra_loras = [_parse_cli_lora(x) for x in (args.lora or [])]
    lint_spec = dict(spec)
    if args.cfg_scale is not None:
        lint_spec["cfg_scale"] = args.cfg_scale
    if args.abc_temp is not None:
        lint_spec["abc_temperature"] = args.abc_temp
    if args.abc_rep_penalty is not None:
        lint_spec["abc_repetition_penalty"] = args.abc_rep_penalty
    errors, warnings, resolved = lint_project(
        lint_spec,
        project_dir,
        override_abc_file=args.use_abc,
        override_cover_backend=args.cover_backend,
        extra_loras=extra_loras,
        allow_boundary_lyrics=args.allow_boundary_lyrics,
    )

    if args.dry_run or not any([args.abc_only, args.render, args.cover_art, args.master, args.swap_voice]):
        eff_preset = args.preset or resolved["preset"]
        eff_num_seeds = args.num_seeds if args.num_seeds is not None else resolved["num_seeds"]
        eff_batch = args.batch_size if args.batch_size is not None else (1 if args.num_seeds and args.num_seeds > 1 else resolved["batch_size"])
        print(f"=== AI Music Studio Dry-Run Linter ({project_id}) ===")
        print(f"  Output Root   : {out_root}")
        print(f"  Mode          : {resolved['mode']} | Preset: {eff_preset} | Audition: {eff_num_seeds} seed(s) x batch {eff_batch}")
        print(f"  Checkpoint    : {resolved['ckpt_name']} ({'OK' if resolved['ckpt_path'] else 'MISSING'})")
        if resolved["mode"] == "cover":
            print(f"  Audio Encoder : {resolved['audio_encoder_name']} ({'OK' if resolved['audio_encoder_path'] else 'MISSING'})")
        if resolved["resolved_loras"]:
            lora_desc = ", ".join(
                f"{l['id']}(ar={l['ar_scale']},nar={l['nar_scale']})" for l in resolved["resolved_loras"]
            )
            print(f"  LoRAs         : {lora_desc}")
        else:
            print("  LoRAs         : (none)")
        print(f"  Lyrics count  : {resolved['cjk_chars']} CJK chars / {resolved['latin_words']} Latin words")
        print(f"  Cover art     : {'enabled (' + (resolved['cover_backend'] or 'default') + ')' if resolved['cover_enabled'] else 'disabled'}")
        print(f"  ComfyUI       : {'ONLINE' if check_comfy_online(args.host, args.port) else 'OFFLINE'} ({args.host}:{args.port})")
        if warnings:
            print(f"\nWarnings ({len(warnings)}):")
            for w in warnings:
                print(f"  ! {w}")
        if errors:
            print(f"\nErrors ({len(errors)}):")
            for e in errors:
                print(f"  X {e}")
            return 2
        print("\n[OK] Linter passed with 0 errors.")
        return 0

    # Any GPU action requires ComfyUI online (except --master and local --swap-voice)
    needs_comfy = bool(args.abc_only or args.render or args.cover_art)
    if needs_comfy and not check_comfy_online(args.host, args.port):
        print(
            f"[ERROR] ComfyUI is not running at http://{args.host}:{args.port}.\n"
            "Start it manually with start_comfyui.cmd before running GPU stages.\n"
            "本机 ComfyUI 尚未启动，请点击页面中的「启动本机 ComfyUI」或顶栏「COMFY :8188」启动后再试。",
            file=sys.stderr,
        )
        return 1

    # Ensure dedicated ComfyUI/output/AI_Music_Studio/<project_id>/ typed subfolders exist
    out_dirs = ensure_music_output_dirs(project_id)

    # Stage: --abc-only
    if args.abc_only:
        abc_block_prefixes = ("[M0]", "[M1]", "[M5]") if resolved["mode"] == "cover" else ("[M0]", "[M1]", "[M2]", "[M5]")
        abc_errors = [e for e in errors if e.startswith(abc_block_prefixes)]
        if abc_errors:
            print("[ERROR] Blocked by Linter:\n" + "\n".join(abc_errors), file=sys.stderr)
            return 2
        abc_text = _resolve_abc_text(spec, project_dir, args.use_abc, project_id=project_id)
        cfg = _build_render_cfg(spec, resolved, abc_text, args)
        if resolved["mode"] == "cover":
            ref_path = Path(resolved["reference_audio_path"])
            out = execute_transcribe_only(cfg, ref_path, host=args.host, port=args.port, free_after=free_after)
        else:
            out = execute_abc_only(cfg, host=args.host, port=args.port, free_after=free_after)
        abc_out_path = music_output_path(project_id, MUSIC_SUBDIRS["scores"], "score.abc")
        abc_out_path.write_text(out["abc"].strip() + "\n", encoding="utf-8")
        spec["abc_file"] = str(abc_out_path)
        _save_project(project_path, spec)
        print(f"[ABC] Saved editable score ({len(out['abc'])} chars, {out['elapsed_sec']}s) -> {abc_out_path}")

    # Stage: --render (supports true multi-seed auditioning via --num-seeds N)
    if args.render:
        render_errors = [e for e in errors if not e.startswith("[M6]")]
        if render_errors:
            print("[ERROR] Blocked by Linter:\n" + "\n".join(render_errors), file=sys.stderr)
            return 2
        abc_text = _resolve_abc_text(spec, project_dir, args.use_abc, project_id=project_id)
        base_cfg = _build_render_cfg(spec, resolved, abc_text, args)
        num_seeds = int(args.num_seeds if args.num_seeds is not None else spec.get("num_seeds", 1))
        if num_seeds < 1:
            num_seeds = 1
        if num_seeds > 1 and args.batch_size is None and "batch_size" not in spec:
            base_cfg["batch_size"] = 1

        scores_dir = out_dirs["scores"]
        takes_dir = out_dirs["takes_raw"]
        stamp = time.strftime("%Y%m%d_%H%M%S")
        ref_path = Path(resolved["reference_audio_path"]) if resolved["reference_audio_path"] else None
        vocal_variants = spec.get("vocal_variants") if isinstance(spec.get("vocal_variants"), list) else []

        qa_entries: list[dict[str, Any]] = []
        total_elapsed = 0.0
        last_res: dict[str, Any] = {}
        max_dur = float(base_cfg.get("max_duration") or 240.0)

        for s_idx in range(1, num_seeds + 1):
            run_cfg = dict(base_cfg)
            if num_seeds > 1:
                if s_idx > 1 or (args.lm_seed is None and args.seed is None):
                    run_cfg.pop("lm_seed", None)
                    run_cfg.pop("seed", None)
                take_prefix = f"{project_id}_{stamp}_s{s_idx:02d}"
            else:
                take_prefix = f"{project_id}_{stamp}"

            # Optional per-seed vocal style variant override/append
            if s_idx <= len(vocal_variants) and vocal_variants[s_idx - 1]:
                var = vocal_variants[s_idx - 1]
                if isinstance(var, str):
                    run_cfg["style"] = f"{run_cfg['style']}. Vocal variation focus: {var}"
                elif isinstance(var, dict):
                    if var.get("style"):
                        run_cfg["style"] = str(var["style"])
                    elif var.get("style_append"):
                        run_cfg["style"] = f"{run_cfg['style']}. {var['style_append']}"
                    if var.get("preset"):
                        for k in (
                            "abc_planning",
                            "abc_temperature",
                            "abc_top_p",
                            "abc_top_k",
                            "abc_repetition_penalty",
                            "temperature",
                            "top_p",
                            "top_k",
                            "repetition_penalty",
                            "cfg_scale",
                        ):
                            run_cfg.pop(k, None)
                        run_cfg = apply_creativity_preset(run_cfg, preset_name=str(var["preset"]))
                    if "abc_planning" in var:
                        run_cfg["abc_planning"] = bool(var["abc_planning"])
                    if "cfg_scale" in var:
                        run_cfg["cfg_scale"] = float(var["cfg_scale"])

            _align_singer_register(run_cfg, spec)  # after any per-seed style override
            if detect_vocal_mode(spec) == "duet" and not _DUET_RE.search(str(run_cfg.get("style") or "")):
                # YuE2 consumes style, not the Studio toggle. Don't let a solo per-seed override
                # replace an existing duet direction; otherwise cue two parts without assigning a singer.
                base_style = str(spec.get("style") or "")
                if _DUET_RE.search(base_style):
                    run_cfg["style"] = base_style
                else:
                    run_cfg["style"] = (str(run_cfg.get("style") or "").rstrip(" .,;") + ", duet vocals").strip(" ,")
            print(
                f"\n[Render {s_idx}/{num_seeds}] preset={run_cfg.get('preset')} "
                f"abc_planning={run_cfg.get('abc_planning')} cfg={run_cfg.get('cfg_scale')} "
                f"batch={run_cfg.get('batch_size')}...",
                flush=True,
            )
            res = execute_yue2_render(
                run_cfg,
                out_dir=takes_dir,
                scores_dir=scores_dir,
                project_id=project_id,
                take_prefix=take_prefix,
                reference_audio_path=ref_path,
                host=args.host,
                port=args.port,
                free_after=False,
            )
            total_elapsed += float(res["elapsed_sec"])
            last_res = res

            abc_warns = check_abc_singability(res.get("abc") or "") if resolved["mode"] != "instrumental" else []
            for b_idx, tpath_str in enumerate(res["takes"], 1):
                qa = analyze_audio(Path(tpath_str), expected_max_duration=max_dur)
                if abc_warns:
                    qa["warnings"] = list(qa.get("warnings") or []) + abc_warns
                    qa["status"] = "WARN"
                qa["seed_index"] = s_idx
                qa["lm_seed"] = res["lm_seed"]
                qa["sampler_seed"] = res["sampler_seed"]
                qa["batch_index"] = b_idx
                qa["preset"] = res.get("preset")
                qa["abc_path"] = res.get("abc_path")
                qa_entries.append(qa)

        if free_after:
            try:
                free_comfy_vram(args.host, args.port)
            except Exception as exc:
                print(f"[YuE2-Render] Warning: /free failed: {exc}", flush=True)

        print("\n=== Audio QA Report ===")
        for idx, qa in enumerate(qa_entries, 1):
            warn_str = " | ".join(qa["warnings"]) if qa["warnings"] else "Clean"
            print(
                f"  [{idx}] {qa['filename']} | seed#{qa['seed_index']} ({qa['preset']}) | "
                f"{qa['duration_sec']}s | BPM~{qa['bpm_est']} | "
                f"{qa['integrated_lufs']} LUFS | TP {qa['true_peak_dbtp']} dBTP | {qa['status']} ({warn_str})"
            )

        existing = [
            entry
            for entry in (spec.get("rendered_takes") or [])
            if isinstance(entry, dict)
            and entry.get("file")
            and resolve_user_path(str(entry["file"]), base_dir=project_dir).is_file()
        ]
        existing.extend(qa_entries)
        spec["rendered_takes"] = existing
        if spec.get("master_output"):
            spec["master_stale"] = True
        spec["last_render"] = {
            "prompt_id": last_res.get("prompt_id"),
            "elapsed_sec": round(total_elapsed, 2),
            "num_seeds": num_seeds,
            "preset": last_res.get("preset"),
            "lm_seed": last_res.get("lm_seed"),
            "sampler_seed": last_res.get("sampler_seed"),
            "generated_seconds": last_res.get("generated_seconds"),
        }
        if last_res.get("abc") and not spec.get("abc_file"):
            (scores_dir / "last_generated.abc").write_text(last_res["abc"] + "\n", encoding="utf-8")
        _save_project(project_path, spec)
        (scores_dir / f"{project_id}_{stamp}_qa.json").write_text(
            json.dumps(qa_entries, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"\n[Render] Done ({num_seeds} seed(s), {len(qa_entries)} take(s)) in {total_elapsed:.1f}s.")
        print(f"  Takes  : {takes_dir}")
        print(f"  Scores : {scores_dir}")

    # Stage: --cover-art
    if args.cover_art:
        cover_cfg = dict(spec.get("cover_art") or {})
        if args.cover_backend:
            cover_cfg["backend"] = args.cover_backend
        if args.cover_style:
            cover_cfg["style"] = args.cover_style
        if args.cover_lora_preset:
            cover_cfg["lora_preset"] = args.cover_lora_preset
        if args.cover_res:
            cover_cfg["resolution"] = args.cover_res
            cover_cfg.pop("width", None)
            cover_cfg.pop("height", None)
        if args.cover_seed is not None:
            cover_cfg["seed"] = args.cover_seed
        merged_spec = dict(spec)
        merged_spec["cover_art"] = cover_cfg
        recheck_errors, _, _ = lint_project(
            merged_spec,
            project_dir,
            override_cover_backend=args.cover_backend,
        )
        cover_errors = [e for e in recheck_errors if e.startswith("[M6]")]
        if cover_errors:
            print("[ERROR] Blocked by Cover Art Linter:\n" + "\n".join(cover_errors), file=sys.stderr)
            return 2
        cover_res = generate_cover_art(
            cover_cfg,
            out_dir=out_dirs["cover_art"],
            project_id=project_id,
            base_dir=project_dir,
            host=args.host,
            port=args.port,
            free_after=free_after,
        )
        spec["cover_art_output"] = cover_res["output_path"]
        _save_project(project_path, spec)
        print(f"[CoverArt] Saved ({cover_res['elapsed_sec']}s) -> {cover_res['output_path']}")

    # Stage: --master
    if args.master:
        sel = spec.get("selected_take")
        if not sel:
            takes = spec.get("rendered_takes") or []
            if len(takes) == 1:
                sel = takes[0]["file"]
            else:
                print(
                    "[ERROR] No take selected. Run with --select <1|2|filename> first.",
                    file=sys.stderr,
                )
                return 1
        src_audio = resolve_user_path(sel, base_dir=project_dir)
        if not src_audio.is_file():
            print(f"[ERROR] Selected take audio file not found: {src_audio}", file=sys.stderr)
            return 1
        cover_path: Path | None = None
        if spec.get("cover_art_output"):
            cand = resolve_user_path(str(spec["cover_art_output"]), base_dir=project_dir)
            if cand.is_file():
                cover_path = cand

        meta = spec.get("metadata") or {}
        slug = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", str(spec.get("project_id") or project_id)).strip("_")
        master_res = master_audio(
            src_audio=src_audio,
            out_dir=out_dirs["master"],
            slug=slug,
            title=str(meta.get("title") or spec.get("title") or project_id),
            artist=str(meta.get("artist") or "YuE2 Music Studio"),
            album=str(meta.get("album") or meta.get("title") or project_id),
            lyrics=str(spec.get("lyrics") or ""),
            cover_image=cover_path,
            target_lufs=args.target_lufs,
            trim_tail_silence=not args.no_trim_tail,
            trim_start_sec=args.trim_start,
            trim_end_sec=args.trim_end,
            fade_out_sec=args.fade_out,
        )
        spec["master_output"] = master_res
        spec["master_stale"] = False
        _save_project(project_path, spec)
        qa = master_res["qa"]
        print("\n=== Mastering Complete ===")
        print(f"  FLAC   : {master_res['master_flac']}")
        print(f"  MP3    : {master_res['master_mp3']}")
        print(f"  Cover  : {'Embedded' if master_res['cover_embedded'] else 'None'}")
        print(
            f"  QA     : {qa['duration_sec']}s | {qa['integrated_lufs']} LUFS | "
            f"TP {qa['true_peak_dbtp']} dBTP | {qa['status']}"
        )

    # Stage 6.5 (L4): --swap-voice (UVR-MDX-NET + Seed-VC 44.1kHz Singing Voice Conversion + Studio Remix)
    if args.swap_voice:
        from voice_swap import run_voice_swap_pipeline

        target_voice_arg = _swap_reference(spec, "lead", args.swap_voice, project_dir)
        co_voice = None
        if args.swap_target != "all":
            co_voice = _swap_reference(spec, "co_singer", args.co_swap_voice or "auto", project_dir)
            if not co_voice and (args.co_swap_voice or args.swap_target == "duet_both"):
                print("[ERROR] 缺少搭档参考：请锁定搭档、绑定 L4 参考或指定 --co-swap-voice。", file=sys.stderr)
                return 2
        if not target_voice_arg and args.swap_target in ("low_register", "high_register"):
            target_voice_arg, co_voice = co_voice, None
        if not target_voice_arg:
            print("[ERROR] 缺少参考人声：先选定试音、绑定素材，或给 --swap-voice 指定路径。", file=sys.stderr)
            return 2
        if args.vc_source:
            src_audio = resolve_user_path(args.vc_source, base_dir=project_dir)
        else:
            sel = spec.get("selected_take") or (spec.get("master_output") or {}).get("master_flac")
            if not sel:
                takes = spec.get("rendered_takes") or []
                if len(takes) == 1:
                    sel = takes[0]["file"]
                else:
                    print("[ERROR] No source audio for --swap-voice. Pass --select <N> or --vc-source <path>.", file=sys.stderr)
                    return 1
            src_audio = resolve_user_path(sel, base_dir=project_dir)
        if not src_audio.is_file():
            print(f"[ERROR] Source audio for --swap-voice not found: {src_audio}", file=sys.stderr)
            return 1

        cover_path = None
        if spec.get("cover_art_output"):
            cand = resolve_user_path(str(spec["cover_art_output"]), base_dir=project_dir)
            if cand.is_file():
                cover_path = cand

        meta = spec.get("metadata") or {}
        voice_tag = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", Path(target_voice_arg).stem).strip("_")
        slug = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", str(spec.get("project_id") or project_id)).strip("_")
        out_stem = f"{slug}_vc_{voice_tag}"
        if args.swap_target != "all":
            out_stem += "_" + args.swap_target
        if args.vc_shift != "0":
            suffix = "auto" if args.vc_shift == "auto" else f"{int(args.vc_shift):+d}"
            out_stem = f"{out_stem}_shift{suffix}"
        vc_res = run_voice_swap_pipeline(
            source_audio=src_audio,
            target_voice=target_voice_arg,
            co_target_voice=co_voice,
            swap_target=args.swap_target,
            work_dir=out_dirs["voice_swap"],
            stems_dir=out_dirs["stems"],
            master_dir=out_dirs["master"],
            out_stem=out_stem,
            diffusion_steps=args.vc_steps,
            inference_cfg_rate=args.vc_cfg,
            semi_tone_shift="auto" if args.vc_shift == "auto" else int(args.vc_shift),
            auto_f0_adjust=False,
            vocal_gain_db=args.vc_gain_db,
            vocal_reverb=args.vc_reverb,
            cover_image=cover_path,
            metadata={
                "title": f"{meta.get('title') or spec.get('title') or project_id} ({voice_tag})",
                "artist": str(meta.get("artist") or "YuE2 Music Studio"),
                "album": str(meta.get("album") or meta.get("title") or project_id),
            },
            lyrics=str(spec.get("lyrics") or ""),
            target_lufs=args.target_lufs,
            trim_start_sec=args.trim_start,
            trim_end_sec=args.trim_end,
            fade_out_sec=args.fade_out,
            comfy_host=args.host,
            comfy_port=args.port,
            base_dir=project_dir,
        )
        swaps = spec.get("voice_swaps") or []
        swaps.append(vc_res)
        spec["voice_swaps"] = swaps
        _save_project(project_path, spec)
        qa = vc_res["qa"]
        print(f"\n[L4-VoiceSwap] Done in {vc_res['elapsed_sec']}s!")
        print(f"[L4-VoiceSwap] F0    : orig={vc_res['orig_vocal_f0_hz']}Hz | ref={vc_res['ref_voice_f0_hz']}Hz | swapped={vc_res['swapped_vocal_f0_hz']}Hz")
        print(f"[L4-VoiceSwap] FLAC  : {vc_res['master_flac']}")
        print(f"[L4-VoiceSwap] MP3   : {vc_res['master_mp3']}")
        print(f"[L4-VoiceSwap] QA    : {qa['duration_sec']}s | {qa['integrated_lufs']} LUFS | TP {qa['true_peak_dbtp']} dBTP | {qa['status']}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
