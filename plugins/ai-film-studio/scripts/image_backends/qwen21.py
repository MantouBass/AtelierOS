"""Adapter for 'YZ金鱼-Qwen_image_2.1-超强多合一.json' — Pure Text-to-Image Flow ONLY.

Extracts strictly the T2I pipeline from the all-in-one workflow and OMITS the prompt-optimizer /
reverse-tagger nodes (`QwenImagePromptOptimizer`, `ImageScaleToTotalPixels`) so Agent-crafted
prompts feed directly into native ComfyUI `TextEncodeQwenImage21` + `QwenImage21Cache` +
`SamplerCustomAdvanced` (8-step Turbo ManualSigmas, CFG 1.0, euler).

Shares the exact same `1080p` / `2k` / `4k` resolution presets as `moss` & `krea2`.
"""

from __future__ import annotations

import copy
import json
import random
from pathlib import Path
from typing import Any

from studio_config import resolve_model_relpath

from .base import (
    IMAGE_RESOLUTION_PRESETS,
    ImageBackend,
    resolve_resolution_preset,
)

DEFAULT_QWEN21_CLIP = "qwen3vl_8b_fp8_heretic.safetensors"
DEFAULT_QWEN21_VAE = "qwen_image_2.1_vae_bf16.safetensors"
DEFAULT_QWEN21_TURBO_SIGMAS = "1.0, 0.978453, 0.95418, 0.926626, 0.89508, 0.845148, 0.704534, 0.414568, 0"
DEFAULT_QWEN21_4K_UPSCALER = "OmniSR_X2_DIV2K.safetensors"

QWEN21_STYLES: dict[str, dict[str, Any]] = {
    "turbo_8step": {
        "description": "默认推荐（官方 Turbo 8步）：qwen-image-2.1-turbo-int8 — 极速8步、强中文/多主体构图服从度，直出干净锚点图",
        "unet_name": r"Qwen-image-2.1\qwen-image-2.1-turbo-int8_convrot.safetensors",
        "loras": [],
        "sigmas": DEFAULT_QWEN21_TURBO_SIGMAS,
        "steps": 8,
        "cfg": 1.0,
        "sampler_name": "euler",
    },
    "asian_portrait": {
        "description": "东亚人物写实（Hina AsianMix v3）：Turbo 8步 + 亚洲写实人像 LoRA，东方人像自然不僵硬",
        "unet_name": r"Qwen-image-2.1\qwen-image-2.1-turbo-int8_convrot.safetensors",
        "loras": [
            {"name": r"Qwen_image\Qwen21-亚洲hina_QwenImage2.1_asianMix_Lora_v3.0-rank64.safetensors", "strength_model": 0.75}
        ],
        "sigmas": DEFAULT_QWEN21_TURBO_SIGMAS,
        "steps": 8,
        "cfg": 1.0,
        "sampler_name": "euler",
    },
    "realism_noctq": {
        "description": "深度写实质感（NoctQ v4 + 8步加速 LoRA）：强真实光影、人像皮肤与环境细节",
        "unet_name": r"Qwen\Qwen21-noctQUncensoredRealismBuiltOn_v40Base_int8_convrot.safetensors",
        "loras": [
            {"name": r"Qwen_image\Qwen-Image-2.1-LR-8step-lora-r128.safetensors", "strength_model": 1.0}
        ],
        "sigmas": DEFAULT_QWEN21_TURBO_SIGMAS,
        "steps": 8,
        "cfg": 1.0,
        "sampler_name": "euler",
    },
    "ray_art": {
        "description": "艺术/电影概念风格（RayQwen21 + 8步加速 LoRA）：强色彩张力与史诗场景氛围",
        "unet_name": r"Qwen\Qwen21-rayQwen21_v1_int8_convrot.safetensors",
        "loras": [
            {"name": r"Qwen_image\Qwen-Image-2.1-LR-8step-lora-r128.safetensors", "strength_model": 1.0}
        ],
        "sigmas": DEFAULT_QWEN21_TURBO_SIGMAS,
        "steps": 8,
        "cfg": 1.0,
        "sampler_name": "euler",
    },
    "anime_2d": {
        "description": "2D 动漫插画（Nick 2Anime）：Turbo 8步 + 动漫风格 LoRA",
        "unet_name": r"Qwen-image-2.1\qwen-image-2.1-turbo-int8_convrot.safetensors",
        "loras": [
            {"name": r"Qwen_image\Qwen21-任转漫Nick_2anime_QwenImage2.1.safetensors", "strength_model": 0.85}
        ],
        "sigmas": DEFAULT_QWEN21_TURBO_SIGMAS,
        "steps": 8,
        "cfg": 1.0,
        "sampler_name": "euler",
    },
}


class Qwen21Backend(ImageBackend):
    backend_id = "qwen21"
    display_name = "Qwen-Image-2.1 纯文生图 (8步 Turbo，去反推)"
    workflow_filename = "YZ金鱼-Qwen_image_2.1-超强多合一.json"
    strengths = (
        "100% ComfyUI 原生 Qwen-Image-2.1 纯文生图流（已去除提示词反推/优化器节点，零多余显存开销）；"
        "8 步极速出图、极强中英文与复杂空间构图理解，共享统一 1080p / 2k / 4k 分辨率档。"
    )

    def list_styles(self) -> dict[str, str]:
        return {k: v["description"] for k, v in QWEN21_STYLES.items()}

    def normalize_and_validate(self, job: dict, clean_gpu_after: bool = False) -> dict:
        style_name = str(job.get("style") or "turbo_8step").strip()
        if style_name not in QWEN21_STYLES:
            raise ValueError(
                f"Unknown qwen21 style '{style_name}'. Available: {list(QWEN21_STYLES)}"
            )
        style = copy.deepcopy(QWEN21_STYLES[style_name])

        save_as = str(job.get("save_as") or job.get("id") or "qwen21_anchor.png").strip()
        if not save_as.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            save_as += ".png"

        prompt = str(job.get("prompt") or "").strip()
        if not prompt:
            raise ValueError(f"Image asset '{save_as}' has an empty prompt.")

        aspect = str(job.get("aspect") or "16:9")
        resolution_preset = str(job.get("resolution") or "1080p").strip().lower()
        # Qwen-Image-2.1 requires multiples of 32 for clean 2x2 latent alignment
        res_info = resolve_resolution_preset(
            resolution=resolution_preset if resolution_preset in IMAGE_RESOLUTION_PRESETS else None,
            aspect=aspect,
            megapixels=job.get("megapixels"),
            multiple=32,
            width=job.get("width"),
            height=job.get("height"),
        )

        unet_raw = str(job.get("unet_name") or style["unet_name"])
        clip_raw = str(job.get("clip_name") or DEFAULT_QWEN21_CLIP)
        vae_raw = str(job.get("vae_name") or DEFAULT_QWEN21_VAE)

        found_u, unet_name = resolve_model_relpath(["diffusion_models", "unet"], unet_raw)
        if not found_u:
            raise FileNotFoundError(f"Qwen2.1 UNet '{unet_raw}' not found in models/diffusion_models")
        found_c, clip_name = resolve_model_relpath(["text_encoders", "clip"], clip_raw)
        if not found_c:
            found_c, clip_name = resolve_model_relpath(["text_encoders", "clip"], "qwen3vl_8b_int8_convrot.safetensors")
            if not found_c:
                raise FileNotFoundError(f"Qwen2.1 CLIP '{clip_raw}' not found in models/text_encoders")
        found_v, vae_name = resolve_model_relpath(["vae"], vae_raw)
        if not found_v:
            raise FileNotFoundError(f"Qwen2.1 VAE '{vae_raw}' not found in models/vae")

        raw_loras = copy.deepcopy(job["loras"]) if isinstance(job.get("loras"), list) else copy.deepcopy(style["loras"])
        norm_loras: list[dict[str, Any]] = []
        for item in raw_loras:
            if isinstance(item, str):
                item = {"name": item, "strength_model": 0.8}
            lname = str(item.get("name") or "").strip()
            if not lname:
                continue
            found_l, resolved_l = resolve_model_relpath(["loras"], lname)
            if not found_l:
                raise FileNotFoundError(f"Qwen2.1 LoRA '{lname}' not found in models/loras")
            norm_loras.append({
                "name": resolved_l,
                "strength_model": float(item.get("strength_model", item.get("strength", 0.8))),
            })

        upscale_model_4k = ""
        if res_info["use_2x_upscale"]:
            up_req = str(job.get("upscale_model_4k") or DEFAULT_QWEN21_4K_UPSCALER)
            found_up, resolved_up = resolve_model_relpath(["upscale_models"], up_req)
            if not found_up:
                raise FileNotFoundError(f"Qwen2.1 4K upscale model '{up_req}' not found in models/upscale_models")
            upscale_model_4k = resolved_up

        gen_mp = (res_info["gen_width"] * res_info["gen_height"]) / 1_000_000.0
        seed_val = int(job["seed"]) if job.get("seed") is not None else random.randint(1, 2**48 - 1)
        stem = Path(save_as).stem

        return {
            "backend": self.backend_id,
            "style": style_name,
            "save_as": save_as,
            "filename_prefix": str(job.get("filename_prefix") or f"Qwen21_{stem}"),
            "prompt": prompt,
            "negative_prompt": str(job.get("negative_prompt") or ""),
            "aspect": aspect,
            "resolution": res_info["resolution_preset"],
            "gen_width": res_info["gen_width"],
            "gen_height": res_info["gen_height"],
            "width": res_info["width"],
            "height": res_info["height"],
            "use_2x_upscale": res_info["use_2x_upscale"],
            "upscale_model_4k": upscale_model_4k,
            "tiled_vae": bool(job.get("tiled_vae", gen_mp > 2.5)),
            "unet_name": unet_name,
            "clip_name": clip_name,
            "vae_name": vae_name,
            "loras": norm_loras,
            "cache_device": str(job.get("cache_device") or "auto"),
            "cache_dtype": str(job.get("cache_dtype") or "default"),
            "sigmas": str(job.get("sigmas") or style["sigmas"]),
            "steps": int(job.get("steps", style["steps"])),
            "cfg": float(job.get("cfg", style["cfg"])),
            "sampler_name": str(job.get("sampler_name", style["sampler_name"])),
            "seed": seed_val,
            "clean_gpu_after": bool(clean_gpu_after),
        }

    def compile_api_prompt(self, cfg: dict) -> tuple[dict, str]:
        g: dict[str, Any] = {
            "1": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": cfg["unet_name"], "weight_dtype": "default"},
            },
            "2": {
                "class_type": "CLIPLoader",
                "inputs": {"clip_name": cfg["clip_name"], "type": "qwen_image", "device": "default"},
            },
            "3": {
                "class_type": "VAELoader",
                "inputs": {"vae_name": cfg["vae_name"]},
            },
        }

        model_ref: list[Any] = ["1", 0]
        for idx, lora in enumerate(cfg.get("loras") or [], 1):
            lid = f"30{idx}"
            g[lid] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {
                    "model": model_ref,
                    "lora_name": lora["name"],
                    "strength_model": float(lora["strength_model"]),
                },
            }
            model_ref = [lid, 0]

        # #339 QwenImage21Cache
        g["339"] = {
            "class_type": "QwenImage21Cache",
            "inputs": {
                "model": model_ref,
                "device": cfg.get("cache_device", "auto"),
                "dtype": cfg.get("cache_dtype", "default"),
            },
        }
        model_ref = ["339", 0]

        # #9 TextEncodeQwenImage21 (direct prompt — NO QwenImagePromptOptimizer / NO reverse tagger!)
        g["9"] = {
            "class_type": "TextEncodeQwenImage21",
            "inputs": {
                "clip": ["2", 0],
                "vae": ["3", 0],
                "prompt": cfg["prompt"],
                "negative_prompt": cfg.get("negative_prompt", ""),
                "resolution": 0,
            },
        }
        g["11"] = {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": int(cfg["gen_width"]), "height": int(cfg["gen_height"]), "batch_size": 1},
        }
        g["15"] = {
            "class_type": "KSamplerSelect",
            "inputs": {"sampler_name": cfg.get("sampler_name", "euler")},
        }
        g["16"] = {
            "class_type": "RandomNoise",
            "inputs": {"noise_seed": int(cfg["seed"])},
        }
        g["17"] = {
            "class_type": "CFGGuider",
            "inputs": {
                "model": model_ref,
                "positive": ["9", 0],
                "negative": ["9", 1],
                "cfg": float(cfg.get("cfg", 1.0)),
            },
        }
        g["19"] = {
            "class_type": "ManualSigmas",
            "inputs": {"sigmas": cfg["sigmas"]},
        }
        g["24"] = {
            "class_type": "SamplerCustomAdvanced",
            "inputs": {
                "noise": ["16", 0],
                "guider": ["17", 0],
                "sampler": ["15", 0],
                "sigmas": ["19", 0],
                "latent_image": ["11", 0],
            },
        }

        if cfg.get("tiled_vae"):
            g["14"] = {
                "class_type": "VAEDecodeTiled",
                "inputs": {
                    "samples": ["24", 0],
                    "vae": ["3", 0],
                    "tile_size": 512,
                    "overlap": 64,
                    "temporal_size": 64,
                    "temporal_overlap": 8,
                },
            }
        else:
            g["14"] = {
                "class_type": "VAEDecode",
                "inputs": {"samples": ["24", 0], "vae": ["3", 0]},
            }

        img_ref: list[Any] = ["14", 0]

        if cfg.get("use_2x_upscale") and cfg.get("upscale_model_4k"):
            g["201"] = {
                "class_type": "UpscaleModelLoader",
                "inputs": {"model_name": cfg["upscale_model_4k"]},
            }
            g["202"] = {
                "class_type": "ImageUpscaleWithModel",
                "inputs": {"upscale_model": ["201", 0], "image": img_ref},
            }
            g["203"] = {
                "class_type": "ImageScale",
                "inputs": {
                    "image": ["202", 0],
                    "upscale_method": "lanczos",
                    "width": int(cfg["width"]),
                    "height": int(cfg["height"]),
                    "crop": "disabled",
                },
            }
            img_ref = ["203", 0]

        g["208"] = {
            "class_type": "easy cleanGpuUsed",
            "inputs": {"anything": img_ref},
        }
        g["22"] = {
            "class_type": "SaveImage",
            "inputs": {"images": ["208", 0], "filename_prefix": cfg["filename_prefix"]},
        }
        return g, "22"

    def export_ui_workflow(self, cfg: dict, dest_path: Path) -> None:
        api_graph, _ = self.compile_api_prompt(cfg)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_text(json.dumps(api_graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
