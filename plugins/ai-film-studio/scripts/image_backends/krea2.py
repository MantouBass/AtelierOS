"""Adapter for '▶▷Krea2-Lora双采极清USD放大.json' (Krea 2 Dual-Pass & Optional USD Upscale).

Krea 2 does NOT use external `1080p / 2k / 4k` resolution presets — its output size is
determined purely by `aspect` + `krea2_mode`:
1. `two_pass` (DEFAULT): Native ~1MP Pass 1 -> 1.5x bicubic latent upscale -> Pass 2
   (5 steps, euler/simple, denoise 0.5) -> VAEDecode (16:9 -> 1920x1088, 9:16 -> 1088x1920, 1:1 -> 1536x1536).
2. `usd_upscale` (OPTIONAL): Adds Stage 03 `UltimateSDUpscale` (OmniSR_X4_DIV2K, upscale_by=1.5,
   4 steps, euler/simple, denoise=0.2, 2x2 uniform tiling) on top of Pass 2 (16:9 -> 2880x1632,
   9:16 -> 1632x2880, 1:1 -> 2304x2304) for ultra-crisp micro-detail.

Supports rich checkpoint (`style`) + LoRA (`lora_preset` or custom `loras[]`) pairing tailored to
characters, quad-view turnarounds, landscapes, Guofeng, film realism, and anime.
"""

from __future__ import annotations

import copy
import json
import math
import random
from pathlib import Path
from typing import Any

from studio_config import WORKFLOWS_DIR, resolve_model_relpath

from .base import (
    IMAGE_RESOLUTION_PRESETS,
    RESOLUTION_SELECTOR_LABELS,
    ImageBackend,
    resolve_resolution_preset,
    round_to_multiple,
)

DEFAULT_KREA2_CLIP = "qwen3vl_4b_fp8_scaled.safetensors"
DEFAULT_KREA2_VAE = "qwen_image_vae.safetensors"
DEFAULT_KREA2_USD_UPSCALER = "OmniSR_X4_DIV2K.safetensors"
DEFAULT_KREA2_4K_UPSCALER = "OmniSR_X2_DIV2K.safetensors"

KREA2_MODES = ("two_pass", "usd_upscale")

# Native Pass 1 (~1 MP) base dimensions per aspect matching ▶▷Krea2-Lora双采极清USD放大.json:
# Pass 2 (1.5x latent) -> two_pass output; Stage 03 (1.5x USD) -> usd_upscale output.
KREA2_PASS1_BASE_BY_ASPECT: dict[str, tuple[int, int]] = {
    "16:9": (1280, 720),
    "9:16": (720, 1280),
    "1:1": (1024, 1024),
    "3:4": (896, 1152),
    "4:3": (1152, 896),
}


def _resolve_krea2_pass1_size(aspect: str) -> tuple[int, int]:
    key = str(aspect or "16:9").strip()
    if key in KREA2_PASS1_BASE_BY_ASPECT:
        return KREA2_PASS1_BASE_BY_ASPECT[key]
    parts = key.split(":")
    if len(parts) == 2:
        try:
            aw, ah = float(parts[0]), float(parts[1])
            if aw > 0 and ah > 0:
                base_area = 1024.0 * 1024.0
                p1_w = max(512, round_to_multiple(math.sqrt(base_area * (aw / ah)), 16))
                p1_h = max(512, round_to_multiple(math.sqrt(base_area * (ah / aw)), 16))
                return p1_w, p1_h
        except ValueError:
            pass
    return KREA2_PASS1_BASE_BY_ASPECT["16:9"]

# Checkpoints verified in ComfyUI/models/diffusion_models/Krea2/ & workflow Note #259
KREA2_STYLES: dict[str, dict[str, Any]] = {
    "cinematic_director": {
        "description": "默认推荐（电影导演构图）：Krea2-serendipity_v30 — 强镜头调度、空间深度、多主体分镜与角色LoRA兼容性极佳",
        "unet_name": r"Krea2\Krea2-serendipity_v30_int8_convrot.safetensors",
        "steps": 8,
        "sampler_name": "euler",
        "scheduler": "simple",
        "best_for": ["scene", "character", "keyframe", "storyboard"],
    },
    "asian_portrait": {
        "description": "东亚写实人物首选：Krea2-intorealismAsian_v1 — 精准保留中/日/泰东亚面部特征与辨识度，拒绝千人一面",
        "unet_name": r"Krea2\Krea2-intorealismAsian_krea2_v1_int8_convrot.safetensors",
        "steps": 8,
        "sampler_name": "euler",
        "scheduler": "simple",
        "best_for": ["character"],
    },
    "raw_film_skin": {
        "description": "RAW 电影胶片与皮肤毛孔质感：Krea2-moodyKrea2Mix_v8 — 超真实皮肤纹理、毛孔、发丝与衣料细节",
        "unet_name": r"Krea2\Krea2-moodyKrea2Mix_v8_int8_convrot.safetensors",
        "steps": 10,
        "sampler_name": "euler_ancestral",
        "scheduler": "beta",
        "best_for": ["character", "keyframe"],
    },
    "natural_camera": {
        "description": "日常真实相机高清：Krea2-日常相机Softrealism_v10 — 自然写实抓拍与现代都市人物/室内场景",
        "unet_name": r"Krea2\Krea2-日常相机Softrealism_v10_int8-★★★★真实高清.safetensors",
        "steps": 8,
        "sampler_name": "euler",
        "scheduler": "simple",
        "best_for": ["character", "scene"],
    },
    "beauty_aesthetic": {
        "description": "真实唯美高清：Krea2-AingmixKrea2Kroma_v10 — 适合古风/言情/唯美光影人像与诗意场景",
        "unet_name": r"Krea2\Krea2-AingmixKrea2Kroma_v10_int8_convrot-★★★真实唯美高清.safetensors",
        "steps": 8,
        "sampler_name": "euler",
        "scheduler": "simple",
        "best_for": ["character", "scene"],
    },
    "landscape_art": {
        "description": "史诗风景与概念艺术首选：Krea2-rayArtshoot_v5 — 全风格艺术表现力与宏大环境构图突出",
        "unet_name": r"Krea2\Krea2-rayArtshoot_v5_int8_convrot.safetensors",
        "steps": 8,
        "sampler_name": "er_sde",
        "scheduler": "simple",
        "best_for": ["scene", "style_motif", "vehicle"],
    },
    "minimal_realism": {
        "description": "纯粹极简写实相机：Krea2-kWALUAN_v08 — 无妥协写实基底，与风格 LoRA 叠搭极稳",
        "unet_name": r"Krea2\Krea2-kWALUAN_v08INT8_int8.safetensors",
        "steps": 11,
        "sampler_name": "euler",
        "scheduler": "simple",
        "best_for": ["scene", "prop", "character"],
    },
    "photo_flex": {
        "description": "通用照片写实+高 LoRA 兼容：Krea2-intorealismKrea2_v40 — 兼顾自然人物、环境与道具真实感",
        "unet_name": r"Krea2\Krea2-intorealismKrea2_v40_int8_convrot.safetensors",
        "steps": 10,
        "sampler_name": "euler",
        "scheduler": "simple",
        "best_for": ["character", "scene", "prop"],
    },
    "semi_anime": {
        "description": "半写实动漫质感：Krea2-kALUAN_v03 — 兼顾动画表现力与立体光影",
        "unet_name": r"Krea2\Krea2-kALUAN_v03INT8_int8.safetensors",
        "steps": 11,
        "sampler_name": "euler",
        "scheduler": "simple",
        "best_for": ["character", "scene"],
    },
    "anime_genesis": {
        "description": "纯 2D 动漫插画：Krea2-seeKrea2_genesis_v2 — Turbo 速度直出二次元番剧与角色立绘",
        "unet_name": r"Krea2\Krea2-seeKrea2_genesis_v2_int8_convrot.safetensors",
        "steps": 8,
        "sampler_name": "euler",
        "scheduler": "simple",
        "best_for": ["character", "scene", "style_motif"],
    },
}

# Local Krea2 LoRA recipes (ComfyUI/models/loras/Krea2-功能/) matched by screenplay subject/mood
KREA2_LORA_PRESETS: dict[str, dict[str, Any]] = {
    "none": {
        "description": "纯净主模型（不额外叠 LoRA）",
        "loras": [],
    },
    "quad_view": {
        "description": "角色四视图定妆专用（QuadView）：强约束多角度角色设定表一致性",
        "loras": [{"name": r"Krea2-功能\Krea2-四视图QuadView_krea2_v1.safetensors", "strength_model": 0.85}],
    },
    "guofeng_classic": {
        "description": "古韵国风优化：适合古装人物、汉唐宋明建筑、江湖茶肆与东方山河风景",
        "loras": [{"name": r"Krea2-功能\krea2_古韵国风优化版本.safetensors", "strength_model": 0.85}],
    },
    "epic_cinematic_light": {
        "description": "史诗电影柔光（MJ 影视柔光）：适合史诗风景空镜、大片光影氛围与电影感人像",
        "loras": [
            {
                "name": r"Krea2-功能\krea2-Cc-MJ-影视柔光（权重0.8-1.2人物柔光滤镜，史诗场景都可以出）.safetensors",
                "strength_model": 0.9,
            }
        ],
    },
    "mj_color_filter": {
        "description": "高级电影色彩滤镜（MJ 风格滤镜）：强化画面影调层次与大片高级感",
        "loras": [
            {
                "name": r"Krea2-功能\krea2-Cc-MJ-风格滤镜（单独使用时权重0.5-1.0，搭配使用建议权重1.0-1.1）      .safetensors",
                "strength_model": 0.75,
            }
        ],
    },
    "fantasy_realism": {
        "description": "真实幻想（0.55 不锁脸）：适合仙侠/奇幻/玄幻场景与角色，兼顾真实皮肤与幻想光影",
        "loras": [
            {
                "name": r"Krea2-功能\Kook_Krea-2-真实幻想（推荐lora权重0.5-0.7，0.5不锁脸，0.7锁脸）.safetensors",
                "strength_model": 0.55,
            }
        ],
    },
    "asian_hina_portrait": {
        "description": "亚洲精细人像（Hina v4）：强化东亚人物面部细节、清透肤质与东方神态",
        "loras": [{"name": r"Krea2-功能\Krea2-亚洲hina_krea2Turbo_lora_tqd_v4.0.safetensors", "strength_model": 0.7}],
    },
    "charm_style": {
        "description": "风情唯美氛围（Cc 风情万种风格）：适合精致古风/民国/都市剧情女主角氛围定妆",
        "loras": [{"name": r"Krea2-功能\krea2-Cc风情万种-风格（权重0.5-1.0）.safetensors", "strength_model": 0.65}],
    },
    "ins_portrait": {
        "description": "现代时尚人像（Cc Ins风）：优化现代人像肢体姿态与镜头自然感",
        "loras": [
            {
                "name": r"Krea2-功能\krea2-Cc-Ins风-人像（权重0.7-1.2，网红人像，肢体动作美观）.safetensors",
                "strength_model": 0.8,
            }
        ],
    },
    "anime_illustration": {
        "description": "二次元精细插画风（GPT Image 2 Anime）：动漫/国漫/轻小说视觉风格",
        "loras": [
            {"name": r"Krea2-功能\GPT_Image_2_Anime_Illustration_Style12138_c1-st6000.safetensors", "strength_model": 0.9}
        ],
    },
}


class Krea2Backend(ImageBackend):
    backend_id = "krea2"
    display_name = "Krea2-Lora双采极清 (默认二采 / 可选USD放大)"
    workflow_filename = "▶▷Krea2-Lora双采极清USD放大.json"
    strengths = (
        "极致电影摄影质感与东亚写实人像（原生双档：默认二采 two_pass / 可选二采+USD放大 usd_upscale，无 1080p/2k/4k 预设）；"
        "支持按剧本人物/四视图/古风/史诗风景/动漫智能选配主模型与 Krea2 专属 LoRA。"
    )

    def list_styles(self) -> dict[str, str]:
        out = {k: v["description"] for k, v in KREA2_STYLES.items()}
        out["_lora_presets"] = ", ".join(KREA2_LORA_PRESETS.keys())
        out["_modes"] = "two_pass (默认二采出图) | usd_upscale (可选 USD 分块精修放大)"
        return out

    def normalize_and_validate(self, job: dict, clean_gpu_after: bool = False) -> dict:
        style_name = str(job.get("style") or "cinematic_director").strip()
        if style_name not in KREA2_STYLES:
            raise ValueError(
                f"Unknown krea2 style '{style_name}'. Available: {list(KREA2_STYLES)}"
            )
        style = copy.deepcopy(KREA2_STYLES[style_name])

        krea2_mode = str(job.get("krea2_mode") or "two_pass").strip().lower()
        if krea2_mode not in KREA2_MODES:
            raise ValueError(f"Unknown krea2_mode '{krea2_mode}'. Choose from {KREA2_MODES}.")

        save_as = str(job.get("save_as") or job.get("id") or "krea2_anchor.png").strip()
        if not save_as.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            save_as += ".png"

        prompt = str(job.get("prompt") or "").strip()
        if not prompt:
            raise ValueError(f"Image asset '{save_as}' has an empty prompt.")

        aspect = str(job.get("aspect") or "16:9")
        # Krea 2 ignores 1080p/2k/4k presets; output dimensions come purely from aspect + krea2_mode
        # (unless explicit width & height are both supplied by advanced callers).
        pass2_scale = float(job.get("pass2_scale", 1.5))
        usd_scale = float(job.get("usd_scale", 1.5))

        if job.get("width") and job.get("height"):
            final_w = round_to_multiple(int(job["width"]), 16)
            final_h = round_to_multiple(int(job["height"]), 16)
            denom = pass2_scale * (usd_scale if krea2_mode == "usd_upscale" else 1.0)
            p1_w = max(512, round_to_multiple(final_w / denom, 16))
            p1_h = max(512, round_to_multiple(final_h / denom, 16))
            p2_w = round_to_multiple(p1_w * pass2_scale, 16)
            p2_h = round_to_multiple(p1_h * pass2_scale, 16)
        else:
            p1_w, p1_h = _resolve_krea2_pass1_size(aspect)
            p2_w = round_to_multiple(p1_w * pass2_scale, 16)
            p2_h = round_to_multiple(p1_h * pass2_scale, 16)
            if krea2_mode == "usd_upscale":
                final_w = round_to_multiple(p2_w * usd_scale, 16)
                final_h = round_to_multiple(p2_h * usd_scale, 16)
            else:
                final_w, final_h = p2_w, p2_h
        use_4k_omnisr = False

        unet_raw = str(job.get("unet_name") or style["unet_name"])
        clip_raw = str(job.get("clip_name") or DEFAULT_KREA2_CLIP)
        vae_raw = str(job.get("vae_name") or DEFAULT_KREA2_VAE)

        found_u, unet_name = resolve_model_relpath(["diffusion_models", "unet"], unet_raw)
        if not found_u:
            raise FileNotFoundError(f"Krea2 UNet '{unet_raw}' not found in models/diffusion_models")
        found_c, clip_name = resolve_model_relpath(["text_encoders", "clip"], clip_raw)
        if not found_c:
            raise FileNotFoundError(f"Krea2 CLIP '{clip_raw}' not found in models/text_encoders")
        found_v, vae_name = resolve_model_relpath(["vae"], vae_raw)
        if not found_v:
            raise FileNotFoundError(f"Krea2 VAE '{vae_raw}' not found in models/vae")

        # Resolve LoRAs from lora_preset (can be comma-separated e.g. 'quad_view,guofeng_classic') + explicit loras[]
        raw_loras: list[dict[str, Any]] = []
        lora_preset_raw = str(job.get("lora_preset") or "none").strip()
        if lora_preset_raw and lora_preset_raw.lower() != "none":
            for lp_key in [x.strip() for x in lora_preset_raw.split(",") if x.strip()]:
                if lp_key not in KREA2_LORA_PRESETS:
                    raise ValueError(
                        f"Unknown krea2 lora_preset '{lp_key}'. Available: {list(KREA2_LORA_PRESETS)}"
                    )
                raw_loras.extend(copy.deepcopy(KREA2_LORA_PRESETS[lp_key]["loras"]))
        if isinstance(job.get("loras"), list):
            for item in job["loras"]:
                raw_loras.append({"name": item, "strength_model": 0.8} if isinstance(item, str) else dict(item))

        norm_loras: list[dict[str, Any]] = []
        for item in raw_loras:
            lname = str(item.get("name") or "").strip()
            if not lname:
                continue
            found_l, resolved_l = resolve_model_relpath(["loras"], lname)
            if not found_l:
                raise FileNotFoundError(f"Krea2 LoRA '{lname}' not found in models/loras")
            norm_loras.append({
                "name": resolved_l,
                "strength_model": float(item.get("strength_model", item.get("strength", 0.8))),
            })

        upscale_model = ""
        if krea2_mode == "usd_upscale":
            up_req = str(job.get("usd_upscaler") or DEFAULT_KREA2_USD_UPSCALER)
            found_up, resolved_up = resolve_model_relpath(["upscale_models"], up_req)
            if not found_up:
                raise FileNotFoundError(f"Krea2 USD upscale model '{up_req}' not found in models/upscale_models")
            upscale_model = resolved_up
        elif use_4k_omnisr:
            up_req = str(job.get("upscale_model_4k") or DEFAULT_KREA2_4K_UPSCALER)
            found_up, resolved_up = resolve_model_relpath(["upscale_models"], up_req)
            if not found_up:
                raise FileNotFoundError(f"Krea2 4K upscale model '{up_req}' not found in models/upscale_models")
            upscale_model = resolved_up

        seed_val = int(job["seed"]) if job.get("seed") is not None else random.randint(1, 2**48 - 1)
        usd_seed = int(job["usd_seed"]) if job.get("usd_seed") is not None else ((seed_val + 666) & 0xFFFFFFFFFFFF)

        # Match workflow #193 SimpleMathDual+ formula: (a * c + 64 * d) / d with d=2 tile divisions
        usd_tile_div = max(1, int(job.get("usd_tile_div", 2)))
        usd_tile_w = round_to_multiple((p2_w * usd_scale + 64 * usd_tile_div) / usd_tile_div, 8)
        usd_tile_h = round_to_multiple((p2_h * usd_scale + 64 * usd_tile_div) / usd_tile_div, 8)

        stem = Path(save_as).stem
        return {
            "backend": self.backend_id,
            "style": style_name,
            "krea2_mode": krea2_mode,
            "lora_preset": lora_preset_raw,
            "save_as": save_as,
            "filename_prefix": str(job.get("filename_prefix") or f"Krea2_{stem}"),
            "prompt": prompt,
            "aspect": aspect,
            "resolution": krea2_mode,
            "pass1_width": p1_w,
            "pass1_height": p1_h,
            "pass2_width": p2_w,
            "pass2_height": p2_h,
            "width": final_w,
            "height": final_h,
            "pass2_scale": pass2_scale,
            "pass2_steps": int(job.get("pass2_steps", 5)),
            "pass2_denoise": float(job.get("pass2_denoise", 0.5)),
            "use_4k_omnisr": use_4k_omnisr,
            "upscale_model": upscale_model,
            "usd_scale": usd_scale,
            "usd_steps": int(job.get("usd_steps", 4)),
            "usd_denoise": float(job.get("usd_denoise", 0.2)),
            "usd_tile_w": usd_tile_w,
            "usd_tile_h": usd_tile_h,
            "usd_seed": usd_seed,
            "unet_name": unet_name,
            "clip_name": clip_name,
            "vae_name": vae_name,
            "loras": norm_loras,
            "steps": int(job.get("steps", style["steps"])),
            "cfg": float(job.get("cfg", 1.0)),
            "sampler_name": str(job.get("sampler_name", style["sampler_name"])),
            "scheduler": str(job.get("scheduler", style["scheduler"])),
            "seed": seed_val,
            "clean_gpu_after": bool(clean_gpu_after),
        }

    def compile_api_prompt(self, cfg: dict) -> tuple[dict, str]:
        g: dict[str, Any] = {
            "214": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": cfg["unet_name"], "weight_dtype": "default"},
            },
            "212": {
                "class_type": "CLIPLoader",
                "inputs": {"clip_name": cfg["clip_name"], "type": "krea2", "device": "default"},
            },
            "213": {
                "class_type": "VAELoader",
                "inputs": {"vae_name": cfg["vae_name"]},
            },
        }

        model_ref: list[Any] = ["214", 0]
        for idx, lora in enumerate(cfg.get("loras") or [], 1):
            lid = f"217_{idx}"
            g[lid] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {
                    "model": model_ref,
                    "lora_name": lora["name"],
                    "strength_model": float(lora["strength_model"]),
                },
            }
            model_ref = [lid, 0]

        g["215"] = {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["212", 0], "text": cfg["prompt"]},
        }
        g["209"] = {
            "class_type": "ConditioningZeroOut",
            "inputs": {"conditioning": ["215", 0]},
        }
        g["210"] = {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": int(cfg["pass1_width"]), "height": int(cfg["pass1_height"]), "batch_size": 1},
        }
        # Pass 1 (01一采出图)
        g["203"] = {
            "class_type": "KSampler",
            "inputs": {
                "model": model_ref,
                "positive": ["215", 0],
                "negative": ["209", 0],
                "latent_image": ["210", 0],
                "seed": int(cfg["seed"]),
                "steps": int(cfg["steps"]),
                "cfg": float(cfg.get("cfg", 1.0)),
                "sampler_name": cfg["sampler_name"],
                "scheduler": cfg["scheduler"],
                "denoise": 1.0,
            },
        }
        # Pass 2 (02二采出图 — Default output tier)
        g["222"] = {
            "class_type": "LatentUpscaleBy",
            "inputs": {
                "samples": ["203", 0],
                "upscale_method": "bicubic",
                "scale_by": float(cfg.get("pass2_scale", 1.5)),
            },
        }
        g["221"] = {
            "class_type": "KSampler",
            "inputs": {
                "model": model_ref,
                "positive": ["215", 0],
                "negative": ["209", 0],
                "latent_image": ["222", 0],
                "seed": int(cfg["seed"]),
                "steps": int(cfg.get("pass2_steps", 5)),
                "cfg": float(cfg.get("cfg", 1.0)),
                "sampler_name": "euler",
                "scheduler": "simple",
                "denoise": float(cfg.get("pass2_denoise", 0.5)),
            },
        }
        p2_mp = (cfg["pass2_width"] * cfg["pass2_height"]) / 1_000_000.0
        if p2_mp > 2.5:
            g["223"] = {
                "class_type": "VAEDecodeTiled",
                "inputs": {
                    "samples": ["221", 0],
                    "vae": ["213", 0],
                    "tile_size": 512,
                    "overlap": 64,
                    "temporal_size": 64,
                    "temporal_overlap": 8,
                },
            }
        else:
            g["223"] = {
                "class_type": "VAEDecode",
                "inputs": {"samples": ["221", 0], "vae": ["213", 0]},
            }

        img_ref: list[Any] = ["223", 0]

        if cfg["krea2_mode"] == "usd_upscale":
            # Optional Stage 03: UltimateSDUpscale (exact parameters from workflow #191/#199)
            g["191"] = {
                "class_type": "UpscaleModelLoader",
                "inputs": {"model_name": cfg["upscale_model"]},
            }
            g["199"] = {
                "class_type": "UltimateSDUpscale",
                "inputs": {
                    "image": img_ref,
                    "model": model_ref,
                    "positive": ["215", 0],
                    "negative": ["209", 0],
                    "vae": ["213", 0],
                    "upscale_by": float(cfg.get("usd_scale", 1.5)),
                    "seed": int(cfg["usd_seed"]),
                    "steps": int(cfg.get("usd_steps", 4)),
                    "cfg": float(cfg.get("cfg", 1.0)),
                    "sampler_name": "euler",
                    "scheduler": "simple",
                    "denoise": float(cfg.get("usd_denoise", 0.2)),
                    "upscale_model": ["191", 0],
                    "mode_type": "Linear",
                    "tile_width": int(cfg["usd_tile_w"]),
                    "tile_height": int(cfg["usd_tile_h"]),
                    "mask_blur": 16,
                    "tile_padding": 64,
                    "seam_fix_mode": "None",
                    "seam_fix_denoise": 1.0,
                    "seam_fix_width": 64,
                    "seam_fix_mask_blur": 8,
                    "seam_fix_padding": 16,
                    "force_uniform_tiles": True,
                    "tiled_decode": False,
                    "batch_size": 1,
                },
            }
            img_ref = ["199", 0]
            # Fit cleanly to exact 1080p/2k/4k dimensions
            g["229"] = {
                "class_type": "ImageScale",
                "inputs": {
                    "image": img_ref,
                    "upscale_method": "lanczos",
                    "width": int(cfg["width"]),
                    "height": int(cfg["height"]),
                    "crop": "disabled",
                },
            }
            img_ref = ["229", 0]
        elif cfg.get("use_4k_omnisr") and cfg.get("upscale_model"):
            g["226"] = {
                "class_type": "UpscaleModelLoader",
                "inputs": {"model_name": cfg["upscale_model"]},
            }
            g["227"] = {
                "class_type": "ImageUpscaleWithModel",
                "inputs": {"upscale_model": ["226", 0], "image": img_ref},
            }
            g["228"] = {
                "class_type": "ImageScale",
                "inputs": {
                    "image": ["227", 0],
                    "upscale_method": "lanczos",
                    "width": int(cfg["width"]),
                    "height": int(cfg["height"]),
                    "crop": "disabled",
                },
            }
            img_ref = ["228", 0]
        elif (cfg["pass2_width"], cfg["pass2_height"]) != (cfg["width"], cfg["height"]):
            g["228"] = {
                "class_type": "ImageScale",
                "inputs": {
                    "image": img_ref,
                    "upscale_method": "lanczos",
                    "width": int(cfg["width"]),
                    "height": int(cfg["height"]),
                    "crop": "disabled",
                },
            }
            img_ref = ["228", 0]

        g["230"] = {
            "class_type": "easy cleanGpuUsed",
            "inputs": {"anything": img_ref},
        }
        g["220"] = {
            "class_type": "SaveImage",
            "inputs": {"images": ["230", 0], "filename_prefix": cfg["filename_prefix"]},
        }
        return g, "220"

    def export_ui_workflow(self, cfg: dict, dest_path: Path) -> None:
        api_graph, _ = self.compile_api_prompt(cfg)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_text(json.dumps(api_graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
