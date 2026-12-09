#!/usr/bin/env python3
"""OpenBMB/VoxCPM2 48kHz voice design, controllable cloning and film audio.

Stage 5B designs and auditions voice masters; Stage 6.5 clones narration and
character dialogue, checks pitch/prosody and calibrates H3 lock_source timing.
Stage 7 handles the FFmpeg mix, acoustic space and broadcast loudness.
"""

from __future__ import annotations

import gc
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from run_h3_8shot import calculate_length
from run_t2i import free_comfy_vram
from studio_config import (
    DEFAULT_TTS_ENGINE,
    FFMPEG_EXE,
    FFPROBE_EXE,
    INPUT_DIR,
    VOXCPM2_CACHE_DIR,
    VOXCPM2_MODEL_DIR,
    studio_output_dir,
)

SUPPORTED_TTS_ENGINES = ("voxcpm2",)

INTENSITY_F0_DRIFT_BOUNDS: dict[str, tuple[float, float]] = {
    # (max_drop_pct, max_rise_pct) relative to character master median F0
    "calm": (25.0, 25.0),
    "intimate": (25.0, 25.0),
    "dramatic": (32.0, 48.0),
    "commanding": (32.0, 55.0),
    "climax": (32.0, 85.0),
    "battle_cry": (32.0, 85.0),
}

DEFAULT_VOXCPM2_DESIGN_CFG = 2.2
DEFAULT_VOXCPM2_CLONE_CFG = 2.5
DEFAULT_VOXCPM2_TIMESTEPS = 15


def normalize_tts_engine(engine: str | None = None, project: dict | None = None) -> str:
    """Accept stored selectors from any project version without migrating it on disk."""
    return DEFAULT_TTS_ENGINE


# H3 trained sweet-spot bounds (17n+5 @ 24fps): 5s=124f (5.17s) .. 15s=362f (15.08s)
H3_MIN_DURATION_SEC = 5
H3_MAX_DURATION_SEC = 15
H3_MAX_GRID_SECONDS = round(calculate_length(H3_MAX_DURATION_SEC) / 24.0, 2)  # 15.08s
DEFAULT_LEAD_IN_SEC = 0.35
DEFAULT_TAIL_PAD_SEC = 0.90
MAX_SAFE_SINGLE_NARRATION_SEC = 13.80

# ---------------------------------------------------------------------------
# Audio Probing & Conversion Helpers
# ---------------------------------------------------------------------------

def _file_sha256_short(path: Path) -> str:
    import hashlib as _hashlib

    if not path.is_file():
        return ""
    h = _hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _audio_job_fingerprint(job: dict[str, Any], ref_path: Path) -> str:
    import hashlib as _hashlib

    payload = {
        "track_kind": job.get("track_kind"),
        "tts_engine": job.get("tts_engine"),
        "text": job.get("text"),
        "prosody_instruct": job.get("prosody_instruct"),
        "prosody_arc": job.get("prosody_arc"),
        "intensity": job.get("intensity"),
        "cfg_value": job.get("cfg_value"),
        "inference_timesteps": job.get("inference_timesteps"),
        # Frozen neutral slots in the existing on-disk fingerprint, not synthesis parameters.
        "duration_factor": 1.0,
        "emotion_mode": "base",
        "emotion_vector": None,
        "emotion_description": "",
        "emotion_weight": 0.62 if job.get("track_kind") == "dialogue_tts" else 0.6,
        "reference_audio": job.get("reference_audio"),
        "ref_sha256": _file_sha256_short(ref_path),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return _hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def probe_audio_duration(path: Path) -> float:
    """Return exact audio duration in seconds via ffprobe."""
    proc = subprocess.run(
        [
            str(FFPROBE_EXE), "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed on {path}: {proc.stderr.strip()}")
    val = proc.stdout.strip()
    if not val:
        raise RuntimeError(f"ffprobe returned empty duration for {path}")
    return round(float(val), 3)


def has_audio_stream(video_path: Path) -> bool:
    """Return True if video_path contains at least one audio stream."""
    proc = subprocess.run(
        [
            str(FFPROBE_EXE), "-v", "error",
            "-select_streams", "a",
            "-show_entries", "stream=codec_type",
            "-of", "csv=p=0",
            str(video_path),
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return proc.returncode == 0 and bool(proc.stdout.strip())


def convert_to_pcm_wav(
    src_audio: Path,
    dst_wav: Path,
    sample_rate: int = 48000,
    channels: int = 1,
    trim_silence: bool = False,
) -> Path:
    """Transcode any ComfyUI audio output (.flac/.wav/.mp3) into clean PCM WAV."""
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(src_audio),
    ]
    if trim_silence:
        # Gently trim only genuine dead digital silence while preserving 80ms natural onset
        # and 300ms full acoustic decay on the tail (NEVER clip soft final syllables!)
        cmd += [
            "-af",
            "silenceremove=start_periods=1:start_duration=0.02:start_threshold=-50dB:start_silence=0.08,"
            "areverse,silenceremove=start_periods=1:start_duration=0.05:start_threshold=-58dB:start_silence=0.30,areverse",
        ]
    cmd += [
        "-acodec", "pcm_s16le",
        "-ar", str(sample_rate),
        "-ac", str(channels),
        str(dst_wav),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0 or not dst_wav.is_file():
        raise RuntimeError(f"FFmpeg WAV conversion failed ({src_audio} -> {dst_wav}): {res.stderr}")
    return dst_wav


def probe_voice_f0_hz(wav_path: Path) -> dict[str, float]:
    """Measure local vocal acoustics via librosa (0 cloud cost): F0 pitch, brightness (centroid), texture (ZCR)."""
    try:
        import librosa
        import numpy as np
        import soundfile as sf

        y, sr = sf.read(str(wav_path))
        if y.ndim > 1:
            y = np.mean(y, axis=-1)
        if sr != 16000:
            y = librosa.resample(y.astype(np.float32), orig_sr=sr, target_sr=16000)
        y = y.astype(np.float32)
        f0, voiced_flag, _ = librosa.pyin(y, fmin=55, fmax=450, sr=16000)
        vf0 = f0[voiced_flag & ~np.isnan(f0)]
        if len(vf0) < 5:
            return {}
        stats: dict[str, float] = {
            "median_hz": round(float(np.median(vf0)), 1),
            "p25_hz": round(float(np.percentile(vf0, 25)), 1),
            "p75_hz": round(float(np.percentile(vf0, 75)), 1),
            "max_hz": round(float(np.max(vf0)), 1),
        }
        try:
            cent = librosa.feature.spectral_centroid(y=y, sr=16000)[0]
            zcr = librosa.feature.zero_crossing_rate(y=y)[0]
            n_min = min(len(cent), len(voiced_flag))
            mask = voiced_flag[:n_min]
            if np.any(mask):
                stats["centroid_hz"] = round(float(np.median(cent[:n_min][mask])), 1)
                stats["zcr"] = round(float(np.median(zcr[:n_min][mask])), 4)
        except Exception:
            pass
        return stats
    except Exception:
        return {}


AUDITION_TAKE_MODIFIERS: list[tuple[str, str, str]] = [
    ("A", "沉厚稳重", "，胸腔共鸣更厚实沉稳，发声位置偏低，尾音克制下沉"),
    ("B", "颗粒锋芒", "，喉腔带细腻风霜颗粒质感，吐字更有年龄层次与性格锋芒"),
    ("C", "松弛口语", "，日常自然松弛口语节奏，轻重音生活化，柔和贴耳"),
]

STUDIO_CAST_LIBRARY_DIR = INPUT_DIR / "studio_voice_cast"

ACOUSTIC_SPACE_PRESETS: dict[str, dict[str, Any]] = {
    "none": {
        "eq": "",
        "reverb": "",
        "amb_db": None,
        "desc": "原样直出（仅 -16 LUFS 响度统一）",
    },
    "closeup_dry": {
        "eq": "highpass=f=70",
        "reverb": "",
        "amb_db": -31.0,
        "desc": "极近特写近讲（保留低频温暖感 + 极微弱空气底噪）",
    },
    "stone_hall": {
        "eq": "highpass=f=85,lowpass=f=11500,equalizer=f=3200:t=q:w=1.2:g=-1.8",
        "reverb": "aecho=0.86:0.88:24|43:0.14|0.07",
        "amb_db": -26.0,
        "desc": "石壁大殿中景（距离EQ + 轻微石墙早期反射 + 同场底噪粘合）",
    },
    "wood_room": {
        "eq": "highpass=f=88,lowpass=f=12200,equalizer=f=2800:t=q:w=1.2:g=-1.2",
        "reverb": "aecho=0.88:0.90:18|31:0.11|0.05",
        "amb_db": -27.0,
        "desc": "室内木屋中景（暖调距离EQ + 轻短反射 + 室内底噪粘合）",
    },
    "outdoor_storm": {
        "eq": "highpass=f=115,lowpass=f=10500,equalizer=f=220:t=q:w=1.0:g=-2.2",
        "reverb": "",
        "amb_db": -24.0,
        "desc": "暴雨旷野户外（去近讲低频隆声 + 空气衰减 + 风雨底噪粘合）",
    },
    "outdoor_open": {
        "eq": "highpass=f=105,lowpass=f=11200,equalizer=f=200:t=q:w=1.0:g=-1.8",
        "reverb": "",
        "amb_db": -28.0,
        "desc": "开阔户外自然场（去近讲轰鸣 + 轻环境空气底噪）",
    },
    "modern_interior": {
        "eq": "highpass=f=85,lowpass=f=13500",
        "reverb": "aecho=0.92:0.90:14|23:0.08|0.04",
        "amb_db": -29.0,
        "desc": "现代室内自然场（自然收音距离感 + 微弱房噪粘合）",
    },
}


def infer_f0_range_hz(instruct: str, explicit_range: Any = None) -> tuple[float, float] | None:
    """Return target (min_hz, max_hz) F0 range for VoxCPM2 audition pitch QC."""
    if isinstance(explicit_range, (list, tuple)) and len(explicit_range) == 2:
        lo, hi = float(explicit_range[0]), float(explicit_range[1])
        if 40 <= lo < hi <= 500:
            return (lo, hi)
    txt = str(instruct or "")
    import re as _re
    if _re.search(r"女声|女中音|女低音|女性|女子", txt):
        if _re.search(r"低沉|偏低|中低音|女低音|成熟", txt):
            return (145.0, 225.0)
        return (160.0, 255.0)
    if _re.search(r"男低音|男声|大叔|武将|老将|将军|中年男|老匠|男性", txt):
        if _re.search(r"男低音|极低|粗犷|武将|老将|将军|大叔|四[十0-9]|五[十0-9]|六[十0-9]|纪录片", txt):
            return (65.0, 132.0)
        return (90.0, 168.0)
    return None


def build_padded_dialogue_drive_wav(
    src_wav: Path,
    dst_wav: Path,
    *,
    lead_in_sec: float,
    target_total_sec: float,
    sample_rate: int = 48000,
) -> Path:
    """Pad dialogue WAV with exact lead_in silence + trailing silence to match H3 17n+5 grid for lock_source."""
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    delay_ms = max(0, int(round(float(lead_in_sec) * 1000)))
    total_dur = max(float(target_total_sec), 1.0)
    cmd = [
        str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(src_wav),
        "-af", f"adelay={delay_ms},apad=whole_dur={total_dur:.3f},atrim=0:{total_dur:.3f}",
        "-acodec", "pcm_s16le", "-ar", str(sample_rate), "-ac", "1",
        str(dst_wav),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0 or not dst_wav.is_file():
        raise RuntimeError(f"FFmpeg dialogue drive WAV padding failed ({src_wav} -> {dst_wav}): {res.stderr}")
    return dst_wav


# ---------------------------------------------------------------------------
# H3 17n+5 Duration Calibration
# ---------------------------------------------------------------------------

# Warn when the silent tail after the last spoken word exceeds this (H3 improvises extra actions in dead air:
# listeners open their mouths, characters turn around again, etc.).
TAIL_SLACK_WARN_SEC = 2.0
CARRY_FRAMES = 22  # LanxiH3LongVideo latent carry (must match run_h3_8shot.estimate_timeline)


def h3_grid_seconds(duration_int: float) -> float:
    return round(calculate_length(duration_int) / 24.0, 2)


def _frames_to_duration(frames: int) -> float | int:
    """Express a 17n+5 frame count as a project.json duration that round-trips through calculate_length()."""
    base = round(frames / 24.0, 2)
    for extra in (0.0, 0.01, -0.01, 0.02, -0.02):
        cand = round(base + extra, 2)
        if calculate_length(cand) == frames:
            return int(cand) if float(cand).is_integer() else cand
    return base


def _continuous_net_frames(durations: list[float]) -> int:
    """Net frames of a latent-continued sequence, matching the node: first seg = calculate_length(d),
    later segs = 17n content frames (the 22 carry frames are generated then trimmed)."""
    total = 0
    for i, d in enumerate(durations):
        if i == 0:
            total += calculate_length(d)
        else:
            nominal = max(5, int(round(float(d) * 24)))
            total += max(17, int(round(nominal / 17.0)) * 17)
    return total


def probe_phrase_windows(wav_path: Any, lead_in_sec: float = 0.0, top_db: float = 35.0, merge_gap: float = 0.25) -> list[list[float]]:
    """Speech phrase windows (clip clock, lead-in included) so visual beats can be aligned to the real narration."""
    try:
        import librosa  # type: ignore
        y, sr = librosa.load(str(wav_path), sr=16000)
        iv = librosa.effects.split(y, top_db=top_db, frame_length=1024, hop_length=256)
    except Exception:
        return []
    merged: list[list[float]] = []
    for a, b in iv:
        a_s, b_s = float(a) / sr, float(b) / sr
        if merged and a_s - merged[-1][1] < merge_gap:
            merged[-1][1] = b_s
        else:
            merged.append([a_s, b_s])
    return [[round(a + float(lead_in_sec), 2), round(b + float(lead_in_sec), 2)] for a, b in merged]


def calibrate_single_shot_duration(
    audio_duration_sec: float,
    lead_in_sec: float = DEFAULT_LEAD_IN_SEC,
    tail_pad_sec: float = DEFAULT_TAIL_PAD_SEC,
    min_sec: int = H3_MIN_DURATION_SEC,
    max_sec: int = H3_MAX_DURATION_SEC,
) -> dict[str, Any]:
    """Map measured narration audio duration onto MiniMax H3's 17n+5 (24fps) grid.

    Returns dict with:
      - audio_seconds: measured WAV seconds
      - needed_seconds: audio_seconds + lead_in + tail_pad
      - recommended_duration: integer duration (5..15) for project.json segment
      - actual_grid_seconds: real H3 clip duration (17n+5 / 24)
      - actual_grid_frames: real H3 clip frame count
      - breathing_tail_sec: actual_grid_seconds - (lead_in + audio_seconds)
      - exceeds_single_shot_limit: True if needed_seconds > H3 15s grid (15.08s)
    """
    needed = round(float(audio_duration_sec) + float(lead_in_sec) + float(tail_pad_sec), 3)
    # Search the real 17n+5 frame grid (0.71s steps) instead of whole seconds (up to 1.4s of dead air).
    lo_frames = calculate_length(min_sec)
    hi_frames = calculate_length(max_sec)
    grid_frames = hi_frames
    exceeds = True
    for fr in range(lo_frames, hi_frames + 1, 17):
        if round(fr / 24.0, 2) >= needed:
            grid_frames = fr
            exceeds = False
            break
    chosen = _frames_to_duration(grid_frames)
    grid_sec = round(grid_frames / 24.0, 2)
    tail = round(grid_sec - (float(lead_in_sec) + float(audio_duration_sec)), 2)
    return {
        "audio_seconds": round(float(audio_duration_sec), 3),
        "lead_in_sec": round(float(lead_in_sec), 2),
        "tail_pad_sec": round(float(tail_pad_sec), 2),
        "needed_seconds": needed,
        "recommended_duration": chosen,
        "actual_grid_seconds": grid_sec,
        "actual_grid_frames": grid_frames,
        "breathing_tail_sec": tail,
        "tail_slack_sec": round(grid_sec - needed, 2),
        "exceeds_single_shot_limit": exceeds,
    }


def calibrate_continuous_durations(
    audio_duration_sec: float,
    num_segments: int,
    lead_in_sec: float = DEFAULT_LEAD_IN_SEC,
    tail_pad_sec: float = DEFAULT_TAIL_PAD_SEC,
    overlap_frames: int = 20,
) -> dict[str, Any]:
    """Distribute calibrated 5-6s segment durations across a continuous H3 sequence."""
    if not (1 <= num_segments <= 8):
        raise ValueError(f"Continuous sequence must have 1..8 segments (got {num_segments})")
    needed = round(float(audio_duration_sec) + float(lead_in_sec) + float(tail_pad_sec), 3)
    # Start all segments at 5s (5.17s grid), bump segments up to 6s (6.58s) -> 7s -> ... until net duration >= needed
    durations = [5] * num_segments

    def _net_seconds(durs: list[int]) -> float:
        return round(_continuous_net_frames(durs) / 24.0, 2)

    idx = 0
    while _net_seconds(durations) < needed:
        if all(d >= H3_MAX_DURATION_SEC for d in durations):
            break
        if durations[idx] < H3_MAX_DURATION_SEC:
            durations[idx] += 1
        idx = (idx + 1) % num_segments

    net_sec = _net_seconds(durations)
    exceeds = net_sec < needed
    min_segments = 1
    while min_segments < 8 and _net_seconds([5] * min_segments) < needed:
        min_segments += 1
    return {
        "audio_seconds": round(float(audio_duration_sec), 3),
        "lead_in_sec": round(float(lead_in_sec), 2),
        "tail_pad_sec": round(float(tail_pad_sec), 2),
        "needed_seconds": needed,
        "segment_durations": durations,
        "actual_net_seconds": net_sec,
        "breathing_tail_sec": round(net_sec - (float(lead_in_sec) + float(audio_duration_sec)), 2),
        "tail_slack_sec": round(net_sec - needed, 2),
        "min_segments_needed": min_segments,
        "exceeds_sequence_limit": exceeds,
    }


# ---------------------------------------------------------------------------
# Model Existence Validators
# ---------------------------------------------------------------------------

def probe_prosody_contour(wav_path: Path) -> dict[str, Any]:
    """Measure start/mid/end 3-segment YIN F0 (Hz) & RMS (dB) contour for intra-line arc QA."""
    try:
        import librosa
        import numpy as np
        import soundfile as sf

        y, sr = sf.read(str(wav_path))
        if y.ndim > 1:
            y = np.mean(y, axis=-1)
        y16 = librosa.resample(y.astype(np.float32), orig_sr=sr, target_sr=16000) if sr != 16000 else y.astype(np.float32)
        yt, _ = librosa.effects.trim(y16, top_db=35)
        if len(yt) < 4800:
            yt = y16
        n = len(yt)
        f0s: list[float | None] = []
        rmss: list[float] = []
        for seg in (yt[: n // 3], yt[n // 3 : 2 * n // 3], yt[2 * n // 3 :]):
            rmss.append(round(float(20.0 * np.log10(np.sqrt(np.mean(seg ** 2)) + 1e-12)), 1))
            f0 = librosa.yin(seg, fmin=65, fmax=420, sr=16000)
            rms = librosa.feature.rms(y=seg, frame_length=1024, hop_length=256)[0]
            m = min(len(f0), len(rms))
            vf = f0[:m][rms[:m] > np.percentile(rms[:m], 35)]
            vf = vf[(vf > 70) & (vf < 400)]
            f0s.append(round(float(np.median(vf)), 1) if len(vf) >= 3 else None)
        return {
            "f0_thirds_hz": f0s,
            "f0_rise_hz": round(f0s[2] - f0s[0], 1) if (f0s[0] and f0s[2]) else None,
            "rms_thirds_db": rmss,
            "rms_rise_db": round(rmss[2] - rmss[0], 1),
        }
    except Exception:
        return {}


def validate_voxcpm2_models() -> Path:
    """Verify local OpenBMB/VoxCPM2 weights under ComfyUI/models/voxcpm/VoxCPM2 (never C: cache)."""
    model_dir = VOXCPM2_MODEL_DIR.resolve()
    cfg = model_dir / "config.json"
    weights = (
        list(model_dir.glob("*.safetensors"))
        + list(model_dir.glob("*.pth"))
        + list(model_dir.glob("*.pt"))
    )
    if not cfg.is_file() or not weights:
        raise FileNotFoundError(
            f"Missing OpenBMB/VoxCPM2 weights in {model_dir}. "
            "Expected local model directory: ComfyUI/models/voxcpm/VoxCPM2/."
        )
    try:
        import importlib.util
        if importlib.util.find_spec("voxcpm") is None:
            raise ImportError("voxcpm package not found")
    except Exception as exc:
        raise RuntimeError(
            "Python package 'voxcpm' (>=2.0) is required for VoxCPM2. "
            "Install into python_embeded via: python.exe -m pip install voxcpm"
        ) from exc
    return model_dir


def _configure_voxcpm2_env() -> None:
    """Redirect HF/ModelScope cache env vars to G-drive ComfyUI/models/voxcpm/_cache."""
    VOXCPM2_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    os.environ["HF_HOME"] = str(VOXCPM2_CACHE_DIR / "hf")
    os.environ["HF_HUB_CACHE"] = str(VOXCPM2_CACHE_DIR / "hf" / "hub")
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(VOXCPM2_CACHE_DIR / "hf" / "hub")
    os.environ["MODELSCOPE_CACHE"] = str(VOXCPM2_CACHE_DIR / "modelscope")


def _load_voxcpm2_model(host: str, port: int):
    """Free ComfyUI VRAM cleanly, then load local VoxCPM2 (48kHz, enable_denoiser=False, optimize=False)."""
    model_dir = validate_voxcpm2_models()
    _configure_voxcpm2_env()
    try:
        free_comfy_vram(host, port)
        time.sleep(1.0)
    except Exception:
        pass
    from voxcpm import VoxCPM

    t0 = time.time()
    print(f"[VoxCPM2] Loading local 48kHz model from {model_dir}...", flush=True)
    model = VoxCPM(
        voxcpm_model_path=str(model_dir),
        zipenhancer_model_path=None,
        enable_denoiser=False,
        optimize=False,
        device="cuda",
    )
    sr = int(model.tts_model.sample_rate)
    print(f"[VoxCPM2] Ready in {time.time() - t0:.1f}s (native {sr}Hz)", flush=True)
    return model, sr


def _unload_voxcpm2_model(model: Any) -> None:
    """Explicitly release VoxCPM2 VRAM so subsequent ComfyUI H3/T2I stages have full GPU memory."""
    try:
        del model
    except Exception:
        pass
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    except Exception:
        pass
    print("Released VoxCPM2 model from CUDA VRAM.", flush=True)


def _seed_voxcpm2(seed: int) -> None:
    import random
    import numpy as np
    import torch

    s = int(seed) & 0x7FFFFFFF
    random.seed(s)
    np.random.seed(s)
    torch.manual_seed(s)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(s)


def _strip_outer_parens(desc: str) -> str:
    s = str(desc or "").strip()
    if (s.startswith("(") and s.endswith(")")) or (s.startswith("（") and s.endswith("）")):
        s = s[1:-1].strip()
    return s


def _sanitize_voxcpm2_style_prompt(desc: str, max_chars: int = 20) -> str:
    """Clean prosody_instruct into a short pure acoustic style tag safe for VoxCPM2 `(style)text`.

    VoxCPM2 breaks out of control mode and reads the instruction aloud if `(style)` contains
    nested parentheses (e.g. pinyin `(zhòng)`), quoted script excerpts, timing numbers (`0.25秒`),
    or long multi-clause director choreography.
    """
    import re as _re

    s = _strip_outer_parens(desc)
    if not s:
        return ""
    # Count quoted script references before stripping; heavily scripted beat-by-beat notes are safer
    # replaced by deterministic intensity/arc acoustic tags than mangled fragments.
    quoted_spans = _re.findall(r"“[^”]*”|\"[^\"]*\"|「[^」]*」|『[^』]*』", s)
    # 1. Remove any inner parenthetical blocks (e.g., pinyin like (zhòng), (gāo pián)) and stray parens
    prev = None
    while prev != s:
        prev = s
        s = _re.sub(r"\([^()]*\)|（[^（）]*）", "", s)
    s = _re.sub(r"[()（）]", "", s)
    # 2. Remove quoted script snippets and timing / pronunciation-correction choreography clauses
    s = _re.sub(r"“[^”]*”|\"[^\"]*\"|「[^」]*」|『[^』]*』", "", s)
    s = _re.sub(r"(?:微停|停顿|各停|停)\s*\d+(?:\.\d+)?\s*秒", "", s)
    s = _re.sub(r"\d+(?:\.\d+)?\s*秒", "", s)
    s = _re.sub(r"(?:将|把)?[^，,。；;]{0,12}(?:读准为|读准|读成|咬字为|重读去声|重读并|点题|引文前|三候名称之间)[^，,。；;]*", "", s)
    # 3. Drop clauses left grammatically broken after quote stripping (e.g., 在处 / 与形成 / 强调 / 读略带)
    raw_clauses = [c.strip() for c in _re.split(r"[，,；;。]+", s) if c.strip()]
    clean_clauses: list[str] = []
    for cl in raw_clauses:
        cl = _re.sub(r"^(?:在处|在|与|并|随后|以及|同时|然后|最后一句|末句|前半句|后半句|尾音|读)", "", cl).strip()
        cl = _re.sub(r"(?:在处|在|处|与|强调|时|后)$", "", cl).strip()
        cjk_chars = _re.findall(r"[\u4e00-\u9fff]", cl)
        latin_chars = _re.findall(r"[A-Za-z]", cl)
        if len(cjk_chars) < 2 and len(latin_chars) < 3:
            continue
        if _re.search(r"在处|与形成|与对比|读略带|咬字为", cl):
            continue
        clean_clauses.append(cl)
    if not clean_clauses or (len(quoted_spans) >= 2 and len("，".join(clean_clauses)) > max_chars):
        return ""
    s = "，".join(clean_clauses)
    eff_max = max_chars if not _re.search(r"[A-Za-z]{3,}", s) else max(max_chars, 36)
    if len(s) > eff_max:
        cut = s[:eff_max]
        last_sep = max(cut.rfind("，"), cut.rfind("、"), cut.rfind(" "))
        if last_sep >= 6:
            cut = cut[:last_sep]
        s = cut.strip("，,；;、。 ")
    return s


def _estimate_max_speech_seconds(text: str) -> float:
    """Upper bound for normal speech duration; catches VoxCPM2 control-prompt leakage / babble."""
    import re as _re

    clean = _re.sub(r"\([^()]*\)|（[^（）]*）", "", str(text or ""))
    cjk_count = len(_re.findall(r"[\u4e00-\u9fff]", clean))
    latin_words = len(_re.findall(r"[A-Za-z0-9']+", clean))
    # Chinese ~0.40s/char allows slow poetic pacing; English ~0.72s/word allows 85-100wpm dramatic delivery
    est = cjk_count * 0.40 + latin_words * 0.72 + 2.4
    return round(max(3.5, est), 2)


def build_voxcpm2_clone_text(job: dict[str, Any]) -> str:
    """Format `(style_prompt)text` for VoxCPM2 Controllable Clone (never injects parens in continuation mode)."""
    text = str(job.get("text") or "").strip()
    if job.get("prompt_wav_path") and job.get("prompt_text"):
        # Continuation mode reads parenthesized text aloud — never inject leading parens!
        return text
    style = _sanitize_voxcpm2_style_prompt(job.get("prosody_instruct") or job.get("style_prompt") or "")
    if not style:
        # Native acoustic directions when detailed director notes are absent or unsafe to read aloud.
        intensity = {
            "calm": "温和自然，节奏舒缓", "intimate": "温和自然，节奏舒缓",
            "dramatic": "沉稳清晰，富有张力", "commanding": "沉稳清晰，富有张力",
            "climax": "激昂饱满，铿锵有力", "battle_cry": "激昂饱满，铿锵有力",
        }.get(job.get("intensity"), "")
        arc = {"crescendo": "渐强上扬", "fall": "尾音沉稳", "snap": "转折有力"}.get(job.get("prosody_arc"), "")
        style = "，".join(part for part in (intensity, arc) if part)
    if style:
        return f"({style}){text}"
    return text


# ---------------------------------------------------------------------------
# Stage 5/6: Voice Design Job Preparation & Execution
# ---------------------------------------------------------------------------

def prepare_voice_jobs(
    project: dict,
    project_dir: Path,
    only_ids: set[str] | None = None,
    reuse_existing: bool = False,
    default_audition_takes: int = 1,
    tts_engine_override: str | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    raw_voices = project.get("voice_assets") or []
    if not isinstance(raw_voices, list):
        raise ValueError("project['voice_assets'] must be a list of voice design dicts.")

    engine = normalize_tts_engine(tts_engine_override, project)
    pid = str(project.get("project_id") or project.get("title") or "H3_Project").strip()
    voices_dir = project_dir / "audio" / "voices"
    jobs: list[dict[str, Any]] = []
    skipped: list[str] = []

    for idx, raw in enumerate(raw_voices, 1):
        vid = str(raw.get("id") or f"voice_{idx:02d}").strip()
        save_as = str(raw.get("save_as") or f"Voice_{pid}_{vid}.wav").strip()
        if not save_as.lower().endswith(".wav"):
            save_as = f"{Path(save_as).stem}.wav"
        if only_ids and vid not in only_ids and save_as not in only_ids and Path(save_as).stem not in only_ids:
            continue

        project_wav = (voices_dir / save_as).resolve()
        staged_wav = (INPUT_DIR / save_as).resolve()
        if reuse_existing and project_wav.is_file() and staged_wav.is_file():
            skipped.append(save_as)
            continue

        reuse_from = raw.get("reuse_from")
        if reuse_from:
            src_cand = Path(str(reuse_from)).expanduser()
            if not src_cand.is_absolute():
                src_cand = (project_dir / src_cand).resolve()
            if not src_cand.is_file():
                raise FileNotFoundError(
                    f"Voice asset '{vid}' specifies reuse_from='{reuse_from}', which does not exist at {src_cand}"
                )
            jobs.append({
                "id": vid,
                "role": str(raw.get("role") or "narrator").strip().lower(),
                "save_as": save_as,
                "mode": "reuse_series_master",
                "reuse_from": str(src_cand),
                "project_wav": str(project_wav),
                "staged_wav": str(staged_wav),
            })
            continue

        instruct = str(
            raw.get("instruct")
            or raw.get("voice_design_prompt")
            or raw.get("voice_prompt")
            or raw.get("voice_description")
            or raw.get("description")
            or ""
        ).strip()
        sample_text = str(
            raw.get("sample_text")
            or raw.get("audition_text")
            or raw.get("audition_sentence")
            or raw.get("reference_text")
            or raw.get("sample")
            or raw.get("test_text")
            or ""
        ).strip()
        if not instruct or not sample_text:
            raise ValueError(
                f"Voice asset '{vid}' requires non-empty 'instruct' (or 'voice_design_prompt') "
                "and 'sample_text' (6-10s audition sentence) for voice design."
            )

        # 0F. Clean Voice Master Guard: block sigh/breath/laughter paralinguistic cues in instruct
        import re as _re
        bad_cue = _re.search(
            r"叹气|轻叹|叹息|气声|喘息|抽泣|哽咽|咳嗽|清嗓|哼声|大笑|轻笑|"
            r"\bsigh(?:ing|s)?\b|\bgasp(?:ing)?\b|\bbreathy\b|\bpant(?:ing)?\b|"
            r"\bsob(?:bing)?\b|\bcough(?:ing)?\b|\blaugh(?:ing)?\b",
            instruct,
            _re.IGNORECASE,
        )
        if bad_cue:
            raise ValueError(
                f"Voice asset '{vid}' instruct contains paralinguistic artifact cue '{bad_cue.group(0)}'. "
                "Reference cloning can carry leading sighs/breaths into every spoken line. "
                "Describe ONLY clean neutral vocal timbre (age, gender, resonance, clarity, steady pacing) "
                "in voice_assets[].instruct, with zero sigh/breath/laughter cues."
            )

        # 0F-1b. Describe the desired vocal timbre positively.
        neg_cue = _re.search(
            r"(?:非|不要|不带|无|避免|切忌)[^，,。；;\s]{1,10}(?:腔|音|声|感)",
            instruct,
        )
        if neg_cue:
            raise ValueError(
                f"Voice asset '{vid}' instruct contains negative clause '{neg_cue.group(0)}'. "
                "Use 100% pure positive acoustic descriptions only (exact age, pitch register, chest resonance, "
                "timbre texture, and steady conversational pacing)."
            )

        # 0F-2. Vocal Register & Anti-Announcer Casting Warnings (v3.0 Pure-Positive Casting)
        voice_warnings: list[str] = []
        has_register_cue = bool(
            _re.search(
                r"低音|中低音|中音|中高音|高音|低沉|醇厚|偏低|偏高|\b(?:low|mid-low|mid|alto|baritone|tenor)\b",
                instruct,
                _re.IGNORECASE,
            )
        )
        if not has_register_cue:
            voice_warnings.append(
                f"[Voice:{vid}] instruct lacks an explicit vocal pitch/register cue (e.g. '自然中低音区' / '厚重男低音'). "
                "Add pure-positive pitch register & natural conversational texture to match the approved character turnaround sheet."
            )
        bias_cue = _re.search(r"清亮|明亮|吐字利落|吐字清晰利落|字正腔圆", instruct)
        if bias_cue:
            voice_warnings.append(
                f"[Voice:{vid}] instruct uses bright/announcer-leaning cue '{bias_cue.group(0)}'. "
                "Replace with grounded cinematic positive descriptors (e.g. '生活化松弛口语感、温和胸腔共鸣、自然沉稳')."
            )

        f0_range = infer_f0_range_hz(instruct, raw.get("f0_range_hz"))
        casting_profile = raw.get("casting_profile") if isinstance(raw.get("casting_profile"), dict) else None
        role_str = str(raw.get("role") or "narrator").strip().lower()
        if role_str == "character" and not casting_profile:
            voice_warnings.append(
                f"[Voice:{vid}] Missing 6-dim 'casting_profile' (visual_age, grooming_aura, temperament, "
                "era_register, vocal_texture, cadence). Filling casting_profile from the approved Stage 5A "
                "turnaround sheet greatly improves film-grade face-to-voice match."
            )

        audition_takes = max(1, min(3, int(raw.get("audition_takes", default_audition_takes))))
        custom_mods = raw.get("audition_modifiers") if isinstance(raw.get("audition_modifiers"), list) else None
        jobs.append({
            "id": vid,
            "project_id": pid,
            "role": role_str,
            "save_as": save_as,
            "tts_engine": engine,
            "mode": "voxcpm2_voicedesign",
            "instruct": instruct,
            "sample_text": sample_text,
            "casting_profile": casting_profile,
            "audition_takes": audition_takes,
            "audition_modifiers": custom_mods,
            "auditions_dir": str((voices_dir / "auditions").resolve()),
            "seed": int(raw.get("seed", 2026112800 + idx * 17)),
            "cfg_value": float(raw.get("cfg_value", DEFAULT_VOXCPM2_DESIGN_CFG)),
            "inference_timesteps": int(raw.get("inference_timesteps", DEFAULT_VOXCPM2_TIMESTEPS)),
            "f0_range_hz": list(f0_range) if f0_range else None,
            "max_f0_retries": int(raw.get("max_f0_retries", 3)),
            "project_wav": str(project_wav),
            "staged_wav": str(staged_wav),
            "warnings": voice_warnings,
        })

    # 0F-4. Ensemble F0 Separation Check across speaking character roles
    char_jobs = [
        j for j in jobs
        if j.get("mode") == "voxcpm2_voicedesign"
        and j.get("role") == "character"
        and j.get("f0_range_hz")
    ]
    for i_a in range(len(char_jobs)):
        for i_b in range(i_a + 1, len(char_jobs)):
            ja, jb = char_jobs[i_a], char_jobs[i_b]
            mid_a = 0.5 * (float(ja["f0_range_hz"][0]) + float(ja["f0_range_hz"][1]))
            mid_b = 0.5 * (float(jb["f0_range_hz"][0]) + float(jb["f0_range_hz"][1]))
            if abs(mid_a - mid_b) < 20.0:
                ja["warnings"].append(
                    f"[Ensemble Separation] '{ja['id']}' (F0 mid {mid_a:.0f}Hz) and '{jb['id']}' (F0 mid {mid_b:.0f}Hz) "
                    "have closely overlapping pitch centers (<20Hz apart). Separate their F0 ranges or vocal textures "
                    "so viewers immediately distinguish speakers."
                )

    if any(j["mode"] == "voxcpm2_voicedesign" for j in jobs):
        validate_voxcpm2_models()

    return jobs, skipped


async def execute_voice_jobs(
    host: str,
    port: int,
    jobs: list[dict[str, Any]],
    free_after: bool = True,
) -> list[dict[str, Any]]:
    if not jobs:
        return []

    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    vox_design_jobs = [j for j in jobs if j["mode"] == "voxcpm2_voicedesign"]
    reuse_jobs = [j for j in jobs if j["mode"] == "reuse_series_master"]

    # Handle series-internal reused masters locally first
    for j in reuse_jobs:
        src = Path(j["reuse_from"])
        proj_wav = Path(j["project_wav"])
        staged_wav = Path(j["staged_wav"])
        convert_to_pcm_wav(src, proj_wav, sample_rate=48000, channels=1)
        shutil.copy2(proj_wav, staged_wav)
        dur = probe_audio_duration(proj_wav)
        print(f"[Voice Reuse] '{j['id']}' -> {j['save_as']} ({dur:.2f}s, copied from {src.name})", flush=True)
        results.append({
            "id": j["id"],
            "role": j["role"],
            "save_as": j["save_as"],
            "mode": "reuse_series_master",
            "duration_seconds": dur,
            "project_wav": str(proj_wav),
            "staged_input_path": str(staged_wav),
            "elapsed_seconds": 0.0,
        })

    if vox_design_jobs:
        import soundfile as sf
        import tempfile as _tf

        vox_model, vox_sr = _load_voxcpm2_model(host, port)
        try:
            for idx, j in enumerate(vox_design_jobs, 1):
                f0_bounds = j.get("f0_range_hz")
                max_attempts = 1 + (int(j.get("max_f0_retries", 3)) if f0_bounds else 0)
                proj_wav = Path(j["project_wav"])
                staged_wav = Path(j["staged_wav"])
                num_takes = max(1, min(3, int(j.get("audition_takes", 1))))
                aud_dir = Path(j.get("auditions_dir") or (proj_wav.parent / "auditions"))
                out_audio_dir = studio_output_dir(str(j.get("project_id") or "AI_Film_Project"), "02_audio")
                out_audio_dir.mkdir(parents=True, exist_ok=True)
                t0 = time.time()

                custom_mods = j.get("audition_modifiers")
                if num_takes == 1:
                    take_specs = [("M", "默认主态", "")]
                elif isinstance(custom_mods, list) and len(custom_mods) >= num_takes:
                    take_specs = []
                    for ci, cm in enumerate(custom_mods[:num_takes]):
                        code = ["A", "B", "C"][ci]
                        if isinstance(cm, dict):
                            take_specs.append((code, str(cm.get("label") or f"戏路{code}"), str(cm.get("modifier") or "")))
                        else:
                            take_specs.append((code, f"戏路{code}", str(cm)))
                else:
                    take_specs = AUDITION_TAKE_MODIFIERS[:num_takes]

                take_records: list[dict[str, Any]] = []
                best_take_rec: dict[str, Any] | None = None
                best_take_score = float("inf")

                with _tf.TemporaryDirectory(prefix="vox_vd_") as td:
                    for t_idx, (take_code, take_label, take_mod) in enumerate(take_specs):
                        base_inst = _strip_outer_parens(j["instruct"]).rstrip("。.")
                        cur_instruct = (base_inst + take_mod) if take_mod else base_inst
                        take_seed_base = int(j["seed"]) + t_idx * 503
                        v_leaf = (
                            Path(j["save_as"]).stem
                            if num_takes == 1
                            else f"{Path(j['save_as']).stem}_take{take_code}"
                        )
                        chosen_seed = take_seed_base
                        chosen_f0: dict[str, float] = {}
                        best_dist = float("inf")
                        best_tmp: Path | None = None

                        for attempt in range(max_attempts):
                            cur_seed = take_seed_base + attempt * 101
                            _seed_voxcpm2(cur_seed)
                            take_tag = f" [Take {take_code}:{take_label}]" if num_takes > 1 else ""
                            retry_tag = f" (retry {attempt}/{max_attempts - 1}, seed={cur_seed})" if attempt > 0 else ""
                            print(
                                f"[VoxCPM2 VoiceDesign {idx}/{len(vox_design_jobs)}] '{j['id']}' ({j['role']}){take_tag} -> {j['save_as']}{retry_tag}...",
                                flush=True,
                            )
                            wav_np = vox_model.generate(
                                text=f"({cur_instruct}){j['sample_text']}",
                                cfg_value=float(j.get("cfg_value", DEFAULT_VOXCPM2_DESIGN_CFG)),
                                inference_timesteps=int(j.get("inference_timesteps", DEFAULT_VOXCPM2_TIMESTEPS)),
                            )
                            raw_tmp = Path(td) / f"take{take_code}_raw_{attempt}.wav"
                            cand_wav = Path(td) / f"take{take_code}_cand_{attempt}.wav"
                            sf.write(str(raw_tmp), wav_np, vox_sr)
                            convert_to_pcm_wav(raw_tmp, cand_wav, sample_rate=48000, channels=1, trim_silence=True)
                            f0_stats = probe_voice_f0_hz(cand_wav)
                            med_hz = f0_stats.get("median_hz")

                            if not f0_bounds:
                                chosen_seed, chosen_f0, best_tmp = cur_seed, f0_stats, cand_wav
                                best_dist = 0.0
                                break
                            if med_hz is None:
                                if best_tmp is None:
                                    chosen_seed, chosen_f0, best_tmp = cur_seed, f0_stats, cand_wav
                                    best_dist = 999.0
                                continue

                            lo, hi = float(f0_bounds[0]), float(f0_bounds[1])
                            if lo <= med_hz <= hi:
                                chosen_seed, chosen_f0, best_tmp = cur_seed, f0_stats, cand_wav
                                best_dist = 0.0
                                cent_s = f", bright={f0_stats['centroid_hz']:.0f}Hz" if f0_stats.get("centroid_hz") else ""
                                print(
                                    f"  [Acoustic Gate PASS] F0={med_hz:.1f}Hz in [{lo:.0f}, {hi:.0f}]Hz{cent_s} (seed={cur_seed})",
                                    flush=True,
                                )
                                break

                            dist = (lo - med_hz) if med_hz < lo else (med_hz - hi)
                            if dist < best_dist:
                                best_dist = dist
                                chosen_seed, chosen_f0, best_tmp = cur_seed, f0_stats, cand_wav
                            print(
                                f"  [Acoustic Gate RETRY] F0={med_hz:.1f}Hz outside [{lo:.0f}, {hi:.0f}]Hz — retrying with new seed...",
                                flush=True,
                            )

                        assert best_tmp is not None
                        take_dur = probe_audio_duration(best_tmp)
                        export_wav = (out_audio_dir / f"{v_leaf}.wav").resolve()
                        shutil.copy2(best_tmp, export_wav)
                        saved_take_path = export_wav
                        if num_takes > 1:
                            aud_dir.mkdir(parents=True, exist_ok=True)
                            saved_take_path = (aud_dir / f"{j['id']}_take{take_code}.wav").resolve()
                            shutil.copy2(best_tmp, saved_take_path)
                        if f0_bounds and chosen_f0.get("median_hz") is not None:
                            lo, hi = float(f0_bounds[0]), float(f0_bounds[1])
                            mid = 0.5 * (lo + hi)
                            score = best_dist * 10.0 + abs(float(chosen_f0["median_hz"]) - mid)
                        else:
                            score = float(t_idx)
                        rec = {
                            "take": take_code,
                            "label": take_label,
                            "instruct_used": cur_instruct,
                            "seed_used": chosen_seed,
                            "f0_stats": chosen_f0,
                            "prosody_contour": probe_prosody_contour(saved_take_path),
                            "duration_seconds": take_dur,
                            "wav_path": str(saved_take_path),
                            "raw_output_path": str(export_wav),
                            "score": round(score, 2),
                        }
                        take_records.append(rec)
                        if score < best_take_score:
                            best_take_score = score
                            best_take_rec = rec

                    assert best_take_rec is not None
                    proj_wav.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(best_take_rec["wav_path"], proj_wav)
                    shutil.copy2(proj_wav, staged_wav)

                dur = probe_audio_duration(proj_wav)
                elapsed = round(time.time() - t0, 1)
                bf0 = best_take_rec["f0_stats"]
                f0_str = f", F0={bf0['median_hz']:.1f}Hz" if bf0.get("median_hz") else ""
                br_str = f", bright={bf0['centroid_hz']:.0f}Hz" if bf0.get("centroid_hz") else ""
                take_note = f", auto-picked Take {best_take_rec['take']} ({best_take_rec['label']})" if num_takes > 1 else ""
                print(
                    f"  -> Master WAV ready (48kHz VoxCPM2): {proj_wav.name} ({dur:.2f}s{f0_str}{br_str}{take_note}, seed={best_take_rec['seed_used']}) & staged to input/{j['save_as']} ({elapsed}s)",
                    flush=True,
                )
                if num_takes > 1:
                    print(f"  -> Audition Pool ({num_takes} takes for '{j['id']}' — pick via --select-take {j['id']}=A|B|C):", flush=True)
                    for tr in take_records:
                        tf0 = tr["f0_stats"].get("median_hz")
                        tbr = tr["f0_stats"].get("centroid_hz")
                        mark = " *AUTO*" if tr["take"] == best_take_rec["take"] else ""
                        print(
                            f"     [Take {tr['take']} {tr['label']}]{mark} F0={tf0}Hz bright={tbr}Hz ({tr['duration_seconds']:.2f}s) -> {tr['wav_path']}",
                            flush=True,
                        )
                results.append({
                    "id": j["id"],
                    "role": j["role"],
                    "save_as": j["save_as"],
                    "tts_engine": "voxcpm2",
                    "mode": "voxcpm2_voicedesign",
                    "selected_take": best_take_rec["take"] if num_takes > 1 else None,
                    "audition_takes": take_records if num_takes > 1 else [],
                    "casting_profile": j.get("casting_profile"),
                    "seed_used": best_take_rec["seed_used"],
                    "f0_stats": bf0,
                    "f0_range_hz": f0_bounds,
                    "duration_seconds": dur,
                    "raw_output_path": best_take_rec["raw_output_path"],
                    "project_wav": str(proj_wav),
                    "staged_input_path": str(staged_wav),
                    "elapsed_seconds": elapsed,
                })
        finally:
            if free_after:
                _unload_voxcpm2_model(vox_model)

    return results


def select_voice_take(
    project: dict,
    project_dir: Path,
    manifest: dict,
    voice_id: str,
    take_code: str,
) -> dict[str, Any]:
    """Promote an audition take (A/B/C) to the active project master WAV + ComfyUI/input/ staged WAV."""
    tcode = str(take_code or "").strip().upper()
    if tcode not in {"A", "B", "C"}:
        raise ValueError(f"Invalid take code '{take_code}' for '{voice_id}'. Choose A, B, or C.")
    save_as = _resolve_voice_input_name(project, voice_id)
    aud_wav = (project_dir / "audio" / "voices" / "auditions" / f"{voice_id}_take{tcode}.wav").resolve()
    if not aud_wav.is_file():
        raise FileNotFoundError(
            f"Audition take file not found: {aud_wav}. Run --voices-only --audition-takes 3 first."
        )
    proj_wav = (project_dir / "audio" / "voices" / save_as).resolve()
    staged_wav = (INPUT_DIR / save_as).resolve()
    proj_wav.parent.mkdir(parents=True, exist_ok=True)
    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(aud_wav, proj_wav)
    shutil.copy2(proj_wav, staged_wav)
    f0_stats = probe_voice_f0_hz(proj_wav)
    dur = probe_audio_duration(proj_wav)
    v_entry = manifest.setdefault("voices", {}).setdefault(voice_id, {"id": voice_id, "save_as": save_as})
    v_entry["selected_take"] = tcode
    v_entry["f0_stats"] = f0_stats
    v_entry["duration_seconds"] = dur
    v_entry["project_wav"] = str(proj_wav)
    v_entry["staged_input_path"] = str(staged_wav)
    for t_rec in v_entry.get("audition_takes") or []:
        if isinstance(t_rec, dict) and str(t_rec.get("take") or "").upper() == tcode:
            if t_rec.get("seed_used") is not None:
                v_entry["seed_used"] = t_rec["seed_used"]
            if t_rec.get("raw_output_path"):
                v_entry["raw_output_path"] = t_rec["raw_output_path"]
            break
    return {
        "voice_id": voice_id,
        "selected_take": tcode,
        "source_audition": str(aud_wav),
        "project_wav": str(proj_wav),
        "staged_input_path": str(staged_wav),
        "duration_seconds": dur,
        "f0_stats": f0_stats,
    }


def archive_voice_to_cast_library(
    project: dict,
    project_dir: Path,
    manifest: dict,
    voice_id: str,
    cast_label: str | None = None,
) -> dict[str, Any]:
    """Archive an approved project voice master + 6-dim casting profile into ComfyUI/input/studio_voice_cast/."""
    import datetime as _dt
    import re as _re

    va_match = None
    for va in project.get("voice_assets") or []:
        if str(va.get("id") or "").strip() == voice_id:
            va_match = va
            break
    save_as = _resolve_voice_input_name(project, voice_id)
    src_wav = (project_dir / "audio" / "voices" / save_as).resolve()
    if not src_wav.is_file():
        src_wav = (INPUT_DIR / save_as).resolve()
    if not src_wav.is_file():
        raise FileNotFoundError(f"Approved voice master for '{voice_id}' not found ({save_as}).")

    STUDIO_CAST_LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
    pid = str(project.get("project_id") or "project").strip()
    raw_name = cast_label or f"{pid}_{voice_id}"
    safe_name = _re.sub(r"[^\w\-]+", "_", raw_name).strip("_") or voice_id
    dst_wav = (STUDIO_CAST_LIBRARY_DIR / f"Cast_{safe_name}.wav").resolve()
    shutil.copy2(src_wav, dst_wav)

    f0_stats = probe_voice_f0_hz(dst_wav)
    dur = probe_audio_duration(dst_wav)
    index_path = STUDIO_CAST_LIBRARY_DIR / "cast_index.json"
    cast_index: dict[str, Any] = {}
    if index_path.is_file():
        try:
            cast_index = json.loads(index_path.read_text(encoding="utf-8"))
        except Exception:
            cast_index = {}

    record = {
        "cast_id": safe_name,
        "label": cast_label or voice_id,
        "wav_path": str(dst_wav),
        "role": (va_match or {}).get("role", "character"),
        "instruct": (va_match or {}).get("instruct", ""),
        "sample_text": (va_match or {}).get("sample_text", ""),
        "casting_profile": (va_match or {}).get("casting_profile"),
        "f0_range_hz": (va_match or {}).get("f0_range_hz"),
        "f0_stats": f0_stats,
        "duration_seconds": dur,
        "source_project": pid,
        "archived_at": _dt.datetime.now().isoformat(timespec="seconds"),
    }
    cast_index[safe_name] = record
    index_path.write_text(json.dumps(cast_index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return record


# ---------------------------------------------------------------------------
# Stage 6.5: VoxCPM2 Speech Synthesis & H3 Duration Calibration
# ---------------------------------------------------------------------------

def _resolve_voice_input_name(project: dict, voice_ref: str) -> str:
    """Resolve a voice_assets id or explicit filename to its ComfyUI/input/ filename."""
    vref = str(voice_ref or "").strip()
    pid = str(project.get("project_id") or project.get("title") or "H3_Project").strip()
    voice_assets = [va for va in (project.get("voice_assets") or []) if isinstance(va, dict)]
    resolved: list[tuple[dict, str, str]] = []
    for va in voice_assets:
        vid = str(va.get("id") or "").strip()
        save_as = str(va.get("save_as") or f"Voice_{pid}_{vid}.wav").strip()
        if not save_as.lower().endswith(".wav"):
            save_as = f"{Path(save_as).stem}.wav"
        resolved.append((va, vid, save_as))
        if vref == vid or vref == save_as or vref == Path(save_as).stem:
            return save_as
    # Graceful fallback when narration omits explicit voice_id (defaults to 'narrator') while voice_assets uses 'S0' or a narrator role.
    if vref.lower() in ("narrator", "s0", ""):
        for va, vid, save_as in resolved:
            role_txt = str(va.get("role") or "").lower()
            if vid.upper() == "S0" or "narrator" in role_txt or "旁白" in role_txt or "主讲" in role_txt:
                return save_as
        if len(resolved) == 1:
            return resolved[0][2]
    if vref.lower().endswith((".wav", ".flac", ".mp3")):
        return vref
    raise ValueError(
        f"Narration references voice '{vref}', which was not found in project['voice_assets']. "
        "Define it in voice_assets and run --voices-only first."
    )


def prepare_narration_jobs(
    project: dict,
    project_dir: Path,
    only_seq_ids: set[str] | None = None,
    strict_voice_files: bool = False,
    tts_engine_override: str | None = None,
) -> list[dict[str, Any]]:
    """Collect all speech jobs (narration + Route-1 dialogue_tts) for OpenBMB/VoxCPM2 48kHz."""
    engine = normalize_tts_engine(tts_engine_override, project)
    nar_dir = project_dir / "audio" / "narration"
    dlg_dir = project_dir / "audio" / "dialogue"
    pid = str(project.get("project_id") or project.get("title") or "H3_Project").strip()
    jobs: list[dict[str, Any]] = []
    defaults_audio = (project.get("defaults") or {}).get("narration") or {}
    base_seed = int((project.get("defaults") or {}).get("seed", 2026112800))

    for seq_idx, seq in enumerate(project.get("sequences") or [], 1):
        sid = str(seq.get("id") or f"seq_{seq_idx:02d}").strip()
        if only_seq_ids and sid not in only_seq_ids:
            continue
        segments = seq.get("segments") or []

        # Route 1: Pre-synthesized character dialogue (VoxCPM2 -> H3 lock_source lip-sync)
        seq_dlg = seq.get("dialogue_tts")
        if isinstance(seq_dlg, dict) and str(seq_dlg.get("text") or "").strip():
            if len(segments) > 1:
                raise ValueError(
                    f"Sequence '{sid}' configures sequence-level 'dialogue_tts' across {len(segments)} continuous segments. "
                    "Route-1 lock_source dialogue_tts only supports single-segment standalone shots (<=15s). "
                    "Split dialogue beats into adjacent standalone sequences (1 segment each)."
                )
            voice_key = str(seq_dlg.get("voice") or "").strip()
            ref_input = _resolve_voice_input_name(project, voice_key)
            if strict_voice_files and not (INPUT_DIR / ref_input).is_file():
                raise FileNotFoundError(
                    f"Voice master '{ref_input}' for dialogue sequence '{sid}' not found in {INPUT_DIR}. "
                    "Run --voices-only first to generate & stage voice masters."
                )
            out_wav = (dlg_dir / f"{sid}.wav").resolve()
            drive_input_name = f"Dlg_{pid}_{sid}.wav"
            drive_project_wav = (dlg_dir / f"{sid}_drive.wav").resolve()
            intensity = str(seq_dlg.get("intensity") or "dramatic").strip().lower()
            drop_lim, rise_lim = INTENSITY_F0_DRIFT_BOUNDS.get(intensity, (32.0, 48.0))
            jobs.append({
                "key": sid,
                "project_id": pid,
                "seq_id": sid,
                "track_kind": "dialogue_tts",
                "tts_engine": engine,
                "scope": "sequence",
                "segment_index": None,
                "num_segments": len(segments),
                "mode": str(seq.get("mode") or ("continuous" if len(segments) > 1 else "standalone")).lower(),
                "text": str(seq_dlg["text"]).strip(),
                "prosody_instruct": str(seq_dlg.get("prosody_instruct") or seq_dlg.get("style_prompt") or seq_dlg.get("emotion_description") or "").strip(),
                "prosody_arc": str(seq_dlg.get("prosody_arc") or "").strip().lower(),
                "intensity": intensity,
                "cfg_value": float(seq_dlg.get("cfg_value", DEFAULT_VOXCPM2_CLONE_CFG)),
                "inference_timesteps": int(seq_dlg.get("inference_timesteps", DEFAULT_VOXCPM2_TIMESTEPS)),
                "voice_id": voice_key,
                "reference_audio": ref_input,
                "lead_in_sec": float(seq_dlg.get("lead_in_sec", 0.45)),
                "tail_pad_sec": float(seq_dlg.get("tail_pad_sec", 0.95)),
                "max_f0_drop_pct": float(seq_dlg.get("max_f0_drop_pct", drop_lim)),
                "max_f0_rise_pct": float(seq_dlg.get("max_f0_rise_pct", rise_lim)),
                "seed": int(seq_dlg.get("seed", base_seed + seq_idx * 47)),
                "output_wav": str(out_wav),
                "drive_project_wav": str(drive_project_wav),
                "drive_input_name": drive_input_name,
            })
            continue

        seq_nar = seq.get("narration")
        if isinstance(seq_nar, dict) and str(seq_nar.get("text") or "").strip():
            voice_key = str(seq_nar.get("voice") or defaults_audio.get("voice") or "narrator").strip()
            ref_input = _resolve_voice_input_name(project, voice_key)
            if strict_voice_files and not (INPUT_DIR / ref_input).is_file():
                raise FileNotFoundError(
                    f"Voice master '{ref_input}' for sequence '{sid}' not found in {INPUT_DIR}. "
                    "Run --voices-only first to generate & stage voice masters."
                )
            out_wav = (nar_dir / f"{sid}.wav").resolve()
            intensity = str(seq_nar.get("intensity") or defaults_audio.get("intensity") or "dramatic").strip().lower()
            drop_lim, rise_lim = INTENSITY_F0_DRIFT_BOUNDS.get(intensity, (32.0, 48.0))
            jobs.append({
                "key": sid,
                "project_id": pid,
                "seq_id": sid,
                "track_kind": "narration",
                "tts_engine": engine,
                "scope": "sequence",
                "segment_index": None,
                "num_segments": len(segments),
                "mode": str(seq.get("mode") or ("continuous" if len(segments) > 1 else "standalone")).lower(),
                "text": str(seq_nar["text"]).strip(),
                "prosody_instruct": str(seq_nar.get("prosody_instruct") or seq_nar.get("style_prompt") or seq_nar.get("emotion_description") or "").strip(),
                "prosody_arc": str(seq_nar.get("prosody_arc") or "").strip().lower(),
                "intensity": intensity,
                "cfg_value": float(seq_nar.get("cfg_value", defaults_audio.get("cfg_value", DEFAULT_VOXCPM2_CLONE_CFG))),
                "inference_timesteps": int(seq_nar.get("inference_timesteps", defaults_audio.get("inference_timesteps", DEFAULT_VOXCPM2_TIMESTEPS))),
                "voice_id": voice_key,
                "reference_audio": ref_input,
                "lead_in_sec": float(seq_nar.get("lead_in_sec", defaults_audio.get("lead_in_sec", DEFAULT_LEAD_IN_SEC))),
                "tail_pad_sec": float(seq_nar.get("tail_pad_sec", defaults_audio.get("tail_pad_sec", DEFAULT_TAIL_PAD_SEC))),
                "max_f0_drop_pct": float(seq_nar.get("max_f0_drop_pct", drop_lim)),
                "max_f0_rise_pct": float(seq_nar.get("max_f0_rise_pct", rise_lim)),
                "seed": int(seq_nar.get("seed", base_seed + seq_idx * 31)),
                "output_wav": str(out_wav),
            })
            continue

        # Also support segment-level narration inside continuous sequences
        for seg_idx, seg in enumerate(segments, 1):
            seg_nar = seg.get("narration")
            if not isinstance(seg_nar, dict) or not str(seg_nar.get("text") or "").strip():
                continue
            voice_key = str(seg_nar.get("voice") or defaults_audio.get("voice") or "narrator").strip()
            ref_input = _resolve_voice_input_name(project, voice_key)
            if strict_voice_files and not (INPUT_DIR / ref_input).is_file():
                raise FileNotFoundError(
                    f"Voice master '{ref_input}' for '{sid}' seg {seg_idx} not found in {INPUT_DIR}. "
                    "Run --voices-only first."
                )
            key = f"{sid}_seg{seg_idx:02d}"
            out_wav = (nar_dir / f"{key}.wav").resolve()
            intensity = str(seg_nar.get("intensity") or defaults_audio.get("intensity") or "dramatic").strip().lower()
            drop_lim, rise_lim = INTENSITY_F0_DRIFT_BOUNDS.get(intensity, (32.0, 48.0))
            jobs.append({
                "key": key,
                "project_id": pid,
                "seq_id": sid,
                "track_kind": "narration",
                "tts_engine": engine,
                "scope": "segment",
                "segment_index": seg_idx - 1,
                "num_segments": len(segments),
                "mode": str(seq.get("mode") or ("continuous" if len(segments) > 1 else "standalone")).lower(),
                "text": str(seg_nar["text"]).strip(),
                "prosody_instruct": str(seg_nar.get("prosody_instruct") or seg_nar.get("style_prompt") or seg_nar.get("emotion_description") or "").strip(),
                "prosody_arc": str(seg_nar.get("prosody_arc") or "").strip().lower(),
                "intensity": intensity,
                "cfg_value": float(seg_nar.get("cfg_value", defaults_audio.get("cfg_value", DEFAULT_VOXCPM2_CLONE_CFG))),
                "inference_timesteps": int(seg_nar.get("inference_timesteps", defaults_audio.get("inference_timesteps", DEFAULT_VOXCPM2_TIMESTEPS))),
                "voice_id": voice_key,
                "reference_audio": ref_input,
                "lead_in_sec": float(seg_nar.get("lead_in_sec", defaults_audio.get("lead_in_sec", DEFAULT_LEAD_IN_SEC))),
                "tail_pad_sec": float(seg_nar.get("tail_pad_sec", defaults_audio.get("tail_pad_sec", DEFAULT_TAIL_PAD_SEC))),
                "max_f0_drop_pct": float(seg_nar.get("max_f0_drop_pct", drop_lim)),
                "max_f0_rise_pct": float(seg_nar.get("max_f0_rise_pct", rise_lim)),
                "seed": int(seg_nar.get("seed", base_seed + seq_idx * 31 + seg_idx)),
                "output_wav": str(out_wav),
            })

    if jobs:
        validate_voxcpm2_models()
    return jobs


async def execute_narration_jobs(
    host: str,
    port: int,
    jobs: list[dict[str, Any]],
    manifest_narrations: dict[str, Any],
    *,
    resume: bool = False,
    only_seq_ids: set[str] | None = None,
    free_after: bool = True,
) -> list[dict[str, Any]]:
    if not jobs:
        return []

    results: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for j in jobs:
        out_wav = Path(j["output_wav"])
        ref_path = (INPUT_DIR / j["reference_audio"]).resolve()
        cur_fp = _audio_job_fingerprint(j, ref_path)
        j["input_fingerprint"] = cur_fp
        force_target = bool(only_seq_ids and j["seq_id"] in only_seq_ids)
        if resume and not force_target and out_wav.is_file():
            dur = probe_audio_duration(out_wav)
            max_exp = _estimate_max_speech_seconds(j["text"])
            old_rec = manifest_narrations.get(j["key"]) if isinstance(manifest_narrations, dict) else None
            old_prompt = str((old_rec or {}).get("clone_prompt_used") or "")
            old_fp = str((old_rec or {}).get("input_fingerprint") or "")
            fp_missing = not old_fp
            fp_changed = bool(old_fp and old_fp != cur_fp)
            ref_newer = bool(ref_path.is_file() and ref_path.stat().st_mtime > out_wav.stat().st_mtime + 0.5)
            had_nested_parens = (
                old_prompt.startswith("(")
                and (old_prompt.count("(") > 1 or old_prompt.count(")") > 1)
            )
            old_style_len = (old_prompt.find(")") - 1) if (old_prompt.startswith("(") and ")" in old_prompt) else 0
            had_long_style_prompt = old_style_len > 36
            if dur <= max_exp and not had_nested_parens and not had_long_style_prompt and not fp_missing and not fp_changed and not ref_newer:
                print(f"[Narration Resume] '{j['key']}' ({dur:.2f}s, {out_wav.name})", flush=True)
                resumed_item = {
                    **j,
                    "duration_seconds": dur,
                    "input_fingerprint": cur_fp,
                    "resumed": True,
                    "elapsed_seconds": 0.0,
                }
                if isinstance(old_rec, dict) and old_rec.get("drive_audio_hash"):
                    resumed_item["drive_audio_hash"] = old_rec["drive_audio_hash"]
                results.append(resumed_item)
            else:
                if fp_missing:
                    why = "cached WAV has no input fingerprint"
                elif fp_changed:
                    why = "text/prosody/engine/reference voice changed"
                elif ref_newer:
                    why = "reference voice WAV is newer than cached speech WAV"
                elif dur > max_exp:
                    why = f"duration {dur:.2f}s > max {max_exp:.2f}s"
                elif had_long_style_prompt:
                    why = f"previous clone style prompt too long ({old_style_len} chars, risk of director-note read-aloud)"
                else:
                    why = "previous clone prompt had nested parentheses"
                print(f"[Narration Resume INVALIDATED] '{j['key']}' ({why}) — regenerating cleanly...", flush=True)
                pending.append(j)
        else:
            pending.append(j)

    if pending:
        import soundfile as sf
        import tempfile as _tf

        vox_model, vox_sr = _load_voxcpm2_model(host, port)
        try:
            for idx, j in enumerate(pending, 1):
                cur_cfg = float(j.get("cfg_value", DEFAULT_VOXCPM2_CLONE_CFG))
                cur_steps = int(j.get("inference_timesteps", DEFAULT_VOXCPM2_TIMESTEPS))
                cur_seed = int(j["seed"])
                drop_lim = float(j.get("max_f0_drop_pct", 32.0))
                rise_lim = float(j.get("max_f0_rise_pct", 48.0))
                is_dlg = j.get("track_kind") == "dialogue_tts"
                ref_path = (INPUT_DIR / j["reference_audio"]).resolve()
                master_f0_med = probe_voice_f0_hz(ref_path).get("median_hz") if (is_dlg and ref_path.is_file()) else None
                plain_text = str(j.get("text") or "").strip()
                clone_text = build_voxcpm2_clone_text(j)
                max_expected_dur = _estimate_max_speech_seconds(plain_text)

                out_audio_dir = studio_output_dir(str(j.get("project_id") or "AI_Film_Project"), "02_audio")
                out_audio_dir.mkdir(parents=True, exist_ok=True)
                export_wav = (out_audio_dir / f"TTS_{j['key']}.wav").resolve()
                out_wav = Path(j["output_wav"])

                t0 = time.time()
                best_f0_stats: dict[str, float] = {}
                best_contour: dict[str, Any] = {}
                best_drift_pct: float | None = None
                used_cfg = cur_cfg
                used_clone_text = clone_text

                with _tf.TemporaryDirectory(prefix="vox_clone_") as td:
                    max_tries = 3 if (is_dlg and master_f0_med) else 2
                    best_cand_path: Path | None = None
                    best_cand_dur: float | None = None
                    best_within_tier = False
                    force_plain_text = False
                    for attempt in range(max_tries):
                        try_cfg = cur_cfg if attempt == 0 else round(max(1.8, cur_cfg * 0.85), 2)
                        try_seed = cur_seed if attempt == 0 else cur_seed + 37 * attempt
                        try_text = plain_text if force_plain_text else clone_text
                        _seed_voxcpm2(try_seed)
                        if attempt == 0:
                            retry_note = ""
                        elif force_plain_text:
                            retry_note = f" [Control-leak plain retry cfg={try_cfg}]"
                        else:
                            retry_note = f" [F0-drift retry cfg={try_cfg}]"
                        print(
                            f"[VoxCPM2 Clone {idx}/{len(pending)}] '{j['key']}' (voice={j['voice_id']}, cfg={try_cfg}, steps={cur_steps}, intensity={j.get('intensity', 'dramatic')}){retry_note}...",
                            flush=True,
                        )
                        wav_np = vox_model.generate(
                            text=try_text,
                            reference_wav_path=str(ref_path),
                            cfg_value=try_cfg,
                            inference_timesteps=cur_steps,
                        )
                        raw_tmp = Path(td) / f"raw_{attempt}.wav"
                        cand_wav = Path(td) / f"cand_{attempt}.wav"
                        sf.write(str(raw_tmp), wav_np, vox_sr)
                        convert_to_pcm_wav(raw_tmp, cand_wav, sample_rate=48000, channels=1, trim_silence=True)
                        cand_dur = probe_audio_duration(cand_wav)
                        dur_leaked = cand_dur > max_expected_dur
                        f0_s = probe_voice_f0_hz(cand_wav) if is_dlg else {}
                        contour = probe_prosody_contour(cand_wav)
                        dlg_med = f0_s.get("median_hz")
                        drift_pct = (
                            round(((dlg_med - master_f0_med) / master_f0_med) * 100.0, 1)
                            if (master_f0_med and dlg_med)
                            else None
                        )
                        within_tier = True
                        if drift_pct is not None:
                            if drift_pct < -drop_lim or drift_pct > rise_lim:
                                within_tier = False

                        cand_better = False
                        if best_cand_path is None:
                            cand_better = True
                        elif best_cand_dur is not None and (best_cand_dur > max_expected_dur) and (cand_dur < best_cand_dur):
                            cand_better = True
                        elif (not dur_leaked) and within_tier and (not best_within_tier):
                            cand_better = True
                        elif (not dur_leaked) and (within_tier == best_within_tier) and drift_pct is not None and best_drift_pct is not None and abs(drift_pct) < abs(best_drift_pct):
                            cand_better = True
                        if cand_better:
                            best_cand_path = cand_wav
                            best_cand_dur = cand_dur
                            best_within_tier = within_tier
                            best_f0_stats = f0_s
                            best_contour = contour
                            best_drift_pct = drift_pct
                            used_cfg = try_cfg
                            used_clone_text = try_text
                        if not dur_leaked and within_tier:
                            if drift_pct is not None:
                                print(
                                    f"  [F0 Drift Guard PASS] master={master_f0_med:.1f}Hz -> line={dlg_med:.1f}Hz "
                                    f"(drift={drift_pct:+.1f}%, tier={j.get('intensity','dramatic')} [-{drop_lim:.0f}%,+{rise_lim:.0f}%])",
                                    flush=True,
                                )
                            break
                        if dur_leaked:
                            print(
                                f"  [VoxCPM2 Leak Guard RETRY] '{j['key']}' duration={cand_dur:.2f}s > expected max {max_expected_dur:.2f}s "
                                "(possible control prompt bleed/hallucination) — retrying with plain text + reference voice...",
                                flush=True,
                            )
                            force_plain_text = True
                            continue
                        print(
                            f"  [F0 Drift Guard RETRY] master={master_f0_med:.1f}Hz -> line={dlg_med:.1f}Hz "
                            f"(drift={drift_pct:+.1f}% outside [-{drop_lim:.0f}%,+{rise_lim:.0f}%]) — retrying with cfg={round(max(1.8, cur_cfg * 0.85), 2)}...",
                            flush=True,
                        )

                    assert best_cand_path is not None
                    out_wav.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(best_cand_path, out_wav)
                    shutil.copy2(best_cand_path, export_wav)

                dur = probe_audio_duration(out_wav)
                elapsed = round(time.time() - t0, 1)
                c_f0 = best_contour.get("f0_thirds_hz")
                c_rms = best_contour.get("rms_thirds_db")
                contour_note = f" | F0(前/中/后)={c_f0}Hz RMS={c_rms}dB" if c_f0 else ""
                print(
                    f"  -> Synthesized {out_wav.name} (48kHz VoxCPM2) | exact duration = {dur:.2f}s{contour_note} ({elapsed}s)",
                    flush=True,
                )
                if j.get("prosody_arc") == "crescendo":
                    f0_r = best_contour.get("f0_rise_hz")
                    rms_r = best_contour.get("rms_rise_db")
                    if (f0_r is not None and f0_r < 0) and (rms_r is not None and rms_r < 0):
                        print(
                            f"  [Contour QA WARN] '{j['key']}' requested arc='crescendo' but F0 ({f0_r:+.1f}Hz) & RMS ({rms_r:+.1f}dB) both declined — consider re-rolling --only {j['seq_id']} with higher cfg_value or punchier prosody_instruct.",
                            flush=True,
                        )
                results.append({
                    **j,
                    "tts_engine": "voxcpm2",
                    "clone_prompt_used": used_clone_text,
                    "cfg_used": used_cfg,
                    "raw_output_path": str(export_wav),
                    "duration_seconds": dur,
                    "master_f0_hz": master_f0_med,
                    "dialogue_f0_hz": best_f0_stats.get("median_hz"),
                    "f0_drift_pct": best_drift_pct,
                    "prosody_contour": best_contour,
                    "resumed": False,
                    "elapsed_seconds": elapsed,
                })
        finally:
            if free_after:
                _unload_voxcpm2_model(vox_model)

    return results


def apply_narration_calibration(
    project: dict,
    narration_results: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Update project['sequences'][...]['segments'][...]['duration'] from measured WAV durations.

    Returns (calibration_report, warnings).
    """
    seq_map = {str(s.get("id")): s for s in (project.get("sequences") or [])}
    overlap = int((project.get("defaults") or {}).get("overlap_frames", 20))
    report: list[dict[str, Any]] = []
    warnings: list[str] = []

    for item in narration_results:
        sid = item["seq_id"]
        seq = seq_map.get(sid)
        if not seq:
            continue
        segs = seq.get("segments") or []
        if not segs:
            continue

        if item["scope"] == "sequence" and len(segs) == 1:
            cal = calibrate_single_shot_duration(
                item["duration_seconds"],
                lead_in_sec=item["lead_in_sec"],
                tail_pad_sec=item["tail_pad_sec"],
            )
            old_dur = float(segs[0].get("duration", 8))
            new_dur = cal["recommended_duration"]
            segs[0]["duration"] = new_dur
            if "duration" in seq:
                seq["duration"] = new_dur

            drive_staged_str = None
            if item.get("track_kind") == "dialogue_tts":
                spoken_end_sec = float(item["duration_seconds"]) + float(item["lead_in_sec"])
                if cal["exceeds_single_shot_limit"] or spoken_end_sec > (cal["actual_grid_seconds"] + 0.05):
                    raise ValueError(
                        f"Dialogue sequence '{sid}' speech+lead_in ({spoken_end_sec:.2f}s) exceeds H3 15s single-shot "
                        f"grid ({cal['actual_grid_seconds']:.2f}s); refusing to silently truncate dialogue with atrim. "
                        "Shorten this line or split it into 2 adjacent standalone dialogue shots."
                    )
                src_wav = Path(item["output_wav"])
                drive_proj = Path(item["drive_project_wav"])
                drive_name = str(item["drive_input_name"])
                drive_staged = (INPUT_DIR / drive_name).resolve()
                build_padded_dialogue_drive_wav(
                    src_wav,
                    drive_proj,
                    lead_in_sec=item["lead_in_sec"],
                    target_total_sec=cal["actual_grid_seconds"],
                )
                shutil.copy2(drive_proj, drive_staged)
                segs[0]["audios"] = [drive_name]
                seq["audio_mode"] = "lock_source"
                drive_staged_str = str(drive_staged)
                item["drive_staged_path"] = drive_staged_str
                item["drive_audio_hash"] = _file_sha256_short(drive_staged)

            entry = {
                "key": item["key"],
                "seq_id": sid,
                "track_kind": item.get("track_kind", "narration"),
                "scope": "standalone",
                "old_duration": old_dur,
                "new_duration": new_dur,
                "drive_audio_staged": drive_staged_str,
                **cal,
            }
            entry["phrase_windows_sec"] = probe_phrase_windows(item["output_wav"], item["lead_in_sec"])
            report.append(entry)
            if cal["exceeds_single_shot_limit"]:
                warnings.append(
                    f"[{sid}] Speech is {cal['audio_seconds']:.2f}s (needed {cal['needed_seconds']:.2f}s > "
                    f"H3 15s grid {H3_MAX_GRID_SECONDS}s). Split this line into 2 standalone shots "
                    "or convert to a 2-segment continuous sequence so speech is never clipped!"
                )
            elif cal["breathing_tail_sec"] - float(item["tail_pad_sec"]) > TAIL_SLACK_WARN_SEC:
                warnings.append(
                    f"[Tail-Slack] [{sid}] {cal['breathing_tail_sec']:.2f}s of silent video after the last spoken word "
                    f"(> {TAIL_SLACK_WARN_SEC:.1f}s). H3 improvises extra mouth/body motion in dead air; "
                    "shorten tail_pad_sec or tighten the shot."
                )
        elif item["scope"] == "sequence" and len(segs) > 1:
            cal = calibrate_continuous_durations(
                item["duration_seconds"],
                num_segments=len(segs),
                lead_in_sec=item["lead_in_sec"],
                tail_pad_sec=item["tail_pad_sec"],
                overlap_frames=overlap,
            )
            old_durs = [float(s.get("duration", 5)) for s in segs]
            for seg, nd in zip(segs, cal["segment_durations"]):
                seg["duration"] = nd
            entry = {
                "key": item["key"],
                "seq_id": sid,
                "scope": "continuous_sequence",
                "old_durations": old_durs,
                "new_durations": cal["segment_durations"],
                **cal,
            }
            entry["phrase_windows_sec"] = probe_phrase_windows(item["output_wav"], item["lead_in_sec"])
            report.append(entry)
            if cal["min_segments_needed"] < len(segs) and cal["tail_slack_sec"] > TAIL_SLACK_WARN_SEC:
                warnings.append(
                    f"[Tail-Slack] [{sid}] {len(segs)} segments give {cal['actual_net_seconds']:.2f}s of video for "
                    f"{cal['audio_seconds']:.2f}s of speech ({cal['breathing_tail_sec']:.2f}s silent tail). "
                    f"Use {cal['min_segments_needed']} segments (or lengthen the narration) and place each beat on its "
                    "phrase window (phrase_windows_sec) - otherwise visuals drift ahead of/after the words and H3 "
                    "improvises in the dead tail."
                )
            if cal["exceeds_sequence_limit"]:
                warnings.append(
                    f"[{sid}] Continuous narration ({cal['audio_seconds']:.2f}s) exceeds max capacity of "
                    f"{len(segs)} segments. Add another segment or split the sequence."
                )
        elif item["scope"] == "segment" and item["segment_index"] is not None:
            si = int(item["segment_index"])
            if 0 <= si < len(segs):
                cal = calibrate_single_shot_duration(
                    item["duration_seconds"],
                    lead_in_sec=item["lead_in_sec"],
                    tail_pad_sec=item["tail_pad_sec"],
                )
                old_dur = float(segs[si].get("duration", 6))
                segs[si]["duration"] = cal["recommended_duration"]
                entry = {
                    "key": item["key"],
                    "seq_id": sid,
                    "scope": f"segment_{si + 1}",
                    "old_duration": old_dur,
                    "new_duration": cal["recommended_duration"],
                    **cal,
                }
                report.append(entry)
                if cal["exceeds_single_shot_limit"]:
                    warnings.append(
                        f"[{sid} seg {si + 1}] Narration is {cal['audio_seconds']:.2f}s (> H3 15s limit). "
                        "Shorten or split across two segments."
                    )

    return report, warnings


# ---------------------------------------------------------------------------
# Stage 7.4: FFmpeg Dual-Track Auto-Ducking, Two-Pass Loudnorm, BGM & Audio QA
# ---------------------------------------------------------------------------

def _measure_two_pass_loudnorm(
    base_inputs: list[str],
    pre_filter: str,
    *,
    is_filter_complex: bool,
    pre_label: str = "pre",
    duration_limit_sec: float | None = None,
    target_lufs: float = -16.0,
    target_tp: float = -1.5,
    target_lra: float = 11.0,
) -> dict[str, str]:
    """Run FFmpeg loudnorm Pass 1 and return measured JSON stats for linear Pass 2."""
    import re as _re

    ln_pass1 = f"loudnorm=I={target_lufs}:TP={target_tp}:LRA={target_lra}:print_format=json"
    cmd = [str(FFMPEG_EXE), "-hide_banner", "-nostats", *base_inputs]
    if is_filter_complex:
        cmd += ["-filter_complex", f"{pre_filter};[{pre_label}]{ln_pass1}[aout]", "-map", "[aout]"]
    else:
        af = f"{pre_filter},{ln_pass1}" if pre_filter else ln_pass1
        cmd += ["-vn", "-af", af]
    if duration_limit_sec is not None and duration_limit_sec > 0:
        cmd += ["-t", f"{duration_limit_sec:.3f}"]
    cmd += ["-f", "null", "-"]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
    m = _re.search(r"\{\s*\"input_i\"\s*:.*?\}", proc.stderr or "", flags=_re.DOTALL)
    if not m:
        return {}
    try:
        stats = json.loads(m.group(0))
        input_i = float(stats.get("input_i", "-inf"))
        if not (-65.0 < input_i < 10.0):
            return {}
        return {k: str(v) for k, v in stats.items()}
    except Exception:
        return {}


def _build_loudnorm_filter(
    stats: dict[str, str] | None,
    target_lufs: float = -16.0,
    target_tp: float = -1.5,
    target_lra: float = 11.0,
) -> str:
    """Build two-pass linear loudnorm filter when Pass 1 stats are valid, else fallback to single-pass."""
    if stats and stats.get("input_i") and stats.get("input_i") != "-inf":
        return (
            f"loudnorm=I={target_lufs}:TP={target_tp}:LRA={target_lra}"
            f":measured_I={stats['input_i']}"
            f":measured_LRA={stats['input_lra']}"
            f":measured_TP={stats['input_tp']}"
            f":measured_thresh={stats['input_thresh']}"
            f":offset={stats['target_offset']}"
            f":linear=true"
        )
    return f"loudnorm=I={target_lufs}:TP={target_tp}:LRA={target_lra}"


def analyze_master_audio_qa(
    media_path: Path,
    *,
    target_lufs: float = -16.0,
    max_true_peak: float = -1.0,
    lufs_tolerance: float = 2.5,
) -> dict[str, Any]:
    """Run local FFmpeg EBU R128 loudness & true-peak QA check on final master MP4."""
    import re as _re

    media_path = Path(media_path).resolve()
    dur = probe_audio_duration(media_path) if media_path.is_file() else 0.0
    if not media_path.is_file() or not has_audio_stream(media_path):
        return {
            "status": "WARN",
            "duration_sec": round(dur, 2),
            "integrated_lufs": None,
            "lra_lu": None,
            "true_peak_dbtp": None,
            "target_lufs": target_lufs,
            "warnings": ["Master media has no audio stream or file not found."],
        }

    cmd = [
        str(FFMPEG_EXE), "-hide_banner", "-nostats",
        "-i", str(media_path),
        "-vn", "-af", "ebur128=peak=true",
        "-f", "null", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
    stderr = proc.stderr or ""
    idx = stderr.rfind("Summary:")
    summary = stderr[idx:] if idx >= 0 else stderr

    def _extract(pattern: str) -> float | None:
        m = _re.search(pattern, summary)
        return float(m.group(1)) if m else None

    lufs = _extract(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS")
    lra = _extract(r"LRA:\s*(-?\d+(?:\.\d+)?)\s*LU")
    peak = _extract(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS")

    warnings: list[str] = []
    if lufs is None:
        warnings.append("Could not measure Integrated LUFS (possible pure silence).")
    else:
        if lufs < -50.0:
            warnings.append(f"Master audio is near-silent ({lufs:.1f} LUFS).")
        elif abs(lufs - target_lufs) > lufs_tolerance:
            warnings.append(f"Integrated loudness {lufs:.1f} LUFS deviates from target {target_lufs:.1f} LUFS.")
    if peak is not None and peak > max_true_peak:
        warnings.append(f"True Peak {peak:.2f} dBTP exceeds safe ceiling {max_true_peak:.1f} dBTP (clipping risk).")

    return {
        "status": "WARN" if warnings else "PASS",
        "duration_sec": round(dur, 2),
        "integrated_lufs": round(lufs, 2) if lufs is not None else None,
        "lra_lu": round(lra, 2) if lra is not None else None,
        "true_peak_dbtp": round(peak, 2) if peak is not None else None,
        "target_lufs": target_lufs,
        "warnings": warnings,
    }


def apply_master_bgm_mix(
    video_path: Path,
    bgm_audio: Path,
    output_path: Path,
    *,
    bgm_gain_db: float = -18.0,
    duck_threshold: float = 0.025,
    duck_ratio: float = 5.0,
    duck_attack_ms: float = 35.0,
    duck_release_ms: float = 550.0,
    fade_in_sec: float = 1.0,
    fade_out_sec: float = 2.5,
    loop_bgm: bool = True,
    target_lufs: float = -16.0,
    target_tp: float = -1.5,
    target_lra: float = 11.0,
    two_pass_loudnorm: bool = True,
) -> Path:
    """Layer a continuous external OST/BGM track (e.g. from ai-music-studio) onto the assembled MASTER MP4.

    - Preserves video stream 100% losslessly (`-c:v copy`).
    - Auto-ducks BGM smoothly via sidechain compression whenever dialogue/narration/SFX speaks.
    - Loops or trims BGM cleanly to exact film runtime with fade-in & fade-out, then applies two-pass -16 LUFS.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    vid_dur = max(0.5, probe_audio_duration(video_path))
    vid_has_audio = has_audio_stream(video_path)

    bgm_chain = ["aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"]
    if loop_bgm:
        bgm_chain.append("aloop=loop=-1:size=2000000000")
    bgm_chain.append(f"atrim=0:{vid_dur:.3f},asetpts=PTS-STARTPTS")
    bgm_chain.append(f"volume={float(bgm_gain_db):.1f}dB")
    if fade_in_sec > 0.05:
        fi = min(float(fade_in_sec), vid_dur * 0.25)
        bgm_chain.append(f"afade=t=in:st=0:d={fi:.2f}")
    if fade_out_sec > 0.05:
        fo = min(float(fade_out_sec), vid_dur * 0.35)
        fo_start = max(0.0, vid_dur - fo)
        bgm_chain.append(f"afade=t=out:st={fo_start:.2f}:d={fo:.2f}")
    bgm_spec = ",".join(bgm_chain)

    base_inputs = ["-i", str(video_path), "-i", str(bgm_audio)]
    if vid_has_audio:
        pre_fc = (
            f"[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,asplit=2[main_sc][main_mix];"
            f"[1:a]{bgm_spec}[bgm];"
            f"[bgm][main_sc]sidechaincompress=threshold={duck_threshold}:ratio={duck_ratio}:"
            f"attack={duck_attack_ms}:release={duck_release_ms}:makeup=1[bgm_duck];"
            f"[main_mix][bgm_duck]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[pre]"
        )
    else:
        pre_fc = f"[1:a]{bgm_spec}[pre]"

    stats = (
        _measure_two_pass_loudnorm(
            base_inputs,
            pre_fc,
            is_filter_complex=True,
            pre_label="pre",
            duration_limit_sec=vid_dur,
            target_lufs=target_lufs,
            target_tp=target_tp,
            target_lra=target_lra,
        )
        if two_pass_loudnorm
        else {}
    )
    loudnorm = _build_loudnorm_filter(stats, target_lufs, target_tp, target_lra)

    cmd = [
        str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error", "-y",
        *base_inputs,
        "-filter_complex", f"{pre_fc};[pre]{loudnorm}[aout]",
        "-map", "0:v:0", "-map", "[aout]",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-shortest",
        "-movflags", "+faststart",
        str(output_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0 or not output_path.is_file():
        raise RuntimeError(f"FFmpeg master BGM mix failed for {video_path.name}:\n{res.stderr}")
    return output_path


def mix_sequence_clip_audio(
    video_path: Path,
    output_path: Path,
    narration_wav: Path | None = None,
    *,
    lead_in_sec: float = DEFAULT_LEAD_IN_SEC,
    ambience_gain_db: float = -3.0,
    duck_threshold: float = 0.025,
    duck_ratio: float = 6.0,
    duck_attack_ms: float = 25.0,
    duck_release_ms: float = 350.0,
    target_lufs: float = -16.0,
    target_tp: float = -1.5,
    target_lra: float = 11.0,
    acoustic_space: str | None = None,
    ambience_bed_clip: Path | None = None,
    ambience_bed_db: float | None = None,
    two_pass_loudnorm: bool = True,
) -> Path:
    """Prepare a sequence clip for final master assembly with broadcast-grade & ADR-worldized audio.

    - When `narration_wav` is provided:
      * Keeps H3 video stream 100% untouched (`-c:v copy`).
      * Applies sidechain ducking on H3's diegetic ambience track whenever narration speaks.
      * Mixes ducked ambience + narration at 48kHz stereo and applies two-pass linear -16 LUFS loudnorm.
    - When `narration_wav` is None (character dialogue or pure ambience shot):
      * Keeps H3 video stream 100% untouched (`-c:v copy`).
      * Optionally applies ADR physical worldizing (`acoustic_space`: perspective EQ + subtle early
        reflections + low-level same-scene room-tone bed from `ambience_bed_clip`) so dry lock_source
        dialogue blends physically into the visual space, then applies two-pass linear -16 LUFS loudnorm.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    vid_has_audio = has_audio_stream(video_path)
    vid_dur = probe_audio_duration(video_path) or None

    if narration_wav and narration_wav.is_file():
        delay_ms = max(0, int(round(float(lead_in_sec) * 1000)))
        base_inputs = ["-i", str(video_path), "-i", str(narration_wav)]
        dur_pad = f"apad=whole_dur={vid_dur:.3f},atrim=0:{vid_dur:.3f}" if (vid_dur and vid_dur > 0) else "apad"
        if vid_has_audio:
            pre_fc = (
                f"[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                f"{dur_pad},volume={ambience_gain_db}dB[amb];"
                f"[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                f"adelay={delay_ms}|{delay_ms},{dur_pad},asplit=2[nar_sc][nar_mix];"
                f"[amb][nar_sc]sidechaincompress=threshold={duck_threshold}:ratio={duck_ratio}:"
                f"attack={duck_attack_ms}:release={duck_release_ms}:makeup=1[amb_duck];"
                f"[amb_duck][nar_mix]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[pre]"
            )
        else:
            pre_fc = (
                f"[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                f"adelay={delay_ms}|{delay_ms},{dur_pad}[pre]"
            )
        stats = (
            _measure_two_pass_loudnorm(
                base_inputs,
                pre_fc,
                is_filter_complex=True,
                pre_label="pre",
                duration_limit_sec=vid_dur,
                target_lufs=target_lufs,
                target_tp=target_tp,
                target_lra=target_lra,
            )
            if two_pass_loudnorm
            else {}
        )
        loudnorm = _build_loudnorm_filter(stats, target_lufs, target_tp, target_lra)
        cmd = [
            str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error", "-y",
            *base_inputs,
            "-filter_complex", f"{pre_fc};[pre]{loudnorm}[aout]",
            "-map", "0:v:0", "-map", "[aout]",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            "-shortest",
            "-movflags", "+faststart",
            str(output_path),
        ]
    else:
        if vid_has_audio:
            space_key = str(acoustic_space or "none").strip().lower()
            preset = ACOUSTIC_SPACE_PRESETS.get(space_key, ACOUSTIC_SPACE_PRESETS["none"])
            dlg_chain = ["aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"]
            if preset.get("eq"):
                dlg_chain.append(str(preset["eq"]))
            if preset.get("reverb"):
                dlg_chain.append(str(preset["reverb"]))
            bed_db = ambience_bed_db if ambience_bed_db is not None else preset.get("amb_db")
            use_bed = bool(
                space_key != "none"
                and bed_db is not None
                and ambience_bed_clip
                and ambience_bed_clip.is_file()
                and has_audio_stream(ambience_bed_clip)
            )
            if use_bed:
                base_inputs = ["-i", str(video_path), "-i", str(ambience_bed_clip)]
                pre_fc = (
                    f"[0:a]{','.join(dlg_chain)}[dlg];"
                    f"[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                    f"lowpass=f=6500,volume={float(bed_db):.1f}dB,aloop=loop=-1:size=2000000000[bed];"
                    f"[dlg][bed]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[pre]"
                )
                stats = (
                    _measure_two_pass_loudnorm(
                        base_inputs,
                        pre_fc,
                        is_filter_complex=True,
                        pre_label="pre",
                        duration_limit_sec=vid_dur,
                        target_lufs=target_lufs,
                        target_tp=target_tp,
                        target_lra=target_lra,
                    )
                    if two_pass_loudnorm
                    else {}
                )
                loudnorm = _build_loudnorm_filter(stats, target_lufs, target_tp, target_lra)
                cmd = [
                    str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error", "-y",
                    *base_inputs,
                    "-filter_complex", f"{pre_fc};[pre]{loudnorm}[aout]",
                    "-map", "0:v:0", "-map", "[aout]",
                    "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                    "-shortest",
                    "-movflags", "+faststart",
                    str(output_path),
                ]
            else:
                pre_af = ",".join(dlg_chain)
                stats = (
                    _measure_two_pass_loudnorm(
                        ["-i", str(video_path)],
                        pre_af,
                        is_filter_complex=False,
                        duration_limit_sec=vid_dur,
                        target_lufs=target_lufs,
                        target_tp=target_tp,
                        target_lra=target_lra,
                    )
                    if two_pass_loudnorm
                    else {}
                )
                loudnorm = _build_loudnorm_filter(stats, target_lufs, target_tp, target_lra)
                dlg_chain.append(loudnorm)
                cmd = [
                    str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(video_path),
                    "-map", "0:v:0", "-map", "0:a:0",
                    "-c:v", "copy",
                    "-af", ",".join(dlg_chain),
                    "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                    "-movflags", "+faststart",
                    str(output_path),
                ]
        else:
            # Generate silent 48kHz stereo track so concat stays perfectly audio-synced
            cmd = [
                str(FFMPEG_EXE), "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(video_path),
                "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                "-shortest",
                "-movflags", "+faststart",
                str(output_path),
            ]

    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0 or not output_path.is_file():
        raise RuntimeError(f"FFmpeg dual-track audio mix failed for {video_path.name}:\n{res.stderr}")
    return output_path
