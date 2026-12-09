#!/usr/bin/env python3
"""Subtitle (.srt/.ass), FFmpeg transition/burn-in helpers, and portable JianyingPro draft exporter.

Zero third-party Python dependencies (stdlib + bundled ffmpeg/ffprobe only).
All generated JianyingPro drafts use portable ``__PROJECT_ROOT__`` placeholders plus a
zero-dependency Windows ``一键导入剪映.cmd`` script so an entire project folder can be
sent directly to a colleague on any computer with zero missing media.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from studio_config import FFMPEG_EXE, FFPROBE_EXE, STUDIO_SUBDIRS, studio_output_dir

DEFAULT_LEAD_IN_SEC = 0.35
VALID_SUBTITLE_STYLES = ("cinema", "douyin")
VALID_TRANSITIONS = ("none", "fade", "fadeblack")


def _new_uuid() -> str:
    return str(uuid.uuid4()).upper()


def _sec_to_us(seconds: float) -> int:
    return max(0, int(round(float(seconds) * 1_000_000)))


def probe_media_info(path: Path) -> dict[str, Any]:
    """Return {duration, width, height, fps, has_video, has_audio} via ffprobe."""
    if not path.is_file():
        return {"duration": 0.0, "width": 0, "height": 0, "fps": 24.0, "has_video": False, "has_audio": False}
    cmd = [
        str(FFPROBE_EXE),
        "-v", "error",
        "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate,duration",
        "-of", "json",
        str(path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
        data = json.loads(proc.stdout or "{}")
    except Exception:
        return {"duration": 0.0, "width": 0, "height": 0, "fps": 24.0, "has_video": False, "has_audio": False}

    fmt_dur = float((data.get("format") or {}).get("duration") or 0.0)
    width = 0
    height = 0
    fps = 24.0
    has_video = False
    has_audio = False
    stream_dur = 0.0
    for st in data.get("streams") or []:
        ctype = st.get("codec_type")
        if ctype == "video" and not has_video:
            has_video = True
            width = int(st.get("width") or 0)
            height = int(st.get("height") or 0)
            rfr = str(st.get("r_frame_rate") or "24/1")
            if "/" in rfr:
                num, den = rfr.split("/", 1)
                try:
                    n, d = float(num), float(den)
                    if d > 0 and n > 0:
                        fps = round(n / d, 3)
                except ValueError:
                    pass
            try:
                stream_dur = max(stream_dur, float(st.get("duration") or 0.0))
            except ValueError:
                pass
        elif ctype == "audio":
            has_audio = True
            try:
                stream_dur = max(stream_dur, float(st.get("duration") or 0.0))
            except ValueError:
                pass

    return {
        "duration": round(fmt_dur if fmt_dur > 0 else stream_dur, 4),
        "width": width,
        "height": height,
        "fps": fps,
        "has_video": has_video,
        "has_audio": has_audio,
    }


def _extract_native_dialogue_text(seq_obj: dict[str, Any]) -> str:
    """Extract spoken <d>...</d> text from H3 segments when no external narration/dialogue_tts exists."""
    parts: list[str] = []
    for seg in seq_obj.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        prompt = str(seg.get("prompt") or "")
        for blk in re.findall(r"<d>(.*?)</d>", prompt, re.IGNORECASE | re.DOTALL):
            cleaned = re.sub(r"\[[^\]]*\]|\(\s*S\d+\s*\)", "", blk).strip()
            if cleaned:
                parts.append(cleaned)
    return " ".join(parts).strip()


def _split_caption_chunks(text: str, max_chars: int = 20) -> list[str]:
    """Split Chinese/English spoken text into readable subtitle lines at natural punctuation."""
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return []
    if len(clean) <= max_chars:
        return [clean]

    # Split on major sentence terminators first, keeping punctuation attached.
    raw_clauses = [c.strip() for c in re.split(r"(?<=[。！？!?；;…])", clean) if c.strip()]
    chunks: list[str] = []
    for clause in raw_clauses:
        if len(clause) <= max_chars:
            chunks.append(clause)
            continue
        # Further split long clauses on commas/pauses.
        sub_parts = [p.strip() for p in re.split(r"(?<=[，,、：:——\-])", clause) if p.strip()]
        buf = ""
        for part in sub_parts:
            if not buf:
                buf = part
            elif len(buf) + len(part) <= max_chars:
                buf += part
            else:
                chunks.append(buf)
                buf = part
        if buf:
            # Hard-wrap any remaining unpunctuated super-long span.
            while len(buf) > max_chars + 4:
                chunks.append(buf[:max_chars])
                buf = buf[max_chars:]
            if buf:
                chunks.append(buf)

    # Merge tiny trailing fragments (<= 4 chars) into previous chunk if reasonable.
    merged: list[str] = []
    for ch in chunks:
        cleaned_ch = ch.strip("，,、 ")
        if not cleaned_ch:
            continue
        if merged and len(cleaned_ch) <= 4 and len(merged[-1]) + len(cleaned_ch) <= max_chars + 4:
            merged[-1] = merged[-1] + cleaned_ch
        else:
            merged.append(cleaned_ch)
    return merged or [clean]


def _char_weight(text: str) -> float:
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z0-9']+", text))
    pauses = len(re.findall(r"[，,、；;：:。！？!?…]", text))
    return max(1.0, cjk * 1.0 + latin * 1.4 + pauses * 0.45)


def build_timeline_subtitles(
    project: dict[str, Any],
    manifest: dict[str, Any],
    project_dir: Path,
    seq_clips: list[tuple[str, Path]],
    *,
    width: int = 1920,
    height: int = 1080,
    transition_sec: float = 0.0,
) -> list[dict[str, Any]]:
    """Build exact timeline subtitle cues aligned to real clip & WAV durations."""
    seq_map: dict[str, dict[str, Any]] = {}
    for idx, s in enumerate(project.get("sequences") or [], 1):
        if isinstance(s, dict):
            sid = str(s.get("id") or f"seq_{idx:02d}")
            seq_map[sid] = s

    narr_manifest = manifest.get("narrations") or manifest.get("narration") or {}
    defaults_nar = (project.get("defaults") or {}).get("narration") or {}
    is_portrait = height > width
    max_chars = 14 if is_portrait else 22

    cues: list[dict[str, Any]] = []
    cursor_sec = 0.0
    total_clips = len(seq_clips)

    for idx, (sid, clip_path) in enumerate(seq_clips):
        clip_info = probe_media_info(clip_path)
        clip_dur = float(clip_info["duration"] or 0.0)
        if clip_dur <= 0:
            continue
        seq_obj = seq_map.get(sid) or {}

        spoken_text = ""
        lead_in = float(defaults_nar.get("lead_in_sec", DEFAULT_LEAD_IN_SEC))
        wav_dur = 0.0

        seq_nar = seq_obj.get("narration")
        seq_dlg = seq_obj.get("dialogue_tts")
        m_entry = narr_manifest.get(sid) or {}

        if isinstance(seq_dlg, dict) and str(seq_dlg.get("text") or "").strip():
            spoken_text = str(seq_dlg["text"]).strip()
            lead_in = float(m_entry.get("lead_in_sec", seq_dlg.get("lead_in_sec", lead_in)))
            wav_dur = float(m_entry.get("duration_seconds") or 0.0)
            if wav_dur <= 0 and m_entry.get("output_wav") and Path(str(m_entry["output_wav"])).is_file():
                wav_dur = probe_media_info(Path(str(m_entry["output_wav"])))["duration"]
        elif isinstance(seq_nar, dict) and str(seq_nar.get("text") or "").strip():
            spoken_text = str(seq_nar["text"]).strip()
            lead_in = float(m_entry.get("lead_in_sec", seq_nar.get("lead_in_sec", lead_in)))
            wav_dur = float(m_entry.get("duration_seconds") or 0.0)
            if wav_dur <= 0:
                cand_wav = m_entry.get("output_wav")
                if cand_wav and Path(str(cand_wav)).is_file():
                    wav_dur = probe_media_info(Path(str(cand_wav)))["duration"]
                else:
                    fb = project_dir / "02_audio" / "narration" / f"{sid}.wav"
                    if not fb.is_file():
                        fb = project_dir / "audio" / "narration" / f"{sid}.wav"
                    if fb.is_file():
                        wav_dur = probe_media_info(fb)["duration"]
        else:
            spoken_text = _extract_native_dialogue_text(seq_obj)

        if spoken_text:
            usable_end = cursor_sec + max(0.5, clip_dur - (transition_sec * 0.5 if idx < total_clips - 1 else 0.08))
            span_start = min(usable_end - 0.3, cursor_sec + max(0.0, lead_in))
            if wav_dur > 0:
                span_end = min(usable_end, span_start + wav_dur)
            else:
                span_end = max(span_start + 0.5, usable_end - 0.25)
            span_dur = max(0.4, span_end - span_start)

            chunks = _split_caption_chunks(spoken_text, max_chars=max_chars)
            weights = [_char_weight(c) for c in chunks]
            total_w = sum(weights) or 1.0
            sub_cur = span_start
            for c_idx, (chunk, w) in enumerate(zip(chunks, weights)):
                if c_idx == len(chunks) - 1:
                    c_end = span_end
                else:
                    c_dur = max(0.45, span_dur * (w / total_w))
                    c_end = min(span_end - 0.15, sub_cur + c_dur)
                if c_end > sub_cur + 0.05:
                    cues.append(
                        {
                            "index": len(cues) + 1,
                            "seq_id": sid,
                            "start": round(sub_cur, 3),
                            "end": round(c_end, 3),
                            "text": chunk,
                        }
                    )
                sub_cur = c_end

        if idx < total_clips - 1 and transition_sec > 0:
            cursor_sec += max(0.2, clip_dur - transition_sec)
        else:
            cursor_sec += clip_dur

    return cues


def _fmt_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hrs = ms_total // 3_600_000
    rem = ms_total % 3_600_000
    mins = rem // 60_000
    rem %= 60_000
    secs = rem // 1000
    ms = rem % 1000
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def _fmt_ass_time(seconds: float) -> str:
    cs_total = max(0, int(round(seconds * 100)))
    hrs = cs_total // 360_000
    rem = cs_total % 360_000
    mins = rem // 6_000
    rem %= 6_000
    secs = rem // 100
    cs = rem % 100
    return f"{hrs:d}:{mins:02d}:{secs:02d}.{cs:02d}"


def _escape_ass_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")


def write_srt(cues: list[dict[str, Any]], out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for idx, cue in enumerate(cues, 1):
        lines.append(str(idx))
        lines.append(f"{_fmt_srt_time(cue['start'])} --> {_fmt_srt_time(cue['end'])}")
        lines.append(str(cue["text"]).strip())
        lines.append("")
    out_path.write_text("\n".join(lines), encoding="utf-8-sig")
    return out_path


def write_ass(
    cues: list[dict[str, Any]],
    out_path: Path,
    *,
    width: int = 1920,
    height: int = 1080,
    style: str = "cinema",
    title: str = "AI Film Studio",
) -> Path:
    """Write a styled ASS subtitle file suitable for external auto-loading or FFmpeg libass burn-in."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    play_w = max(320, int(width or 1920))
    play_h = max(320, int(height or 1080))
    is_portrait = play_h > play_w
    style_key = style if style in VALID_SUBTITLE_STYLES else "cinema"

    scale_base = min(play_w, play_h) / 1080.0
    if style_key == "douyin":
        font_size = max(26, int(round((58 if is_portrait else 62) * scale_base)))
        primary = "&H0000D7FF"   # BGR warm gold-yellow
        outline_col = "&H00101010"
        back_col = "&H80000000"
        bold = -1
        outline = round(3.4 * scale_base, 1)
        shadow = round(1.8 * scale_base, 1)
        margin_v = int(round((240 if is_portrait else 68) * (play_h / (1920.0 if is_portrait else 1080.0))))
    else:
        font_size = max(24, int(round((48 if is_portrait else 52) * scale_base)))
        primary = "&H00FFFFFF"   # crisp cinema white
        outline_col = "&H00181818"
        back_col = "&H64000000"
        bold = 0
        outline = round(2.6 * scale_base, 1)
        shadow = round(1.2 * scale_base, 1)
        margin_v = int(round((210 if is_portrait else 56) * (play_h / (1920.0 if is_portrait else 1080.0))))

    margin_lr = max(28, int(round(play_w * 0.05)))
    header = [
        "[Script Info]",
        f"Title: {title}",
        "ScriptType: v4.00+",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        f"PlayResX: {play_w}",
        f"PlayResY: {play_h}",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,Microsoft YaHei,{font_size},{primary},&H000000FF,{outline_col},{back_col},"
        f"{bold},0,0,0,100,100,1.0,0,1,{outline},{shadow},2,{margin_lr},{margin_lr},{margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    events = [
        f"Dialogue: 0,{_fmt_ass_time(cue['start'])},{_fmt_ass_time(cue['end'])},Default,,0,0,0,,{_escape_ass_text(str(cue['text']))}"
        for cue in cues
    ]
    out_path.write_text("\n".join(header + events) + "\n", encoding="utf-8-sig")
    return out_path


def _ffmpeg_video_encode_args(use_nvenc: bool = True) -> list[str]:
    if use_nvenc:
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "19", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"]


def _escape_ffmpeg_filter_path(path: Path) -> str:
    raw = str(path.resolve()).replace("\\", "/")
    raw = raw.replace(":", "\\:").replace("'", "\\'")
    return raw


def burn_ass_subtitles(input_mp4: Path, ass_path: Path, output_mp4: Path) -> Path:
    """Burn ASS subtitles onto input_mp4 using RTX h264_nvenc (with automatic libx264 fallback)."""
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    escaped_ass = _escape_ffmpeg_filter_path(ass_path)
    last_err = ""
    for use_nvenc in (True, False):
        cmd = [
            str(FFMPEG_EXE), "-y",
            "-i", str(input_mp4),
            "-vf", f"ass='{escaped_ass}'",
            *_ffmpeg_video_encode_args(use_nvenc),
            "-c:a", "copy",
            "-movflags", "+faststart",
            str(output_mp4),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode == 0 and output_mp4.is_file() and output_mp4.stat().st_size > 0:
            return output_mp4
        last_err = (proc.stderr or proc.stdout or "")[-600:]
    raise RuntimeError(f"FFmpeg ASS subtitle burn-in failed: {last_err}")


def assemble_clips_with_transitions(
    clip_paths: list[Path],
    output_path: Path,
    *,
    transition: str = "fade",
    transition_dur: float = 0.4,
) -> Path:
    """Stitch video clips with xfade + acrossfade transitions using RTX h264_nvenc (fallback libx264)."""
    if not clip_paths:
        raise ValueError("No clip paths provided.")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if len(clip_paths) == 1 or transition not in ("fade", "fadeblack"):
        shutil.copy2(clip_paths[0], output_path)
        return output_path

    infos = [probe_media_info(p) for p in clip_paths]
    target_w = max((i["width"] for i in infos if i["width"] > 0), default=1920)
    target_h = max((i["height"] for i in infos if i["height"] > 0), default=1080)
    all_have_audio = all(i["has_audio"] for i in infos)

    inputs: list[str] = []
    for p in clip_paths:
        inputs.extend(["-i", str(p)])

    filter_parts: list[str] = []
    for idx in range(len(clip_paths)):
        filter_parts.append(
            f"[{idx}:v]scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
            f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2,fps=24,format=yuv420p,setsar=1,setpts=PTS-STARTPTS[v{idx}]"
        )
        if all_have_audio:
            filter_parts.append(f"[{idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=PTS-STARTPTS[a{idx}]")

    cur_v = "[v0]"
    cur_a = "[a0]"
    running_dur = max(0.5, float(infos[0]["duration"] or 5.0))
    for idx in range(1, len(clip_paths)):
        seg_dur = max(0.5, float(infos[idx]["duration"] or 5.0))
        eff_td = min(transition_dur, max(0.15, min(running_dur, seg_dur) * 0.25))
        offset = max(0.05, round(running_dur - eff_td, 3))
        out_v = f"[vx{idx}]"
        filter_parts.append(
            f"{cur_v}[v{idx}]xfade=transition={transition}:duration={eff_td:.3f}:offset={offset:.3f}{out_v}"
        )
        cur_v = out_v
        if all_have_audio:
            out_a = f"[ax{idx}]"
            filter_parts.append(f"{cur_a}[a{idx}]acrossfade=d={eff_td:.3f}:c1=tri:c2=tri{out_a}")
            cur_a = out_a
        running_dur = running_dur + seg_dur - eff_td

    filter_complex = ";".join(filter_parts)
    last_err = ""
    for use_nvenc in (True, False):
        cmd = [
            str(FFMPEG_EXE), "-y",
            *inputs,
            "-filter_complex", filter_complex,
            "-map", cur_v,
            *(["-map", cur_a, "-c:a", "aac", "-b:a", "192k", "-ar", "48000"] if all_have_audio else ["-an"]),
            *_ffmpeg_video_encode_args(use_nvenc),
            "-movflags", "+faststart",
            str(output_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode == 0 and output_path.is_file() and output_path.stat().st_size > 0:
            return output_path
        last_err = (proc.stderr or proc.stdout or "")[-600:]
    raise RuntimeError(f"FFmpeg transition assembly failed: {last_err}")


def write_delivery_readme(
    project: dict[str, Any],
    project_dir: Path,
    *,
    delivery_mode: str,
    clips_source: str,
    subtitle_files: list[Path] | None = None,
    has_bgm: bool = False,
) -> Path:
    """Write a colleague-friendly 00_交付说明.md inside the project root."""
    pid = str(project.get("project_id") or project_dir.name)
    title = str(project.get("title") or pid)
    aspect = str((project.get("defaults") or {}).get("aspect") or "16:9")
    seq_count = len(project.get("sequences") or [])
    img_count = len(project.get("image_assets") or [])
    sub_names = ", ".join(p.name for p in (subtitle_files or []) if p and p.is_file())

    lines = [
        f"# {title}（{pid}）— 全量项目交付包说明",
        "",
        f"- **项目 ID**：`{pid}` · **画幅**：`{aspect}` · **分镜数**：`{seq_count}` · **定妆资产**：`{img_count}`",
        f"- **交付模式**：`{'跨电脑剪映交付包 (06_jianying_draft)' if delivery_mode == 'jianying_draft' else 'FFmpeg 一步到位成片 (05_master)'}`",
        f"- **分镜清晰度来源**：`{clips_source}`",
        f"- **配乐 BGM**：`{'已自包含于 02_audio/bgm/' if has_bgm else '无'}`",
    ]
    if sub_names:
        lines.append(f"- **精准字幕文件**：`{sub_names}`")
    lines.extend([
        "",
        "## 目录结构一览（整个文件夹打包发同事即可，所有资料全在里面）",
        "",
        "- `01_screenplay.md`：完整剧本、旁白/台词文案与中文表演谱",
        "- `02_storyboard_prompts.md` & `project.json`：全套分镜提示词与工程配置",
        "- `01_images/`：角色四视图、场景与道具定妆锚点图",
        "- `02_audio/`：48kHz 旁白与台词 WAV（如挂载 BGM，已同步收拢在 `02_audio/bgm/`）",
        "- `03_clips_raw/`：H3 原始渲染分镜视频",
        "- `04_clips_upscaled/`：SeedVR2 超分放大分镜视频（如已执行放大）",
        "- `05_master/`：FFmpeg 一步到位成片 MP4 + 同名自动装载 ASS / SRT 字幕（选择出口 1 时生成）",
        "- `06_jianying_draft/`：跨电脑即插即用剪映专业版多轨草稿包（选择出口 2 时生成）",
        "",
        "## 同事如何导入剪映专业版（3 步零丢素材）",
        "",
        f"1. 将整个 `{project_dir.name}` 文件夹完整解压到自己电脑任意盘符（桌面 / D 盘 / E 盘均可，**请勿移动内部子文件夹结构**）。",
        "2. 进入 `06_jianying_draft` 目录，**双击 `一键导入剪映.cmd`**（纯 Windows 系统内置脚本，无需安装 Python 或 ComfyUI）。",
        "3. 脚本会自动定位本机剪映草稿箱并替换为当前电脑真实路径；随后打开**剪映专业版**，首页即可直接看到已排好「主视频轨 + 旁白/对白音轨 + BGM 轨 + 精准字幕轨」的完整多轨工程。",
        "",
    ])
    readme_path = project_dir / "00_交付说明.md"
    readme_path.write_text("\n".join(lines), encoding="utf-8")
    return readme_path


def _portable_placeholder_path(file_path: Path, project_dir: Path) -> str:
    resolved = file_path.resolve()
    proj_resolved = project_dir.resolve()
    try:
        rel = resolved.relative_to(proj_resolved).as_posix()
        return f"__PROJECT_ROOT__/{rel}"
    except ValueError:
        return resolved.as_posix()


def _make_jianying_text_content(text: str, style: str = "cinema") -> str:
    """Build JianyingPro 5.9–11.x rich-text JSON content string for a subtitle segment."""
    is_douyin = style == "douyin"
    fill_color = [1.0, 0.843, 0.0] if is_douyin else [1.0, 1.0, 1.0]
    size = 8.5 if is_douyin else 7.2
    payload = {
        "styles": [
            {
                "fill": {
                    "alpha": 1.0,
                    "content": {
                        "render_type": "solid",
                        "solid": {"alpha": 1.0, "color": fill_color},
                    },
                },
                "range": [0, len(text)],
                "size": size,
                "bold": is_douyin,
                "italic": False,
                "underline": False,
                "strokes": [
                    {
                        "content": {"solid": {"alpha": 1.0, "color": [0.06, 0.06, 0.06]}},
                        "width": 0.08 if is_douyin else 0.06,
                    }
                ],
            }
        ],
        "text": text,
    }
    return json.dumps(payload, ensure_ascii=False)


def _make_jianying_segment(
    material_id: str,
    *,
    source_start_us: int,
    source_dur_us: int,
    target_start_us: int,
    target_dur_us: int,
    volume: float = 1.0,
    extra_refs: list[str] | None = None,
    clip_transform_y: float = 0.0,
    is_text: bool = False,
) -> dict[str, Any]:
    return {
        "cartoon": False,
        "clip": {
            "alpha": 1.0,
            "flip": {"horizontal": False, "vertical": False},
            "rotation": 0.0,
            "scale": {"x": 1.0, "y": 1.0},
            "transform": {"x": 0.0, "y": clip_transform_y},
        },
        "common_keyframes": [],
        "enable_adjust": True,
        "enable_color_curves": True,
        "enable_color_match_adjust": False,
        "enable_color_wheels": True,
        "enable_lut": True,
        "enable_smart_color_adjust": False,
        "extra_material_refs": list(extra_refs or []),
        "group_id": "",
        "hdr_settings": {"intensity": 1.0, "mode": 1, "nits": 1000},
        "id": _new_uuid(),
        "intensifies_audio": False,
        "is_placeholder": False,
        "is_tone_modify": False,
        "keyframe_refs": [],
        "last_nonzero_volume": volume if volume > 0 else 1.0,
        "material_id": material_id,
        "render_index": 14000 if is_text else 0,
        "responsive_layout": {"enable": False, "horizontal_pos_layout": 0, "size_layout": 0, "target_follow": "", "vertical_pos_layout": 0},
        "reverse": False,
        "source_timerange": None if is_text else {"duration": source_dur_us, "start": source_start_us},
        "speed": 1.0,
        "target_timerange": {"duration": target_dur_us, "start": target_start_us},
        "template_id": "",
        "template_scene": "default",
        "track_attribute": 0,
        "track_render_index": 0,
        "uniform_scale": {"on": True, "value": 1.0},
        "visible": True,
        "volume": volume,
    }


def _build_import_cmd_script(draft_display_name: str) -> str:
    """Return a zero-dependency Windows .cmd launcher invoking inline PowerShell to import the draft."""
    safe_name = re.sub(r'[\\/:*?"<>|]+', "_", draft_display_name).strip() or "AI_Film_Draft"
    ps_body = rf'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ScriptDir = $PSScriptRoot
if (-not $ScriptDir) {{ $ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }}
$ProjectRoot = (Resolve-Path (Join-Path $ScriptDir '..')).Path
$TemplateDir = Join-Path $ScriptDir 'draft_template'

if (-not (Test-Path (Join-Path $TemplateDir 'draft_content.json'))) {{
    Write-Host '[错误] 找不到 draft_template\draft_content.json，请确认未破坏目录结构。' -ForegroundColor Red
    Read-Host '按回车键退出'
    exit 1
}}

function Find-JianyingDraftRoot {{
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA 'JianyingPro\User Data\Projects\com.lveditor.draft'),
        (Join-Path $env:USERPROFILE 'AppData\Local\JianyingPro\User Data\Projects\com.lveditor.draft')
    )
    $cfgFile = Join-Path $env:LOCALAPPDATA 'JianyingPro\User Data\Config\draft_root_path.json'
    if (Test-Path $cfgFile) {{
        try {{
            $cfg = Get-Content $cfgFile -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($cfg.draft_root_path -and (Test-Path $cfg.draft_root_path)) {{
                $candidates = @($cfg.draft_root_path) + $candidates
            }}
        }} catch {{}}
    }}
    foreach ($c in $candidates) {{
        if ($c -and (Test-Path $c)) {{ return (Resolve-Path $c).Path }}
    }}
    Add-Type -AssemblyName System.Windows.Forms | Out-Null
    $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
    $dlg.Description = '请选择本机剪映专业版草稿目录 (com.lveditor.draft)'
    if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK -and $dlg.SelectedPath) {{
        return $dlg.SelectedPath
    }}
    return $null
}}

$DraftRoot = Find-JianyingDraftRoot
if (-not $DraftRoot) {{
    Write-Host '[已取消] 未选择剪映草稿目录。' -ForegroundColor Yellow
    Read-Host '按回车键退出'
    exit 2
}}

$BaseName = '{safe_name}'
$TargetDir = Join-Path $DraftRoot $BaseName
if (Test-Path $TargetDir) {{
    $stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
    $BaseName = "${{BaseName}}_${{stamp}}"
    $TargetDir = Join-Path $DraftRoot $BaseName
}}
New-Item -ItemType Directory -Path $TargetDir -Force | Out-Null

$ProjPosix = $ProjectRoot.Replace('\', '/')
$TargetPosix = $TargetDir.Replace('\', '/')
$RootPosix = $DraftRoot.Replace('\', '/')

foreach ($fname in @('draft_content.json', 'draft_meta_info.json', 'draft_settings', 'draft_virtual_store.json')) {{
    $src = Join-Path $TemplateDir $fname
    if (Test-Path $src) {{
        $raw = Get-Content $src -Raw -Encoding UTF8
        $raw = $raw.Replace('__PROJECT_ROOT__', $ProjPosix)
        $raw = $raw.Replace('__DRAFT_FOLD_PATH__', $TargetPosix)
        $raw = $raw.Replace('__DRAFT_ROOT_PATH__', $RootPosix)
        $raw = $raw.Replace('__DRAFT_NAME__', $BaseName)
        [System.IO.File]::WriteAllText((Join-Path $TargetDir $fname), $raw, (New-Object System.Text.UTF8Encoding($false)))
    }}
}}

$coverSrc = Join-Path $TemplateDir 'draft_cover.jpg'
if (Test-Path $coverSrc) {{
    Copy-Item $coverSrc (Join-Path $TargetDir 'draft_cover.jpg') -Force
}}

Write-Host ''
Write-Host '============================================================' -ForegroundColor Green
Write-Host '  剪映专业版多轨草稿导入成功！' -ForegroundColor Green
Write-Host "  草稿名称：$BaseName" -ForegroundColor Cyan
Write-Host "  草稿目录：$TargetDir" -ForegroundColor Cyan
Write-Host "  素材来源：$ProjectRoot" -ForegroundColor Cyan
Write-Host '============================================================' -ForegroundColor Green
Write-Host '提示：现在打开（或重启）剪映专业版，即可在首页草稿箱看到该项目。' -ForegroundColor White
Write-Host '注意：剪辑期间请勿移动或删除当前项目文件夹。' -ForegroundColor Yellow
Write-Host ''
Read-Host '按回车键关闭窗口'
'''.strip()

    # Keep the .cmd tiny by storing the PowerShell script right beside it (import_jianying.ps1)
    # so Chinese encoding and quotes never break under cmd.exe!
    return ps_body


def export_jianying_delivery_package(
    project: dict[str, Any],
    manifest: dict[str, Any],
    project_dir: Path,
    seq_clips: list[tuple[str, Path]],
    *,
    bgm_path: Path | None = None,
    subtitle_style: str = "cinema",
    clips_source: str = "04_clips_upscaled",
) -> dict[str, Any]:
    """Generate a self-contained portable JianyingPro draft package inside 06_jianying_draft/."""
    if not seq_clips:
        raise ValueError("No sequence clips available to export JianyingPro draft.")

    pid = str(project.get("project_id") or project_dir.name)
    title = str(project.get("title") or pid)
    draft_root_dir = project_dir / STUDIO_SUBDIRS["jianying_draft"]
    template_dir = draft_root_dir / "draft_template"
    template_dir.mkdir(parents=True, exist_ok=True)

    # Probe first clip for canvas geometry & fps
    first_info = probe_media_info(seq_clips[0][1])
    canvas_w = int(first_info["width"] or 1920)
    canvas_h = int(first_info["height"] or 1080)
    canvas_fps = int(round(float(first_info["fps"] or 24.0)))
    if canvas_fps not in (24, 25, 30, 50, 60):
        canvas_fps = 24
    is_portrait = canvas_h > canvas_w

    # Self-contain external BGM inside 02_audio/bgm/ so colleague never loses music
    portable_bgm: Path | None = None
    if bgm_path and bgm_path.is_file():
        try:
            bgm_path.resolve().relative_to(project_dir.resolve())
            portable_bgm = bgm_path.resolve()
        except ValueError:
            bgm_dest_dir = project_dir / STUDIO_SUBDIRS["audio"] / "bgm"
            bgm_dest_dir.mkdir(parents=True, exist_ok=True)
            bgm_dest = (bgm_dest_dir / bgm_path.name).resolve()
            if not bgm_dest.is_file() or bgm_dest.stat().st_size != bgm_path.stat().st_size:
                shutil.copy2(bgm_path, bgm_dest)
            portable_bgm = bgm_dest

    # Build subtitles and write .srt + .ass inside 06_jianying_draft/
    cues = build_timeline_subtitles(
        project,
        manifest,
        project_dir,
        seq_clips,
        width=canvas_w,
        height=canvas_h,
        transition_sec=0.0,
    )
    srt_path = write_srt(cues, draft_root_dir / f"{pid}.srt")
    ass_path = write_ass(cues, draft_root_dir / f"{pid}.ass", width=canvas_w, height=canvas_h, style=subtitle_style, title=title)

    # Pick a cover thumbnail if available
    cover_candidates: list[Path] = []
    for img_dir in (project_dir / STUDIO_SUBDIRS["images"], project_dir / "_qa_frames"):
        if img_dir.is_dir():
            cover_candidates.extend(sorted(img_dir.glob("*.jpg")))
            cover_candidates.extend(sorted(img_dir.glob("*.png")))
    cover_dst = template_dir / "draft_cover.jpg"
    has_cover = False
    if cover_candidates:
        src_cov = cover_candidates[0]
        try:
            subprocess.run(
                [str(FFMPEG_EXE), "-y", "-i", str(src_cov), "-frames:v", "1", "-q:v", "3", str(cover_dst)],
                capture_output=True,
                timeout=15,
            )
            has_cover = cover_dst.is_file()
        except Exception:
            has_cover = False

    seq_map: dict[str, dict[str, Any]] = {
        str(s.get("id") or f"seq_{i:02d}"): s
        for i, s in enumerate(project.get("sequences") or [], 1)
        if isinstance(s, dict)
    }
    narr_manifest = manifest.get("narrations") or manifest.get("narration") or {}
    defaults_nar = (project.get("defaults") or {}).get("narration") or {}

    mat_videos: list[dict[str, Any]] = []
    mat_audios: list[dict[str, Any]] = []
    mat_texts: list[dict[str, Any]] = []
    mat_speeds: list[dict[str, Any]] = []
    mat_canvases: list[dict[str, Any]] = []
    mat_sound_maps: list[dict[str, Any]] = []
    mat_vocal_seps: list[dict[str, Any]] = []
    meta_videos: list[dict[str, Any]] = []
    meta_audios: list[dict[str, Any]] = []

    video_segments: list[dict[str, Any]] = []
    narration_segments: list[dict[str, Any]] = []
    bgm_segments: list[dict[str, Any]] = []
    text_segments: list[dict[str, Any]] = []

    cursor_us = 0
    now_us = int(time.time() * 1_000_000)

    for sid, clip_path in seq_clips:
        info = probe_media_info(clip_path)
        dur_us = _sec_to_us(info["duration"] or 5.0)
        if dur_us <= 0:
            continue

        seq_obj = seq_map.get(sid) or {}
        seq_nar = seq_obj.get("narration")
        expects_external_nar = (
            isinstance(seq_nar, dict)
            and bool(str(seq_nar.get("text") or "").strip())
            and not isinstance(seq_obj.get("dialogue_tts"), dict)
        )

        # Find narration WAV if applicable
        nar_wav: Path | None = None
        lead_in_sec = float(defaults_nar.get("lead_in_sec", DEFAULT_LEAD_IN_SEC))
        if expects_external_nar:
            m_entry = narr_manifest.get(sid) or {}
            cand = m_entry.get("output_wav") if m_entry.get("track_kind") != "dialogue_tts" else None
            if cand and Path(str(cand)).is_file():
                nar_wav = Path(str(cand))
                lead_in_sec = float(m_entry.get("lead_in_sec", lead_in_sec))
            else:
                for fb in (
                    project_dir / STUDIO_SUBDIRS["audio"] / "narration" / f"{sid}.wav",
                    project_dir / "audio" / "narration" / f"{sid}.wav",
                ):
                    if fb.is_file():
                        nar_wav = fb
                        lead_in_sec = float(seq_nar.get("lead_in_sec", lead_in_sec))
                        break

        vid_id = _new_uuid()
        spd_id = _new_uuid()
        cnv_id = _new_uuid()
        scm_id = _new_uuid()
        vsp_id = _new_uuid()
        clip_placeholder = _portable_placeholder_path(clip_path, project_dir)

        mat_videos.append(
            {
                "aigc_type": "none",
                "audio_fade": None,
                "cartoon_path": "",
                "category_id": "",
                "category_name": "local",
                "check_flag": 63487,
                "crop": {
                    "lower_left_x": 0.0, "lower_left_y": 1.0,
                    "lower_right_x": 1.0, "lower_right_y": 1.0,
                    "upper_left_x": 0.0, "upper_left_y": 0.0,
                    "upper_right_x": 1.0, "upper_right_y": 0.0,
                },
                "crop_ratio": "free",
                "crop_scale": 1.0,
                "duration": dur_us,
                "extra_type_option": 0,
                "formula_id": "",
                "freeze": None,
                "has_audio": bool(info["has_audio"]),
                "height": int(info["height"] or canvas_h),
                "id": vid_id,
                "intensifies_audio_path": "",
                "intensifies_path": "",
                "is_ai_generate_content": False,
                "is_copyright": False,
                "is_unified_beauty_mode": False,
                "local_id": "",
                "local_material_id": vid_id,
                "material_id": vid_id,
                "material_name": clip_path.name,
                "material_url": "",
                "matting": {"flag": 0, "has_use_quick_brush": False, "has_use_quick_eraser": False, "interactiveTime": [], "path": "", "strokes": []},
                "media_path": "",
                "object_locked": None,
                "origin_material_id": "",
                "path": clip_placeholder,
                "picture_from": "none",
                "picture_set_category_id": "",
                "picture_set_category_name": "",
                "request_id": "",
                "reverse_intensifies_path": "",
                "reverse_path": "",
                "smart_motion": None,
                "source": 0,
                "source_platform": 0,
                "stable": {"matrix_path": "", "stable_level": 0, "time_range": {"duration": 0, "start": 0}},
                "team_id": "",
                "type": "video",
                "video_algorithm": {"algorithms": [], "deflicker": None, "motion_blur_config": None, "noise_reduction": None, "path": "", "quality_enhance": None, "time_range": None},
                "width": int(info["width"] or canvas_w),
            }
        )
        mat_speeds.append({"curve_speed": None, "id": spd_id, "mode": 0, "speed": 1.0, "type": "speed"})
        mat_canvases.append({"album_image": "", "blur": 0.0, "color": "", "id": cnv_id, "image": "", "image_id": "", "image_name": "", "source_platform": 0, "team_id": "", "type": "canvas_color"})
        mat_sound_maps.append({"audio_channel_mapping": 0, "id": scm_id, "is_config_open": False, "type": ""})
        mat_vocal_seps.append({"choice": 0, "id": vsp_id, "production_path": "", "time_range": None, "type": "vocal_separation"})
        meta_videos.append(
            {
                "create_time": int(time.time()),
                "duration": dur_us,
                "extra_info": clip_path.name,
                "file_Path": clip_placeholder,
                "height": int(info["height"] or canvas_h),
                "id": vid_id,
                "import_time": int(time.time()),
                "import_time_ms": int(time.time() * 1000),
                "metetype": "video",
                "roughcut_time_range": {"duration": dur_us, "start": 0},
                "sub_time_range": {"duration": -1, "start": -1},
                "type": 0,
                "width": int(info["width"] or canvas_w),
            }
        )

        # Keep original clip ambience at 40% when external narration is present so colleague can fine-tune
        clip_vol = 0.4 if nar_wav is not None else 1.0
        video_segments.append(
            _make_jianying_segment(
                vid_id,
                source_start_us=0,
                source_dur_us=dur_us,
                target_start_us=cursor_us,
                target_dur_us=dur_us,
                volume=clip_vol,
                extra_refs=[spd_id, cnv_id, scm_id, vsp_id],
            )
        )

        if nar_wav is not None and nar_wav.is_file():
            nar_info = probe_media_info(nar_wav)
            nar_dur_us = _sec_to_us(nar_info["duration"] or 0.0)
            if nar_dur_us > 0:
                lead_us = _sec_to_us(lead_in_sec)
                eff_nar_dur_us = min(nar_dur_us, max(100_000, dur_us - lead_us))
                aud_id = _new_uuid()
                a_spd_id = _new_uuid()
                a_scm_id = _new_uuid()
                a_vsp_id = _new_uuid()
                nar_placeholder = _portable_placeholder_path(nar_wav, project_dir)
                mat_audios.append(
                    {
                        "app_id": 0,
                        "category_id": "",
                        "category_name": "local",
                        "check_flag": 1,
                        "duration": nar_dur_us,
                        "effect_id": "",
                        "formula_id": "",
                        "id": aud_id,
                        "intensifies_path": "",
                        "local_material_id": aud_id,
                        "music_id": "",
                        "name": nar_wav.name,
                        "path": nar_placeholder,
                        "query": "",
                        "request_id": "",
                        "resource_id": "",
                        "search_id": "",
                        "source_from": "",
                        "source_platform": 0,
                        "team_id": "",
                        "text_id": "",
                        "tone_category_id": "",
                        "tone_category_name": "",
                        "tone_effect_id": "",
                        "tone_effect_name": "",
                        "tone_platform": "",
                        "tone_second_category_id": "",
                        "tone_second_category_name": "",
                        "tone_speaker": "",
                        "tone_type": "",
                        "type": "extract_music",
                        "video_id": "",
                        "wave_points": [],
                    }
                )
                mat_speeds.append({"curve_speed": None, "id": a_spd_id, "mode": 0, "speed": 1.0, "type": "speed"})
                mat_sound_maps.append({"audio_channel_mapping": 0, "id": a_scm_id, "is_config_open": False, "type": ""})
                mat_vocal_seps.append({"choice": 0, "id": a_vsp_id, "production_path": "", "time_range": None, "type": "vocal_separation"})
                meta_audios.append(
                    {
                        "create_time": int(time.time()),
                        "duration": nar_dur_us,
                        "extra_info": nar_wav.name,
                        "file_Path": nar_placeholder,
                        "height": 0,
                        "id": aud_id,
                        "import_time": int(time.time()),
                        "import_time_ms": int(time.time() * 1000),
                        "metetype": "music",
                        "roughcut_time_range": {"duration": nar_dur_us, "start": 0},
                        "sub_time_range": {"duration": -1, "start": -1},
                        "type": 0,
                        "width": 0,
                    }
                )
                narration_segments.append(
                    _make_jianying_segment(
                        aud_id,
                        source_start_us=0,
                        source_dur_us=eff_nar_dur_us,
                        target_start_us=cursor_us + lead_us,
                        target_dur_us=eff_nar_dur_us,
                        volume=1.0,
                        extra_refs=[a_spd_id, a_scm_id, a_vsp_id],
                    )
                )

        cursor_us += dur_us

    total_duration_us = cursor_us

    # Optional self-contained BGM track (loops cleanly across total duration)
    if portable_bgm is not None and portable_bgm.is_file() and total_duration_us > 0:
        bgm_info = probe_media_info(portable_bgm)
        bgm_dur_us = _sec_to_us(bgm_info["duration"] or 0.0)
        if bgm_dur_us > 0:
            bgm_placeholder = _portable_placeholder_path(portable_bgm, project_dir)
            bgm_cursor = 0
            while bgm_cursor < total_duration_us:
                seg_len = min(bgm_dur_us, total_duration_us - bgm_cursor)
                if seg_len < 100_000:
                    break
                b_id = _new_uuid()
                b_spd = _new_uuid()
                b_scm = _new_uuid()
                b_vsp = _new_uuid()
                mat_audios.append(
                    {
                        "app_id": 0,
                        "category_id": "",
                        "category_name": "local",
                        "check_flag": 1,
                        "duration": bgm_dur_us,
                        "effect_id": "",
                        "formula_id": "",
                        "id": b_id,
                        "intensifies_path": "",
                        "local_material_id": b_id,
                        "music_id": "",
                        "name": portable_bgm.name,
                        "path": bgm_placeholder,
                        "query": "",
                        "request_id": "",
                        "resource_id": "",
                        "search_id": "",
                        "source_from": "",
                        "source_platform": 0,
                        "team_id": "",
                        "text_id": "",
                        "tone_category_id": "",
                        "tone_category_name": "",
                        "tone_effect_id": "",
                        "tone_effect_name": "",
                        "tone_platform": "",
                        "tone_second_category_id": "",
                        "tone_second_category_name": "",
                        "tone_speaker": "",
                        "tone_type": "",
                        "type": "music",
                        "video_id": "",
                        "wave_points": [],
                    }
                )
                mat_speeds.append({"curve_speed": None, "id": b_spd, "mode": 0, "speed": 1.0, "type": "speed"})
                mat_sound_maps.append({"audio_channel_mapping": 0, "id": b_scm, "is_config_open": False, "type": ""})
                mat_vocal_seps.append({"choice": 0, "id": b_vsp, "production_path": "", "time_range": None, "type": "vocal_separation"})
                if bgm_cursor == 0:
                    meta_audios.append(
                        {
                            "create_time": int(time.time()),
                            "duration": bgm_dur_us,
                            "extra_info": portable_bgm.name,
                            "file_Path": bgm_placeholder,
                            "height": 0,
                            "id": b_id,
                            "import_time": int(time.time()),
                            "import_time_ms": int(time.time() * 1000),
                            "metetype": "music",
                            "roughcut_time_range": {"duration": bgm_dur_us, "start": 0},
                            "sub_time_range": {"duration": -1, "start": -1},
                            "type": 0,
                            "width": 0,
                        }
                    )
                bgm_segments.append(
                    _make_jianying_segment(
                        b_id,
                        source_start_us=0,
                        source_dur_us=seg_len,
                        target_start_us=bgm_cursor,
                        target_dur_us=seg_len,
                        volume=0.25,
                        extra_refs=[b_spd, b_scm, b_vsp],
                    )
                )
                bgm_cursor += seg_len

    # Subtitle text track
    text_y = -0.58 if is_portrait else -0.78
    for cue in cues:
        start_us = _sec_to_us(cue["start"])
        end_us = _sec_to_us(cue["end"])
        dur_us = max(100_000, end_us - start_us)
        txt = str(cue["text"]).strip()
        if not txt:
            continue
        tid = _new_uuid()
        mat_texts.append(
            {
                "add_type": 2,
                "alignment": 1,
                "background_alpha": 1.0,
                "background_color": "",
                "background_height": 0.14,
                "background_horizontal_offset": 0.0,
                "background_round_radius": 0.0,
                "background_style": 0,
                "background_vertical_offset": 0.0,
                "background_width": 0.14,
                "bold_width": 0.0,
                "border_alpha": 1.0,
                "border_color": "#101010",
                "border_width": 0.08,
                "check_flag": 7,
                "content": _make_jianying_text_content(txt, style=subtitle_style),
                "font_category_id": "",
                "font_category_name": "",
                "font_id": "",
                "font_name": "",
                "font_path": "",
                "font_resource_id": "",
                "font_size": 8.5 if subtitle_style == "douyin" else 7.2,
                "font_source_platform": 0,
                "font_team_id": "",
                "font_title": "none",
                "font_url": "",
                "fonts": [],
                "force_apply_line_max_width": False,
                "global_alpha": 1.0,
                "group_id": "",
                "has_shadow": True,
                "id": tid,
                "initial_scale": 1.0,
                "is_rich_text": False,
                "italic_degree": 0,
                "ktv_color": "",
                "language": "",
                "layer_weight": 1,
                "letter_spacing": 0.0,
                "line_feed": 1,
                "line_max_width": 0.86,
                "line_spacing": 0.02,
                "name": "",
                "original_size": [],
                "preset_category": "",
                "preset_category_id": "",
                "preset_has_set_alignment": False,
                "preset_id": "",
                "preset_index": 0,
                "preset_name": "",
                "recognize_task_id": "",
                "recognize_type": 0,
                "relevance_segment": [],
                "shadow_alpha": 0.75,
                "shadow_angle": -45.0,
                "shadow_color": "#000000",
                "shadow_distance": 4.0,
                "shadow_point": {"x": 0.636, "y": -0.636},
                "shadow_smoothing": 0.45,
                "shape_clip_x": False,
                "shape_clip_y": False,
                "style_name": "",
                "sub_type": 0,
                "subtitle_keywords": None,
                "text_alpha": 1.0,
                "text_color": "#FFD700" if subtitle_style == "douyin" else "#FFFFFF",
                "text_curve": None,
                "text_preset_resource_id": "",
                "text_size": 30,
                "text_to_audio_ids": [],
                "tts_auto_update": False,
                "type": "subtitle",
                "typesetting": 0,
                "underline": False,
                "underline_offset": 0.22,
                "underline_width": 0.05,
                "use_effect_default_color": True,
                "words": {"end_time": [], "start_time": [], "text": []},
            }
        )
        text_segments.append(
            _make_jianying_segment(
                tid,
                source_start_us=0,
                source_dur_us=dur_us,
                target_start_us=start_us,
                target_dur_us=dur_us,
                volume=1.0,
                extra_refs=[],
                clip_transform_y=text_y,
                is_text=True,
            )
        )

    tracks: list[dict[str, Any]] = [
        {"attribute": 0, "flag": 0, "id": _new_uuid(), "is_default_name": True, "name": "", "segments": video_segments, "type": "video"},
    ]
    if narration_segments:
        tracks.append({"attribute": 0, "flag": 0, "id": _new_uuid(), "is_default_name": False, "name": "旁白与配音轨", "segments": narration_segments, "type": "audio"})
    if bgm_segments:
        tracks.append({"attribute": 0, "flag": 0, "id": _new_uuid(), "is_default_name": False, "name": "配乐 BGM 轨", "segments": bgm_segments, "type": "audio"})
    if text_segments:
        tracks.append({"attribute": 0, "flag": 0, "id": _new_uuid(), "is_default_name": False, "name": "字幕轨", "segments": text_segments, "type": "text"})

    draft_id = _new_uuid()
    draft_content = {
        "canvas_config": {"height": canvas_h, "ratio": "original", "width": canvas_w},
        "color_space": 0,
        "config": {
            "adjust_max_index": 1,
            "attachment_info": [],
            "combination_max_index": 1,
            "export_range": None,
            "extract_audio_last_index": 1,
            "lyrics_recognition_id": "",
            "lyrics_sync": True,
            "lyrics_taskinfo": [],
            "maintrack_adsorb": True,
            "material_save_mode": 0,
            "multi_language_current": "none",
            "multi_language_list": [],
            "multi_language_main": "none",
            "multi_language_mode": "none",
            "original_sound_last_index": 1,
            "record_audio_last_index": 1,
            "sticker_max_index": 1,
            "subtitle_keywords_config": None,
            "subtitle_recognition_id": "",
            "subtitle_sync": True,
            "subtitle_taskinfo": [],
            "system_font_list": [],
            "video_mute": False,
            "zoom_info_params": None,
        },
        "cover": None,
        "create_time": 0,
        "duration": total_duration_us,
        "extra_info": None,
        "fps": float(canvas_fps),
        "free_render_index_mode_on": False,
        "group_container": None,
        "id": draft_id,
        "keyframe_graph_list": [],
        "keyframes": {
            "adjusts": [], "audios": [], "effects": [], "filters": [],
            "handwrites": [], "stickers": [], "texts": [], "videos": [],
        },
        "last_modified_platform": {
            "app_id": 3704, "app_source": "lv", "app_version": "5.9.0",
            "device_id": "", "hard_disk_id": "", "mac_address": "",
            "os": "windows", "os_version": "10.0.22631",
        },
        "materials": {
            "ai_translates": [], "audio_balances": [], "audio_effects": [], "audio_fades": [],
            "audio_track_indexes": [], "audios": mat_audios, "beats": [], "canvases": mat_canvases,
            "chromas": [], "color_curves": [], "digital_humans": [], "drafts": [], "effects": [],
            "flowers": [], "green_screens": [], "handwrites": [], "hsl": [], "images": [],
            "log_color_wheels": [], "loudnesses": [], "manual_deformations": [], "masks": [],
            "material_animations": [], "material_colors": [], "multi_language_refs": [],
            "placeholders": [], "plugin_effects": [], "primary_color_wheels": [], "realtime_denoises": [],
            "shapes": [], "smart_crops": [], "smart_relights": [], "sound_channel_mappings": mat_sound_maps,
            "speeds": mat_speeds, "stickers": [], "tail_leaders": [], "text_templates": [],
            "texts": mat_texts, "time_marks": [], "transitions": [], "video_effects": [],
            "video_trackings": [], "videos": mat_videos, "vocal_beautifys": [], "vocal_separations": mat_vocal_seps,
        },
        "mutable_config": None,
        "name": "__DRAFT_NAME__",
        "new_version": "110.0.0",
        "platform": {
            "app_id": 3704, "app_source": "lv", "app_version": "5.9.0",
            "device_id": "", "hard_disk_id": "", "mac_address": "",
            "os": "windows", "os_version": "10.0.22631",
        },
        "relationships": [],
        "render_index_track_mode_on": True,
        "retouch_cover": None,
        "source": "default",
        "static_cover_image_path": "",
        "time_marks": None,
        "tracks": tracks,
        "update_time": 0,
        "version": 360000,
    }

    draft_meta_info = {
        "cloud_package_completed_time": "",
        "draft_cloud_capcut_purchase_info": "",
        "draft_cloud_last_action_download": False,
        "draft_cloud_materials": [],
        "draft_cloud_purchase_info": "",
        "draft_cloud_template_id": "",
        "draft_cloud_tutorial_info": "",
        "draft_cloud_videocut_purchase_info": "",
        "draft_cover": "draft_cover.jpg" if has_cover else "",
        "draft_deeplink_url": "",
        "draft_enterprise_info": {"draft_enterprise_extra": "", "draft_enterprise_id": "", "draft_enterprise_name": "", "enterprise_material": []},
        "draft_fold_path": "__DRAFT_FOLD_PATH__",
        "draft_id": draft_id,
        "draft_is_ai_packaging_used": False,
        "draft_is_ai_shorts": False,
        "draft_is_ai_translate": False,
        "draft_is_article_video_draft": False,
        "draft_is_from_deeplink": "false",
        "draft_is_invisible": False,
        "draft_materials": [
            {"type": 0, "value": meta_videos},
            {"type": 1, "value": []},
            {"type": 2, "value": []},
            {"type": 3, "value": []},
            {"type": 6, "value": []},
            {"type": 7, "value": []},
            {"type": 8, "value": meta_audios},
        ],
        "draft_materials_copied_info": [],
        "draft_name": "__DRAFT_NAME__",
        "draft_new_version": "",
        "draft_removable_storage_device": "",
        "draft_root_path": "__DRAFT_ROOT_PATH__",
        "draft_segment_extra_info": [],
        "draft_timeline_materials_size_": 0,
        "draft_type": "",
        "tm_draft_cloud_completed": "",
        "tm_draft_cloud_modified": 0,
        "tm_draft_create": now_us,
        "tm_draft_modified": now_us,
        "tm_draft_removed": 0,
        "tm_duration": total_duration_us,
    }

    (template_dir / "draft_content.json").write_text(
        json.dumps(draft_content, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (template_dir / "draft_meta_info.json").write_text(
        json.dumps(draft_meta_info, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (template_dir / "draft_settings").write_text(
        f"[General]\ndraft_create_time={int(time.time())}\ndraft_last_edit_time={int(time.time())}\nreal_edit_seconds=0\nreal_edit_keys=0\n",
        encoding="utf-8",
    )
    (template_dir / "draft_virtual_store.json").write_text(
        json.dumps({"draft_materials": [], "draft_virtual_store": []}, ensure_ascii=False),
        encoding="utf-8",
    )

    draft_display = f"{title}_{pid}" if title != pid else pid
    ps_script = _build_import_cmd_script(draft_display)
    ps_path = draft_root_dir / "import_jianying.ps1"
    ps_path.write_text(ps_script + "\n", encoding="utf-8-sig")

    cmd_path = draft_root_dir / "一键导入剪映.cmd"
    cmd_content = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "powershell.exe -NoProfile -ExecutionPolicy Bypass -File \"%~dp0import_jianying.ps1\"\r\n"
    )
    cmd_path.write_text(cmd_content, encoding="utf-8")

    readme_path = write_delivery_readme(
        project,
        project_dir,
        delivery_mode="jianying_draft",
        clips_source=clips_source,
        subtitle_files=[ass_path, srt_path],
        has_bgm=portable_bgm is not None,
    )

    return {
        "draft_dir": str(draft_root_dir.resolve()),
        "template_dir": str(template_dir.resolve()),
        "import_cmd": str(cmd_path.resolve()),
        "subtitle_srt": str(srt_path.resolve()),
        "subtitle_ass": str(ass_path.resolve()),
        "readme_path": str(readme_path.resolve()),
        "bgm_path": str(portable_bgm) if portable_bgm else None,
        "clip_count": len(video_segments),
        "narration_count": len(narration_segments),
        "subtitle_count": len(text_segments),
        "duration_sec": round(total_duration_us / 1_000_000.0, 2),
        "clips_source": clips_source,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
