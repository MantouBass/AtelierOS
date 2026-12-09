#!/usr/bin/env python3
"""TE-Speed-SeedVR2 accelerated video upscaler runner for ComfyUI.

Compiles and submits the video-upscale branch from
`ComfyUI/user/default/workflows/TE-Speed-SeedVR2 加速插件-提速100%.json`:
  [52: TESpeedSeedVR2Loader] ──▶ [60: TESpeedSeedVR2Integrated] ──▶ [57: VHS_VideoCombine]
  [56: VHS_LoadVideoPath]    ──┘  (preserves original FPS via 58: VHS_VideoInfoLoaded
                                   and original AUDIO directly into 57: VHS_VideoCombine)

Recommended defaults for H3 megapixels=1.0 output (16:9 1376x768 / 9:16 768x1376) on RTX 5070 Ti 16GB:
- max_long_edge = 1920  (1080p Full HD: 1920x1072 or 1072x1920; ~1.4x crisp restoration)
- steps = 1             (SeedVR2 native 1-step diffusion super-resolution)
- processing_control_value = 0.0 (TE frame-cache off when steps=1 per plugin docs)
- mode = "balanced"
- color_correction_method = "lab"
- attention_backend = "sage"
- vae_tiling = "auto", vae_tile_size = 512, vae_tile_overlap = 64
- video_batch_size = 0 (auto up to 21 frames), temporal_overlap = 1 (~4 frames crossfaded)
- vram_budget_gb = 0.0 (auto 80% VRAM), spatial_window_batch = 5
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import urllib.request
import uuid
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from studio_config import (
    COMFY_DIR,
    DEFAULT_HOST,
    DEFAULT_PORT,
    MODELS_DIR,
    comfy_http_base,
    local_urlopen,
    resolve_model_relpath,
    resolve_user_path,
)

DEFAULT_SEEDVR2_CONFIG = {
    "dit_name": "seedvr2_ema_3b_fp8_e4m3fn.safetensors",
    "vae_name": "ema_vae_fp16.safetensors",
    "max_long_edge": 1920,
    "steps": 1,
    "processing_control_value": 0.0,
    "mode": "balanced",
    "color_correction_method": "lab",
    "attention_backend": "sage",
    "vae_tiling": "auto",
    "vae_tile_size": 512,
    "vae_tile_overlap": 64,
    "video_batch_size": 0,
    "temporal_overlap": 1,
    "vram_budget_gb": 0.0,
    "spatial_window_batch": 5,
    "format": "video/nvenc_h264-mp4",
    "pix_fmt": "yuv420p",
    "bitrate": 10,
    "megabit": True,
    "save_metadata": True,
}

SEEDVR2_PRESETS = {
    "1080p": {"max_long_edge": 1920, "bitrate": 10},
    "2k": {"max_long_edge": 2560, "bitrate": 16},
}

VALID_MODES = {"quality", "balanced", "speed"}
VALID_COLOR_METHODS = {"lab", "wavelet", "adain", "none"}
VALID_ATTENTION_BACKENDS = {"sage", "comfy_auto"}
VALID_VAE_TILING = {"auto", "enabled", "disabled"}


def normalize_seedvr2_config(raw: dict | None = None) -> dict:
    cfg = dict(DEFAULT_SEEDVR2_CONFIG)
    if isinstance(raw, dict):
        for k, v in raw.items():
            if v is not None and k in cfg:
                cfg[k] = v

    cfg["max_long_edge"] = max(256, min(4096, int(round(int(cfg["max_long_edge"]) / 16) * 16)))
    cfg["steps"] = max(1, min(20, int(cfg["steps"])))
    cfg["processing_control_value"] = max(0.0, min(1.0, float(cfg["processing_control_value"])))
    if cfg["steps"] == 1 and cfg["processing_control_value"] > 0.0:
        # Per TE-Speed-SeedVR2 README: frame cache cannot warm up within one chunk when steps=1
        cfg["processing_control_value"] = 0.0

    if cfg["mode"] not in VALID_MODES:
        raise ValueError(f"Invalid seedvr2 mode '{cfg['mode']}'. Choose from {sorted(VALID_MODES)}.")
    if cfg["color_correction_method"] not in VALID_COLOR_METHODS:
        raise ValueError(
            f"Invalid color_correction_method '{cfg['color_correction_method']}'. "
            f"Choose from {sorted(VALID_COLOR_METHODS)}."
        )
    if cfg["attention_backend"] not in VALID_ATTENTION_BACKENDS:
        raise ValueError(
            f"Invalid attention_backend '{cfg['attention_backend']}'. "
            f"Choose from {sorted(VALID_ATTENTION_BACKENDS)}."
        )
    if cfg["vae_tiling"] not in VALID_VAE_TILING:
        raise ValueError(
            f"Invalid vae_tiling '{cfg['vae_tiling']}'. Choose from {sorted(VALID_VAE_TILING)}."
        )

    cfg["vae_tile_size"] = max(256, min(1024, int(cfg["vae_tile_size"])))
    cfg["vae_tile_overlap"] = max(32, min(256, int(cfg["vae_tile_overlap"])))
    cfg["video_batch_size"] = max(0, int(cfg["video_batch_size"]))
    cfg["temporal_overlap"] = max(0, min(16, int(cfg["temporal_overlap"])))
    cfg["vram_budget_gb"] = max(0.0, min(128.0, float(cfg["vram_budget_gb"])))
    cfg["spatial_window_batch"] = max(0, min(4096, int(cfg["spatial_window_batch"])))
    cfg["bitrate"] = max(1, int(cfg["bitrate"]))
    cfg["megabit"] = bool(cfg["megabit"])
    cfg["save_metadata"] = bool(cfg["save_metadata"])
    return cfg


def validate_seedvr2_models(cfg: dict) -> None:
    dit_path, dit_rel = resolve_model_relpath(["SEEDVR2", "diffusion_models", "unet"], cfg["dit_name"])
    vae_path, vae_rel = resolve_model_relpath(["SEEDVR2", "vae"], cfg["vae_name"])
    if not dit_path:
        raise FileNotFoundError(f"SeedVR2 DiT model '{cfg['dit_name']}' not found in models/SEEDVR2")
    if not vae_path:
        raise FileNotFoundError(f"SeedVR2 VAE model '{cfg['vae_name']}' not found in models/SEEDVR2")
    cfg["dit_name"] = dit_rel
    cfg["vae_name"] = vae_rel


def compile_seedvr2_video_prompt(
    video_path: Path,
    filename_prefix: str,
    cfg: dict,
    seed: int | None = None,
) -> dict:
    resolved_video = video_path.resolve()
    if not resolved_video.is_file():
        raise FileNotFoundError(f"Input video not found for SeedVR2 upscale: {resolved_video}")

    use_seed = int(seed if seed is not None else (int(time.time() * 1000) & 0x7FFFFFFF))

    return {
        "52": {
            "class_type": "TESpeedSeedVR2Loader",
            "inputs": {
                "dit_name": cfg["dit_name"],
                "vae_name": cfg["vae_name"],
            },
        },
        "56": {
            "class_type": "VHS_LoadVideoPath",
            "inputs": {
                "video": str(resolved_video),
                "force_rate": 0,
                "custom_width": 0,
                "custom_height": 0,
                "frame_load_cap": 0,
                "skip_first_frames": 0,
                "select_every_nth": 1,
                "format": "None",
            },
        },
        "58": {
            "class_type": "VHS_VideoInfoLoaded",
            "inputs": {
                "video_info": ["56", 3],
            },
        },
        "60": {
            "class_type": "TESpeedSeedVR2Integrated",
            "inputs": {
                "model": ["52", 0],
                "vae": ["52", 1],
                "images": ["56", 0],
                "max_long_edge": cfg["max_long_edge"],
                "seed": use_seed,
                "steps": cfg["steps"],
                "processing_control_value": cfg["processing_control_value"],
                "mode": cfg["mode"],
                "color_correction_method": cfg["color_correction_method"],
                "attention_backend": cfg["attention_backend"],
                "vae_tiling": cfg["vae_tiling"],
                "vae_tile_size": cfg["vae_tile_size"],
                "vae_tile_overlap": cfg["vae_tile_overlap"],
                "video_batch_size": cfg["video_batch_size"],
                "temporal_overlap": cfg["temporal_overlap"],
                "vram_budget_gb": cfg["vram_budget_gb"],
                "spatial_window_batch": cfg["spatial_window_batch"],
            },
        },
        "57": {
            "class_type": "VHS_VideoCombine",
            "inputs": {
                "images": ["60", 0],
                "audio": ["56", 2],
                "frame_rate": ["58", 0],
                "loop_count": 0,
                "filename_prefix": filename_prefix,
                "format": cfg["format"],
                "pix_fmt": cfg["pix_fmt"],
                "bitrate": cfg["bitrate"],
                "megabit": cfg["megabit"],
                "save_metadata": cfg["save_metadata"],
                "pingpong": False,
                "save_output": True,
            },
        },
    }


async def submit_seedvr2_and_watch(host: str, port: int, api_prompt: dict) -> list[str]:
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
                        "ERROR submitting SeedVR2 prompt: "
                        + json.dumps(body, ensure_ascii=False, indent=2)
                    )
                prompt_id = body["prompt_id"]
                print(f"Submitted TE-Speed-SeedVR2 prompt_id={prompt_id}", flush=True)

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
                        print(f"[{time.time() - t0:6.1f}s] SeedVR2 upscale finished!", flush=True)
                        break
                    node_cls = api_prompt.get(str(node_id), {}).get("class_type", node_id)
                    print(f"[{time.time() - t0:6.1f}s] Executing node {node_id} ({node_cls})...", flush=True)
                elif mtype == "progress":
                    val = data.get("value", 0)
                    mx = data.get("max", 1)
                    now = time.time()
                    if val in (1, mx) or (now - last_step_print) >= 5.0:
                        print(
                            f"[{now - t0:6.1f}s]   Progress {val}/{mx} ({val * 100.0 / max(1, mx):.1f}%)",
                            flush=True,
                        )
                        last_step_print = now
                elif mtype == "execution_error":
                    raise RuntimeError(
                        "SeedVR2 EXECUTION ERROR: " + json.dumps(data, ensure_ascii=False, indent=2)
                    )

        video_files: list[str] = []
        deadline = time.time() + 15.0
        while True:
            req = urllib.request.Request(f"{base_http}/history/{prompt_id}")
            with local_urlopen(req, timeout=10.0) as hresp:
                hist = json.loads(hresp.read().decode("utf-8"))
            entry = hist.get(prompt_id, {})
            outputs = entry.get("outputs", {})
            for _nid, nout in outputs.items():
                for key in ("gifs", "videos", "animated"):
                    for item in nout.get(key) or []:
                        if isinstance(item, dict) and item.get("filename") and item.get("type") == "output":
                            fname = item["filename"]
                            if not fname.lower().endswith((".mp4", ".mkv", ".mov", ".webm")):
                                continue
                            sub = item.get("subfolder") or ""
                            out_path = (COMFY_DIR / "output" / sub / fname).resolve()
                            if out_path.is_file():
                                video_files.append(str(out_path))
            if video_files or time.time() >= deadline:
                break
            await asyncio.sleep(0.5)
        if not video_files:
            raise RuntimeError(
                f"ComfyUI history for SeedVR2 prompt_id={prompt_id} reported no output video files; "
                "refusing to guess from global output directory."
            )
        return video_files


def main() -> int:
    parser = argparse.ArgumentParser(description="TE-Speed-SeedVR2 accelerated video upscaler for ComfyUI")
    parser.add_argument("--video", required=True, help="Path to input video file (.mp4)")
    parser.add_argument("--prefix", default=None, help="Output filename prefix in ComfyUI/output/")
    parser.add_argument("--preset", default=None, choices=["1080p", "2k"], help="Resolution preset: 1080p (1920px, 10Mbps) or 2k (2560px, 16Mbps)")
    parser.add_argument("--max-long-edge", type=int, default=None, help="Target long edge in pixels (default: 1920 = 1080p)")
    parser.add_argument("--steps", type=int, default=1, help="SeedVR2 sampling steps (default: 1)")
    parser.add_argument("--cache-threshold", type=float, default=0.0, help="TE frame-cache processing_control_value (default: 0.0; only effective when steps>1)")
    parser.add_argument("--mode", default="balanced", choices=["quality", "balanced", "speed"])
    parser.add_argument("--color", default="lab", choices=["lab", "wavelet", "adain", "none"])
    parser.add_argument("--attention", default="sage", choices=["sage", "comfy_auto"])
    parser.add_argument("--temporal-overlap", type=int, default=1, help="Latent frames shared between chunks (default: 1)")
    parser.add_argument("--video-batch-size", type=int, default=0, help="Frames per DiT chunk (default: 0=auto)")
    parser.add_argument("--vram-budget-gb", type=float, default=None, help="VRAM budget in GB (default: 0.0=auto 80%% VRAM)")
    parser.add_argument("--spatial-window-batch", type=int, default=5, help="Spatial windows per attention call (default: 5; 0=auto)")
    parser.add_argument("--bitrate", type=int, default=None, help="NVENC H.264 output bitrate in Mbps (default: 10 for 1080p, 16 for 2k)")
    parser.add_argument("--seed", type=int, default=None, help="Optional random seed")
    parser.add_argument("--no-free", action="store_true", help="Skip ComfyUI /free VRAM cleanup after upscaling")
    parser.add_argument("--dry-run", action="store_true", help="Validate models and dump compiled API prompt without executing")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()

    video_path = resolve_user_path(args.video)
    prefix = args.prefix or f"{video_path.stem}_seedvr2"
    preset_vals = SEEDVR2_PRESETS.get((args.preset or "").lower(), {})
    raw_cfg: dict[str, Any] = {
        **preset_vals,
        "steps": args.steps,
        "processing_control_value": args.cache_threshold,
        "mode": args.mode,
        "color_correction_method": args.color,
        "attention_backend": args.attention,
        "temporal_overlap": args.temporal_overlap,
        "video_batch_size": args.video_batch_size,
        "spatial_window_batch": args.spatial_window_batch,
    }
    if args.max_long_edge is not None:
        raw_cfg["max_long_edge"] = args.max_long_edge
    if args.vram_budget_gb is not None:
        raw_cfg["vram_budget_gb"] = args.vram_budget_gb
    if args.bitrate is not None:
        raw_cfg["bitrate"] = args.bitrate
    cfg = normalize_seedvr2_config(raw_cfg)
    validate_seedvr2_models(cfg)
    api_prompt = compile_seedvr2_video_prompt(video_path, prefix, cfg, seed=args.seed)

    if args.dry_run:
        print(json.dumps({"validation": "OK", "config": cfg, "api_prompt": api_prompt}, ensure_ascii=False, indent=2))
        return 0

    t0 = time.time()
    try:
        files = asyncio.run(submit_seedvr2_and_watch(args.host, args.port, api_prompt))
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        if not args.no_free:
            try:
                req = urllib.request.Request(
                    f"{comfy_http_base(args.host, args.port)}/free",
                    data=json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with local_urlopen(req, timeout=10.0):
                    pass
            except Exception as exc:
                print(f"Warning: SeedVR2 /free cleanup failed: {exc}", file=sys.stderr)
    print(json.dumps({
        "status": "upscaled",
        "elapsed_seconds": round(time.time() - t0, 1),
        "input_video": str(video_path),
        "output_files": files,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
