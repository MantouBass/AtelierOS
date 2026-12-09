#!/usr/bin/env python3
"""Compile, validate, export, and execute 1-8 shot MiniMax H3 long-video specs,
including optional upstream T2I anchor generation via pluggable image_backends."""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import os
import re
import shutil
import sys
import time
import urllib.request
import uuid
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from run_t2i import execute_image_jobs, prepare_image_jobs
from studio_config import (
    COMFY_DIR,
    INPUT_DIR,
    MODELS_DIR,
    PORTABLE_ROOT,
    SKILL_DIR,
    WORKFLOWS_DIR,
    local_urlopen,
    resolve_model_relpath,
    resolve_user_path,
)

BUNDLED_WORKFLOW = SKILL_DIR / "workflows" / "H3长视频最优工作流.json"
DEFAULT_WORKFLOW = WORKFLOWS_DIR / "H3长视频最优工作流.json"
LEGACY_WORKFLOW = WORKFLOWS_DIR / "H3长视频操作台8分镜潜空间.json"
PIKA_FLEX_MANUAL_SIGMAS = "1.0, 0.972973, 0.923077, 0.8, 0.571429, 0.333333, 0.0"

OFFICIAL_TAG_RE = re.compile(r"<\s*(Image|Picture|Video|Audio)\s*(\d+)\s*>", re.IGNORECASE)
SUBJECT_TAG_RE = re.compile(r"<\s*Subject\s*(\d+)\s*>", re.IGNORECASE)
STANDALONE_PIC_DEF_RE = re.compile(
    r"^\s*<Picture\s+(\d+)>\s+is\s+<Subject\s+\d+>", re.IGNORECASE | re.MULTILINE
)
RETENTION_PIC_RE = re.compile(
    r"^\s*<Picture\s+(\d+)>\s*\(([^)]*)\)\s*:\s*(fully_preserved|partially_preserved)",
    re.IGNORECASE | re.MULTILINE,
)
STATIC_ENDING_PATTERNS = [
    r"\bsettles\s+on\b",
    r"\bframe\s+holds\b",
    r"\bholds\s+for\s+\w+\s+second",
    r"\bfreezes?\b",
    r"\bcut\s+to\s+black\b",
    r"\bfade\s+to\s+black\b",
]
ONSCREEN_CLUTTER_PATTERNS = [
    r"\bsubtitles?\b",
    r"\bcaptions?\b",
    r"\btext\s+overlay\b",
    r"\btitle\s+card\b",
    r"\bwatermark\b",
    r"\bfloating\s+text\b",
    r"\bon[- ]screen\s+text\b",
    r"\bcallouts?\b",
    r"\blabels?\s+reading\b",
    r"字幕",
    r"花字",
    r"标题文字",
    r"水印",
]
STUDIO_BG_PATTERNS = [
    r"\bstudio\s+background\b",
    r"\bgre?y\s+studio\b",
    r"\bneutral\s+light[- ]?gre?y\b",
    r"\bwhite\s+background\b",
    r"\bsolid\s+background\b",
    r"纯灰",
    r"灰底",
    r"白底",
    r"影棚背景",
]


_SECTION_RE = re.compile(
    r"^(subject_definitions|summary|retention_analysis|detailed_description|integrated_multimodal_description|"
    r"overall_soundscape|non_diegetic_music)\s*:\s*", re.I | re.M
)


def _h3_sections(prompt: str) -> dict[str, str]:
    matches = list(_SECTION_RE.finditer(prompt))
    return {
        m[1].lower(): prompt[m.end():matches[i+1].start() if i+1 < len(matches) else len(prompt)].strip()
        for i, m in enumerate(matches)
    }


# Keep English word boundaries: e.g. "panel" is not a pan and "tracking" is not a truck.
_CAMERA_MOVES = {
    "push": r"\b(?:push(?:es|ed|ing)?[- ]+in|doll(?:y|ies|ying)?[- ]+in)\b|推镜|推近|推进",
    "pull": r"\b(?:pull(?:s|ed|ing)?[- ]+(?:out|back)|doll(?:y|ies|ying)[- ]+(?:out|back))\b|拉镜|拉远|拉回",
    "truck": r"\btruck(?:s|ed|ing)?\b|横移",
    "pan": r"\bpan(?:s|ned|ning)?\b|摇镜|摇摄|横摇|左摇|右摇",
    "tilt": r"\btilt(?:s|ed|ing)?\b|俯仰|上摇|下摇",
    "pedestal": r"\b(?:pedestal(?:s|ed|ing)?|cran(?:e|es|ed|ing))\b|升降|升镜|降镜",
    "arc": r"\b(?:arc(?:s|ed|ing)?|orbit(?:s|ed|ing)?)\b|环绕|弧移",
    "tracking": r"\b(?:(?:camera\s+)?track(?:s|ed|ing)?\s+(?:along|across|beside|behind|past|parallel|laterally|with)|tracking[- ]+shot|lateral[- ]+track(?:ing)?|follow[- ]+shot)\b|跟拍|跟随镜头",
    "handheld": r"\b(?:hand[- ]?held|camera[- ]shake)\b|手持",
    "zoom": r"\bzoom(?:s|ed|ing)?\b|变焦",
    "static": r"\b(?:static|locked[- ]off|fixed[- ]camera|stationary[- ]camera)\b|固定镜头|定镜",
    "cut": r"\b(?:cut|cuts|cutting)[- ]+to\b|\b(?:cutaway|jump[- ]cut|hard[- ]cut)\b|<scenetrans>|切镜|切至",
}
_CAMERA_ANGLES = {
    "low": r"\blow[- ]angle\b|仰拍",
    "high": r"\bhigh[- ]angle\b|俯拍",
    "top-down": r"\b(?:top[- ]down|bird['’]s[- ]eye)\b|顶拍|鸟瞰",
    "ots": r"\b(?:over[- ]the[- ]shoulder|ots)\b|过肩",
    "close-up": r"\b(?:close[- ]?up|cu)\b|特写",
    "extreme close-up": r"\b(?:extreme[- ]close[- ]?up|ecu)\b|大特写",
    "two-shot": r"\btwo[- ]shot\b|双人镜头",
    "reverse": r"\breverse(?:[- ](?:angle|shot))?\b|反打",
}
_EXPLICIT_CAMERA = re.compile(
    r"\b(?:push(?:es|ed|ing)?[- ]in|pull(?:s|ed|ing)?[- ](?:out|back)|truck(?:s|ing)?|pan(?:s|ning)?|"
    r"tilt(?:s|ing)?|pedestal|arc(?:s|ing)?|orbit(?:s|ing)?|track(?:s|ing)?|cran(?:e|es|ing)|"
    r"doll(?:y|ies|ying)|zoom(?:s|ing)?|hand[- ]?held|shake|pov|over[- ]the[- ]shoulder|"
    r"(?:low|high)[- ]angle|top[- ]down|bird['\u2019]s[- ]eye|cuts?\s+to)\b|推镜|推近|拉镜|拉远|横移|摇镜|俯仰|升降|环绕|跟拍|过肩|仰拍|俯拍",
    re.I,
)
_UNSUPPORTED_MOVE = re.compile(
    r"\b(?:dolly[- ]+zoom|vertigo[- ]+effect|zolly|(?:whip|swish)[- ]+pan|"
    r"360\s*[-–]?\s*(?:degrees?|°)?\s*[-–]?\s*(?:orbit|arc|pan|rotation|spin))\b|"
    r"希区柯克变焦|滑动变焦|甩镜|360\s*度大?环绕", re.I,
)
_DISCARD_SKETCH = re.compile(
    r"(?:discard|ignore|strip|drop|without|not use)[^\n.]{0,80}"
    r"(?:monochrome|black[- ]and[- ]white|b&w|sketch|linework|pencil|charcoal)|"
    r"(?:忽略|丢弃|去掉).{0,20}(?:黑白|素描|线稿)", re.I,
)


_NEGATION_PREFIX = re.compile(
    r"(?:\b(?:no|not|without|never|avoid|zero|free\s+of|don't|do\s+not)\b|无|不要|切勿|禁止|没有)\s*$", re.I
)
_DISCARD_NEGATED_VERB = re.compile(r"\b(?:never|do\s+not|don't)\s+$", re.I)


def _is_negated(text: str, start: int) -> bool:
    return bool(_NEGATION_PREFIX.search(text[max(0, start - 24):start]))


def _has_unnegated(text: str, pattern: str | re.Pattern[str]) -> bool:
    matches = pattern.finditer(text) if isinstance(pattern, re.Pattern) else re.finditer(pattern, text, re.I)
    return any(not _is_negated(text, m.start()) for m in matches)


def _features(text: str, patterns: dict[str, str]) -> set[str]:
    return {name for name, pattern in patterns.items() if _has_unnegated(text, pattern)}


def _has_valid_sketch_discard(retention: str) -> bool:
    for m in _DISCARD_SKETCH.finditer(retention):
        if _DISCARD_NEGATED_VERB.search(retention[max(0, m.start() - 16):m.start()]):
            continue
        return True
    return False


def _storyboard_reference_errors(
    images: list[str],
    retention: str,
    seg_idx: int,
    storyboard_sheet_names: set[str] | None = None,
) -> list[str]:
    errors = []
    weak = bool(re.search(r"\bweak_reference\b", retention, re.I) and _has_valid_sketch_discard(retention))
    sheet_set = {s.casefold() for s in (storyboard_sheet_names or ())}
    for image in images:
        parts = Path(str(image).replace("\\", "/")).parts
        dir_parts = {p.casefold() for p in parts[:-1]}
        name = parts[-1].casefold() if parts else ""
        stem = Path(name).stem
        if (
            name in sheet_set
            or any(tag in name for tag in ("storyboard_grid", "storyboard_page", "storyboard_sheet"))
            or ("storyboard" in dir_parts and stem.endswith("_sheet"))
        ):
            errors.append(f"[0K-6] Segment {seg_idx}: never feed a whole storyboard sheet ({image}) to H3; use a clean crop.")
        elif not weak and ("storyboard" in dir_parts or name.startswith("sb_shot_") or "_sb_shot" in name):
            errors.append(f"[0K-6] Segment {seg_idx}: mark {image} as weak_reference in retention_analysis "
                          "and explicitly discard the monochrome sketch/linework.")
    return errors


def _dialogue_source(obj: dict) -> bool:
    return bool(str(obj.get("audio_track") or "").lower() == "dialogue"
                or obj.get("dialogue_tts") or obj.get("lock_source")
                or str(obj.get("audio_mode") or "").lower() == "lock_source")


def _sequence_body(seg: dict) -> str:
    prompt = seg.get("prompt") or seg.get("h3_prompt")
    fields = _h3_sections(prompt) if isinstance(prompt, str) else (prompt or {})
    keys = ("detailed_description", "integrated_multimodal_description", "det_desc", "int_desc")
    texts = [str(value) for k in keys if (value := (fields.get(k) or seg.get(k)))]
    return "\n".join(texts) if texts or fields else (prompt if isinstance(prompt, str) else "")


def lint_project_cinematography(validated_seqs: list[dict]) -> list[str]:
    """Detect repeated coverage in timeline order, once per streak rather than once per segment."""
    warnings = []
    simple = repeated = flat_dialogue = 0
    longest = 0
    previous = None
    for i, seq in enumerate(validated_seqs):
        cfg = seq.get("cfg") or seq
        segments = cfg.get("segments") or []
        body = "\n".join(_sequence_body(seg) for seg in segments)
        moves, angles = _features(body, _CAMERA_MOVES), _features(body, _CAMERA_ANGLES)
        if moves <= {"push"}:
            simple += 1
            key = (moves, angles)
            repeated = repeated + 1 if key == previous else 1
            previous = key
            longest = max(longest, repeated)
        else:
            previous, repeated = None, 0
        dialogue = (cfg.get("_dialogue_sequence") or _dialogue_source(seq) or _dialogue_source(cfg)
                    or any(_dialogue_source(seg) for seg in segments) or re.search(r"<d>", body, re.I))
        flat_dialogue = flat_dialogue + 1 if dialogue and angles == {"two-shot"} else 0
        if flat_dialogue == 3:
            start = validated_seqs[i-2].get("id", i-1)
            warnings.append(f"[0K-4] Dialogue coverage {start}–{seq.get('id', i+1)} repeats the two-shot. "
                            "Vary with OTS, reverse angle or a close-up.")
    count = len(validated_seqs)
    if count >= 4 and (simple * 5 >= count * 3 or longest >= 3):
        warnings.insert(0, f"[0K-1] {simple}/{count} sequences have only a push or no camera move "
                           f"(longest identical move/framing run: {longest}). Vary the camera blocking.")
    return warnings


def lint_h3_prompt(
    prompt: str,
    seg_idx: int,
    *,
    has_keyframes: bool,
    has_refs: bool,
    is_continuous: bool,
    duration: int,
    allow_bgm: bool = False,
    allow_onscreen_text: bool = False,
    has_external_narration: bool = False,
    has_dialogue_tts: bool = False,
    audio_mode: str = "native",
    images: list[str] | None = None,
    lead_in_sec: float = 0.4,
    storyboard_sheet_names: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Detect H3 prompt anti-patterns (snap-back, broken subject IDs, banned BGM, on-screen clutter).

    Returns (errors, warnings).
    """
    errors: list[str] = []
    warnings: list[str] = []
    sec_map = _h3_sections(prompt or "")
    subj_def = sec_map.get("subject_definitions", "")
    ret_ana = sec_map.get("retention_analysis", "")
    errors.extend(_storyboard_reference_errors(images or [], ret_ana, seg_idx, storyboard_sheet_names))
    if not prompt:
        return errors, warnings
    int_desc = sec_map.get("integrated_multimodal_description", "")
    det_desc = sec_map.get("detailed_description") or int_desc
    sound_sec = sec_map.get("overall_soundscape", "")
    bgm_sec = sec_map.get("non_diegetic_music", "")

    # 0K: evaluate only the shot body, never the soundscape or reference instructions.
    body_text = (det_desc or int_desc) if has_refs else (int_desc or det_desc)
    if body_text:
        split = int(len(body_text) * 0.70)
        head, tail = body_text[:split], body_text[split:]
        if (not _has_unnegated(head, _EXPLICIT_CAMERA)
                and _has_unnegated(tail, r"\b(?:drifts?|push(?:es)?|glides?|moves?)\s+(?:subtly|gently|softly|slightly)\b")):
            warnings.append(f"[0K-2] Segment {seg_idx}: a weak camera move is tacked onto the ending. "
                            "Establish a motivated move or angle earlier in the shot.")
        for banned in _UNSUPPORTED_MOVE.finditer(body_text):
            if not _is_negated(body_text, banned.start()):
                errors.append(f"[0K-3] Segment {seg_idx}: unsupported H3 camera move '{banned[0]}'.")
                break
        shots = re.split(r"(?=\[Shot\s+\d+\])", body_text, flags=re.I)
        # Ignore a shared preamble on tagged shots. An untagged body describes one shot.
        for shot in (shots[1:] if len(shots) > 1 else shots):
            moves = _features(shot, _CAMERA_MOVES)
            axes = moves & {"truck", "pan", "tilt", "pedestal"}
            if moves & {"push", "pull"}:
                axes.add("push_pull")
            if "arc" in moves:
                axes.add("arc_orbit")
            if ("tracking" in moves and _has_unnegated(
                    shot,
                    r"\b(?:lateral[- ]+track(?:ing)?|track(?:s|ed|ing)?\s+(?:laterally|across|beside|parallel))\b|横移跟拍")):
                axes.add("truck")
            if _has_unnegated(
                    shot,
                    r"\b(?:camera[- ]+rolls?|dutch[- ]+(?:angle|roll|tilt)|rolls?\s+(?:left|right|cw|ccw|clockwise|counterclockwise)|rolling[- ]+camera)\b|滚转"):
                axes.add("roll")
            if len(axes) >= 3:
                marker = re.match(r"\[Shot\s+\d+\]", shot, re.I)
                errors.append(f"[0K-3] Segment {seg_idx} {marker[0] if marker else '(single shot)'}: "
                              f"conflicting camera axes ({', '.join(sorted(axes))}); keep at most two.")
        locked_speech = has_dialogue_tts or (str(audio_mode).lower() == "lock_source" and bool(re.search(r"<d>", body_text, re.I)))
        if locked_speech:
            cut_zones: list[str] = []
            if len(shots) > 2:
                cut_zones.extend(shots[2:])
            for cm in re.finditer(r"\bcuts?\s+to\b", body_text, re.I):
                win = body_text[max(0, cm.start() - 90):min(len(body_text), cm.end() + 160)]
                # Exclude 0I-6 lip-closure sentences so they never falsely satisfy post-cut safety.
                win = re.sub(r"[^.!?\n]*\blips?\s+clos\w*[^.!?\n]*", "", win, flags=re.I)
                cut_zones.append(win)
            if cut_zones and not all(
                    re.search(r"<scenetrans>|\breaction\b|\bafter\s+(?:the\s+)?(?:line|dialogue|speech|sentence|speaking)\b", z, re.I)
                    for z in cut_zones):
                warnings.append(f"[0K-5] Segment {seg_idx}: cut during locked dialogue without a reaction "
                                "or an explicit transition after the line.")

    # 0A. Strict NO-BGM enforcement (default allow_bgm=False)
    if not allow_bgm:
        if "non_diegetic_music" not in sec_map or bgm_sec.strip().upper() != "N/A":
            errors.append(
                f"Segment {seg_idx} non_diegetic_music must be strictly 'N/A' (got {bgm_sec!r}). "
                "Background music is disabled by studio rule."
            )

    # 0B. Strict Clean-Frame enforcement (no subtitles / text overlays / watermarks / UI clutter)
    if not allow_onscreen_text and det_desc:
        for pat in ONSCREEN_CLUTTER_PATTERNS:
            m = re.search(pat, det_desc, re.IGNORECASE)
            if m:
                # Ignore explicit negation like "no subtitles", "no text overlays", "no watermarks"
                prefix = det_desc[max(0, m.start() - 18) : m.start()].lower()
                if re.search(r"\b(no|without|zero|never)\b", prefix):
                    continue
                errors.append(
                    f"Segment {seg_idx} contains forbidden on-screen text/clutter cue '{m.group(0)}'. "
                    "Subtitles, captions, watermarks, and floating overlays are forbidden; keep frame 100% clean."
                )

    # 0C & 0D. Strict Closed-Mouth & Dual-Track Collision enforcement
    if det_desc:
        has_dialogue_tag = bool(re.search(r"<d>", det_desc, re.IGNORECASE))
        has_narrator_cue = bool(
            re.search(
                r"\(\s*S0\s*\)|\b(?:narrator|voiceover|voice-over|off-screen\s+voice)\b|旁白",
                det_desc,
                re.IGNORECASE,
            )
        )
        has_character_dialogue = bool(re.search(r"\(\s*S[1-9]\d*\s*\)", det_desc, re.IGNORECASE))

        # 0D-1. Never mix off-screen narration (S0) and on-screen character dialogue (S1+) in the SAME segment
        if has_dialogue_tag and has_narrator_cue and has_character_dialogue:
            errors.append(
                f"Segment {seg_idx} mixes off-screen narration (S0) and on-screen character dialogue (S1+) "
                "inside the same single shot, which risks vocal collision. Split character dialogue and narration "
                "into adjacent shots."
            )

        # 0D-2. External TTS narration track shots must NOT contain <d> speech tags in H3 prompt
        if has_external_narration and has_dialogue_tag:
            errors.append(
                f"Segment {seg_idx} uses an external TTS narration track, so its H3 prompt must NOT "
                "contain <d> speech tags. Keep H3 focused on pure visuals + diegetic overall_soundscape only."
            )

        is_narration_only_shot = has_external_narration or (
            has_dialogue_tag and has_narrator_cue and not has_character_dialogue
        )
        if is_narration_only_shot:
            combined_visual = f"{subj_def}\n{det_desc}"
            has_no_people = bool(
                re.search(
                    r"\b(?:no\s+people|no\s+humans|empty\s+landscape|uninhabited)\b|无人空镜",
                    det_desc,
                    re.IGNORECASE,
                )
            )
            has_visible_person = (not has_no_people) and bool(
                re.search(
                    r"\b(?:man|men|woman|women|person|people|character|characters|soldier|soldiers|guard|guards|"
                    r"warrior|warriors|villager|villagers|crowd|envoy|governor|general|emperor|official|officials|"
                    r"merchant|merchants|child|children|elder|boy|girl|figure|figures|horseman|horsemen|traveler|travelers|"
                    r"courier|detective|protagonist|he|she|his|her|they|their)\b|"
                    r"(?:人物|男人|女人|士兵|百姓|群众|使者|太守|将军|孩童|老人|角色)",
                    combined_visual,
                    re.IGNORECASE,
                )
            )
            has_closed_mouth_cue = bool(
                re.search(
                    r"(?:lips?|mouths?)\s+(?:\w+\s+){0,4}(?:closed|shut|sealed)|"
                    r"(?:closed|shut|sealed)\s+(?:lips?|mouths?)|"
                    r"(?:闭着嘴|嘴唇紧闭|双唇紧闭|全程闭嘴|嘴巴闭合|紧闭双唇)",
                    det_desc,
                    re.IGNORECASE,
                )
            )
            if has_visible_person and not has_closed_mouth_cue:
                errors.append(
                    f"Segment {seg_idx} is a narration-only shot (no character dialogue) with visible person(s), "
                    "but detailed_description lacks an explicit closed-mouth constraint. "
                    "Add explicit wording such as: 'All visible characters/people on screen keep their lips and mouths completely closed throughout the shot (zero lip movement or talking).'"
                )

        # 0E. Native H3 Dialogue Speech-Budget Check (only for uncalibrated native H3 speech;
        # Route-1 dialogue_tts uses the measured length of its VoxCPM2 WAV instead.)
        if has_dialogue_tag and not has_external_narration and not has_dialogue_tts:
            d_blocks = re.findall(r"<d>(.*?)</d>", det_desc, re.IGNORECASE | re.DOTALL)
            cleaned_speech = " ".join(
                re.sub(r"\[[^\]]*\]|\(\s*S\d+\s*\)", "", blk) for blk in d_blocks
            ).strip()
            cjk_chars = len(re.findall(r"[\u4e00-\u9fff]", cleaned_speech))
            en_words = len(re.findall(r"[A-Za-z0-9']+", cleaned_speech))
            minor_pauses = len(re.findall(r"[,，、;；:：]", cleaned_speech))
            major_pauses = len(re.findall(r"[。\.!！\?？…]", cleaned_speech))
            if cjk_chars > 0 or en_words > 0:
                speech_sec = cjk_chars / 3.2 + en_words / 2.2 + minor_pauses * 0.25 + major_pauses * 0.35
                overhead = 1.6 + (0.85 if is_continuous else 0.0)
                min_needed_sec = round(speech_sec + overhead, 2)
                grid_sec = round(calculate_length(duration) / 24.0, 2)
                if grid_sec < min_needed_sec:
                    rec_dur = duration
                    for cand in range(max(5, int(-(-float(duration) // 1))), 16):
                        if round(calculate_length(cand) / 24.0, 2) >= min_needed_sec:
                            rec_dur = cand
                            break
                    max_safe_cjk = max(4, int((grid_sec - overhead - 0.5) * 3.2))
                    errors.append(
                        f"Segment {seg_idx} native H3 dialogue ({cjk_chars} CJK chars, {en_words} EN words; "
                        f"est. {min_needed_sec:.1f}s incl. lead-in/tail) exceeds duration={duration}s "
                        f"(H3 grid {grid_sec:.2f}s) and will cut off mid-sentence! "
                        f"Shorten dialogue to <= {max_safe_cjk} CJK chars or increase duration to >= {rec_dur}s "
                        "(for multi-line exchanges, prefer standalone 8-10s shot/reverse-shot cuts)."
                    )

        # 0I. Official H3 lock_source Lip-Sync Contract (v3.1)
        if has_dialogue_tts or (str(audio_mode).lower() == "lock_source" and has_dialogue_tag):
            # 0I-1: retention_analysis must mark <Audio 1> with fully_copy (not fully_preserved)
            if not re.search(r"<\s*audio\s*1\s*>[^\n]*fully_copy", ret_ana, re.IGNORECASE):
                errors.append(
                    f"Segment {seg_idx} uses lock_source dialogue lip-sync, so retention_analysis MUST mark "
                    "'<Audio 1>: fully_copy - preserve the source dialogue audio unchanged...' (do not use fully_preserved)."
                )
            # 0I-2: overall_soundscape must NOT invent competing SFX under lock_source
            norm_sound = re.sub(r"\s+", " ", sound_sec.strip()).rstrip(".。").lower()
            valid_lock_sound = norm_sound in {
                "preserve the source audio unchanged",
                "preserve the source video's original audio unchanged",
                "原样保留源音频不变",
                "保持源音频不变",
            }
            if not valid_lock_sound:
                errors.append(
                    f"Segment {seg_idx} uses lock_source, so overall_soundscape MUST be strictly "
                    f"'Preserve the source audio unchanged.' (got {sound_sec[:80]!r}). "
                    "Inventing competing SFX (table slams, rain, clatter) degrades H3 lock_source lip-sync; "
                    "add physical space reverb/ambience in Stage 7.4 via acoustic_space instead."
                )
            # 0I-3: Speaker ID (S1+) must be OUTSIDE <d>[Chinese]...</d>
            if re.search(r"<d>\s*\[[^\]]+\]\s*\(\s*S\d+\s*\)", det_desc, re.IGNORECASE):
                errors.append(
                    f"Segment {seg_idx} places speaker tag '(S1+)' INSIDE <d>[Chinese](S1)...</d>. "
                    "Per official H3 syntax, keep '(S1)' OUTSIDE <d>: e.g. '<Subject 1> (S1) says: <d>[Chinese]中文台词</d>'."
                )
            # 0I-4: Warn if phoneme-level pause-closure lip-sync cues are missing
            if not re.search(
                r"(?:phoneme|consonant|vocal\s+pause|syllable|close\w*\s+(?:his|her|their)\s+lips\s+(?:naturally|during)|停顿.*闭)",
                det_desc,
                re.IGNORECASE,
            ):
                warnings.append(
                    f"Segment {seg_idx} lock_source prompt lacks phoneme-level lip-sync & pause-closure phrasing "
                    "(e.g. 'matching every syllable onset and release, clear consonant closures, closing lips naturally "
                    "during vocal pauses with evolving upper-body gestures'). Adding this prevents frozen-body open-mouth drift."
                )
            # 0I-5: Pre-speech blocking vs lead_in_sec guard (HARD ERROR)
            if has_dialogue_tts and float(lead_in_sec) < 1.2:
                d_match = re.search(r"<d>", det_desc, re.IGNORECASE)
                pre_speech = det_desc[: d_match.start()] if d_match else ""
                if pre_speech:
                    pre_pats = (
                        r"\bfirst\b[^.!?]{0,180}\bthen\b",
                        r"\bbefore\s+(?:speaking|saying|replying|answering)\b",
                        r"\b(?:lifts?|raises?|holds?)\b[^.!?]{0,90}\b(?:to|beside|near)\s+(?:his|her|their)\s+ear\b",
                        r"先[^，。！？]{2,24}(?:再|随后|然后)[^，。！？]{0,16}(?:开口|说|答|回)",
                    )
                    hit_pre = next((re.search(p, pre_speech, re.IGNORECASE) for p in pre_pats if re.search(p, pre_speech, re.IGNORECASE)), None)
                    if hit_pre is not None:
                        errors.append(
                            f"[0I-5] Segment {seg_idx} dialogue_tts has lead_in_sec={float(lead_in_sec):.2f}s (< 1.2s, "
                            f"voice starts at ~frame {int(round(float(lead_in_sec) * 24))}), yet detailed_description puts "
                            f"multi-step silent pre-speech action before <d> ('{hit_pre.group(0)[:60]}'). Voice will play while "
                            "character lips stay still! Either start speaking immediately with concurrent gestures, set "
                            "dialogue_tts.lead_in_sec to 1.5-2.5s, or split the silent action into its own preceding shot."
                        )
            # 0I-6: Post-speech speaker lip-closure guard (WARNING)
            if not re.search(
                r"(?:after|upon)\s+(?:the\s+)?(?:final|last|spoken)\s+(?:syllable|word|line)[^.\n]{0,120}(?:close|seal|shut)|"
                r"(?:closes?|seals?)\s+(?:his|her|their)\s+lips\s+(?:immediately|cleanly|warmly|firmly|shut)|"
                r"(?:说完|尾音落|末字).{0,18}(?:闭唇|闭合双唇|抿唇|闭嘴)",
                det_desc,
                re.IGNORECASE,
            ):
                warnings.append(
                    f"[0I-6] Segment {seg_idx} lock_source prompt lacks explicit post-speech speaker lip-closure phrasing "
                    "(e.g. 'After the final syllable, <Subject> closes lips cleanly and keeps them closed with relaxed breathing'). "
                    "Adding this prevents unclosed parted-mouth drift in the silent tail."
                )

        # 0G. Multi-Character Anti-Clone / Exact-Headcount Guard
        char_imgs = [
            im for im in (images or [])
            if any(tok in str(im).lower() for tok in ("char_", "4view", "character", "turnaround"))
        ]
        if len(char_imgs) >= 2:
            combined_guard = f"{ret_ana}\n{det_desc}"
            has_headcount_guard = bool(
                re.search(
                    r"\b(?:exactly\s+(?:two|three|four|2|3|4)|only\s+(?:two|three|four|2|3|4)|strictly\s+(?:two|three|2|3)|"
                    r"no\s+duplicate|never\s+duplicate|no\s+third\s+person|no\s+extra\s+(?:person|people|figure|character))\b|"
                    r"(?:仅(?:有)?[两二三四234]人|严格(?:只有)?[两二三四234]人|严禁分身|无重复角色|绝无第三人)",
                    combined_guard,
                    re.IGNORECASE,
                )
            )
            if not has_headcount_guard:
                errors.append(
                    f"Segment {seg_idx} connects {len(char_imgs)} character reference sheets ({', '.join(char_imgs)}), "
                    "which risks AI character cloning/duplication. Explicitly state exact headcount, left/right spatial "
                    "placement, and anti-duplication in detailed_description/retention_analysis (e.g., "
                    "'Exactly two people appear in the entire frame (no duplicate characters, no third person, no extra "
                    "over-the-shoulder figure): <Subject 1> stands alone on the left..., <Subject 2> sits alone on the right...')."
                )

        # 0J. Scene-Anchor Spatial Geometry & Camera-Axis Consistency Guard
        combined_spatial = f"{sec_map.get('summary', '')}\n{det_desc}"
        axis_conflict_pats = (
            r"\bturns?\s+(?:\w+\s+){0,2}back\s+toward\s+(?:the\s+)?camera\s+and\s+(?:the\s+)?(?:distant|far|background|shop|shopfront|storefront|door|doorway|gate|hall|building)\b",
            r"\btoward\s+(?:the\s+)?camera\s+and\s+(?:the\s+)?(?:distant|far|background)\b",
            r"朝镜头(?:和|与)远处",
        )
        hit_axis = next((re.search(p, combined_spatial, re.IGNORECASE) for p in axis_conflict_pats if re.search(p, combined_spatial, re.IGNORECASE)), None)
        if hit_axis is not None:
            errors.append(
                f"[0J] Segment {seg_idx} conflates facing the camera with facing a distant/background landmark "
                f"('{hit_axis.group(0)[:60]}'). Camera and distant background landmark sit on opposite sides of the 180-degree axis! "
                "Generate a reverse-angle scene anchor looking OUT from the doorway/landmark, or stage the character walking toward the foreground camera."
            )
        elif re.search(r"\bwalks?\s+(?:\w+\s+){0,2}away\s+from\s+(?:the\s+)?camera\b", combined_spatial, re.IGNORECASE) and re.search(
            r"\b(?:at\s+the\s+end\s+of|ahead|background|distant\s+shop|shopfront)\b", subj_def, re.IGNORECASE
        ):
            warnings.append(
                f"[0J] Segment {seg_idx} stages walking AWAY from the camera while subject_definitions describes the scene "
                "landmark in the background/ahead. Verify the scene anchor looks OUT away from the landmark (reverse angle), "
                "or characters leaving the shop will walk back toward it."
            )

    if not has_refs:
        if is_continuous and duration > 6:
            warnings.append(
                f"Segment {seg_idx} in a continuous sequence is {duration}s (>6s). "
                "5-6s per continuous segment keeps motion dense and prevents tail drift/snap-back."
            )
        return errors, warnings

    # 1. Catch "<Picture N> is <Subject M>" in subject_definitions (causes H3 snap-back!)
    for m in STANDALONE_PIC_DEF_RE.finditer(subj_def):
        errors.append(
            f"Segment {seg_idx} subject_definitions starts a line with '<Picture {m.group(1)}> is <Subject ...>'. "
            "This tells H3 to treat the reference image itself as a concrete target frame (causing reference snap-back!). "
            "Rewrite as: '<Subject M> is the <description> in <Picture N>, ...'."
        )

    # 2. Catch "<Picture N> (character/person/cat/prop...): fully_preserved" in retention_analysis
    if not has_keyframes:
        for m in RETENTION_PIC_RE.finditer(ret_ana):
            label_desc = m.group(2).lower()
            is_frame_anchor = any(
                k in label_desc
                for k in ("first frame", "last frame", "keyframe", "composition", "storyboard", "opening")
            )
            if not is_frame_anchor:
                errors.append(
                    f"Segment {seg_idx} retention_analysis uses standalone '<Picture {m.group(1)}> ({m.group(2)}): {m.group(3)}'. "
                    "Standalone <Picture N> in retention_analysis makes H3 reproduce the reference image directly as a frame (snap-back!). "
                    "Track characters/props/environments via '<Subject M> (appears in [Shot 1]): fully_preserved - ...' instead."
                )

    # 3. Catch undefined <Subject N> referenced in summary/retention/detailed_description
    if subj_def:
        defined_subjects = {int(x) for x in SUBJECT_TAG_RE.findall(subj_def)}
        for sec_name in ("summary", "retention_analysis", "detailed_description"):
            body = sec_map.get(sec_name, "")
            used_subjects = {int(x) for x in SUBJECT_TAG_RE.findall(body)}
            undefined = sorted(used_subjects - defined_subjects)
            if undefined:
                errors.append(
                    f"Segment {seg_idx} {sec_name} references undefined "
                    + ", ".join(f"<Subject {u}>" for u in undefined)
                    + f" (defined in subject_definitions: {sorted(defined_subjects)})."
                )

    # 4. Warn on static ending / freeze phrasing in detailed_description (especially continuous blocks)
    if det_desc:
        for pat in STATIC_ENDING_PATTERNS:
            m = re.search(pat, det_desc, re.IGNORECASE)
            if m:
                warnings.append(
                    f"Segment {seg_idx} detailed_description contains static-ending phrase '{m.group(0)}', "
                    "which can trigger reference-image snap-back at the tail. Keep subtle camera/subject motion active to the final frame."
                )

    # 5. Warn if continuous segment exceeds 6s sweet spot
    if is_continuous and duration > 6:
        warnings.append(
            f"Segment {seg_idx} in a continuous sequence is {duration}s (>6s). "
            "5-6s per continuous segment keeps motion dense and prevents tail drift/snap-back."
        )

    return errors, warnings

WORKFLOW_LORAS = {
    "pika_flex": {
        "node_id": 10,
        "name": "pika_h3_flex_ref2va_v1_bf16.safetensors",
        "strength_model": 1.0,
        "always_on": False,
        "default_enabled": True,
    },
    "step600": {
        "node_id": 10,
        "name": "minimax_h3_turbo_v4_step600_ema_pruned_comfyui.safetensors",
        "strength_model": 1.0,
        "always_on": False,
        "default_enabled": False,
    },
}

TURBO_PROFILES = {
    "pika_flex": {
        "lora_name": WORKFLOW_LORAS["pika_flex"]["name"],
        "lora_strength": 1.0,
        "steps": 6,
        "sampler_name": "lcm",
        "scheduler": "native_flow",
        "manual_sigmas": PIKA_FLEX_MANUAL_SIGMAS,
    },
    "step600": {
        "lora_name": WORKFLOW_LORAS["step600"]["name"],
        "lora_strength": 1.0,
        "steps": 8,
        "sampler_name": "dual_clock_euler",
        "scheduler": "native_flow",
        "manual_sigmas": "",
    },
    "none": {
        "lora_name": "",
        "lora_strength": 0.0,
        "steps": 12,
        "sampler_name": "dual_clock_euler",
        "scheduler": "native_flow",
        "manual_sigmas": "",
    },
}

PRESETS = {
    "5070ti_balanced": {
        "unet_name": r"Minimax_H3\Cobijada_H3_Hybrid_Uncensored_pruned_hybrid_int8_convrot_pruned.safetensors",
        "clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
        "video_vae_name": "minimax_h3_video_vae_fp16.safetensors",
        "audio_vae_name": "minimax_h3_audio_vae_fp32.safetensors",
        "turbo_profile": "pika_flex",
        "steps": 6,
        "cfg": 1.0,
        "global_loras": [
            {"name": WORKFLOW_LORAS["pika_flex"]["name"], "strength_model": 1.0},
        ],
    },
    "5070ti_int8_clip": {
        "unet_name": r"Minimax_H3\Cobijada_H3_Hybrid_Uncensored_pruned_hybrid_int8_convrot_pruned.safetensors",
        "clip_name": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
        "video_vae_name": "minimax_h3_video_vae_fp16.safetensors",
        "audio_vae_name": "minimax_h3_audio_vae_fp32.safetensors",
        "turbo_profile": "pika_flex",
        "steps": 6,
        "cfg": 1.0,
        "global_loras": [
            {"name": WORKFLOW_LORAS["pika_flex"]["name"], "strength_model": 1.0},
        ],
    },
    "5070ti_pruned": {
        "unet_name": "Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors",
        "clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
        "video_vae_name": "minimax_h3_video_vae_fp16.safetensors",
        "audio_vae_name": "minimax_h3_audio_vae_fp32.safetensors",
        "turbo_profile": "pika_flex",
        "steps": 6,
        "cfg": 1.0,
        "global_loras": [
            {"name": WORKFLOW_LORAS["pika_flex"]["name"], "strength_model": 1.0},
        ],
    },
    "5070ti_hybrid": {
        "unet_name": r"Minimax_H3\Cobijada_H3_Hybrid_Uncensored_pruned_hybrid_int8_convrot_pruned.safetensors",
        "clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
        "video_vae_name": "minimax_h3_video_vae_fp16.safetensors",
        "audio_vae_name": "minimax_h3_audio_vae_fp32.safetensors",
        "turbo_profile": "pika_flex",
        "steps": 6,
        "cfg": 1.0,
        "global_loras": [
            {"name": WORKFLOW_LORAS["pika_flex"]["name"], "strength_model": 1.0},
        ],
    },
    "5070ti_fast_vram": {
        "unet_name": "minimax_h3_ref2va_pruned_w4a8_mixed.safetensors",
        "clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
        "video_vae_name": "minimax_h3_video_vae_int8_convrot.safetensors",
        "audio_vae_name": "minimax_h3_audio_vae_fp32.safetensors",
        "turbo_profile": "pika_flex",
        "steps": 6,
        "cfg": 1.0,
        "global_loras": [
            {"name": WORKFLOW_LORAS["pika_flex"]["name"], "strength_model": 1.0},
        ],
    },
    "workflow_original": {
        "unet_name": r"Minimax_H3\Cobijada_H3_Hybrid_Uncensored_pruned_hybrid_int8_convrot_pruned.safetensors",
        "clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
        "video_vae_name": "minimax_h3_video_vae_fp16.safetensors",
        "audio_vae_name": "minimax_h3_audio_vae_fp32.safetensors",
        "turbo_profile": "pika_flex",
        "steps": 6,
        "cfg": 1.0,
        "global_loras": [
            {"name": WORKFLOW_LORAS["pika_flex"]["name"], "strength_model": 1.0},
        ],
    },
}


def _lora_basename(name: str) -> str:
    return Path(str(name or "").replace("\\", "/")).name.lower()


def _parse_sigmas_count(sigmas_text: str) -> int:
    vals = re.findall(r"[-+]?(?:\d*\.\d+|\d+)", str(sigmas_text or ""))
    return max(0, len(vals) - 1)


def resolve_workflow_loras_and_steps(
    spec: dict, preset: dict
) -> tuple[list[dict], int, str, str, str, str, list[str]]:
    """Resolve optimal H3 turbo profile, global LoRAs, steps, sampler, scheduler, and ManualSigmas.

    Profiles:
    1. `pika_flex` (DEFAULT): `pika_h3_flex_ref2va_v1_bf16.safetensors` (strength 1.0) +
       `ManualSigmas` (`1.0, 0.972973, 0.923077, 0.8, 0.571429, 0.333333, 0.0`) + `lcm` + `steps=6`.
       Never stacks secondary turbo LoRAs (`step600`) on top of Pika Flex.
       If `pika_h3_flex_ref2va_v1_bf16.safetensors` is not installed locally but `step600` is,
       falls back gracefully to `step600` with a warning.
    2. `step600`: `minimax_h3_turbo_v4_step600_ema_pruned_comfyui.safetensors` (strength 1.0) +
       `dual_clock_euler` + `native_flow` + `steps=8`.
    3. `none`: no acceleration LoRA + `dual_clock_euler` + `native_flow` + `steps=12`.
    """
    notes: list[str] = []
    explicit_profile = str(spec.get("turbo_profile") or "").strip().lower()
    if explicit_profile in TURBO_PROFILES:
        profile_name = explicit_profile
    elif "enable_step600_lora" in spec and spec["enable_step600_lora"] is False:
        profile_name = "none"
    else:
        profile_name = str(preset.get("turbo_profile") or "pika_flex").strip().lower()
        if profile_name not in TURBO_PROFILES:
            profile_name = "pika_flex"

    if profile_name == "pika_flex":
        pika_found, _ = _resolve_model_relpath(["loras"], WORKFLOW_LORAS["pika_flex"]["name"])
        if not pika_found:
            step600_found, _ = _resolve_model_relpath(["loras"], WORKFLOW_LORAS["step600"]["name"])
            if step600_found:
                profile_name = "step600"
                notes.append(
                    "pika_h3_flex_ref2va_v1_bf16.safetensors not found in models/loras; "
                    "falling back to legacy 'step600' (8 steps, dual_clock_euler)."
                )

    prof = TURBO_PROFILES[profile_name]
    raw_loras = (
        copy.deepcopy(spec["global_loras"])
        if ("global_loras" in spec and isinstance(spec["global_loras"], list))
        else copy.deepcopy(preset["global_loras"])
    )

    pika_base = _lora_basename(WORKFLOW_LORAS["pika_flex"]["name"])
    step600_base = _lora_basename(WORKFLOW_LORAS["step600"]["name"])
    primary_strength = float(prof["lora_strength"]) if prof["lora_name"] else 0.0
    extra_loras: list[dict] = []
    for entry in raw_loras:
        if not isinstance(entry, dict) or not entry.get("name"):
            continue
        bname = _lora_basename(entry["name"])
        strength = float(entry.get("strength_model", 1.0))
        is_pika = bname == pika_base or "pika_h3_flex" in bname
        is_step600 = bname == step600_base or "step600" in bname
        if is_pika:
            if profile_name == "pika_flex":
                primary_strength = strength
            continue
        if is_step600:
            if profile_name == "step600":
                primary_strength = strength
            continue
        extra_loras.append({"name": str(entry["name"]), "strength_model": strength})

    ordered: list[dict] = []
    if prof["lora_name"]:
        ordered.append({
            "name": prof["lora_name"],
            "strength_model": primary_strength,
        })
    ordered.extend(extra_loras)

    manual_sigmas = str(
        spec["manual_sigmas"] if "manual_sigmas" in spec and spec["manual_sigmas"] is not None else prof["manual_sigmas"]
    ).strip()
    sampler_name = str(spec.get("sampler_name") or prof["sampler_name"]).strip()
    scheduler = str(spec.get("scheduler") or prof["scheduler"]).strip()

    raw_steps = spec.get("steps")
    if manual_sigmas:
        sig_steps = _parse_sigmas_count(manual_sigmas)
        if sig_steps >= 1:
            steps = sig_steps
        else:
            steps = int(raw_steps) if raw_steps is not None else int(prof["steps"])
    else:
        steps = int(raw_steps) if raw_steps is not None else int(prof["steps"])

    return ordered, steps, profile_name, sampler_name, scheduler, manual_sigmas, notes


def calculate_length(duration_seconds: float) -> int:
    requested = max(5, round(float(duration_seconds) * 24))
    return requested + (5 - (requested % 17)) % 17


def _resolve_model_relpath(subdirs: list[str], rel_name: str) -> tuple[Path | None, str]:
    return resolve_model_relpath(subdirs, rel_name)


def _find_model(subdirs: list[str], rel_name: str) -> Path | None:
    found, _ = resolve_model_relpath(subdirs, rel_name)
    return found


def _stage_or_resolve_input(raw_path: str, planned_inputs: set[str] | None = None) -> str:
    if not raw_path:
        return ""
    val = str(raw_path).strip()
    if not val or val in ("(none)", "None"):
        return ""
    norm_val = val.replace("\\", "/")
    direct = INPUT_DIR / norm_val
    if direct.is_file():
        return norm_val
    if planned_inputs and norm_val in planned_inputs:
        return norm_val
    ext_path = Path(val).expanduser()
    if not ext_path.is_absolute():
        ext_path = (PORTABLE_ROOT / ext_path).resolve()
    if ext_path.is_file():
        import hashlib as _hashlib

        INPUT_DIR.mkdir(parents=True, exist_ok=True)
        src_resolved = ext_path.resolve()
        dst = (INPUT_DIR / ext_path.name).resolve()
        if src_resolved != dst:
            if dst.is_file():
                # Avoid colliding distinct files that share a basename (e.g. voices/A/dialogue.wav vs voices/B/dialogue.wav)
                src_hash = _hashlib.sha256(src_resolved.read_bytes()).hexdigest()[:8]
                dst_hash = _hashlib.sha256(dst.read_bytes()).hexdigest()[:8]
                if src_hash != dst_hash:
                    unique_name = f"{ext_path.stem}_{src_hash}{ext_path.suffix}"
                    dst = (INPUT_DIR / unique_name).resolve()
                    if not dst.is_file():
                        shutil.copy2(src_resolved, dst)
                    return unique_name
            else:
                shutil.copy2(src_resolved, dst)
        return dst.name
    raise FileNotFoundError(
        f"Media file '{raw_path}' not found in '{INPUT_DIR}' or at '{ext_path}'."
    )


def normalize_and_validate(
    spec: dict,
    range_override: str | None = None,
    planned_inputs: set[str] | None = None,
    storyboard_sheet_names: set[str] | None = None,
) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    preset_name = spec.get("preset", "5070ti_balanced")
    if preset_name not in PRESETS:
        raise ValueError(f"Unknown preset '{preset_name}'. Available: {list(PRESETS)}")
    preset = copy.deepcopy(PRESETS[preset_name])

    (
        global_loras,
        resolved_steps,
        turbo_profile,
        resolved_sampler,
        resolved_scheduler,
        manual_sigmas,
        profile_notes,
    ) = resolve_workflow_loras_and_steps(spec, preset)
    warnings.extend(profile_notes)

    default_upscaler = "minimax_h3_latent_upscaler_3d_fp16.safetensors"
    if not _find_model(["latent_upscale_models"], default_upscaler):
        default_upscaler = "auto"

    attention_mode = str(spec.get("attention_mode") or "sage_mem_eff").strip().lower()
    if attention_mode not in ("sage_mem_eff", "pytorch"):
        attention_mode = "sage_mem_eff"

    cfg = {
        "title": str(spec.get("title") or "H3_8Shot"),
        "output_prefix": str(spec.get("output_prefix") or spec.get("title") or "H3_8Shot"),
        "preset": preset_name,
        "turbo_profile": turbo_profile,
        "unet_name": spec.get("unet_name") or preset["unet_name"],
        "weight_dtype": spec.get("weight_dtype", "default"),
        "clip_name": spec.get("clip_name") or preset["clip_name"],
        "video_vae_name": spec.get("video_vae_name") or preset["video_vae_name"],
        "audio_vae_name": spec.get("audio_vae_name") or preset["audio_vae_name"],
        "aspect": spec.get("aspect", "16:9"),
        "megapixels": float(spec.get("megapixels", 1.0)),
        "ref_image_size": spec.get("ref_image_size", "match"),
        "audio_mode": spec.get("audio_mode", "lock_source"),
        "audio_denoise_strength": max(0.0, min(1.0, float(spec.get("audio_denoise_strength", 0.0)))),
        "drive_audio_ordinal": max(0, min(6, int(spec.get("drive_audio_ordinal", 1)))),
        "steps": resolved_steps,
        "shift_video": float(spec.get("shift_video", 12.0)),
        "shift_audio": float(spec.get("shift_audio", 3.0)),
        "seed": int(spec.get("seed", int(time.time() * 1000) & 0x7FFFFFFF)),
        "context_noise": float(spec.get("context_noise", 0.08)),
        "drift_anchor": float(spec.get("drift_anchor", 0.35)),
        "drift_lock": bool(spec.get("drift_lock", True)),
        "selflift": bool(spec.get("selflift", False)),
        "selflift_scale": float(spec.get("selflift_scale", 1.5)),
        "selflift_transition_step": int(spec.get("selflift_transition_step", 4)),
        "selflift_lowres_scale": float(spec.get("selflift_lowres_scale", 0.65)),
        "upscaler_model": str(spec.get("upscaler_model") or default_upscaler),
        "use_latent_cache": bool(spec.get("use_latent_cache", False)),
        "latent_cache_path": str(spec.get("latent_cache_path") or ""),
        "cache_version": int(spec.get("cache_version", 0)),
        "step_mode": bool(spec.get("step_mode", False)),
        "reload_tail": bool(spec.get("reload_tail", False)),
        "cfg": float(spec.get("cfg", preset["cfg"])),
        "release_clip": bool(spec.get("release_clip", True)),
        "free_between_segments": bool(spec.get("free_between_segments", True)),
        "sampler_name": resolved_sampler,
        "scheduler": resolved_scheduler,
        "manual_sigmas": manual_sigmas,
        "attention_mode": attention_mode,
        "latent_continue": bool(spec.get("latent_continue", True)),
        "overlap_frames": int(spec.get("overlap_frames", 20)),
        "enable_step600_lora": turbo_profile == "step600",
        "allow_bgm": bool(spec.get("allow_bgm", False)),
        "allow_onscreen_text": bool(spec.get("allow_onscreen_text", False)),
        "global_loras": global_loras,
    }

    for key, label, subdirs in [
        ("unet_name", "UNet", ["diffusion_models", "unet"]),
        ("clip_name", "CLIP", ["text_encoders", "clip"]),
        ("video_vae_name", "Video VAE", ["vae"]),
        ("audio_vae_name", "Audio VAE", ["vae"]),
    ]:
        found_m, resolved_m = _resolve_model_relpath(subdirs, cfg[key])
        if not found_m:
            raise FileNotFoundError(f"{label} model '{cfg[key]}' not found in {subdirs}")
        cfg[key] = resolved_m

    for lora in cfg["global_loras"]:
        lname = lora.get("name", "").replace("/", os.sep).replace("\\", os.sep)
        if lname:
            found_l, resolved_l = _resolve_model_relpath(["loras"], lname)
            if not found_l:
                raise FileNotFoundError(f"Global LoRA '{lname}' not found in models/loras")
            lora["name"] = resolved_l
        else:
            lora["name"] = lname

    raw_segs = spec.get("segments")
    if not isinstance(raw_segs, list) or not (1 <= len(raw_segs) <= 8):
        raise ValueError("spec['segments'] must be a list of 1 to 8 segment dicts.")

    def _assemble_segment_prompt(raw_seg: dict) -> str:
        p = raw_seg.get("prompt")
        if isinstance(p, str) and p.strip():
            return p.strip()
        src = p if isinstance(p, dict) else (raw_seg.get("h3_prompt") if isinstance(raw_seg.get("h3_prompt"), dict) else raw_seg)
        if not isinstance(src, dict):
            return ""
        h3_keys = (
            "summary",
            "integrated_multimodal_description",
            "detailed_description",
            "subject_definitions",
            "retention_analysis",
            "overall_soundscape",
            "non_diegetic_music",
        )
        parts: list[str] = []
        for k in h3_keys:
            val = src.get(k)
            if isinstance(val, str) and val.strip():
                parts.append(f"{k}: {val.strip()}")
            elif isinstance(val, (dict, list)) and val:
                parts.append(f"{k}: {json.dumps(val, ensure_ascii=False)}")
        if not parts:
            return ""
        if not any(part.startswith("integrated_multimodal_description:") for part in parts):
            return "integrated_multimodal_description:\n" + "\n".join(parts)
        return "\n".join(parts)

    norm_segs = []
    for idx, raw in enumerate(raw_segs, 1):
        _d_raw = float(raw.get("duration", 5))
        # Fractional seconds are allowed (17n+5 grid steps, e.g. 8.71s) so calibration can avoid dead-air tails.
        dur = max(2, min(30, int(_d_raw) if float(_d_raw).is_integer() else round(_d_raw, 2)))
        prompt = _assemble_segment_prompt(raw)
        if not prompt:
            warnings.append(f"Segment {idx} has an empty prompt.")
        first_frame = _stage_or_resolve_input(raw.get("first_frame", ""), planned_inputs)
        last_frame = _stage_or_resolve_input(raw.get("last_frame", ""), planned_inputs)

        images = []
        for img in (raw.get("images") or [])[:6]:
            resolved = _stage_or_resolve_input(img, planned_inputs)
            if resolved and resolved not in images:
                images.append(resolved)

        videos = []
        for vid in (raw.get("videos") or [])[:2]:
            if isinstance(vid, str):
                vid = {"name": vid, "muted": False}
            vname = _stage_or_resolve_input(vid.get("name", ""), planned_inputs)
            if vname:
                videos.append({"name": vname, "muted": bool(vid.get("muted", False))})

        audios = []
        for aud in (raw.get("audios") or [])[:3]:
            if isinstance(aud, str):
                aud = {"name": aud}
            aname = _stage_or_resolve_input(aud.get("name", ""), planned_inputs)
            if aname:
                audios.append({
                    "name": aname,
                    "trimStart": float(aud.get("trimStart", 0) or 0),
                    "trimEnd": float(aud["trimEnd"]) if aud.get("trimEnd") is not None else None,
                })

        mods = []
        for mod in (raw.get("mods") or [])[:8]:
            if isinstance(mod, str):
                mod = {"name": mod}
            mname = str(mod.get("name") or "").strip()
            if mname:
                mods.append({
                    "name": mname,
                    "strength": float(mod.get("strength", 1.0)),
                    "count": int(mod.get("count", 1)),
                })

        seg_loras = []
        for sl in (raw.get("loras") or [])[:4]:
            if isinstance(sl, str):
                sl = {"name": sl, "strength_model": 1.0}
            lname = str(sl.get("name") or "").strip()
            if lname:
                found_sl, resolved_sl = _resolve_model_relpath(["loras"], lname)
                if not found_sl:
                    raise FileNotFoundError(f"Segment {idx} LoRA '{lname}' not found in models/loras")
                seg_loras.append({
                    "name": resolved_sl.replace("\\", "/"),
                    "strength_model": float(sl.get("strength_model", sl.get("strength", 1.0))),
                })

        has_keyframes = bool(first_frame or last_frame)
        has_refs = bool(images or videos or audios or mods)
        if has_keyframes and has_refs:
            raise ValueError(
                f"Segment {idx} mixes keyframes (first_frame/last_frame) with reference media "
                "(images/videos/audios/mods). Hybrid mode is disabled on this ComfyUI build. "
                "Place opening/scene anchors inside 'images' for pure Ref2VA, or omit 'images' for pure I2VA/FL2VA."
            )

        pic_limit = (1 if first_frame else 0) + (1 if last_frame else 0) + len(images)
        vid_limit = len(mods) + len(videos)
        aud_limit = sum(1 for v in videos if not v["muted"]) + len(audios)
        limits = {"picture": pic_limit, "image": pic_limit, "video": vid_limit, "audio": aud_limit}
        for match in OFFICIAL_TAG_RE.finditer(prompt):
            kind = match.group(1).lower()
            ordinal = int(match.group(2))
            if ordinal < 1 or ordinal > limits[kind]:
                raise ValueError(
                    f"Segment {idx} prompt references {match.group(0)}, "
                    f"but connected {kind} count is {limits[kind]}."
                )

        has_seg_dlg_tts = bool(
            isinstance(raw.get("dialogue_tts"), dict) and str(raw["dialogue_tts"].get("text") or "").strip()
        )
        has_spec_dlg_tts = bool(
            isinstance(spec.get("dialogue_tts"), dict) and str(spec["dialogue_tts"].get("text") or "").strip()
        )
        has_dlg_tts = has_seg_dlg_tts or has_spec_dlg_tts
        seg_nar_val = raw.get("narration")
        has_seg_nar = isinstance(seg_nar_val, dict) and bool(str(seg_nar_val.get("text") or "").strip())
        has_spec_nar = (
            isinstance(spec.get("narration"), dict)
            and bool(str(spec["narration"].get("text") or "").strip())
            and seg_nar_val is not False
            and not has_seg_dlg_tts
        )
        has_ext_nar = has_seg_nar or has_spec_nar
        if has_dlg_tts:
            dlg_cfg = raw["dialogue_tts"] if has_seg_dlg_tts else spec["dialogue_tts"]
            cfg_v = float(dlg_cfg.get("cfg_value", 2.5))
            if cfg_v < 1.4 or cfg_v > 3.5:
                warnings.append(
                    f"Segment {idx} dialogue_tts VoxCPM2 cfg_value={cfg_v} is outside sweet spot (1.8-3.0; default 2.5)."
                )
            has_dir = bool(
                str(dlg_cfg.get("prosody_instruct") or dlg_cfg.get("style_prompt") or dlg_cfg.get("emotion_description") or "").strip()
            )
            if not has_dir:
                warnings.append(
                    f"Segment {idx} dialogue_tts lacks Chinese Line Direction ('prosody_instruct'). "
                    "Add a clear prosody_instruct describing tone, breath cadence, and emotional progression (e.g. start calm -> rising climax) for VoxCPM2."
                )
        dlg_lead_in = float(dlg_cfg.get("lead_in_sec", 0.4)) if has_dlg_tts else 0.4
        lint_errors, lint_warnings = lint_h3_prompt(
            prompt,
            idx,
            has_keyframes=has_keyframes,
            has_refs=has_refs,
            is_continuous=bool(cfg["latent_continue"] and len(raw_segs) > 1),
            duration=dur,
            allow_bgm=cfg["allow_bgm"],
            allow_onscreen_text=cfg["allow_onscreen_text"],
            has_external_narration=has_ext_nar,
            has_dialogue_tts=has_dlg_tts,
            audio_mode=cfg["audio_mode"],
            # Staging may flatten storyboard/shot_01.png to shot_01.png; lint the source path.
            images=list(dict.fromkeys(str(img) for img in (raw.get("images") or [])[:6])),
            lead_in_sec=dlg_lead_in,
            storyboard_sheet_names=storyboard_sheet_names,
        )
        warnings.extend(lint_warnings)
        if lint_errors:
            raise ValueError(
                "H3 Ref2VA Anti-Snapback / Prompt Lint FAILED:\n  - " + "\n  - ".join(lint_errors)
            )

        norm_segs.append({
            "duration": dur,
            "prompt": prompt,
            "first_frame": first_frame,
            "last_frame": last_frame,
            "images": images,
            "videos": videos,
            "audios": audios,
            "mods": mods,
            "loras": seg_loras,
        })

    # 0H. Continuous sequence anti-clone guard: forbid dropping a character sheet then re-inserting it later
    if cfg["latent_continue"] and len(norm_segs) > 1:
        char_appearances: dict[str, list[int]] = {}
        for s_idx, nseg in enumerate(norm_segs, 1):
            for im in nseg["images"]:
                if any(tok in str(im).lower() for tok in ("char_", "4view", "character", "turnaround")):
                    char_appearances.setdefault(im, []).append(s_idx)
        for char_img, seg_nums in char_appearances.items():
            if len(seg_nums) >= 2:
                for a, b in zip(seg_nums, seg_nums[1:]):
                    if b - a > 1:
                        raise ValueError(
                            f"Continuous sequence drops character reference '{char_img}' after seg {a} "
                            f"and re-introduces it in seg {b} (A -> B -> A+B pattern). In latent continuation, "
                            "this frequently triggers over-the-shoulder character cloning/duplication! "
                            "Either keep character references consistent across continuous segments, or split "
                            "shot/reverse-shot dialogue exchanges into clean standalone cuts."
                        )

    count = len(norm_segs)
    raw_range = spec.get("range") if isinstance(spec.get("range"), dict) else {}
    r_start = max(1, min(count, int(raw_range.get("start", 1))))
    r_end = max(1, min(count, int(raw_range.get("end", count))))
    if range_override:
        parts = range_override.split("-")
        r_start = max(1, min(count, int(parts[0])))
        r_end = max(1, min(count, int(parts[-1])))
    if r_start > r_end:
        r_start, r_end = r_end, r_start

    cfg["range"] = {"start": r_start, "end": r_end}
    cfg["segments"] = norm_segs
    cfg["_dialogue_sequence"] = _dialogue_source(spec) or any(_dialogue_source(seg) for seg in raw_segs)
    return cfg, warnings


def build_segments_json_str(cfg: dict) -> str:
    payload = {
        "version": 1,
        "segments": cfg["segments"],
        "range": cfg["range"],
        "overlap_frames": cfg["overlap_frames"],
        "latent_continue": cfg["latent_continue"],
    }
    return json.dumps(payload, ensure_ascii=False)


def estimate_timeline(cfg: dict) -> dict:
    start_idx = cfg["range"]["start"] - 1
    end_idx = start_idx if cfg["step_mode"] else (cfg["range"]["end"] - 1)
    total_frames = 0
    per_seg = []
    for idx in range(start_idx, end_idx + 1):
        seg = cfg["segments"][idx]
        carried = 22 if (cfg["latent_continue"] and idx > 0 and (idx > start_idx or cfg.get("use_latent_cache"))) else 0
        if carried:
            # Matches updated ComfyUI-MiniMaxH3-lanxi run_long_video: generates
            # content_frames (17n) + CARRY_FRAMES (22), then trims CARRY_FRAMES.
            nominal_frames = max(5, int(round(float(seg["duration"]) * 24)))
            content_frames = max(17, int(round(nominal_frames / 17.0)) * 17)
            raw_frames = content_frames + carried
            net_frames = content_frames
        else:
            raw_frames = calculate_length(seg["duration"])
            net_frames = raw_frames
        total_frames += net_frames
        per_seg.append({
            "segment": idx + 1,
            "requested_sec": seg["duration"],
            "raw_frames": raw_frames,
            "carried_frames": carried,
            "net_frames": net_frames,
            "net_sec": round(net_frames / 24.0, 2),
        })
    return {
        "active_range": f"{start_idx + 1}..{end_idx + 1}",
        "total_frames": total_frames,
        "total_seconds": round(total_frames / 24.0, 2),
        "segments": per_seg,
    }


def compile_api_prompt(cfg: dict) -> dict:
    segments_str = build_segments_json_str(cfg)
    prompt_graph: dict[str, dict] = {}

    prompt_graph["1"] = {
        "class_type": "LanxiH3Studio",
        "inputs": {
            "main_mode": "multi_segment",
            "clip_name": cfg["clip_name"],
            "video_vae_name": cfg["video_vae_name"],
            "audio_vae_name": cfg["audio_vae_name"],
            "aspect": cfg["aspect"],
            "megapixels": cfg["megapixels"],
            "ref_image_size": cfg["ref_image_size"],
            "audio_mode": cfg["audio_mode"],
            "prompt": "",
            "first_frame": "",
            "last_frame": "",
            "hybrid_audio": "",
            "ref_image_1": "",
            "ref_image_2": "",
            "ref_image_3": "",
            "ref_image_4": "",
            "ref_image_5": "",
            "ref_image_6": "",
            "ref_image_7": "",
            "ref_image_8": "",
            "ref_image_9": "",
            "ref_video_1": "",
            "ref_video_2": "",
            "ref_video_3": "",
            "ref_audio_1": "",
            "ref_audio_2": "",
            "ref_audio_3": "",
            "task_type": "auto",
            "audio_denoise_strength": cfg["audio_denoise_strength"],
            "drive_audio_ordinal": cfg["drive_audio_ordinal"],
            "strict_prompt_tags": True,
            "gh_state_json": "",
            "refmods_json": "",
            "segments_json": segments_str,
        },
    }

    prompt_graph["2"] = {
        "class_type": "UNETLoader",
        "inputs": {
            "unet_name": cfg["unet_name"],
            "weight_dtype": cfg["weight_dtype"],
        },
    }

    model_ref: list = ["2", 0]
    for i, lora in enumerate(cfg["global_loras"], 1):
        node_id = f"lora_{i}"
        prompt_graph[node_id] = {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {
                "model": model_ref,
                "lora_name": lora["name"],
                "strength_model": float(lora.get("strength_model", 1.0)),
            },
        }
        model_ref = [node_id, 0]

    prompt_graph["9"] = {
        "class_type": "ModelAttentionBackend",
        "inputs": {
            "model": model_ref,
            "attention": "pytorch attention",
        },
    }
    final_model_ref: list = ["9", 0]
    if cfg.get("attention_mode", "sage_mem_eff") == "sage_mem_eff":
        prompt_graph["21"] = {
            "class_type": "MiniMaxH3MemoryEfficientSageAttentionPatch",
            "inputs": {
                "model": final_model_ref,
            },
        }
        final_model_ref = ["21", 0]

    long_video_inputs: dict = {
        "model": final_model_ref,
        "segments": ["1", 0],
        "steps": cfg["steps"],
        "shift_video": cfg["shift_video"],
        "shift_audio": cfg["shift_audio"],
        "sampler_name": cfg["sampler_name"],
        "scheduler": cfg["scheduler"],
        "seed": cfg["seed"],
        "context_noise": cfg["context_noise"],
        "drift_anchor": cfg["drift_anchor"],
        "drift_lock": cfg["drift_lock"],
        "selflift": cfg["selflift"],
        "selflift_scale": cfg["selflift_scale"],
        "selflift_transition_step": cfg["selflift_transition_step"],
        "selflift_lowres_scale": cfg["selflift_lowres_scale"],
        "upscaler_model": cfg["upscaler_model"],
        "cfg": cfg["cfg"],
        "release_clip": cfg["release_clip"],
        "free_between_segments": cfg["free_between_segments"],
    }

    if cfg.get("manual_sigmas"):
        prompt_graph["33"] = {
            "class_type": "ManualSigmas",
            "inputs": {
                "sigmas": cfg["manual_sigmas"],
            },
        }
        long_video_inputs["sigmas"] = ["33", 0]

    if cfg.get("use_latent_cache"):
        prompt_graph["43"] = {
            "class_type": "LanxiH3LatentCache",
            "inputs": {
                "enable": True,
                "cache_path": cfg.get("latent_cache_path") or "",
                "cache_version": int(cfg.get("cache_version", 0)),
            },
        }
        long_video_inputs["latent_cache"] = ["43", 0]

    prompt_graph["6"] = {
        "class_type": "LanxiH3LongVideo",
        "inputs": long_video_inputs,
    }

    prompt_graph["65"] = {
        "class_type": "CreateVideo",
        "inputs": {
            "images": ["6", 0],
            "audio": ["6", 1],
            "fps": 24.0,
            "bit_depth": "auto",
            "color_space": "sRGB",
            "chroma_subsampling": "auto",
            "codec": "none",
        },
    }

    prompt_graph["66"] = {
        "class_type": "SaveVideo",
        "inputs": {
            "video": ["65", 0],
            "filename_prefix": cfg.get("output_prefix") or cfg["title"],
            "format": "mp4",
            "format.codec": "h264",
            "format.codec.encoding": "auto",
        },
    }
    return prompt_graph


def export_ui_workflow(cfg: dict, dest_path: Path) -> None:
    candidates = [
        BUNDLED_WORKFLOW,
        DEFAULT_WORKFLOW,
        LEGACY_WORKFLOW,
        WORKFLOWS_DIR / "test_clockmaker_8shot.json",
    ]
    tpl_path = next((p for p in candidates if p.is_file()), None)
    if tpl_path is None:
        api_graph = compile_api_prompt(cfg)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_text(json.dumps(api_graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[H3] UI template not found in {WORKFLOWS_DIR}; exported API workflow JSON -> {dest_path}")
        return
    wf = json.loads(tpl_path.read_text(encoding="utf-8"))
    segments_str = build_segments_json_str(cfg)
    primary_lora = cfg["global_loras"][0] if cfg.get("global_loras") else None

    for node in wf.get("nodes", []):
        ntype = node.get("type")
        nid = node.get("id")
        if ntype == "LanxiH3Studio":
            props = node.setdefault("properties", {})
            try:
                gh_state = json.loads(props.get("gh_h3_state") or "{}")
            except Exception:
                gh_state = {}
            gh_state["mode"] = "multi_segment"
            gh_state["segments"] = cfg["segments"]
            gh_state["segmentRange"] = cfg["range"]
            gh_state["latentContinue"] = cfg["latent_continue"]
            gh_state["activeSegment"] = max(0, cfg["range"]["start"] - 1)
            gh_state_str = json.dumps(gh_state, ensure_ascii=False)
            props["gh_h3_state"] = gh_state_str

            named = node.setdefault("widgets_values_named", {})
            named["main_mode"] = "multi_segment"
            named["clip_name"] = cfg["clip_name"]
            named["video_vae_name"] = cfg["video_vae_name"]
            named["audio_vae_name"] = cfg["audio_vae_name"]
            named["aspect"] = cfg["aspect"]
            named["megapixels"] = cfg["megapixels"]
            named["ref_image_size"] = cfg["ref_image_size"]
            named["audio_mode"] = cfg["audio_mode"]
            named["audio_denoise_strength"] = cfg["audio_denoise_strength"]
            named["drive_audio_ordinal"] = cfg["drive_audio_ordinal"]
            named["gh_state_json"] = gh_state_str
            named["segments_json"] = segments_str

            wv = node.get("widgets_values")
            if isinstance(wv, list) and len(wv) >= 34:
                wv[0] = "multi_segment"
                wv[1] = cfg["clip_name"]
                wv[2] = cfg["video_vae_name"]
                wv[3] = cfg["audio_vae_name"]
                wv[4] = cfg["aspect"]
                wv[5] = cfg["megapixels"]
                wv[6] = cfg["ref_image_size"]
                wv[7] = cfg["audio_mode"]
                wv[10] = cfg["audio_denoise_strength"]
                wv[11] = cfg["drive_audio_ordinal"]
                wv[31] = gh_state_str
                wv[33] = segments_str

        elif ntype == "UNETLoader":
            node["widgets_values"] = [cfg["unet_name"], cfg["weight_dtype"]]
            if "widgets_values_named" in node:
                node["widgets_values_named"]["unet_name"] = cfg["unet_name"]
                node["widgets_values_named"]["weight_dtype"] = cfg["weight_dtype"]

        elif ntype == "LoraLoaderModelOnly":
            if nid in (10, 20):
                if primary_lora:
                    node["mode"] = 0
                    node["widgets_values"] = [primary_lora["name"], float(primary_lora.get("strength_model", 1.0))]
                    if "widgets_values_named" in node:
                        node["widgets_values_named"]["lora_name"] = primary_lora["name"]
                        node["widgets_values_named"]["strength_model"] = float(primary_lora.get("strength_model", 1.0))
                else:
                    node["mode"] = 4

        elif ntype == "MiniMaxH3MemoryEfficientSageAttentionPatch":
            node["mode"] = 0 if cfg.get("attention_mode", "sage_mem_eff") == "sage_mem_eff" else 4

        elif ntype == "ManualSigmas":
            if cfg.get("manual_sigmas"):
                node["mode"] = 0
                node["widgets_values"] = [cfg["manual_sigmas"]]
                if "widgets_values_named" in node:
                    node["widgets_values_named"]["sigmas"] = cfg["manual_sigmas"]
            else:
                node["mode"] = 4

        elif ntype == "LanxiH3LatentCache":
            cache_on = bool(cfg.get("use_latent_cache", False))
            cache_path = str(cfg.get("latent_cache_path") or "")
            cache_ver = int(cfg.get("cache_version", 0))
            node["widgets_values"] = [cache_on, cache_path, cache_ver, None]
            if "widgets_values_named" in node:
                node["widgets_values_named"]["enable"] = cache_on
                node["widgets_values_named"]["cache_path"] = cache_path
                node["widgets_values_named"]["cache_version"] = cache_ver

        elif ntype == "LanxiH3LongVideo":
            # Exact 18-widget order matching updated ComfyUI-MiniMaxH3-lanxi schema
            node["widgets_values"] = [
                cfg["steps"],
                cfg["shift_video"],
                cfg["shift_audio"],
                cfg["seed"],
                "fixed",
                cfg["context_noise"],
                cfg["drift_anchor"],
                cfg["drift_lock"],
                cfg["selflift"],
                cfg["selflift_scale"],
                cfg["selflift_transition_step"],
                cfg["selflift_lowres_scale"],
                cfg["upscaler_model"],
                cfg["cfg"],
                cfg["release_clip"],
                cfg["free_between_segments"],
                cfg["sampler_name"],
                cfg["scheduler"],
            ]
            node["widgets_values_named"] = {
                "steps": cfg["steps"],
                "shift_video": cfg["shift_video"],
                "shift_audio": cfg["shift_audio"],
                "seed": cfg["seed"],
                "control_after_generate": "fixed",
                "context_noise": cfg["context_noise"],
                "drift_anchor": cfg["drift_anchor"],
                "drift_lock": cfg["drift_lock"],
                "selflift": cfg["selflift"],
                "selflift_scale": cfg["selflift_scale"],
                "selflift_transition_step": cfg["selflift_transition_step"],
                "selflift_lowres_scale": cfg["selflift_lowres_scale"],
                "upscaler_model": cfg["upscaler_model"],
                "cfg": cfg["cfg"],
                "release_clip": cfg["release_clip"],
                "free_between_segments": cfg["free_between_segments"],
                "sampler_name": cfg["sampler_name"],
                "scheduler": cfg["scheduler"],
            }

        elif ntype == "RTXVideoSuperResolution":
            node["mode"] = 4

        elif ntype == "SaveVideo":
            out_prefix = cfg.get("output_prefix") or cfg["title"]
            if isinstance(node.get("widgets_values"), list) and len(node["widgets_values"]) >= 1:
                node["widgets_values"][0] = out_prefix
            if "widgets_values_named" in node:
                node["widgets_values_named"]["filename_prefix"] = out_prefix

        elif ntype == "WASSaveVideo":
            if isinstance(node.get("widgets_values"), list) and len(node["widgets_values"]) >= 3:
                node["widgets_values"][2] = cfg["title"]
            if "widgets_values_named" in node:
                node["widgets_values_named"]["filename_prefix"] = cfg.get("output_prefix") or cfg["title"]

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_text(json.dumps(wf, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


async def submit_and_watch_return_files(host: str, port: int, api_prompt: dict) -> list[str]:
    import aiohttp

    client_id = str(uuid.uuid4())
    from studio_config import comfy_http_base, comfy_ws_url

    base_http = comfy_http_base(host, port)
    ws_url = comfy_ws_url(host, port, client_id)

    timeout = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=None)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
        async with session.ws_connect(ws_url, heartbeat=25.0) as ws:
            payload = {"prompt": api_prompt, "client_id": client_id}
            async with session.post(f"{base_http}/prompt", json=payload) as resp:
                body = await resp.json()
                if resp.status != 200 or "prompt_id" not in body:
                    raise RuntimeError(
                        "ERROR submitting prompt: " + json.dumps(body, ensure_ascii=False, indent=2)
                    )
                prompt_id = body["prompt_id"]
                print(f"Submitted H3 video prompt_id={prompt_id}")

            last_step_print = 0.0
            t0 = time.time()
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                packet = json.loads(msg.data)
                mtype = packet.get("type")
                data = packet.get("data") or {}
                if data.get("prompt_id") and data.get("prompt_id") != prompt_id:
                    continue

                if mtype == "executing":
                    node_id = data.get("node")
                    if node_id is None:
                        print(f"[{time.time() - t0:6.1f}s] Video execution finished!")
                        break
                    node_cls = api_prompt.get(str(node_id), {}).get("class_type", node_id)
                    print(f"[{time.time() - t0:6.1f}s] Executing node {node_id} ({node_cls})...", flush=True)
                elif mtype == "progress":
                    val = data.get("value", 0)
                    mx = data.get("max", 1)
                    now = time.time()
                    if val in (1, mx) or (now - last_step_print) >= 5.0:
                        print(f"[{now - t0:6.1f}s]   Step {val}/{mx} ({val * 100.0 / max(1, mx):.1f}%)", flush=True)
                        last_step_print = now
                elif mtype == "execution_error":
                    raise RuntimeError(
                        "EXECUTION ERROR: " + json.dumps(data, ensure_ascii=False, indent=2)
                    )

        saved_files: list[str] = []
        deadline = time.time() + 15.0
        while True:
            req = urllib.request.Request(f"{base_http}/history/{prompt_id}")
            with local_urlopen(req, timeout=10.0) as hresp:
                hist = json.loads(hresp.read().decode("utf-8"))
            entry = hist.get(prompt_id, {})
            outputs = entry.get("outputs", {})
            for _nid, nout in outputs.items():
                for key in ("gifs", "videos", "images", "animated"):
                    for item in nout.get(key) or []:
                        if isinstance(item, dict) and item.get("filename") and item.get("type") == "output":
                            sub = item.get("subfolder") or ""
                            out_path = (COMFY_DIR / "output" / sub / item["filename"]).resolve()
                            if out_path.is_file():
                                saved_files.append(str(out_path))
            if saved_files or time.time() >= deadline:
                break
            await asyncio.sleep(0.5)
        if not saved_files:
            raise RuntimeError(
                f"ComfyUI history for H3 prompt_id={prompt_id} reported no output video files; "
                "refusing to guess from global output directory."
            )
        return saved_files


async def submit_and_watch(host: str, port: int, api_prompt: dict) -> int:
    t0 = time.time()
    try:
        saved_files = await submit_and_watch_return_files(host, port, api_prompt)
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps({
        "status": "completed",
        "elapsed_seconds": round(time.time() - t0, 1),
        "output_files": saved_files,
    }, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Full T2I Anchor + H3 8-shot latent long-video pipeline")
    parser.add_argument("--spec", required=True, help="Path to unified or video-only spec JSON")
    parser.add_argument("--range", default=None, help="Optional segment range override, e.g. '1-1' or '2-8'")
    parser.add_argument("--images-only", action="store_true", help="Only generate 'image_assets' anchors and stop")
    parser.add_argument("--skip-images", action="store_true", help="Skip 'image_assets' generation (assume already in input/)")
    parser.add_argument("--reuse-existing-images", action="store_true", help="Skip T2I jobs whose save_as already exists in input/")
    parser.add_argument("--dry-run", action="store_true", help="Validate T2I + H3 specs, models, and timeline offline")
    parser.add_argument("--turbo-profile", default=None, choices=list(TURBO_PROFILES), help="H3 acceleration stack: pika_flex (default 6-step LCM + ManualSigmas), step600 (legacy 8-step), none (12-step)")
    parser.add_argument("--step600", action="store_true", help="Use legacy step600 turbo LoRA (8 steps, dual_clock_euler)")
    parser.add_argument("--no-step600", action="store_true", help="Disable turbo LoRA (switches default steps to 12)")
    parser.add_argument("--steps", type=int, default=None, help="Override LanxiH3LongVideo steps (default: 6 with pika_flex)")
    parser.add_argument("--megapixels", type=float, default=None, help="Override LanxiH3Studio megapixels (default: 1.0)")
    parser.add_argument("--drift-anchor", type=float, default=None, help="Override closed-loop latent drift correction strength (0.0-1.0, default 0.35)")
    parser.add_argument("--no-drift-lock", action="store_true", help="Use rolling EMA drift anchor instead of locking to segment 1")
    parser.add_argument("--attention-mode", default=None, choices=["sage_mem_eff", "pytorch"], help="Attention backend: sage_mem_eff (default 16GB VRAM) or pytorch")
    parser.add_argument("--save-ui-workflow", default=None, help="Save UI-compatible H3 ComfyUI workflow JSON to this path")
    parser.add_argument("--dump-api", default=None, help="Optional path to dump compiled H3 /prompt API JSON")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8188)
    args = parser.parse_args()

    spec_path = Path(args.spec).expanduser()
    if not spec_path.is_absolute():
        spec_path = (PORTABLE_ROOT / spec_path).resolve()
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    if args.turbo_profile:
        spec["turbo_profile"] = args.turbo_profile
    elif args.no_step600:
        spec["turbo_profile"] = "none"
    elif args.step600:
        spec["turbo_profile"] = "step600"
    if args.steps is not None:
        spec["steps"] = args.steps
    if args.megapixels is not None:
        spec["megapixels"] = args.megapixels
    if args.drift_anchor is not None:
        spec["drift_anchor"] = args.drift_anchor
    if args.no_drift_lock:
        spec["drift_lock"] = False
    if args.attention_mode:
        spec["attention_mode"] = args.attention_mode

    t2i_jobs, t2i_skipped = [], []
    planned_inputs: set[str] = set()
    if spec.get("image_assets") and not args.skip_images:
        t2i_jobs, t2i_skipped = prepare_image_jobs(spec, reuse_existing=args.reuse_existing_images)
        planned_inputs = {j["save_as"] for j in t2i_jobs} | set(t2i_skipped)
        print(f"Validated {len(t2i_jobs)} upstream T2I anchor job(s)" + (f" ({len(t2i_skipped)} cached)" if t2i_skipped else ""))

    if args.images_only:
        if args.dry_run:
            print(json.dumps({"validation": "OK", "t2i_jobs": len(t2i_jobs)}, ensure_ascii=False, indent=2))
            return 0
        res = asyncio.run(execute_image_jobs(args.host, args.port, t2i_jobs, free_after=True))
        print(json.dumps({"status": "images_completed", "generated_images": res}, ensure_ascii=False, indent=2))
        return 0

    # Pre-validate H3 video spec (recognizing planned_inputs during pre-flight)
    cfg, warnings = normalize_and_validate(spec, range_override=args.range, planned_inputs=planned_inputs)
    timeline = estimate_timeline(cfg)

    print(f"Validated H3 spec '{cfg['title']}' | Preset: {cfg['preset']} | UNet: {cfg['unet_name']}")
    print(f"Active segments: {timeline['active_range']} | Est. net output: {timeline['total_frames']} frames ({timeline['total_seconds']}s @ 24fps)")
    for w in warnings:
        print(f"  WARNING: {w}")

    if args.save_ui_workflow:
        ui_path = Path(args.save_ui_workflow).expanduser()
        if not ui_path.is_absolute():
            ui_path = (PORTABLE_ROOT / ui_path).resolve()
        export_ui_workflow(cfg, ui_path)
        print(f"Saved H3 UI workflow: {ui_path}")

    if args.dry_run:
        api_prompt = compile_api_prompt(cfg)
        if args.dump_api:
            dump_path = Path(args.dump_api).expanduser()
            if not dump_path.is_absolute():
                dump_path = (PORTABLE_ROOT / dump_path).resolve()
            dump_path.parent.mkdir(parents=True, exist_ok=True)
            dump_path.write_text(json.dumps(api_prompt, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({
            "validation": "OK",
            "t2i_jobs": len(t2i_jobs),
            "timeline": timeline,
        }, ensure_ascii=False, indent=2))
        return 0

    # Phase 1: Execute upstream T2I anchor jobs & clean VRAM via /free
    if t2i_jobs:
        asyncio.run(execute_image_jobs(args.host, args.port, t2i_jobs, free_after=True))

    # Re-verify all staged media files now physically exist in ComfyUI/input/
    cfg, _ = normalize_and_validate(spec, range_override=args.range, planned_inputs=None)
    api_prompt = compile_api_prompt(cfg)
    if args.dump_api:
        dump_path = Path(args.dump_api).expanduser()
        if not dump_path.is_absolute():
            dump_path = (PORTABLE_ROOT / dump_path).resolve()
        dump_path.parent.mkdir(parents=True, exist_ok=True)
        dump_path.write_text(json.dumps(api_prompt, ensure_ascii=False, indent=2), encoding="utf-8")

    # Phase 2: Execute H3 8-shot latent long-video workflow
    return asyncio.run(submit_and_watch(args.host, args.port, api_prompt))


if __name__ == "__main__":
    raise SystemExit(main())
