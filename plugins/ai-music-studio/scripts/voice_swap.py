#!/usr/bin/env python3
"""L4 Voice-Swap & Custom Timbre Pipeline for ai-music-studio:
UVR-MDX-NET-Voc_FT.onnx + Seed-VC (44.1kHz Singing) + VoxCPM2 48kHz VoiceDesign + FFmpeg Studio Glue.

Decouples melody/arrangement generation (YuE2) from vocal timbre identity:
  1. UVR-MDX-NET-Voc_FT.onnx (ONNX CUDA) cleanly splits song into Vocals + Instrumental
     (cached per source fingerprint with non-silence RMS guard).
  2. Dual pre-VC + post-VC RMVPE F0 + -20 dB RMS anti-bleed gate zeros instrumental intro/break bleed
     before Whisper/Seed-VC runs, preventing phantom sighs/breaths.
  3. Seed-VC 44.1kHz F0-conditioned Singing DiT (45 steps default) converts the isolated Vocals stem to
     ANY target reference voice (including VoxCPM2 48kHz VoiceDesign minted voices or studio cast in ComfyUI/input/),
     strictly preserving key/melody (auto_f0_adjust=False; shift 0 or +/-12 octave) and Mandarin lyrics clarity.
  4. Active-RMS loudness matching + FFmpeg studio vocal glue + optional surgical trim_start/trim_end
     + two-pass -14 LUFS FLAC/320k MP3 mastering.

Models are stored cleanly under ComfyUI/models/voice_swap/{bs_roformer,seed_vc}/.
"""

from __future__ import annotations

import gc
import hashlib
import importlib.util
import json
import math
import random
import shutil
import tempfile
from contextlib import contextmanager
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import librosa
import numpy as np
import soundfile as sf

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from audio_qa import master_audio, probe_audio_metadata  # noqa: E402
from music_config import (  # noqa: E402
    DEFAULT_HOST,
    DEFAULT_PORT,
    FFMPEG_EXE,
    INPUT_DIR,
    MODELS_DIR,
    SKILL_DIR,
    check_comfy_online,
    free_comfy_vram,
    resolve_user_path,
)

VOXCPM2_MODEL_DIR = MODELS_DIR / "voxcpm" / "VoxCPM2"
VOXCPM2_CACHE_DIR = MODELS_DIR / "voxcpm" / "_cache"
STUDIO_CAST_LIBRARY_DIR = INPUT_DIR / "studio_voice_cast"
VOICE_SWAP_MODELS_DIR = MODELS_DIR / "voice_swap"
BS_ROFORMER_DIR = VOICE_SWAP_MODELS_DIR / "bs_roformer"
SEED_VC_CACHE_DIR = VOICE_SWAP_MODELS_DIR / "seed_vc"

VENDOR_DIR = SKILL_DIR / "vendor"
AUDIO_SEP_DIR = VENDOR_DIR / "python-audio-separator"
SEED_VC_DIR = VENDOR_DIR / "seed-vc"

DEFAULT_ROFORMER_MODEL = "UVR-MDX-NET-Voc_FT.onnx"

VOCAL_REVERB_PRESETS: dict[str, str] = {
    "dry": "highpass=f=85,equalizer=f=3200:t=q:w=1.2:g=1.2,acompressor=threshold=-16dB:ratio=2.4:attack=12:release=120:makeup=1",
    "rock": (
        "highpass=f=85,equalizer=f=220:t=q:w=1.0:g=-1.2,equalizer=f=3200:t=q:w=1.2:g=1.6,"
        "acompressor=threshold=-16dB:ratio=2.5:attack=12:release=120:makeup=1.2,"
        "aecho=0.88:0.86:22|38:0.12|0.08"
    ),
    "epic": (
        "highpass=f=85,equalizer=f=3000:t=q:w=1.2:g=1.4,"
        "acompressor=threshold=-16dB:ratio=2.4:attack=12:release=130:makeup=1.2,"
        "aecho=0.85:0.84:35|65:0.18|0.12"
    ),
    "hall": (
        "highpass=f=85,equalizer=f=2800:t=q:w=1.2:g=1.0,"
        "acompressor=threshold=-17dB:ratio=2.2:attack=15:release=150:makeup=1.0,"
        "aecho=0.82:0.82:55|95:0.24|0.16"
    ),
}


def resolve_reference_voice(ref: str | Path, base_dir: Path | None = None) -> Path:
    """Resolve a target reference voice from explicit path or ComfyUI/input(/studio_voice_cast)."""
    raw = str(ref).strip()
    candidates = [
        resolve_user_path(raw, base_dir=base_dir),
        (INPUT_DIR / raw).resolve(),
        (INPUT_DIR / "studio_voice_cast" / raw).resolve(),
    ]
    for c in candidates:
        if c.is_file():
            return c
    # Fuzzy stem match inside ComfyUI/input/
    if INPUT_DIR.is_dir():
        low = raw.lower()
        for p in sorted(INPUT_DIR.rglob("*")):
            if p.is_file() and p.suffix.lower() in {".wav", ".flac", ".mp3", ".m4a"}:
                if p.name.lower() == low or p.stem.lower() == low:
                    return p.resolve()
    raise FileNotFoundError(
        f"Reference voice audio not found: '{raw}'. "
        f"Provide a valid file path or a filename in {INPUT_DIR}."
    )


def list_available_voices() -> list[Path]:
    """List reusable reference voices in ComfyUI/input/ (shared studio cast & demos)."""
    if not INPUT_DIR.is_dir():
        return []
    found: list[Path] = []
    for p in sorted(INPUT_DIR.rglob("*")):
        if p.is_file() and p.suffix.lower() in {".wav", ".flac", ".mp3"}:
            if STUDIO_CAST_LIBRARY_DIR in p.parents or any(k in p.name.lower() for k in ("voice", "ref", "singer", "cast", "vocal")):
                found.append(p)
    return found


def validate_voxcpm2_models() -> Path:
    """Read-only preflight: no model import, download or cache creation."""
    root = VOXCPM2_MODEL_DIR.resolve()
    if not (root / "config.json").is_file() or not any(
        f.is_file() for suffix in ("*.safetensors", "*.pth", "*.pt") for f in root.glob(suffix)
    ):
        raise FileNotFoundError(f"Missing local OpenBMB/VoxCPM2 config or weights: {root}")
    if importlib.util.find_spec("voxcpm") is None:
        raise RuntimeError("Install voxcpm >= 2.0 in the embedded Python environment.")
    return root


def check_l4_status() -> dict[str, Any]:
    try:
        validate_voxcpm2_models()
        vox_ready = True
    except (FileNotFoundError, RuntimeError):
        vox_ready = False
    return {
        "audio_separator_vendor": AUDIO_SEP_DIR.is_dir(),
        "seed_vc_vendor": SEED_VC_DIR.is_dir(),
        "separator_model": DEFAULT_ROFORMER_MODEL,
        "bs_roformer_dir": str(BS_ROFORMER_DIR),
        "bs_roformer_cached": (BS_ROFORMER_DIR / DEFAULT_ROFORMER_MODEL).is_file(),
        "seed_vc_cache_dir": str(SEED_VC_CACHE_DIR),
        "seed_vc_cached": any(SEED_VC_CACHE_DIR.rglob("*.pth")),
        "voxcpm2_ready": vox_ready,
        "available_studio_voices": [p.name for p in list_available_voices()],
    }


def _load_voxcpm2_model(host: str, port: int):
    model_dir = validate_voxcpm2_models()
    cache = VOXCPM2_CACHE_DIR.resolve()
    cache.mkdir(parents=True, exist_ok=True)
    os.environ.update(HF_HOME=str(cache / "hf"), HF_HUB_CACHE=str(cache / "hf" / "hub"),
                      HUGGINGFACE_HUB_CACHE=str(cache / "hf" / "hub"), MODELSCOPE_CACHE=str(cache / "modelscope"))
    if check_comfy_online(host, port):
        try:
            free_comfy_vram(host, port)  # only /free; keep the service online
        except Exception as exc:
            print(f"[VoxCPM2] /free skipped: {exc}", flush=True)
    from voxcpm import VoxCPM

    model = VoxCPM(voxcpm_model_path=str(model_dir), zipenhancer_model_path=None,
                   enable_denoiser=False, optimize=False, device="cuda")
    return model, int(model.tts_model.sample_rate)


def _unload_voxcpm2_model(model: Any) -> None:
    import torch

    # The caller still owns the wrapper during this call. Drop its large engine first.
    if hasattr(model, "tts_model"):
        del model.tts_model
    del model
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
        torch.cuda.ipc_collect()


def _seed_voxcpm2(seed: int) -> None:
    import torch

    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


_SINGER_PROMPT_BLOCK = re.compile(r"不要|禁止|不是|非[\u4e00-\u9fff]{1,6}腔|无[\u4e00-\u9fff]{1,4}腔|避免|切忌|轻叹|叹气|喘息|抽气|哽咽|气声")
_DEFAULT_AUDITION_TEXT = "晚风慢慢越过海湾，我把月光留在胸膛。山那边啊，谁在呼唤？让这一声从低处升起，悠悠落回你的远方。"
_SINGER_TAKES = (("A", "沉厚稳重", "胸腔共鸣厚实，尾音沉稳"), ("B", "质感锋芒", "颗粒鲜明，咬字有棱角"),
                 ("C", "松弛自然", "口语松弛，共鸣舒展"))


def singer_file_stem(label: str) -> str:
    return re.sub(r"[^\w-]+", "_", str(label)).strip("_")[:96] or "Singer"


def _register(f0: float | None) -> tuple[str, str]:
    if f0 is None:
        return "未检出稳定基频", ""
    if f0 < 145:
        return "低沉男中低音", "deep bass-baritone vocal"
    if f0 < 185:
        return "温暖男中高音", "warm baritone-tenor vocal"
    if f0 <= 235:
        return "醇厚女中音", "rich mezzo-soprano vocal"
    return "清亮女高音", "bright soprano vocal"


def probe_voice_profile(wav_path: Path) -> dict:
    """Estimate register, not singer identity. Decode up to 90s in mono; report full duration."""
    duration = probe_audio_metadata(wav_path)["duration_sec"]
    proc = subprocess.run([str(FFMPEG_EXE), "-v", "error", "-nostdin", "-i", str(wav_path), "-map", "0:a:0",
                           "-t", "90", "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1"],
                          capture_output=True, timeout=120)
    if proc.returncode or not proc.stdout:
        raise ValueError(f"Cannot decode singer reference {wav_path}: {proc.stderr.decode(errors='replace')[:300]}")
    y = np.frombuffer(proc.stdout, dtype="<f4").copy()
    f0_hz, centroid, score = None, None, 0.0
    if y.size >= 2048 and np.max(np.abs(y)) > 1e-4:
        pitch, voiced, _ = librosa.pyin(y, fmin=55, fmax=900, sr=16000)
        rms = librosa.feature.rms(y=y)[0]
        active = rms > max(1e-4, rms.max() * 0.015)
        valid = voiced & np.isfinite(pitch) & active
        if np.count_nonzero(valid) >= 5:
            f0_hz = round(float(np.median(pitch[valid])), 1)
            bright = librosa.feature.spectral_centroid(y=y, sr=16000)[0]
            centroid = round(float(np.median(bright[valid])), 1)
            # Recording quality indicator: voiced coverage of active frames, discounted for clipping.
            score = round(100 * float(valid.sum() / active.sum()) * (1 - float((np.abs(y) >= 0.999).mean())), 1)
    register, english = _register(f0_hz)
    return dict(f0_median_hz=f0_hz, centroid_hz=centroid, duration_sec=duration, score=score,
                register_hint=register, english_vocal_hint=english)


def recommend_vc_shift(source_f0_hz, target_f0_hz) -> int:
    try:
        source, target = float(source_f0_hz), float(target_f0_hz)
    except (TypeError, ValueError, OverflowError):
        return 0
    if not all(math.isfinite(v) and v > 0 for v in (source, target)):
        return 0
    delta = 12 * (math.log2(target) - math.log2(source))
    if abs(delta) < 6.5 and not math.isclose(abs(delta), 6.5, rel_tol=0, abs_tol=1e-12):
        return 0
    return 12 if delta > 0 else -12


def design_singer_auditions_voxcpm2(*, instruct: str, voice_name: str, project_id: str, out_dir: Path,
                                    sample_text: str = "", num_takes: int = 3, seed: int | None = None,
                                    host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> dict:
    instr = instruct.strip().translate(str.maketrans("()（）", "，，，，")).strip("， ")
    text = sample_text.strip() or _DEFAULT_AUDITION_TEXT
    hit = _SINGER_PROMPT_BLOCK.search(instr + "\n" + text)
    if not instr or hit:
        raise ValueError(f"试音需纯正向声学描述，不含否定或副语言词：{hit.group() if hit else '描述为空'}")
    if num_takes not in (1, 2, 3):
        raise ValueError("audition takes must be 1, 2 or 3")
    clean_name = singer_file_stem(voice_name)
    base_seed = (random.SystemRandom().randrange(2**31) if seed is None else seed) & 0x7fffffff
    pool = (Path(out_dir) / "auditions").resolve()
    pool.mkdir(parents=True, exist_ok=True)
    takes = []
    with tempfile.TemporaryDirectory(dir=pool) as tmp:
        model, sr = _load_voxcpm2_model(host, port)
        try:
            if sr != 48000:
                raise RuntimeError(f"Expected native VoxCPM2 48kHz, got {sr}Hz")
            for i, (code, label, modifier) in enumerate(_SINGER_TAKES[:num_takes]):
                use_seed = (base_seed + i) & 0x7fffffff
                _seed_voxcpm2(use_seed)
                style = f"{instr}，{modifier}"
                print(f"[VoxCPM2 {i + 1}/{num_takes}] Take {code} · {label} ({use_seed})", flush=True)
                y = np.asarray(model.generate(text=f"({style}){text}", cfg_value=2.2, inference_timesteps=15),
                               dtype=np.float32).squeeze()
                if y.ndim != 1 or not y.size or not np.isfinite(y).all() or np.max(np.abs(y)) < 1e-5:
                    raise ValueError(f"Take {code}: empty, silent or invalid VoxCPM2 audio")
                _, (lo, hi) = librosa.effects.trim(y, top_db=42, frame_length=1024, hop_length=240)
                y = y[max(0, lo - int(.080 * sr)):min(len(y), hi + int(.300 * sr))]
                wav = pool / f"{clean_name}_take{code}.wav"
                staged = Path(tmp) / wav.name
                sf.write(staged, y, sr, subtype="PCM_24")
                takes.append(dict(take=code, label=label, seed=use_seed, instruct_used=style,
                                  wav_path=str(wav), **probe_voice_profile(staged)))
        finally:
            _unload_voxcpm2_model(model)
        # Publish only after the entire requested pool passed generation and analysis.
        for take in takes:
            dst = Path(take["wav_path"])
            (Path(tmp) / dst.name).replace(dst)
    return dict(engine="VoxCPM2 48kHz VoiceDesign", project_id=project_id, voice_name=clean_name,
                instruct=instr, sample_text=text, seed=base_seed, num_takes=num_takes, takes=takes, skipped=False)


def materialize_voice_wav(source: Path, destination: Path) -> Path:
    """Preserve WAV masters bit-for-bit; decode other shelf formats to genuine PCM WAV."""
    source, destination = source.resolve(strict=True), destination.resolve()
    if source == destination:
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        staged = Path(tmp) / "voice.wav"
        if source.suffix.lower() == ".wav" and sf.info(source).format in ("WAV", "WAVEX", "RF64"):
            shutil.copyfile(source, staged)
        else:
            subprocess.run([str(FFMPEG_EXE), "-v", "error", "-nostdin", "-i", str(source), "-map", "0:a:0",
                            "-ac", "1", "-ar", "48000", "-c:a", "pcm_s24le", str(staged)], check=True, timeout=300)
        staged.replace(destination)
    return destination


def archive_singer_to_cast_library(wav_path: Path, label: str, metadata: dict | None = None) -> dict:
    """Film-compatible Cast_ WAV plus per-voice sidecar; never replace a different cast master."""
    root = STUDIO_CAST_LIBRARY_DIR
    root.mkdir(parents=True, exist_ok=True)
    stem = "Cast_" + singer_file_stem(label)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        src = materialize_voice_wav(Path(wav_path), Path(tmp) / "cast.wav")
        with src.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        dst = root / (stem + ".wav")
        # Existing Film assets may not have a sidecar; disambiguate rather than taking ownership.
        i = 0
        while dst.exists() or dst.with_suffix(".json").exists():
            if dst.is_file() and dst.with_suffix(".json").is_file():
                with dst.open("rb") as f:
                    if hashlib.file_digest(f, "sha256").hexdigest() == digest:
                        break
            i += 1
            dst = root / f"{stem}_{digest[:10]}{'' if i == 1 else '_' + str(i)}.wav"
        sidecar = dst.with_suffix(".json")
        record = {**(metadata or {}), "cast_id": dst.stem[5:], "label": label, "role": "singer",
                  "wav_path": str(dst), "metadata_path": str(sidecar), "sha256": digest}
        staged_json = Path(tmp) / "record.json"
        staged_json.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if not dst.exists():
            src.rename(dst)
        staged_json.replace(sidecar)
    return record


def _file_fingerprint(path: Path, model_filename: str = "") -> str:
    st = path.stat()
    key = f"{path.name}|{st.st_size}|{int(st.st_mtime)}|{model_filename}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]


def separate_vocals_bs_roformer(
    source_audio: Path,
    stems_root: Path,
    model_filename: str = DEFAULT_ROFORMER_MODEL,
    force: bool = False,
) -> tuple[Path, Path]:
    """Split source song into (vocals_wav, instrumental_wav) via audio-separator, cached by fingerprint."""
    import torch

    if not AUDIO_SEP_DIR.is_dir():
        raise RuntimeError(f"python-audio-separator vendor directory missing: {AUDIO_SEP_DIR}")

    BS_ROFORMER_DIR.mkdir(parents=True, exist_ok=True)
    cache_dir = stems_root / f"{source_audio.stem}_{_file_fingerprint(source_audio, model_filename)}"
    cache_dir.mkdir(parents=True, exist_ok=True)
    vocals_dst = cache_dir / "vocals.wav"
    inst_dst = cache_dir / "instrumental.wav"

    if not force and vocals_dst.is_file() and inst_dst.is_file():
        v_check, _ = sf.read(str(vocals_dst), stop=44100 * 30)
        if float(np.sqrt(np.mean(v_check ** 2))) > 5e-4:
            print(f"[L4-Sep] Reusing cached stems: {cache_dir}", flush=True)
            return vocals_dst, inst_dst
        print("[L4-Sep] Cached vocals stem appears silent — re-separating...", flush=True)

    if str(AUDIO_SEP_DIR) not in sys.path:
        sys.path.insert(0, str(AUDIO_SEP_DIR))

    from audio_separator.separator import Separator  # noqa: E402

    # Vendored source import has no dist-info metadata; provide a safe version fallback.
    _orig_get_dist = Separator.get_package_distribution

    def _safe_get_dist(self, package_name):
        dist = _orig_get_dist(self, package_name)
        if dist is None:
            return type("_VendoredDist", (), {"version": "vendored"})()
        return dist

    Separator.get_package_distribution = _safe_get_dist

    print(f"[L4-Sep] Separating vocals with {model_filename}...", flush=True)
    t0 = time.time()
    sep = Separator(
        log_level=logging.WARNING,
        model_file_dir=str(BS_ROFORMER_DIR),
        output_dir=str(cache_dir),
        output_format="WAV",
        normalization_threshold=0.98,
        sample_rate=44100,
        use_soundfile=True,
        use_autocast=False,
    )
    sep.load_model(model_filename=model_filename)
    raw_outputs = sep.separate(str(source_audio))

    vocals_raw: Path | None = None
    inst_raw: Path | None = None
    for out_item in raw_outputs:
        p = Path(out_item)
        if not p.is_absolute():
            p = cache_dir / p
        low = p.name.lower()
        if "(vocals)" in low or "vocal" in low:
            vocals_raw = p
        elif "(instrumental)" in low or "instrumental" in low or "no_vocals" in low:
            inst_raw = p

    if vocals_raw is None or inst_raw is None or not vocals_raw.is_file() or not inst_raw.is_file():
        raise RuntimeError(f"BS-RoFormer did not produce both vocals and instrumental stems: {raw_outputs}")

    # Rename into deterministic cached paths
    if vocals_dst.exists():
        vocals_dst.unlink()
    if inst_dst.exists():
        inst_dst.unlink()
    vocals_raw.replace(vocals_dst)
    inst_raw.replace(inst_dst)

    # Guard against silent vocal extraction bugs
    v_full, _ = sf.read(str(vocals_dst))
    v_rms = float(np.sqrt(np.mean(v_full ** 2)))
    if v_rms < 5e-4:
        raise RuntimeError(
            f"Vocal separation produced a near-silent vocals stem (rms={v_rms:.6f}) with model '{model_filename}'."
        )

    # Release VRAM before Seed-VC loads
    del sep
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    print(f"[L4-Sep] Done in {time.time() - t0:.1f}s (vocals rms={v_rms:.4f}) -> {vocals_dst.name}, {inst_dst.name}", flush=True)
    return vocals_dst, inst_dst


def _crossfade(chunk1: np.ndarray, chunk2: np.ndarray, overlap: int) -> np.ndarray:
    fade_out = np.cos(np.linspace(0.0, np.pi / 2.0, overlap)) ** 2
    fade_in = np.cos(np.linspace(np.pi / 2.0, 0.0, overlap)) ** 2
    out = chunk2.copy()
    n = min(len(out), overlap, len(chunk1))
    out[:n] = out[:n] * fade_in[:n] + chunk1[-n:] * fade_out[:n]
    return out


def _stabilize_singing_f0(f0_np: np.ndarray) -> np.ndarray:
    """Repair short detector dropouts/spikes without carrying notes across a breath."""
    from scipy.ndimage import gaussian_filter1d, median_filter

    out = np.array(f0_np, dtype=np.float32, copy=True)
    voiced = np.isfinite(out) & (out > 1.0)
    log_f0 = np.zeros_like(out)
    np.log(out, out=log_f0, where=voiced)
    idx = np.flatnonzero(voiced)
    for k in np.flatnonzero((np.diff(idx) >= 2) & (np.diff(idx) <= 3)):
        left, right = idx[k:k + 2]
        log_f0[left:right + 1] = np.linspace(log_f0[left], log_f0[right], right - left + 1)
        voiced[left:right + 1] = True
    bounds = np.flatnonzero(np.diff(np.r_[False, voiced, False]))
    for start, stop in bounds.reshape(-1, 2):
        if stop - start >= 5:
            med = median_filter(log_f0[start:stop], size=5, mode="nearest")
            log_f0[start:stop] = gaussian_filter1d(med, sigma=1.0, mode="nearest")
    out[voiced] = np.exp(log_f0[voiced])
    return out


def _prepare_reference_audio(ref_np: np.ndarray, sr: int, max_sec: float = 10.0) -> np.ndarray:
    """Pack non-silent reference phrases into the prompt, softening joins."""
    limit = max(0, int(sr * max_sec))
    if len(ref_np) <= sr * 2 or not limit:
        return ref_np[:limit]
    intervals = librosa.effects.split(ref_np, top_db=28, frame_length=1024, hop_length=256)
    if not len(intervals):
        return ref_np[:limit]
    pad = int(0.02 * sr)
    merged = []
    for start, end in intervals:
        start, end = max(0, int(start) - pad), min(len(ref_np), int(end) + pad)
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    chunks = []
    length = 0
    for start, end in merged:
        chunk = ref_np[start:end]
        overlap = min(pad, len(chunks[-1]) // 2, len(chunk) // 2) if chunks else 0
        if overlap:
            chunk = _crossfade(chunks[-1], chunk, overlap)
            chunks[-1] = chunks[-1][:-overlap]
        chunks.append(chunk)
        length += len(chunk) - overlap
        if length >= limit + pad:
            break
    return np.concatenate(chunks)[:limit]


def _build_vocal_activity_mask(
    orig_mono: np.ndarray,
    sr: int,
    f0_alt_np: np.ndarray | None = None,
    threshold_db: float = -32.0,
    min_active_sec: float = 0.10,
    attack_sec: float = 0.18,
    release_sec: float = 0.45,
) -> np.ndarray:
    """Suppress bleed after synthesis; leave room around voiced regions for consonants and tails."""
    n = len(orig_mono)
    hop = 512
    frame = 2048
    rms = librosa.feature.rms(y=orig_mono, frame_length=frame, hop_length=hop, center=True)[0]
    if len(rms) == 0:
        return np.ones(n, dtype=np.float32)

    ref_peak = float(np.percentile(rms, 99.5))
    thresh = max(ref_peak * (10.0 ** (threshold_db / 20.0)), 1e-3)
    rms_active = rms >= thresh

    if f0_alt_np is not None and len(f0_alt_np) > 0:
        f0_voiced = (np.asarray(f0_alt_np, dtype=np.float32) > 1.0).astype(np.float32)
        f0_on_rms = np.interp(
            np.linspace(0, len(f0_voiced) - 1, num=len(rms)),
            np.arange(len(f0_voiced)),
            f0_voiced,
        )
        # Allow a narrow +-220ms collar around voiced pitch so unvoiced initial/final consonants stay intact
        collar = max(1, int(round(0.22 * sr / hop)))
        kernel = np.ones(2 * collar + 1, dtype=np.float32)
        f0_near = np.convolve((f0_on_rms > 0.25).astype(np.float32), kernel, mode="same") > 0.5
        active_bool = rms_active & f0_near
    else:
        active_bool = rms_active

    # Remove isolated sub-80ms micro-blips (e.g., snare/cymbal transients)
    min_frames = max(1, int(round(min_active_sec * sr / hop)))
    cleaned = np.zeros(len(active_bool), dtype=np.float32)
    i = 0
    L = len(active_bool)
    while i < L:
        if active_bool[i]:
            j = i
            while j < L and active_bool[j]:
                j += 1
            if (j - i) >= min_frames:
                cleaned[i:j] = 1.0
            i = j
        else:
            i += 1

    # Smooth lookahead attack & release envelope
    atk_frames = max(1, int(round(attack_sec * sr / hop)))
    rel_frames = max(1, int(round(release_sec * sr / hop)))
    env = np.zeros_like(cleaned)
    cur = 0.0
    rel_decay = 1.0 / rel_frames
    for idx in range(L):
        cur = 1.0 if cleaned[idx] > 0.5 else max(0.0, cur - rel_decay)
        env[idx] = cur

    cur = 0.0
    atk_decay = 1.0 / atk_frames
    for idx in range(L - 1, -1, -1):
        cur = 1.0 if cleaned[idx] > 0.5 else max(0.0, cur - atk_decay)
        if cur > env[idx]:
            env[idx] = cur

    # Cosine-smooth transitions for click-free gating
    env = 0.5 * (1.0 - np.cos(np.pi * np.clip(env, 0.0, 1.0)))
    x_frames = np.linspace(0, n - 1, num=L)
    return np.interp(np.arange(n), x_frames, env).astype(np.float32)


def _match_active_rms(orig_mono: np.ndarray, conv_mono: np.ndarray, gain_db: float = 0.0) -> np.ndarray:
    """Match converted vocal's active-speech RMS to original vocal stem (+ optional user gain)."""
    n = min(len(orig_mono), len(conv_mono))
    orig = orig_mono[:n]
    conv = conv_mono[:n]
    hop = 512
    rms_o = librosa.feature.rms(y=orig, frame_length=2048, hop_length=hop)[0]
    rms_c = librosa.feature.rms(y=conv, frame_length=2048, hop_length=hop)[0]
    if len(rms_o) == 0 or len(rms_c) == 0:
        return conv
    p_o = float(np.percentile(rms_o, 80))
    active = rms_o >= max(p_o * 0.2, 1e-4)
    if np.sum(active) < 10:
        active = np.ones_like(rms_o, dtype=bool)
    ref_rms = float(np.sqrt(np.mean(rms_o[active] ** 2)))
    cur_rms = float(np.sqrt(np.mean(rms_c[active[: len(rms_c)]] ** 2)))
    if cur_rms < 1e-6:
        return conv
    scale = (ref_rms / cur_rms) * (10.0 ** (gain_db / 20.0))
    # Cap extreme gain jumps
    scale = float(np.clip(scale, 0.25, 4.0))
    out = conv * scale
    peak = float(np.max(np.abs(out)))
    if peak > 0.96:
        out = out * (0.96 / peak)
    return out


@contextmanager
def _vc_no_grad():
    import torch
    with torch.no_grad():
        yield


@_vc_no_grad()
def convert_singing_seed_vc(
    vocals_wav: Path,
    target_voice_wav: Path,
    out_wav: Path,
    *,
    diffusion_steps: int = 45,
    inference_cfg_rate: float = 0.55,
    semi_tone_shift: int = 0,
    auto_f0_adjust: bool = False,
    fp16: bool = True,
    vocal_gain_db: float = 0.5,
) -> Path:
    """Convert singing vocal timbre using Seed-VC 44.1kHz F0-conditioned singing DiT."""
    import torch
    import torchaudio
    import yaml

    if not SEED_VC_DIR.is_dir():
        raise RuntimeError(f"Seed-VC vendor directory missing: {SEED_VC_DIR}")

    SEED_VC_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    os.environ["HF_HUB_CACHE"] = str(SEED_VC_CACHE_DIR)
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(SEED_VC_CACHE_DIR)

    if str(SEED_VC_DIR) not in sys.path:
        sys.path.insert(0, str(SEED_VC_DIR))

    from huggingface_hub import hf_hub_download  # noqa: E402
    from modules.audio import mel_spectrogram  # noqa: E402
    from modules.bigvgan import bigvgan  # noqa: E402
    from modules.campplus.DTDNN import CAMPPlus  # noqa: E402
    from modules.commons import build_model, load_checkpoint, recursive_munch  # noqa: E402
    from modules.rmvpe import RMVPE  # noqa: E402
    from transformers import AutoFeatureExtractor, WhisperModel  # noqa: E402

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(
        f"[L4-VC] Loading Seed-VC 44k Singing DiT on {device} "
        f"(steps={diffusion_steps}, cfg={inference_cfg_rate}, shift={semi_tone_shift:+d} st)...",
        flush=True,
    )
    t0 = time.time()

    cache_str = str(SEED_VC_CACHE_DIR)
    dit_ckpt = hf_hub_download(
        repo_id="Plachta/Seed-VC",
        filename="DiT_seed_v2_uvit_whisper_base_f0_44k_bigvgan_pruned_ft_ema_v2.pth",
        cache_dir=cache_str,
    )
    dit_cfg_path = hf_hub_download(
        repo_id="Plachta/Seed-VC",
        filename="config_dit_mel_seed_uvit_whisper_base_f0_44k.yml",
        cache_dir=cache_str,
    )
    rmvpe_ckpt = hf_hub_download(
        repo_id="lj1995/VoiceConversionWebUI",
        filename="rmvpe.pt",
        cache_dir=cache_str,
    )
    campplus_ckpt = hf_hub_download(
        repo_id="funasr/campplus",
        filename="campplus_cn_common.bin",
        cache_dir=cache_str,
    )

    config = yaml.safe_load(open(dit_cfg_path, "r", encoding="utf-8"))
    model_params = recursive_munch(config["model_params"])
    model_params.dit_type = "DiT"
    sr = int(config["preprocess_params"]["sr"])
    hop_length = int(config["preprocess_params"]["spect_params"]["hop_length"])

    model = build_model(model_params, stage="DiT")
    model, _, _, _ = load_checkpoint(
        model, None, dit_ckpt, load_only_params=True, ignore_modules=[], is_distributed=False
    )
    for k in model:
        model[k].eval().to(device)
    model.cfm.estimator.setup_caches(max_batch_size=1, max_seq_length=8192)

    f0_extractor = RMVPE(rmvpe_ckpt, is_half=False, device=device)

    campplus_model = CAMPPlus(feat_dim=80, embedding_size=192)
    campplus_model.load_state_dict(torch.load(campplus_ckpt, map_location="cpu"))
    campplus_model.eval().to(device)

    bigvgan_name = model_params.vocoder.name
    vocoder_fn = bigvgan.BigVGAN.from_pretrained(bigvgan_name, use_cuda_kernel=False, cache_dir=cache_str)
    vocoder_fn.remove_weight_norm()
    vocoder_fn = vocoder_fn.eval().to(device)

    whisper_name = model_params.speech_tokenizer.name
    whisper_model = WhisperModel.from_pretrained(
        whisper_name, torch_dtype=torch.float16, cache_dir=cache_str
    ).to(device)
    del whisper_model.decoder
    whisper_fe = AutoFeatureExtractor.from_pretrained(whisper_name, cache_dir=cache_str)

    def semantic_fn(waves_16k: torch.Tensor) -> torch.Tensor:
        ori_inputs = whisper_fe(
            [waves_16k.squeeze(0).cpu().numpy()], return_tensors="pt", return_attention_mask=True
        )
        ori_input_features = whisper_model._mask_input_features(
            ori_inputs.input_features, attention_mask=ori_inputs.attention_mask
        ).to(device)
        ori_outputs = whisper_model.encoder(
            ori_input_features.to(whisper_model.encoder.dtype),
            head_mask=None,
            output_attentions=False,
            output_hidden_states=False,
            return_dict=True,
        )
        s_ori = ori_outputs.last_hidden_state.to(torch.float32)
        return s_ori[:, : waves_16k.size(-1) // 320 + 1]

    mel_fn_args = {
        "n_fft": config["preprocess_params"]["spect_params"]["n_fft"],
        "win_size": config["preprocess_params"]["spect_params"]["win_length"],
        "hop_size": hop_length,
        "num_mels": config["preprocess_params"]["spect_params"]["n_mels"],
        "sampling_rate": sr,
        "fmin": config["preprocess_params"]["spect_params"].get("fmin", 0),
        "fmax": None if str(config["preprocess_params"]["spect_params"].get("fmax", "None")) == "None" else 8000,
        "center": False,
    }
    to_mel = lambda x: mel_spectrogram(x, **mel_fn_args)

    print(f"[L4-VC] Models loaded in {time.time() - t0:.1f}s. Converting singing track...", flush=True)
    t_vc = time.time()

    source_np, _ = librosa.load(str(vocals_wav), sr=sr, mono=True)
    ref_np, _ = librosa.load(str(target_voice_wav), sr=sr, mono=True)
    ref_np = _prepare_reference_audio(ref_np, sr, max_sec=10.0)

    source_raw_t = torch.tensor(source_np).unsqueeze(0).float().to(device)
    ref_t = torch.tensor(ref_np).unsqueeze(0).float().to(device)

    # Both encoders need continuous phrase context. Gate only the synthesized waveform.
    waves_16k_raw = torchaudio.functional.resample(source_raw_t, sr, 16000)
    f0_raw_np = f0_extractor.infer_from_audio(waves_16k_raw[0], thred=0.03)
    activity_mask = _build_vocal_activity_mask(source_np, sr=sr, f0_alt_np=f0_raw_np)
    gated_ratio = float(np.mean(activity_mask < 0.01)) * 100.0
    print(f"[L4-VC] Dual F0+RMS anti-bleed gate active (silenced {gated_ratio:.1f}% non-vocal intro/breaks).", flush=True)

    if waves_16k_raw.size(-1) <= 16000 * 30:
        s_alt = semantic_fn(waves_16k_raw)
    else:
        overlap_sec = 5
        chunks_s = []
        buf = None
        pos = 0
        total_16k = waves_16k_raw.size(-1)
        while pos < total_16k:
            if buf is None:
                chunk = waves_16k_raw[:, pos : pos + 16000 * 30]
            else:
                chunk = torch.cat([buf, waves_16k_raw[:, pos : pos + 16000 * (30 - overlap_sec)]], dim=-1)
            s_chunk = semantic_fn(chunk)
            if pos == 0:
                chunks_s.append(s_chunk)
            else:
                chunks_s.append(s_chunk[:, 50 * overlap_sec :])
            buf = chunk[:, -16000 * overlap_sec :]
            pos += 30 * 16000 if pos == 0 else chunk.size(-1) - 16000 * overlap_sec
        s_alt = torch.cat(chunks_s, dim=1)

    ref_16k = torchaudio.functional.resample(ref_t, sr, 16000)
    s_ori = semantic_fn(ref_16k)

    mel_src = to_mel(source_raw_t)
    mel_ref = to_mel(ref_t)
    target_lengths = torch.LongTensor([int(mel_src.size(2))]).to(device)
    target2_lengths = torch.LongTensor([int(mel_ref.size(2))]).to(device)

    feat2 = torchaudio.compliance.kaldi.fbank(
        ref_16k, num_mel_bins=80, dither=0, sample_frequency=16000
    )
    feat2 = feat2 - feat2.mean(dim=0, keepdim=True)
    style2 = campplus_model(feat2.unsqueeze(0))

    f0_ori_np = f0_extractor.infer_from_audio(ref_16k[0], thred=0.03)
    f0_alt_np = _stabilize_singing_f0(f0_raw_np)
    f0_ori = torch.from_numpy(f0_ori_np).to(device)[None]
    f0_alt = torch.from_numpy(f0_alt_np).to(device)[None]

    voiced_ori = f0_ori[f0_ori > 1]
    voiced_alt = f0_alt[f0_alt > 1]
    log_f0_alt = torch.log(f0_alt + 1e-5)
    shifted_log_f0 = log_f0_alt.clone()
    if auto_f0_adjust and len(voiced_ori) > 0 and len(voiced_alt) > 0:
        med_ori = torch.median(torch.log(voiced_ori + 1e-5))
        med_alt = torch.median(torch.log(voiced_alt + 1e-5))
        shifted_log_f0[f0_alt > 1] = log_f0_alt[f0_alt > 1] - med_alt + med_ori
    shifted_f0 = torch.exp(shifted_log_f0)
    if semi_tone_shift != 0:
        factor = 2.0 ** (semi_tone_shift / 12.0)
        shifted_f0[f0_alt > 1] = shifted_f0[f0_alt > 1] * factor

    cond, _, _, _, _ = model.length_regulator(s_alt, ylens=target_lengths, n_quantizers=3, f0=shifted_f0)
    prompt_cond, _, _, _, _ = model.length_regulator(s_ori, ylens=target2_lengths, n_quantizers=3, f0=f0_ori)

    max_context_window = sr // hop_length * 30
    overlap_frame_len = 16
    overlap_wave_len = overlap_frame_len * hop_length
    max_source_window = max(64, max_context_window - mel_ref.size(2))

    processed_frames = 0
    generated_chunks: list[np.ndarray] = []
    previous_chunk: torch.Tensor | None = None
    total_frames = cond.size(1)
    chunk_idx = 0

    while processed_frames < total_frames:
        chunk_idx += 1
        chunk_cond = cond[:, processed_frames : processed_frames + max_source_window]
        is_last = processed_frames + max_source_window >= total_frames
        cat_cond = torch.cat([prompt_cond, chunk_cond], dim=1)
        with torch.autocast(device_type=device.type, dtype=torch.float16 if fp16 else torch.float32):
            vc_target = model.cfm.inference(
                cat_cond,
                torch.LongTensor([cat_cond.size(1)]).to(device),
                mel_ref,
                style2,
                None,
                diffusion_steps,
                inference_cfg_rate=inference_cfg_rate,
            )
            vc_target = vc_target[:, :, mel_ref.size(-1) :]
        vc_wave = vocoder_fn(vc_target.float()).squeeze()
        if vc_wave.ndim == 1:
            vc_wave = vc_wave[None, :]

        if processed_frames == 0:
            if is_last:
                generated_chunks.append(vc_wave[0].cpu().numpy())
                break
            generated_chunks.append(vc_wave[0, :-overlap_wave_len].cpu().numpy())
            previous_chunk = vc_wave[0, -overlap_wave_len:]
            processed_frames += vc_target.size(2) - overlap_frame_len
        elif is_last:
            assert previous_chunk is not None
            generated_chunks.append(_crossfade(previous_chunk.cpu().numpy(), vc_wave[0].cpu().numpy(), overlap_wave_len))
            break
        else:
            assert previous_chunk is not None
            generated_chunks.append(
                _crossfade(previous_chunk.cpu().numpy(), vc_wave[0, :-overlap_wave_len].cpu().numpy(), overlap_wave_len)
            )
            previous_chunk = vc_wave[0, -overlap_wave_len:]
            processed_frames += vc_target.size(2) - overlap_frame_len

        pct = min(100, int(processed_frames * 100 / max(1, total_frames)))
        print(f"[L4-VC] Chunk {chunk_idx} done ({pct}%)", flush=True)

    conv_np = np.concatenate(generated_chunks).astype(np.float32)

    # Align exact sample length to source vocal stem
    if len(conv_np) < len(source_np):
        conv_np = np.pad(conv_np, (0, len(source_np) - len(conv_np)))
    else:
        conv_np = conv_np[: len(source_np)]

    # Re-apply strict dual F0+RMS mask post-vocoder so intro/breaks are 100% -inf dB clean, then match active RMS
    conv_np = (conv_np * activity_mask[: len(conv_np)]).astype(np.float32)
    conv_np = _match_active_rms(source_np, conv_np, gain_db=vocal_gain_db)

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_wav), conv_np, sr, subtype="PCM_24")

    # Release VRAM cleanly
    del model, f0_extractor, campplus_model, vocoder_fn, whisper_model
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    print(f"[L4-VC] Converted vocal saved in {time.time() - t_vc:.1f}s -> {out_wav}", flush=True)
    return out_wav


def remix_and_master_voice_swap(
    instrumental_wav: Path,
    converted_vocals_wav: Path,
    out_dir: Path,
    out_stem: str,
    *,
    master_out_dir: Path | None = None,
    vocal_reverb: str = "rock",
    vocal_mix_db: float = 0.0,
    cover_image: Path | None = None,
    metadata: dict[str, str] | None = None,
    lyrics: str | None = None,
    target_lufs: float = -14.0,
    trim_start_sec: float | None = None,
    trim_end_sec: float | None = None,
    fade_out_sec: float = 0.0,
) -> dict[str, Any]:
    """Glue converted mono vocal into stereo instrumental via FFmpeg and run two-pass -14 LUFS mastering."""
    reverb_key = vocal_reverb.strip().lower()
    if reverb_key not in VOCAL_REVERB_PRESETS:
        raise ValueError(f"Unknown vocal_reverb '{vocal_reverb}'. Valid: {list(VOCAL_REVERB_PRESETS.keys())}")

    out_dir.mkdir(parents=True, exist_ok=True)
    raw_remix_wav = out_dir / f"{out_stem}_raw_remix.wav"

    v_filter = VOCAL_REVERB_PRESETS[reverb_key]
    if abs(vocal_mix_db) > 0.01:
        v_filter = f"{v_filter},volume={vocal_mix_db:+.2f}dB"

    filter_complex = (
        f"[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[inst];"
        f"[1:a]aresample=48000,{v_filter},pan=stereo|c0=c0|c1=c0[vox];"
        f"[inst][vox]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0[mix]"
    )
    cmd = [
        str(FFMPEG_EXE),
        "-y",
        "-i",
        str(instrumental_wav),
        "-i",
        str(converted_vocals_wav),
        "-filter_complex",
        filter_complex,
        "-map",
        "[mix]",
        "-c:a",
        "pcm_s24le",
        str(raw_remix_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg voice-swap remix failed:\n{proc.stderr[-1500:]}")

    print(f"[L4-Mix] Studio remix saved -> {raw_remix_wav.name}. Running two-pass mastering...", flush=True)
    meta = metadata or {}
    master_res = master_audio(
        src_audio=raw_remix_wav,
        out_dir=(master_out_dir or out_dir),
        slug=out_stem,
        title=str(meta.get("title") or out_stem),
        artist=str(meta.get("artist") or "YuE2 Music Studio"),
        album=str(meta.get("album") or meta.get("title") or out_stem),
        lyrics=str(lyrics or ""),
        cover_image=cover_image,
        target_lufs=target_lufs,
        trim_tail_silence=True,
        trim_start_sec=trim_start_sec,
        trim_end_sec=trim_end_sec,
        fade_out_sec=fade_out_sec,
    )
    master_res["raw_remix_wav"] = str(raw_remix_wav)
    return master_res


_PITCH_SR = 16000
_PITCH_HOP = 320  # 20 ms frame spacing


def _register_pitch(y: np.ndarray, sr: int) -> np.ndarray:
    analysis = librosa.resample(y, orig_sr=sr, target_sr=_PITCH_SR) if sr != _PITCH_SR else y
    f0, voiced, _ = librosa.pyin(analysis, sr=_PITCH_SR, fmin=55, fmax=900,
                                 frame_length=1024, hop_length=_PITCH_HOP)
    return np.where(voiced & np.isfinite(f0) & (f0 > 0), f0, np.nan)


def _estimate_song_split_hz(pitch: np.ndarray, fallback_hz: float = 230.0) -> float:
    """Find two well-separated registers in this melody, independent of the reference voices."""
    pitch = np.asarray(pitch, dtype=np.float64)
    good = pitch[np.isfinite(pitch) & (pitch >= 65.0) & (pitch <= 850.0)]
    if good.size < 20:
        return fallback_hz
    log_f0 = np.sort(np.log2(good))
    lo, hi = np.percentile(log_f0, (15, 85))
    if hi - lo < 1.0 / 12.0:  # Don't partition a sustained note on vibrato alone.
        return fallback_hz
    n = log_f0.size
    cuts = np.unique(np.searchsorted(log_f0, np.linspace(lo, hi, 64), side="right"))
    cuts = cuts[(cuts >= 0.1 * n) & (n - cuts >= 0.1 * n)]
    if not cuts.size:
        return fallback_hz
    sums = np.cumsum(log_f0)
    weight = cuts / n
    mean_low = sums[cuts - 1] / cuts
    mean_high = (sums[-1] - sums[cuts - 1]) / (n - cuts)
    between = weight * (1.0 - weight) * (mean_high - mean_low) ** 2
    best = int(np.argmax(between))
    if between[best] < 0.70 * np.var(log_f0):
        return fallback_hz
    k = cuts[best]
    # Center the threshold in the winning gap rather than choosing a grid edge.
    split_hz = 2.0 ** (0.5 * (log_f0[k - 1] + log_f0[k]))
    return round(float(np.clip(split_hz, 185.0, 300.0)), 1)


def _build_register_split_masks(vocals_wav: Path | np.ndarray, split_hz: float, sr: int = 44100,
                                *, frame_f0: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Partition a dominant melody by register, not by speaker identity or simultaneous harmonies."""
    y = vocals_wav if isinstance(vocals_wav, np.ndarray) else librosa.load(str(vocals_wav), sr=sr, mono=True)[0]
    if not len(y):
        raise ValueError("Cannot split an empty vocal stem")
    pitch = _register_pitch(y, sr) if frame_f0 is None else frame_f0
    pitch = np.where(np.isfinite(pitch) & (pitch > 0), pitch, np.nan)
    good = np.flatnonzero(np.isfinite(pitch))
    low = np.ones(len(y), dtype=np.float32)
    if not len(good):
        return low, 1.0 - low

    frame_sec = _PITCH_HOP / _PITCH_SR
    long_song = len(y) / sr >= 8.0 and len(pitch) > 200
    half_window_sec = 0.40 if long_song else 0.35 / 2
    radius = min(max(1, round(half_window_sec / frame_sec)), max(1, len(good) // 6))
    windows = np.lib.stride_tricks.sliding_window_view(np.pad(pitch, radius, constant_values=np.nan), 2 * radius + 1)
    voiced_low = np.nanmedian(windows[good], axis=1) < split_hz
    frames = np.arange(len(pitch))
    right = np.searchsorted(good, frames, side="right")
    prev, nxt = np.maximum(right - 1, 0), np.minimum(right, len(good) - 1)
    # Keep consonants/breaths with their preceding singer. Across a long rest use the nearer phrase.
    hold = (good[nxt] - good[prev] - 1) * frame_sec <= 0.30
    labels = voiced_low[np.where(hold | (frames - good[prev] <= good[nxt] - frames), prev, nxt)]
    if long_song:
        # Switch only into a register that persists for a full phrase (>= 1 s).
        starts = np.r_[0, np.flatnonzero(labels[1:] != labels[:-1]) + 1]
        lengths = np.diff(np.r_[starts, len(labels)])
        stable = starts[lengths * frame_sec >= 1.0]
        if stable.size:
            labels = labels[stable[np.maximum(np.searchsorted(stable, frames, side="right") - 1, 0)]]
        else:
            labels[:] = np.count_nonzero(labels) * 2 >= len(labels)
    changes = np.flatnonzero(labels[1:] != labels[:-1]) + 1
    edges = np.clip(np.rint((changes - 0.5) * frame_sec * sr).astype(int), 0, len(y))
    start, state = 0, float(labels[0])
    half = max(1, round(0.035 * sr))
    for i, (edge, frame) in enumerate(zip(edges, changes)):
        left = max(start, edge - half, (edges[i-1] + edge) // 2 if i else 0)
        right = min(len(y), edge + half, (edge + edges[i+1]) // 2 if i+1 < len(edges) else len(y))
        new = float(labels[frame])
        low[start:left] = state
        # Shorten ramps symmetrically when adjacent transitions are unusually close.
        ramp = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, right - left))
        low[left:right] = state + (new - state) * ramp
        start, state = right, new
    low[start:] = state
    return low, 1.0 - low


def _register_targets(lead: tuple, co: tuple | None) -> tuple[float, dict]:
    split = 205.0
    low, high = lead, co or lead
    if co is not None:
        a, b = lead[1], co[1]
        a_ok, b_ok = (f is not None and math.isfinite(f) and f > 0 for f in (a, b))
        if a_ok and b_ok:
            split = min(245.0, max(165.0, math.sqrt(a * b)))
            reverse = a > b
        else:
            reverse = a >= split if a_ok else b < split if b_ok else False
        if reverse:
            low, high = high, low
    return split, {"low_register": low, "high_register": high}


def run_voice_swap_pipeline(
    source_audio: Path,
    target_voice: str | Path,
    work_dir: Path,
    out_stem: str,
    *,
    stems_dir: Path | None = None,
    master_dir: Path | None = None,
    diffusion_steps: int = 45,
    inference_cfg_rate: float = 0.55,
    semi_tone_shift: int | str = "auto",
    auto_f0_adjust: bool = False,
    vocal_gain_db: float = 0.5,
    vocal_reverb: str = "rock",
    cover_image: Path | None = None,
    metadata: dict[str, str] | None = None,
    lyrics: str | None = None,
    target_lufs: float = -14.0,
    trim_start_sec: float | None = None,
    trim_end_sec: float | None = None,
    fade_out_sec: float = 0.0,
    comfy_host: str = "127.0.0.1",
    comfy_port: int = 8188,
    base_dir: Path | None = None,
    co_target_voice: str | Path | None = None,
    swap_target: str = "all",
) -> dict[str, Any]:
    """End-to-end L4 Voice-Swap: Free ComfyUI VRAM -> MDX Vocal Sep -> Seed-VC -> Studio Glue -> Master."""
    t_total = time.time()
    if swap_target not in {"all", "duet_both", "low_register", "high_register"}:
        raise ValueError(f"Unknown swap_target: {swap_target}")
    if swap_target == "duet_both" and not co_target_voice:
        raise ValueError("duet_both requires a co_target_voice")
    ref_path = resolve_reference_voice(target_voice, base_dir=base_dir)
    co_ref = resolve_reference_voice(co_target_voice, base_dir=base_dir) if co_target_voice and swap_target != "all" else None
    if not source_audio.is_file():
        raise FileNotFoundError(f"Source song not found: {source_audio}")

    if str(semi_tone_shift) not in {"auto", "0", "12", "-12"}:
        raise ValueError("semi_tone_shift must be auto, 0, 12 or -12")

    # Politely unload ComfyUI VRAM (without stopping ComfyUI!) before running local PyTorch models
    if check_comfy_online(comfy_host, comfy_port):
        try:
            free_comfy_vram(comfy_host, comfy_port)
            print("[L4] Freed ComfyUI VRAM cleanly before voice-swap (ComfyUI stays online).", flush=True)
        except Exception as exc:
            print(f"[L4] Warning: /free skipped: {exc}", flush=True)

    stems_root = (stems_dir or (work_dir / "stems")).resolve()
    vocals_wav, inst_wav = separate_vocals_bs_roformer(source_audio, stems_root=stems_root)

    vc_wav = work_dir / f"{out_stem}_vocals_vc.wav"
    split_hz = None
    shifts = {}

    def singing_shift(dry_f0, ref_f0) -> int:
        if semi_tone_shift != "auto":
            return int(semi_tone_shift)
        shift = recommend_vc_shift(dry_f0, ref_f0)
        if shift and dry_f0 is not None and dry_f0 > 0:
            projected = dry_f0 * (2.0 ** (shift / 12.0))
            if projected < 115.0 or projected > 520.0:
                return 0
        return shift

    def convert(source: Path, ref: Path, dest: Path, shift: int) -> None:
        convert_singing_seed_vc(vocals_wav=source, target_voice_wav=ref, out_wav=dest,
                                diffusion_steps=diffusion_steps, inference_cfg_rate=inference_cfg_rate,
                                semi_tone_shift=shift, auto_f0_adjust=auto_f0_adjust, fp16=True,
                                vocal_gain_db=vocal_gain_db)

    if swap_target == "all":  # original single-pass path, no resampling, splitting or extra encoding
        source_f0 = probe_voice_profile(vocals_wav)["f0_median_hz"]
        target_f0 = probe_voice_profile(ref_path)["f0_median_hz"]
        semi_tone_shift = singing_shift(source_f0, target_f0)
        print(f"[L4] F0 {source_f0} -> {target_f0} Hz; shift {semi_tone_shift:+d} st", flush=True)
        convert(vocals_wav, ref_path, vc_wav, semi_tone_shift)
    else:
        sr = 44100
        orig, _ = librosa.load(str(vocals_wav), sr=sr, mono=True)
        if not orig.size:
            raise ValueError("Cannot convert an empty vocal stem")
        target_f0 = probe_voice_profile(ref_path)["f0_median_hz"]
        co = (co_ref, probe_voice_profile(co_ref)["f0_median_hz"]) if co_ref else None
        split_hz, targets = _register_targets((ref_path, target_f0), co)
        pitch = _register_pitch(orig, sr)
        split_hz = _estimate_song_split_hz(pitch, fallback_hz=split_hz)
        source_f0 = float(np.nanmedian(pitch)) if np.any(np.isfinite(pitch)) else None
        low, high = _build_register_split_masks(orig, split_hz, sr, frame_f0=pitch)
        centers = np.minimum(np.rint(np.arange(len(pitch)) * _PITCH_HOP * sr / _PITCH_SR).astype(int), len(orig) - 1)
        mix = np.zeros_like(orig)
        work_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work_dir) as tmp:
            for register, mask in (("low_register", low), ("high_register", high)):
                if swap_target not in ("duet_both", register):
                    mix += orig * mask
                    continue
                if not mask.any():
                    continue
                ref, ref_f0 = targets[register]
                measured = pitch[np.isfinite(pitch) & (pitch > 0) & (mask[centers] >= 0.5)]
                dry_f0 = float(np.median(measured)) if measured.size else None
                shift = singing_shift(dry_f0, ref_f0)
                shifts[register] = shift
                # Condition each voice on the full performance and crossfade only its output.
                dest = Path(tmp) / f"{register}_vc.wav"
                convert(vocals_wav, ref, dest, shift)
                converted, _ = librosa.load(str(dest), sr=sr, mono=True)
                mix += librosa.util.fix_length(converted, size=len(orig)) * mask
        sf.write(vc_wav, mix, sr, subtype="PCM_24")
        if swap_target in shifts:
            semi_tone_shift = shifts[swap_target]

    master_res = remix_and_master_voice_swap(
        instrumental_wav=inst_wav,
        converted_vocals_wav=vc_wav,
        out_dir=work_dir,
        master_out_dir=(master_dir or work_dir),
        out_stem=out_stem,
        vocal_reverb=vocal_reverb,
        cover_image=cover_image,
        metadata=metadata,
        lyrics=lyrics,
        target_lufs=target_lufs,
        trim_start_sec=trim_start_sec,
        trim_end_sec=trim_end_sec,
        fade_out_sec=fade_out_sec,
    )

    return {
        "source_audio": str(source_audio),
        "reference_voice": str(ref_path),
        "co_reference_voice": str(co_ref) if co_ref else None,
        "swap_target": swap_target,
        "split_hz": split_hz,
        "register_shifts": shifts,
        "vocals_orig_wav": str(vocals_wav),
        "instrumental_wav": str(inst_wav),
        "vocals_vc_wav": str(vc_wav),
        "semi_tone_shift": semi_tone_shift,
        "vocal_reverb": vocal_reverb,
        "vocal_gain_db": vocal_gain_db,
        "diffusion_steps": diffusion_steps,
        "elapsed_sec": round(time.time() - t_total, 2),
        "orig_vocal_f0_hz": source_f0,
        "ref_voice_f0_hz": target_f0,
        "swapped_vocal_f0_hz": probe_voice_profile(vc_wav)["f0_median_hz"],
        **master_res,
    }


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Standalone L4 Voice-Swap (UVR-MDX-NET + Seed-VC 44k Singing)")
    ap.add_argument("--source", required=True, help="Input song (.flac/.wav/.mp3)")
    ap.add_argument("--voice", required=True, help="Target reference voice audio (or filename in ComfyUI/input)")
    ap.add_argument("--out-dir", required=True, help="Output directory")
    ap.add_argument("--out-stem", default="swapped_MASTER", help="Output filename stem")
    ap.add_argument("--steps", type=int, default=45)
    ap.add_argument("--cfg", type=float, default=0.55)
    ap.add_argument("--shift", choices=("auto", "0", "12", "-12"), default="auto", help="Register-aware octave shift")
    ap.add_argument("--vocal-gain-db", type=float, default=0.5)
    ap.add_argument("--reverb", default="rock", choices=list(VOCAL_REVERB_PRESETS.keys()))
    ap.add_argument("--trim-start", type=float, default=None, help="Optional trim start seconds")
    ap.add_argument("--trim-end", type=float, default=None, help="Optional trim end seconds (cut outro)")
    ap.add_argument("--fade-out", type=float, default=0.0, help="Optional fade-out seconds")
    ap.add_argument("--cover", help="Optional cover art image")
    args = ap.parse_args()

    res = run_voice_swap_pipeline(
        source_audio=Path(args.source).resolve(),
        target_voice=args.voice,
        work_dir=Path(args.out_dir).resolve(),
        out_stem=args.out_stem,
        diffusion_steps=args.steps,
        inference_cfg_rate=args.cfg,
        semi_tone_shift=args.shift,
        vocal_gain_db=args.vocal_gain_db,
        vocal_reverb=args.reverb,
        trim_start_sec=args.trim_start,
        trim_end_sec=args.trim_end,
        fade_out_sec=args.fade_out,
        cover_image=Path(args.cover).resolve() if args.cover else None,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
