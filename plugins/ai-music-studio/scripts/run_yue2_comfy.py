#!/usr/bin/env python3
"""Native ComfyUI YuE2 graph compiler & WebSocket executor.

Uses ONLY ComfyUI official built-in core nodes (zero third-party custom nodes):
- CheckpointLoaderSimple -> YuE2GenerateABC -> YuE2GenerateMusic -> EmptyYuE2LatentAudio
  -> ConditioningZeroOut -> KSampler -> VAEDecodeAudio / VAEDecodeAudioTiled -> SaveAudio
- Cover / Transcribe mode: AudioEncoderLoader + LoadAudio -> SheetSage2AudioToABC -> PreviewAny
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
import shutil
import sys
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from music_config import (  # noqa: E402
    DEFAULT_HOST,
    DEFAULT_PORT,
    INPUT_DIR,
    MUSIC_SUBDIRS,
    OUTPUT_DIR,
    free_comfy_vram,
    local_urlopen,
    music_output_prefix,
)

VALID_SAMPLERS = {
    "dpm_2",
    "euler",
    "euler_ancestral",
    "heun",
    "dpmpp_2m",
    "dpmpp_2s_ancestral",
    "dpmpp_sde",
    "uni_pc",
    "res_multistep",
}
VALID_SCHEDULERS = {"sgm_uniform", "simple", "normal", "karras", "beta", "ddim_uniform"}

CREATIVITY_PRESETS: dict[str, dict[str, Any]] = {
    "standard": {
        "description": "稳健清晰（官方吐字基线：适合手写精准 ABC 骨架或 Cover 翻唱）",
        "abc_planning": True,
        "abc_temperature": 0.7,
        "abc_top_p": 0.9,
        "abc_top_k": 30,
        "abc_repetition_penalty": 1.005,
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": 100,
        "repetition_penalty": 1.2,
        "cfg_scale": 1.0,
    },
    "creative": {
        "description": "安全创意甜点区（温和抬升 ABC 温度 0.82/top_k=50/rep=1.01 丰富和声，同时锁定 cfg=1.0 保中文清晰咬字）",
        "abc_planning": True,
        "abc_temperature": 0.82,
        "abc_top_p": 0.92,
        "abc_top_k": 50,
        "abc_repetition_penalty": 1.01,
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": 100,
        "repetition_penalty": 1.2,
        "cfg_scale": 1.0,
    },
    "wild_off": {
        "description": "自由即兴模式（关闭 ABC 约束，官方安全引导 cfg=1.02；适合重摇滚/说唱/暗黑/梦幻流行）",
        "abc_planning": False,
        "abc_temperature": 0.82,
        "abc_top_p": 0.92,
        "abc_top_k": 50,
        "abc_repetition_penalty": 1.01,
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": 100,
        "repetition_penalty": 1.2,
        "cfg_scale": 1.02,
    },
}


def apply_creativity_preset(cfg: dict[str, Any], preset_name: str | None = None) -> dict[str, Any]:
    """Merge creativity preset defaults underneath explicit project/CLI settings."""
    name = str(preset_name or cfg.get("preset") or cfg.get("creativity_preset") or "standard").strip().lower()
    if name not in CREATIVITY_PRESETS:
        raise ValueError(f"Unknown creativity preset '{name}'. Valid: {list(CREATIVITY_PRESETS.keys())}")
    preset = CREATIVITY_PRESETS[name]
    merged = dict(cfg)
    merged["preset"] = name
    for k, v in preset.items():
        if k == "description":
            continue
        if merged.get(k) is None:
            merged[k] = v
    return merged


def _rand_seed() -> int:
    return random.randint(1, 2**48 - 1)


def stage_audio_to_comfy_input(src_path: Path, dest_name: str | None = None) -> str:
    """Copy a local reference audio file into ComfyUI/input/ for LoadAudio."""
    src = src_path.resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Reference audio not found: {src}")
    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    name = dest_name or f"yue2_ref_{src.name}"
    dst = (INPUT_DIR / name).resolve()
    if dst != src:
        shutil.copy2(src, dst)
    return name


def _comfy_rel(name: str) -> str:
    """Normalize relative model/LoRA paths to OS separator expected by ComfyUI Combo validation."""
    return str(name).replace("/", os.sep).replace("\\", os.sep)


def _attach_lora_chain(
    prompt: dict[str, Any],
    model_ref: list[Any],
    clip_ref: list[Any],
    loras: list[dict[str, Any]] | None,
) -> tuple[list[Any], list[Any]]:
    """Chain native ComfyUI LoraLoader nodes onto (model, clip).

    Each item expects: {"lora_name": "yue2/xxx.safetensors", "ar_scale": float, "nar_scale": float}
    where strength_model == nar_scale and strength_clip == ar_scale.
    """
    if not loras:
        return model_ref, clip_ref

    cur_model = model_ref
    cur_clip = clip_ref
    for idx, item in enumerate(loras):
        lora_name = str(item.get("lora_name") or item.get("name") or "").strip()
        if not lora_name:
            continue
        nar_scale = float(item.get("nar_scale", item.get("strength_model", 0.0)))
        ar_scale = float(item.get("ar_scale", item.get("strength_clip", 1.0)))
        if abs(nar_scale) < 1e-6 and abs(ar_scale) < 1e-6:
            continue
        nid = str(100 + idx)
        prompt[nid] = {
            "class_type": "LoraLoader",
            "inputs": {
                "model": cur_model,
                "clip": cur_clip,
                "lora_name": _comfy_rel(lora_name),
                "strength_model": nar_scale,
                "strength_clip": ar_scale,
            },
        }
        cur_model = [nid, 0]
        cur_clip = [nid, 1]
    return cur_model, cur_clip


def compile_abc_only_prompt(cfg: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Compile a ComfyUI API graph that generates ONLY the editable ABC score."""
    seed = int(cfg.get("lm_seed") or cfg.get("seed") or _rand_seed())
    mode = str(cfg.get("abc_mode") or "full")
    if mode not in ("full", "melody"):
        mode = "full"

    prompt: dict[str, Any] = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": _comfy_rel(cfg["ckpt_name"])},
        },
    }
    _, clip_ref = _attach_lora_chain(prompt, ["1", 0], ["1", 1], cfg.get("resolved_loras"))

    prompt["2"] = {
        "class_type": "YuE2GenerateABC",
        "inputs": {
            "clip": clip_ref,
            "style": str(cfg["style"]),
            "lyrics": str(cfg.get("lyrics") or ""),
            "seed": seed,
            "mode": mode,
            "max_abc_tokens": int(cfg.get("max_abc_tokens", 8192)),
            "temperature": float(cfg.get("abc_temperature", 0.7)),
            "top_p": float(cfg.get("abc_top_p", 0.9)),
            "top_k": int(cfg.get("abc_top_k", 30)),
            "repetition_penalty": float(cfg.get("abc_repetition_penalty", 1.005)),
            "penalty_window": int(cfg.get("abc_penalty_window", 100)),
        },
    }
    prompt["3"] = {
        "class_type": "PreviewAny",
        "inputs": {"source": ["2", 0]},
    }
    return prompt, "3"


def compile_transcribe_prompt(cfg: dict[str, Any], staged_audio_name: str) -> tuple[dict[str, Any], str]:
    """Compile a ComfyUI API graph that transcribes reference audio into ABC via SheetSage2."""
    cover_mode = str(cfg.get("cover_abc_mode") or "melody")
    if cover_mode not in ("melody", "full"):
        cover_mode = "melody"

    prompt: dict[str, Any] = {
        "1": {
            "class_type": "AudioEncoderLoader",
            "inputs": {"audio_encoder_name": _comfy_rel(cfg["audio_encoder_name"])},
        },
        "2": {
            "class_type": "LoadAudio",
            "inputs": {"audio": staged_audio_name},
        },
        "3": {
            "class_type": "SheetSage2AudioToABC",
            "inputs": {
                "audio_encoder": ["1", 0],
                "audio": ["2", 0],
                "mode": cover_mode,
            },
        },
        "4": {
            "class_type": "PreviewAny",
            "inputs": {"source": ["3", 0]},
        },
    }
    return prompt, "4"


def compile_yue2_render_prompt(
    cfg: dict[str, Any],
    filename_prefix: str,
    staged_audio_name: str | None = None,
) -> tuple[dict[str, Any], dict[str, str | None]]:
    """Compile a complete native ComfyUI YuE2 Text-to-Music or Cover API prompt.

    Returns (api_prompt, node_ids) where node_ids maps:
      {"save_node": ..., "abc_preview_node": ..., "seconds_preview_node": ...}
    """
    cfg = apply_creativity_preset(cfg)
    mode = str(cfg.get("mode") or "text_to_music").strip().lower()
    lm_seed = int(cfg.get("lm_seed") if cfg.get("lm_seed") is not None else _rand_seed())
    sampler_seed = int(cfg.get("seed") if cfg.get("seed") is not None else lm_seed)
    abc_planning = bool(cfg.get("abc_planning", True))
    manual_abc = str(cfg.get("abc") or "").strip()
    abc_mode = str(cfg.get("abc_mode") or ("melody" if mode == "cover" else "full"))
    if abc_mode not in ("full", "melody"):
        abc_mode = "melody" if mode == "cover" else "full"

    max_duration = float(cfg.get("max_duration", 240.0))
    batch_size = int(cfg.get("batch_size", 2))
    steps = int(cfg.get("steps", 32))
    sampler_name = str(cfg.get("sampler_name") or "dpm_2")
    scheduler = str(cfg.get("scheduler") or "sgm_uniform")
    tiled_vae = bool(cfg.get("tiled_vae", False))

    prompt: dict[str, Any] = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": _comfy_rel(cfg["ckpt_name"])},
        }
    }
    model_ref, clip_ref = _attach_lora_chain(prompt, ["1", 0], ["1", 1], cfg.get("resolved_loras"))

    abc_input: Any = ""
    abc_preview_node: str | None = None

    if manual_abc:
        abc_input = manual_abc
    elif mode == "cover":
        if not staged_audio_name:
            raise ValueError("Cover mode requires staged reference audio or an explicit 'abc' score.")
        prompt["20"] = {
            "class_type": "AudioEncoderLoader",
            "inputs": {"audio_encoder_name": _comfy_rel(cfg["audio_encoder_name"])},
        }
        prompt["21"] = {
            "class_type": "LoadAudio",
            "inputs": {"audio": staged_audio_name},
        }
        prompt["22"] = {
            "class_type": "SheetSage2AudioToABC",
            "inputs": {
                "audio_encoder": ["20", 0],
                "audio": ["21", 0],
                "mode": abc_mode,
            },
        }
        prompt["23"] = {
            "class_type": "PreviewAny",
            "inputs": {"source": ["22", 0]},
        }
        abc_input = ["23", 0]
        abc_preview_node = "23"
    elif abc_planning:
        prompt["2"] = {
            "class_type": "YuE2GenerateABC",
            "inputs": {
                "clip": clip_ref,
                "style": str(cfg["style"]),
                "lyrics": str(cfg.get("lyrics") or ""),
                "seed": lm_seed,
                "mode": abc_mode,
                "max_abc_tokens": int(cfg.get("max_abc_tokens", 8192)),
                "temperature": float(cfg.get("abc_temperature", 0.7)),
                "top_p": float(cfg.get("abc_top_p", 0.9)),
                "top_k": int(cfg.get("abc_top_k", 30)),
                "repetition_penalty": float(cfg.get("abc_repetition_penalty", 1.005)),
                "penalty_window": int(cfg.get("abc_penalty_window", 100)),
            },
        }
        prompt["3"] = {
            "class_type": "PreviewAny",
            "inputs": {"source": ["2", 0]},
        }
        abc_input = ["3", 0]
        abc_preview_node = "3"

    music_inputs: dict[str, Any] = {
        "clip": clip_ref,
        "style": str(cfg["style"]),
        "lyrics": str(cfg.get("lyrics") or ""),
        "abc": abc_input,
        "seed": lm_seed,
        "mode": abc_mode,
        "max_duration": max_duration,
        "temperature": float(cfg.get("temperature", 1.0)),
        "top_p": float(cfg.get("top_p", 0.95)),
        "top_k": int(cfg.get("top_k", 100)),
        "repetition_penalty": float(cfg.get("repetition_penalty", 1.2)),
    }
    if cfg.get("cfg_scale") is not None:
        music_inputs["cfg_scale"] = float(cfg["cfg_scale"])

    prompt["4"] = {
        "class_type": "YuE2GenerateMusic",
        "inputs": music_inputs,
    }
    prompt["5"] = {
        "class_type": "ConditioningZeroOut",
        "inputs": {"conditioning": ["4", 0]},
    }
    prompt["6"] = {
        "class_type": "PreviewAny",
        "inputs": {"source": ["4", 1]},
    }
    prompt["7"] = {
        "class_type": "EmptyYuE2LatentAudio",
        "inputs": {
            "seconds": ["4", 1],
            "batch_size": batch_size,
        },
    }
    prompt["8"] = {
        "class_type": "KSampler",
        "inputs": {
            "model": model_ref,
            "positive": ["4", 0],
            "negative": ["5", 0],
            "latent_image": ["7", 0],
            "seed": sampler_seed,
            "steps": steps,
            "cfg": float(cfg.get("nar_cfg", 1.0)),
            "sampler_name": sampler_name,
            "scheduler": scheduler,
            "denoise": 1.0,
        },
    }

    if tiled_vae:
        prompt["9"] = {
            "class_type": "VAEDecodeAudioTiled",
            "inputs": {
                "samples": ["8", 0],
                "vae": ["1", 2],
                "tile_size": int(cfg.get("vae_tile_size", 512)),
                "overlap": int(cfg.get("vae_overlap", 64)),
            },
        }
    else:
        prompt["9"] = {
            "class_type": "VAEDecodeAudio",
            "inputs": {
                "samples": ["8", 0],
                "vae": ["1", 2],
            },
        }

    prompt["10"] = {
        "class_type": "SaveAudio",
        "inputs": {
            "audio": ["9", 0],
            "filename_prefix": filename_prefix,
        },
    }

    return prompt, {
        "save_node": "10",
        "abc_preview_node": abc_preview_node,
        "seconds_preview_node": "6",
    }


def _extract_preview_text(outputs: dict[str, Any], node_id: str | None) -> str | None:
    if not node_id:
        return None
    node_out = outputs.get(node_id) or {}
    texts = node_out.get("text")
    if isinstance(texts, list) and texts:
        return "\n".join(str(t) for t in texts if t is not None).strip()
    if isinstance(texts, str):
        return texts.strip()
    return None


def count_vocal_notes_in_abc(abc_text: str) -> int:
    """Count pitched note tokens inside `V: Vocal` tracks (excluding chord symbols & rests)."""
    if not abc_text or not abc_text.strip():
        return 0
    in_vocal = False
    total = 0
    for raw in abc_text.splitlines():
        ln = raw.strip()
        if not ln or ln.startswith("%"):
            continue
        if ln.startswith("V:"):
            in_vocal = "vocal" in ln.lower()
            continue
        if in_vocal and not re.match(r"^[A-Za-z]:", ln):
            no_chords = re.sub(r'"[^"]*"', " ", ln)
            total += len(re.findall(r"[A-Ga-g]", no_chords))
    return total


def sanitize_instrumental_abc(abc_text: str) -> tuple[str, int]:
    """Strip any leaked pitched notes from `V: Vocal` into chord-preserving pure rests."""
    if not abc_text or not abc_text.strip():
        return abc_text, 0
    meter_num, meter_den = 4, 4
    unit_num, unit_den = 1, 16
    in_vocal = False
    replaced_bars = 0
    out_lines: list[str] = []

    def _bar_rest_units() -> int:
        val = (meter_num / max(meter_den, 1)) / (unit_num / max(unit_den, 1))
        return max(1, int(round(val)))

    for raw in abc_text.splitlines():
        s = raw.strip()
        if s.startswith("M:"):
            m = re.match(r"^M:\s*(\d+)\s*/\s*(\d+)", s)
            if m:
                meter_num, meter_den = int(m.group(1)), int(m.group(2))
            elif s.upper() in ("M:C", "M:C|"):
                meter_num, meter_den = 4, 4
            out_lines.append(raw)
            continue
        if s.startswith("L:"):
            m = re.match(r"^L:\s*(\d+)\s*/\s*(\d+)", s)
            if m:
                unit_num, unit_den = int(m.group(1)), int(m.group(2))
            out_lines.append(raw)
            continue
        if s.startswith("V:"):
            in_vocal = "vocal" in s.lower()
            out_lines.append(raw)
            continue
        if s.startswith("%"):
            if re.match(r"^%\s*(?:verse|chorus|pre-chorus|bridge|hook)\b", s, re.IGNORECASE):
                out_lines.append("% interlude")
            else:
                out_lines.append(raw)
            continue
        if in_vocal and s and not re.match(r"^[A-Za-z]:", s):
            no_chords = re.sub(r'"[^"]*"', " ", s)
            if re.search(r"[A-Ga-g]", no_chords):
                units = _bar_rest_units()
                ends_bar = s.endswith("|")
                bars = s.split("|")
                new_bars: list[str] = []
                for idx_b, bar in enumerate(bars):
                    if idx_b == len(bars) - 1 and ends_bar and not bar.strip():
                        new_bars.append("")
                        continue
                    b_no_chords = re.sub(r'"[^"]*"', " ", bar)
                    if re.search(r"[A-Ga-g]", b_no_chords):
                        chords = re.findall(r'"[^"]*"', bar)
                        chord_prefix = chords[0] if chords else ""
                        new_bars.append(f"{chord_prefix}z{units}")
                        replaced_bars += 1
                    else:
                        new_bars.append(bar)
                out_lines.append("|".join(new_bars))
                continue
        out_lines.append(raw)

    return "\n".join(out_lines), replaced_bars


def _extract_audio_files(outputs: dict[str, Any], save_node_id: str | None) -> list[Path]:
    found: list[Path] = []
    nodes_to_check = []
    if save_node_id and save_node_id in outputs:
        nodes_to_check.append(outputs[save_node_id])
    for nid, nout in outputs.items():
        if nid != save_node_id:
            nodes_to_check.append(nout)

    seen: set[Path] = set()
    for nout in nodes_to_check:
        if not isinstance(nout, dict):
            continue
        for key in ("audio", "audios"):
            items = nout.get(key) or []
            for item in items:
                if not isinstance(item, dict) or not item.get("filename"):
                    continue
                sub = item.get("subfolder") or ""
                candidate = (OUTPUT_DIR / sub / item["filename"]).resolve()
                if candidate.is_file() and candidate not in seen:
                    seen.add(candidate)
                    found.append(candidate)
    return found


async def _run_comfy_prompt_async(
    api_prompt: dict[str, Any],
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    label: str = "YuE2",
) -> dict[str, Any]:
    import aiohttp

    client_id = str(uuid.uuid4())
    env_url = os.environ.get("STUDIO_COMFY_URL", "").strip().rstrip("/")
    from urllib.parse import urlsplit as _us
    _ep = _us(env_url) if env_url else None
    if _ep and _ep.scheme in ("http", "https") and (_ep.hostname == host) and ((_ep.port or (443 if _ep.scheme == "https" else 80)) == port):
        base_http = env_url
        ws_url = ("wss://" + base_http[8:] if base_http.startswith("https://") else "ws://" + base_http[7:]) + f"/ws?clientId={client_id}"
    else:
        base_http = f"http://{host}:{port}"
        ws_url = f"ws://{host}:{port}/ws?clientId={client_id}"
    t0 = time.time()

    timeout = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=None)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
        async with session.ws_connect(ws_url, heartbeat=25.0) as ws:
            async with session.post(
                f"{base_http}/prompt",
                json={"prompt": api_prompt, "client_id": client_id},
            ) as resp:
                body = await resp.json()
                if resp.status != 200 or "prompt_id" not in body:
                    raise RuntimeError(
                        f"ComfyUI rejected {label} prompt: {json.dumps(body, ensure_ascii=False)}"
                    )
                prompt_id = body["prompt_id"]
                print(f"[{label}] Queued prompt_id={prompt_id}", flush=True)

            last_node = None
            last_pct = -1
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                packet = json.loads(msg.data)
                mtype = packet.get("type")
                data = packet.get("data") or {}
                if data.get("prompt_id") and data.get("prompt_id") != prompt_id:
                    continue

                if mtype == "executing":
                    node = data.get("node")
                    if node is None:
                        break
                    if node != last_node:
                        ctype = api_prompt.get(str(node), {}).get("class_type", node)
                        print(f"[{label}] Executing node {node} ({ctype})...", flush=True)
                        last_node = node
                        last_pct = -1
                elif mtype == "progress":
                    val = int(data.get("value") or 0)
                    mx = int(data.get("max") or 0)
                    if mx > 0:
                        pct = int(val * 100 / mx)
                        if pct >= last_pct + 10 or val == mx:
                            print(f"[{label}] Progress: {val}/{mx} ({pct}%)", flush=True)
                            last_pct = pct
                elif mtype == "execution_error":
                    raise RuntimeError(
                        f"[{label}] ComfyUI execution error: {json.dumps(data, ensure_ascii=False)}"
                    )

    req = urllib.request.Request(f"{base_http}/history/{prompt_id}")
    with local_urlopen(req, timeout=15.0) as hresp:
        hist = json.loads(hresp.read().decode("utf-8"))

    elapsed = round(time.time() - t0, 2)
    outputs = hist.get(prompt_id, {}).get("outputs", {})
    return {"prompt_id": prompt_id, "elapsed_sec": elapsed, "outputs": outputs}


def execute_abc_only(
    cfg: dict[str, Any],
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    free_after: bool = True,
) -> dict[str, Any]:
    api_prompt, preview_node = compile_abc_only_prompt(cfg)
    res = asyncio.run(_run_comfy_prompt_async(api_prompt, host=host, port=port, label="YuE2-ABC"))
    abc_text = _extract_preview_text(res["outputs"], preview_node) or ""
    if free_after:
        try:
            free_comfy_vram(host, port)
        except Exception as exc:
            print(f"[YuE2-ABC] Warning: /free failed: {exc}", flush=True)
    return {
        "prompt_id": res["prompt_id"],
        "elapsed_sec": res["elapsed_sec"],
        "abc": abc_text,
        "api_prompt": api_prompt,
    }


def execute_transcribe_only(
    cfg: dict[str, Any],
    reference_audio_path: Path,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    free_after: bool = True,
) -> dict[str, Any]:
    staged = stage_audio_to_comfy_input(reference_audio_path)
    api_prompt, preview_node = compile_transcribe_prompt(cfg, staged_audio_name=staged)
    res = asyncio.run(
        _run_comfy_prompt_async(api_prompt, host=host, port=port, label="SheetSage2-Transcribe")
    )
    abc_text = _extract_preview_text(res["outputs"], preview_node) or ""
    if free_after:
        try:
            free_comfy_vram(host, port)
        except Exception as exc:
            print(f"[SheetSage2] Warning: /free failed: {exc}", flush=True)
    return {
        "prompt_id": res["prompt_id"],
        "elapsed_sec": res["elapsed_sec"],
        "staged_audio": staged,
        "abc": abc_text,
        "api_prompt": api_prompt,
    }


def execute_yue2_render(
    cfg: dict[str, Any],
    out_dir: Path,
    take_prefix: str,
    reference_audio_path: Path | None = None,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    free_after: bool = True,
    project_id: str | None = None,
    scores_dir: Path | None = None,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_dir = (scores_dir or out_dir).resolve()
    meta_dir.mkdir(parents=True, exist_ok=True)
    run_cfg = dict(cfg)
    mode_low = str(run_cfg.get("mode") or "text_to_music").lower()
    staged = None
    if mode_low == "cover" and not str(run_cfg.get("abc") or "").strip():
        if reference_audio_path is None:
            raise ValueError("Cover mode requires reference_audio_path when no manual ABC is provided.")
        staged = stage_audio_to_comfy_input(reference_audio_path)

    # Instrumental zero-vocal ABC hard guard: pre-generate ABC with yue2-instrumental LoRA
    # and strip any leaked V: Vocal notes into pure chord rests before YuE2GenerateMusic.
    abc_pre_elapsed = 0.0
    if (
        mode_low == "instrumental"
        and bool(run_cfg.get("abc_planning", True))
        and not str(run_cfg.get("abc") or "").strip()
    ):
        if run_cfg.get("lm_seed") is None:
            run_cfg["lm_seed"] = _rand_seed()
        if run_cfg.get("seed") is None:
            run_cfg["seed"] = run_cfg["lm_seed"]
        abc_res = execute_abc_only(run_cfg, host=host, port=port, free_after=False)
        abc_pre_elapsed = float(abc_res.get("elapsed_sec") or 0.0)
        raw_abc = str(abc_res.get("abc") or "").strip()
        if raw_abc:
            leaked_notes = count_vocal_notes_in_abc(raw_abc)
            if leaked_notes > 0:
                clean_abc, stripped_bars = sanitize_instrumental_abc(raw_abc)
                print(
                    f"[YuE2-Instrumental] Stripped {stripped_bars} leaked V: Vocal bar(s) "
                    f"({leaked_notes} notes) -> pure chord rests to block vocal hallucination.",
                    flush=True,
                )
                run_cfg["abc"] = clean_abc
            else:
                run_cfg["abc"] = raw_abc

    pid = project_id or str(run_cfg.get("project_id") or out_dir.parent.name or "AI_Music_Project")
    comfy_prefix = music_output_prefix(pid, MUSIC_SUBDIRS["takes_raw"], take_prefix)
    api_prompt, node_ids = compile_yue2_render_prompt(
        run_cfg, filename_prefix=comfy_prefix, staged_audio_name=staged
    )
    res = asyncio.run(_run_comfy_prompt_async(api_prompt, host=host, port=port, label="YuE2-Render"))
    outputs = res["outputs"]

    audio_files = _extract_audio_files(outputs, node_ids["save_node"])
    if not audio_files:
        raise RuntimeError(
            f"ComfyUI finished prompt {res['prompt_id']}, but no output audio files were found."
        )

    copied_takes: list[Path] = []
    out_dir_resolved = out_dir.resolve()
    for idx, src in enumerate(audio_files, 1):
        ext = src.suffix or ".flac"
        dst = (out_dir_resolved / f"{take_prefix}_take{idx:02d}{ext}").resolve()
        if src.resolve() == dst:
            copied_takes.append(dst)
        elif src.parent.resolve() == out_dir_resolved:
            # ComfyUI already saved inside 02_takes_raw/; rename cleanly to avoid duplicate 30MB FLACs
            if dst.exists():
                dst.unlink()
            shutil.move(str(src), str(dst))
            copied_takes.append(dst)
        else:
            shutil.copy2(src, dst)
            copied_takes.append(dst)

    abc_text = _extract_preview_text(outputs, node_ids["abc_preview_node"])
    if not abc_text and run_cfg.get("abc"):
        abc_text = str(run_cfg["abc"]).strip()
    abc_saved_path: Path | None = None
    if abc_text:
        abc_saved_path = (meta_dir / f"{take_prefix}.abc").resolve()
        abc_saved_path.write_text(abc_text + "\n", encoding="utf-8")

    seconds_str = _extract_preview_text(outputs, node_ids["seconds_preview_node"])
    (meta_dir / f"{take_prefix}_api_prompt.json").write_text(
        json.dumps(api_prompt, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    if free_after:
        try:
            free_comfy_vram(host, port)
        except Exception as exc:
            print(f"[YuE2-Render] Warning: /free failed: {exc}", flush=True)

    return {
        "prompt_id": res["prompt_id"],
        "elapsed_sec": round(float(res["elapsed_sec"]) + abc_pre_elapsed, 2),
        "takes": [str(p) for p in copied_takes],
        "comfy_outputs": [str(p) for p in audio_files],
        "abc": abc_text or "",
        "abc_path": str(abc_saved_path) if abc_saved_path else None,
        "generated_seconds": seconds_str,
        "lm_seed": api_prompt["4"]["inputs"]["seed"],
        "sampler_seed": api_prompt["8"]["inputs"]["seed"],
        "preset": run_cfg.get("preset", "creative"),
    }
