#!/usr/bin/env python3
"""Local audio QA (ffprobe + ffmpeg ebur128 + librosa) & mastering/tagging for ai-music-studio."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from music_config import FFMPEG_EXE, FFPROBE_EXE  # noqa: E402


def _run_cmd(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def probe_audio_metadata(audio_path: Path) -> dict[str, Any]:
    cmd = [
        str(FFPROBE_EXE),
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-print_format",
        "json",
        str(audio_path),
    ]
    proc = _run_cmd(cmd, timeout=30)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed on {audio_path}: {proc.stderr.strip()}")
    data = json.loads(proc.stdout)
    fmt = data.get("format") or {}
    stream = next((s for s in (data.get("streams") or []) if s.get("codec_type") == "audio"), {})
    return {
        "duration_sec": round(float(fmt.get("duration") or stream.get("duration") or 0.0), 2),
        "sample_rate": int(stream.get("sample_rate") or 0),
        "channels": int(stream.get("channels") or 0),
        "codec": str(stream.get("codec_name") or ""),
        "size_mb": round(audio_path.stat().st_size / (1024 * 1024), 2),
    }


def measure_ebur128(audio_path: Path) -> dict[str, float | None]:
    cmd = [
        str(FFMPEG_EXE),
        "-nostats",
        "-i",
        str(audio_path),
        "-af",
        "ebur128=peak=true",
        "-f",
        "null",
        "-",
    ]
    proc = _run_cmd(cmd, timeout=180)
    text = proc.stderr or ""
    lufs = None
    lra = None
    true_peak = None

    m_i = re.findall(r"^\s*I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", text, flags=re.MULTILINE)
    if m_i:
        lufs = float(m_i[-1])
    m_lra = re.findall(r"^\s*LRA:\s*(-?\d+(?:\.\d+)?)\s*LU", text, flags=re.MULTILINE)
    if m_lra:
        lra = float(m_lra[-1])
    m_tp = re.findall(r"^\s*Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", text, flags=re.MULTILINE)
    if m_tp:
        true_peak = float(m_tp[-1])

    return {"integrated_lufs": lufs, "lra_lu": lra, "true_peak_dbtp": true_peak}


def _librosa_metrics(audio_path: Path) -> dict[str, Any]:
    try:
        import librosa
        import numpy as np

        y, sr = librosa.load(str(audio_path), sr=22050, mono=True)
        if y.size == 0:
            return {"bpm_est": None, "head_silence_sec": None, "tail_silence_sec": None, "spectral_centroid_hz": None}

        tempo, _ = librosa.beat.beat_track(y=y, sr=sr)
        bpm_val = float(np.asarray(tempo).reshape(-1)[0]) if np.size(tempo) else 0.0

        rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=512)[0]
        peak_rms = float(np.max(rms)) if rms.size else 0.0
        thresh = max(1e-4, peak_rms * 0.015)  # ~ -36 dB below peak RMS
        active = np.where(rms > thresh)[0]
        frame_sec = 512.0 / sr
        total_sec = y.size / sr
        if active.size:
            head_sil = round(float(active[0]) * frame_sec, 2)
            tail_sil = round(max(0.0, total_sec - float(active[-1] + 1) * frame_sec), 2)
        else:
            head_sil = round(total_sec, 2)
            tail_sil = round(total_sec, 2)

        cent = librosa.feature.spectral_centroid(y=y, sr=sr)[0]
        cent_hz = round(float(np.median(cent)), 1) if cent.size else None

        return {
            "bpm_est": round(bpm_val, 1) if bpm_val > 0 else None,
            "head_silence_sec": head_sil,
            "tail_silence_sec": tail_sil,
            "spectral_centroid_hz": cent_hz,
        }
    except Exception:
        return {
            "bpm_est": None,
            "head_silence_sec": None,
            "tail_silence_sec": None,
            "spectral_centroid_hz": None,
        }


def analyze_audio(audio_path: Path, expected_max_duration: float | None = None) -> dict[str, Any]:
    meta = probe_audio_metadata(audio_path)
    loud = measure_ebur128(audio_path)
    lib = _librosa_metrics(audio_path)

    warnings: list[str] = []
    if loud["true_peak_dbtp"] is not None and loud["true_peak_dbtp"] > -0.2:
        warnings.append(f"True Peak {loud['true_peak_dbtp']} dBTP is near/above clipping")
    if meta["duration_sec"] < 15.0:
        warnings.append(f"Very short duration ({meta['duration_sec']}s)")
    if expected_max_duration and meta["duration_sec"] >= expected_max_duration - 1.0:
        warnings.append(
            f"Hit max_duration ceiling ({meta['duration_sec']}s / {expected_max_duration}s) — possible abrupt ending"
        )
    if lib["tail_silence_sec"] is not None and lib["tail_silence_sec"] > 6.0:
        warnings.append(f"Long trailing silence ({lib['tail_silence_sec']}s) — recommended trim on master")

    return {
        "file": str(audio_path),
        "filename": audio_path.name,
        **meta,
        **loud,
        **lib,
        "warnings": warnings,
        "status": "WARN" if warnings else "PASS",
    }


def _measure_loudnorm_pass1(
    src: Path,
    target_lufs: float,
    true_peak: float,
    lra: float,
    pre_filters: list[str] | None = None,
) -> dict[str, str]:
    chain = list(pre_filters or [])
    chain.append(f"loudnorm=I={target_lufs}:TP={true_peak}:LRA={lra}:print_format=json")
    af = ",".join(chain)
    cmd = [str(FFMPEG_EXE), "-hide_banner", "-i", str(src), "-af", af, "-f", "null", "-"]
    proc = _run_cmd(cmd, timeout=240)
    m = re.search(r"\{\s*\"input_i\"\s*:.*?\}", proc.stderr or "", flags=re.DOTALL)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except Exception:
        return {}


def master_audio(
    src_audio: Path,
    out_dir: Path,
    slug: str,
    title: str = "",
    artist: str = "YuE2 Music Studio",
    album: str = "",
    lyrics: str = "",
    cover_image: Path | None = None,
    target_lufs: float = -14.0,
    true_peak: float = -1.0,
    lra: float = 11.0,
    trim_tail_silence: bool = True,
    trim_start_sec: float | None = None,
    trim_end_sec: float | None = None,
    fade_out_sec: float = 0.0,
) -> dict[str, Any]:
    """Two-pass -14 LUFS mastering -> lossless FLAC + 320k MP3 with embedded cover art & lyrics."""
    out_dir.mkdir(parents=True, exist_ok=True)
    src = src_audio.resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Source take not found: {src}")

    orig_dur = float(probe_audio_metadata(src)["duration_sec"])
    pre_filters: list[str] = []
    eff_start = max(0.0, float(trim_start_sec)) if trim_start_sec is not None else 0.0
    eff_end = min(orig_dur, float(trim_end_sec)) if trim_end_sec is not None else orig_dur
    if trim_start_sec is not None or trim_end_sec is not None:
        if eff_end <= eff_start + 1.0:
            raise ValueError(
                f"Invalid trim window: start={eff_start:.2f}s, end={eff_end:.2f}s (source={orig_dur:.2f}s)."
            )
        trim_parts: list[str] = []
        if trim_start_sec is not None:
            trim_parts.append(f"start={eff_start:.3f}")
        if trim_end_sec is not None:
            trim_parts.append(f"end={eff_end:.3f}")
        pre_filters.append(f"atrim={':'.join(trim_parts)},asetpts=PTS-STARTPTS")
    eff_dur = max(0.1, eff_end - eff_start)

    stats = _measure_loudnorm_pass1(src, target_lufs, true_peak, lra, pre_filters=pre_filters)
    filters: list[str] = list(pre_filters)
    if stats.get("input_i") and stats.get("input_i") != "-inf":
        filters.append(
            f"loudnorm=I={target_lufs}:TP={true_peak}:LRA={lra}"
            f":measured_I={stats['input_i']}"
            f":measured_LRA={stats['input_lra']}"
            f":measured_TP={stats['input_tp']}"
            f":measured_thresh={stats['input_thresh']}"
            f":offset={stats['target_offset']}"
            f":linear=true:print_format=summary"
        )
    else:
        filters.append(f"loudnorm=I={target_lufs}:TP={true_peak}:LRA={lra}")

    if trim_tail_silence and trim_end_sec is None:
        # Reverse -> gently trim pure silence below -56dB leaving 0.6s natural reverb tail -> reverse back
        filters.append("areverse,silenceremove=start_periods=1:start_silence=0.6:start_threshold=-56dB,areverse")

    if fade_out_sec and fade_out_sec > 0:
        st = max(0.0, eff_dur - float(fade_out_sec))
        filters.append(f"afade=t=out:st={st:.2f}:d={float(fade_out_sec):.2f}")

    af_chain = ",".join(filters)
    has_cover = cover_image is not None and cover_image.is_file()

    common_meta: list[str] = []
    if title:
        common_meta += ["-metadata", f"title={title}"]
    if artist:
        common_meta += ["-metadata", f"artist={artist}"]
    if album:
        common_meta += ["-metadata", f"album={album}"]
    if lyrics:
        common_meta += ["-metadata", f"lyrics={lyrics}"]

    flac_out = (out_dir / f"{slug}_MASTER.flac").resolve()
    mp3_out = (out_dir / f"{slug}_MASTER.mp3").resolve()

    # 1) Lossless 48kHz FLAC
    cmd_flac = [str(FFMPEG_EXE), "-y", "-i", str(src)]
    if has_cover:
        cmd_flac += ["-i", str(cover_image.resolve())]
    cmd_flac += ["-map", "0:a:0"]
    if has_cover:
        cmd_flac += [
            "-map",
            "1:v:0",
            "-c:v",
            "copy",
            "-disposition:v:0",
            "attached_pic",
            "-metadata:s:v",
            "title=Album cover",
            "-metadata:s:v",
            "comment=Cover (front)",
        ]
    cmd_flac += ["-af", af_chain, "-ar", "48000", "-c:a", "flac", "-compression_level", "8"]
    cmd_flac += common_meta + [str(flac_out)]
    p_flac = _run_cmd(cmd_flac, timeout=300)
    if p_flac.returncode != 0:
        raise RuntimeError(f"FFmpeg FLAC mastering failed:\n{p_flac.stderr}")

    # 2) Streaming 320k MP3 (ID3v2.3)
    cmd_mp3 = [str(FFMPEG_EXE), "-y", "-i", str(flac_out)]
    if has_cover:
        cmd_mp3 += ["-i", str(cover_image.resolve())]
    cmd_mp3 += ["-map", "0:a:0"]
    if has_cover:
        cmd_mp3 += [
            "-map",
            "1:v:0",
            "-c:v",
            "mjpeg",
            "-q:v",
            "2",
            "-disposition:v:0",
            "attached_pic",
            "-metadata:s:v",
            "title=Album cover",
            "-metadata:s:v",
            "comment=Cover (front)",
        ]
    cmd_mp3 += [
        "-c:a",
        "libmp3lame",
        "-b:a",
        "320k",
        "-ar",
        "48000",
        "-id3v2_version",
        "3",
    ]
    cmd_mp3 += common_meta + [str(mp3_out)]
    p_mp3 = _run_cmd(cmd_mp3, timeout=300)
    if p_mp3.returncode != 0:
        raise RuntimeError(f"FFmpeg MP3 mastering failed:\n{p_mp3.stderr}")

    qa_master = analyze_audio(flac_out)
    return {
        "master_flac": str(flac_out),
        "master_mp3": str(mp3_out),
        "cover_embedded": bool(has_cover),
        "qa": qa_master,
    }
