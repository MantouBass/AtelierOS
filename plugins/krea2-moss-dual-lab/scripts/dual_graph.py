"""Compile and execute the Krea2 → MOSS image workflow."""

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any
from uuid import uuid4

import aiohttp

from image_backends.krea2 import KREA2_STYLES, KREA2_LORA_PRESETS
from image_backends.moss import MOSS_SPECTRUM_STYLES, MOSS_LORA_PRESETS
from image_backends.base import resolve_resolution_preset
from studio_config import OUTPUT_DIR, resolve_model_relpath, comfy_http_base, comfy_ws_url, local_urlopen
from run_t2i import free_comfy_vram


def _inject_trigger(prompt: str, trigger: str) -> str:
    if not trigger or trigger.lower() in prompt.lower():
        return prompt
    return f"{trigger}, {prompt}" if prompt else trigger


def _model_name(subdirs: list[str], first: str, *fallbacks: str) -> str:
    # The studio resolver returns (path, relative name) for one candidate.
    for candidate in (first, *fallbacks):
        path, relative = resolve_model_relpath(subdirs, candidate)
        if path is not None:
            return relative
    return first


def compile_dual_pass_prompt(
    prompt: str,
    negative_prompt: str = "",
    aspect: str = "16:9",
    resolution: str = "1080p",
    krea2_style: str = "krea2_turbo",
    krea2_lora_preset: str = "dual_mj_cinema",
    moss_style: str = "sft_base",
    moss_lora_preset: str = "dual_film_dream",
    moss_denoise: float = 0.36,
    upscale_mode: str = "dual_pass",
    seed: int = 42,
    item_id: str = "dual_item",
) -> tuple[dict[str, Any], str, dict[str, Any]]:
    if upscale_mode not in ("dual_pass", "seedvr2_ttp"):
        raise ValueError(f"Unknown upscale_mode: {upscale_mode!r}")

    res = resolve_resolution_preset(aspect=aspect, resolution=resolution, multiple=16)
    width, height = int(res["width"]), int(res["height"])
    seed = int(seed)
    graph: dict[str, Any] = {}

    def add(node_id: str, class_type: str, **inputs: Any) -> list[str | int]:
        graph[node_id] = {"class_type": class_type, "inputs": inputs}
        return [node_id, 0]

    def lora_chain(
        model: list[str | int], first_id: int, loras: list[dict[str, Any]],
    ) -> list[str | int]:
        for node_id, lora in enumerate(loras, start=first_id):
            model = add(
                str(node_id), "LoraLoaderModelOnly", model=model,
                lora_name=_model_name(["loras"], lora["name"]),
                strength_model=float(lora.get("strength_model", 0.8)),
            )
        return model

    # Pass 1. Generate the source image with Krea2.
    if krea2_style == "krea2_turbo":
        krea_unet = _model_name(
            ["diffusion_models"], r"Krea2\krea2_turbo_fp8_scaled.safetensors",
            r"Krea2\krea2_turbo_int8_convrot.safetensors",
        )
        p1_steps, p1_sampler, p1_scheduler = 8, "euler", "simple"
    else:
        krea_style = KREA2_STYLES[krea2_style]
        krea_unet = _model_name(["diffusion_models"], krea_style["unet_name"])
        p1_steps = int(krea_style.get("steps", 8))
        p1_sampler = str(krea_style.get("sampler_name", "euler"))
        p1_scheduler = str(krea_style.get("scheduler", "simple"))

    krea_model = add("215", "UNETLoader", unet_name=krea_unet, weight_dtype="default")
    krea_prompt = prompt
    if krea2_lora_preset == "dual_mj_cinema":
        krea_model = lora_chain(krea_model, 210, [
            {"name": r"Krea2-功能\krea2-Cc-MJ-影视柔光（权重0.8-1.2人物柔光滤镜，史诗场景都可以出）.safetensors",
             "strength_model": 0.55},
            {"name": r"Krea2-功能\krea2-Cc-MJ-风格滤镜（单独使用时权重0.5-1.0，搭配使用建议权重1.0-1.1）      .safetensors",
             "strength_model": 0.60},
        ])
    elif krea2_lora_preset != "none" and krea2_lora_preset in KREA2_LORA_PRESETS:
        preset = KREA2_LORA_PRESETS[krea2_lora_preset]
        krea_model = lora_chain(krea_model, 900, preset["loras"])
        krea_prompt = _inject_trigger(prompt, preset.get("trigger") or "")

    add("197", "CLIPLoader", type="krea2", device="default",
        clip_name=_model_name(["text_encoders", "clip"], "qwen3vl_4b_fp8_scaled.safetensors"))
    add("201", "VAELoader", vae_name=_model_name(["vae"], "qwen_image_vae.safetensors"))
    add("199", "CLIPTextEncode", text=krea_prompt, clip=["197", 0])
    add("216", "ConditioningKrea2Rebalance", conditioning=["199", 0], multiplier=1,
        per_layer_weights="1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 2.5, 5.0, 1.1, 4.0, 1.0")
    add("232", "CLIPTextEncode", text=negative_prompt, clip=["197", 0])
    add("200", "ConditioningZeroOut", conditioning=["232", 0])
    add("801", "EmptyLatentImage", width=width, height=height, batch_size=1)
    add("202", "KSampler", model=krea_model, positive=["216", 0], negative=["200", 0],
        latent_image=["801", 0], seed=seed, steps=p1_steps, cfg=1.0,
        sampler_name=p1_sampler, scheduler=p1_scheduler, denoise=1.0)
    add("203", "VAEDecode", samples=["202", 0], vae=["201", 0])

    # Pass 2. Re-encode the Krea2 image and refine it with MOSS.
    moss_cfg = MOSS_SPECTRUM_STYLES[moss_style]
    add("508", "UNETLoader", weight_dtype="default",
        unet_name=_model_name(["diffusion_models"], moss_cfg["unet_name"]))
    moss_model = add("509", "ModelSamplingAuraFlow", model=["508", 0], shift=5, sampling="flow")
    moss_prompt = prompt
    if moss_lora_preset == "dual_film_dream":
        moss_model = lora_chain(moss_model, 799, [
            {"name": r"Moss_image\狂热梦境（0.8-1.2）feverdream-epoch-07.safetensors",
             "strength_model": 0.70},
            {"name": r"Moss_image\复古电影胶片TJFilm Style_Moss_V1.safetensors",
             "strength_model": 0.70},
        ])
    elif moss_lora_preset != "none" and moss_lora_preset in MOSS_LORA_PRESETS:
        preset = MOSS_LORA_PRESETS[moss_lora_preset]
        moss_model = lora_chain(moss_model, 1000, preset["loras"])
        moss_prompt = _inject_trigger(prompt, preset.get("trigger") or "")

    add("512", "CLIPLoader", type="moss_image", device="default",
        clip_name=_model_name(["text_encoders", "clip"], "qwen3.5_9b_bf16.safetensors",
                              "qwen3.5_9b_int8_convrot.safetensors"))
    add("517", "VAELoader",
        vae_name=_model_name(["vae"], "flux2-vae.safetensors", "flux2-vae_small.safetensors"))
    add("233", "VAEEncode", pixels=["203", 0], vae=["517", 0])
    add("230", "CLIPTextEncode", text=moss_prompt, clip=["512", 0])
    add("231", "CLIPTextEncode", text=negative_prompt, clip=["512", 0])
    add("235", "KSampler", model=moss_model, positive=["230", 0], negative=["231", 0],
        latent_image=["233", 0], seed=(seed + 101) % 2147483647, steps=25, cfg=2.5,
        sampler_name="er_sde", scheduler="simple", denoise=float(moss_denoise))
    add("236", "VAEDecode", samples=["235", 0], vae=["517", 0])

    # Pass 3. Optionally upscale and reassemble SeedVR2 tiles.
    prefix = f"AI_Image_Lab/krea2_moss/{item_id}"
    meta = dict(width=width, height=height, upscale_mode=upscale_mode, seed=seed, filename_prefix=prefix)
    if upscale_mode == "dual_pass":
        add("238", "easy cleanGpuUsed", anything=["236", 0])
        add("237", "SaveImage", images=["238", 0], filename_prefix=prefix)
        return graph, "237", meta

    add("813", "ImageScaleBy", image=["236", 0], upscale_method="lanczos", scale_by=2.0)
    add("815", "easy imageSize", image=["813", 0])
    add("814", "ImageResize+", image=["813", 0], width=["815", 0], height=["815", 1],
        interpolation="lanczos", method="stretch", condition="always", multiple_of=8)
    add("817", "TTP_Tile_image_size", image=["814", 0], width_factor=3, height_factor=3, overlap_rate=0.3)
    add("816", "TTP_Image_Tile_Batch", image=["813", 0], tile_width=["817", 0], tile_height=["817", 1])
    add("820", "easy imageSize", image=["816", 0])
    add("821", "ImageScaleBy", image=["816", 0], upscale_method="lanczos", scale_by=0.25)
    add("818", "SeedVR2LoadVAEModel", model="ema_vae_fp16.safetensors", device="cuda:0",
        encode_tiled=True, encode_tile_size=768, encode_tile_overlap=192, decode_tiled=True,
        decode_tile_size=768, decode_tile_overlap=192, tile_debug="false",
        offload_device="cpu", cache_model=False)
    add("819", "SeedVR2LoadDiTModel", model="seedvr2_ema_7b-Q8_K_M.gguf", device="cuda:0",
        blocks_to_swap=0, swap_io_components=False, offload_device="cpu",
        cache_model=False, attention_mode="sdpa")
    add("822", "SeedVR2VideoUpscaler", image=["821", 0], dit=["819", 0], vae=["818", 0],
        seed=seed, resolution=1080, max_resolution=1920, batch_size=1,
        uniform_batch_size=False, color_correction="none", offload_device="cpu", enable_debug=False)
    add("825", "ImageResize+", image=["822", 0], width=["820", 0], height=["820", 1],
        interpolation="lanczos", method="stretch", condition="always", multiple_of=8)
    add("824", "TTP_Image_Assy", tiles=["825", 0], positions=["816", 1],
        original_size=["816", 2], grid_size=["816", 3], padding=256)
    add("830", "easy cleanGpuUsed", anything=["824", 0])
    add("829", "SaveImage", images=["830", 0], filename_prefix=prefix)
    return graph, "829", meta


def _collect_image(
    base_url: str, prompt_id: str, save_node_id: str, output_root: Path, save_as: str,
) -> Path:
    with local_urlopen(f"{base_url}/history/{prompt_id}") as response:
        outputs = json.load(response).get(prompt_id, {}).get("outputs", {})
    images = outputs.get(save_node_id, {}).get("images", [])
    if not images:
        raise RuntimeError(f"ComfyUI prompt {prompt_id} returned no image for node {save_node_id}")
    image = images[0]
    source = (OUTPUT_DIR / image["subfolder"] / image["filename"]).resolve()
    if not source.is_relative_to(OUTPUT_DIR.resolve()) or not source.is_file():
        raise FileNotFoundError(f"ComfyUI history image is unavailable: {source}")
    output_root = output_root.resolve()
    if source.is_relative_to(output_root):
        return source
    destination = (output_root / save_as).resolve()
    if not destination.is_relative_to(output_root):
        raise ValueError(f"Output filename escapes the output directory: {save_as!r}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return destination


async def execute_dual_pass(
    host: str, port: int, graph: dict[str, Any], save_node_id: str,
    output_root: Path, save_as: str, free_after: bool = True,
) -> Path:
    client_id = uuid4().hex
    base_url = comfy_http_base(host, port)
    try:
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=None)
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
            async with session.ws_connect(comfy_ws_url(host, port, client_id), heartbeat=25.0) as ws:
                async with session.post(f"{base_url}/prompt", json={"prompt": graph, "client_id": client_id}) as response:
                    response.raise_for_status()
                    prompt_id = (await response.json())["prompt_id"]
                async for message in ws:
                    if message.type != aiohttp.WSMsgType.TEXT:
                        continue
                    event = message.json()
                    data = event.get("data", {})
                    if data.get("prompt_id") != prompt_id:
                        continue
                    if event["type"] in ("execution_error", "execution_interrupted"):
                        detail = data.get("exception_message") or event["type"]
                        raise RuntimeError(f"ComfyUI prompt {prompt_id}: {detail}")
                    if event["type"] == "executing" and data.get("node") is None:
                        break
                else:
                    raise RuntimeError(f"ComfyUI WebSocket closed before prompt {prompt_id} finished")
        return await asyncio.to_thread(_collect_image, base_url, prompt_id, save_node_id, output_root, save_as)
    finally:
        if free_after:
            await asyncio.to_thread(free_comfy_vram, host, port)
