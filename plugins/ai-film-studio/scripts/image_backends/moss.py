"""Adapter for 'MOSS-Image-Spectrum.json':
1. Primary T2I workflow: MOSS-Image-SFT 25-step + Spectrum Adaptive + Comfy Kitchen Attention + SLG(22)
   with unified 1080p / 2k / 4k resolution presets (4k uses 1080p base + OmniSR_X2_DIV2K 2x upscale).
2. Optional On-Demand Detail Repair workflow (OFF by default): ZIT Local Inpainting ('高分局部修复Z')
   using GH_MaskCropV2 -> 图像缩放范围孤海(1024..2048, /32) -> 图像缩放V2_孤海 -> optional WD14Tagger
   -> ZiT-超越真实BEYOND REALITY-V30 (8 steps, CFG 1.0, euler/simple, denoise 0.5) -> GH_CropRestore.
"""

from __future__ import annotations

import copy
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from studio_config import INPUT_DIR, MOSS_PROMPT_COMPILER, WORKFLOWS_DIR, resolve_model_relpath

from .base import (
    IMAGE_RESOLUTION_PRESETS,
    RESOLUTION_SELECTOR_LABELS,
    ImageBackend,
    resolve_resolution_preset,
)

DEFAULT_NEGATIVE = (
    "worst quality, bad anatomy, watermark, jpeg artifact, amputee, severed hands, severed feet, "
    "twisted arms, twisted legs, multiple arms, multiple fingers, multiple thighs, oily skin, "
    "text, subtitles, captions, logo, signature, UI overlay, floating letters, Chinese characters, "
    "English letters, borders, frames"
)

DEFAULT_SPECTRUM_PARAMS: dict[str, Any] = {
    "warmup_steps": 7,
    "detail_guard_steps": 1,
    "tail_actual_steps": 1,
    "post_guard_horizon_cap": 2,
    "window_size": 2.0,
    "flex_window": 0.5,
    "cache_device": "main_device",
    "error_tolerance": 1.0,
    "debug": False,
    "warn_unverified_sampler": False,
}

DEFAULT_ZIT_PARAMS: dict[str, Any] = {
    "unet_name": r"z_image\ZiT-超越真实BEYOND REALITY-V30.safetensors",
    "clip_name": "qwen_3_4b.safetensors",
    "clip_type": "lumina2",
    "vae_name": "ae.safetensors",
    "steps": 8,
    "cfg": 1.0,
    "sampler_name": "euler",
    "scheduler": "simple",
    "denoise": 0.5,
    "expand_ratio": 1.2,
    "fill_holes": True,
    "crop_min_edge": 1024,
    "crop_max_edge": 2048,
    "crop_divisible": 32,
    "restore_expand_pct": 4,
    "restore_feather_pct": 5,
    "color_restore_strength": 1.0,
    "use_wd14": True,
    "wd14_model": "wd-vit-tagger-v3",
    "wd14_threshold": 0.35,
    "wd14_char_threshold": 0.85,
}

MOSS_SPECTRUM_STYLES: dict[str, dict[str, Any]] = {
    "paxsinica_v3": {
        "description": "默认推荐（MOSS-Image-Spectrum 原配）：Moss-PaxSinica V3 int8 + Spectrum 25步加速，影视质感/人像/国风与写实兼优",
        "unet_name": r"Moss_image\Moss-PaxSinica_V3_int8_convrot-25步★★★★.safetensors",
        "loras": [],
        "steps": 25,
        "cfg": 2.5,
        "sampler_name": "er_sde",
        "scheduler": "simple",
        "slg_single_layers": "22",
        "use_spectrum": True,
    },
    "sft_guanlan": {
        "description": "官方 SFT + 观澜 LoRA（Spectrum 25步加速）：高提示词/四视图布局服从度，国风与影视定妆通用",
        "unet_name": r"Moss_image\moss_image_sft_int8_convrot.safetensors",
        "loras": [{"name": r"Moss_image\KOOK-MOSS-SFT-观澜.safetensors", "strength_model": 1.0}],
        "steps": 25,
        "cfg": 2.5,
        "sampler_name": "er_sde",
        "scheduler": "simple",
        "slg_single_layers": "22",
        "use_spectrum": True,
    },
    "sft_base": {
        "description": "官方纯净 MOSS SFT int8（无 LoRA，Spectrum 25步）：严格忠实提示词与多主体构图",
        "unet_name": r"Moss_image\moss_image_sft_int8_convrot.safetensors",
        "loras": [],
        "steps": 25,
        "cfg": 2.5,
        "sampler_name": "er_sde",
        "scheduler": "simple",
        "slg_single_layers": "22",
        "use_spectrum": True,
    },
    "refined_realism": {
        "description": "绮真 RefinedRealism v3 int8（Spectrum 25步）：真人影视写实人像与自然皮肤纹理",
        "unet_name": r"Moss_image\Moss-绮真RefinedRealism_v3050steps_int8-25步★★★.safetensors",
        "loras": [],
        "steps": 25,
        "cfg": 2.5,
        "sampler_name": "er_sde",
        "scheduler": "simple",
        "slg_single_layers": "22",
        "use_spectrum": True,
    },
    "dirty_realism": {
        "description": "DirtyMoss V2 强写实摄影（Spectrum 25步）：粗粝纪实人物、街景与自然颗粒真实感",
        "unet_name": r"Moss_image\Moss-dirtyMossV2_int8_convrot-25步★★★★.safetensors",
        "loras": [],
        "steps": 25,
        "cfg": 2.5,
        "sampler_name": "er_sde",
        "scheduler": "simple",
        "slg_single_layers": "22",
        "use_spectrum": True,
    },
    "photographic": {
        "description": "自然光学摄影（Moss-Photographic，Spectrum 25步）：自然风景、外景建筑与自然光人像",
        "unet_name": r"Moss_image\Moss-Photographic_sftInt810_int8-25步★★★.safetensors",
        "loras": [],
        "steps": 25,
        "cfg": 2.5,
        "sampler_name": "er_sde",
        "scheduler": "simple",
        "slg_single_layers": "22",
        "use_spectrum": True,
    },
    "moody_cinema": {
        "description": "暗调情绪电影大片（Moss-Moody-Mix V6，Spectrum 25步）：悬疑/雨夜/强明暗对比电影场景",
        "unet_name": r"Moss_image\Moss-Moody-Mix-V6_int8_convrot-25步★★★.safetensors",
        "loras": [],
        "steps": 25,
        "cfg": 2.5,
        "sampler_name": "er_sde",
        "scheduler": "simple",
        "slg_single_layers": "22",
        "use_spectrum": True,
    },
    "ray_art": {
        "description": "史诗风景与造型艺术（Moss-RayArtshoot v1.2，Spectrum 25步）：大场景概念美术与强艺术张力",
        "unet_name": r"Moss_image\Moss-RayArtshoot_v1.2_int8_convrot-25步★★★.safetensors",
        "loras": [],
        "steps": 25,
        "cfg": 2.5,
        "sampler_name": "er_sde",
        "scheduler": "simple",
        "slg_single_layers": "22",
        "use_spectrum": True,
    },
    "anime_oneobsession": {
        "description": "OneObsession 2D 动漫/番剧（Spectrum 25步）：高精细二次元与动画角色定妆",
        "unet_name": r"Moss_image\Moss-OneObsession_MOSS_BASE_v1-INT8-25步动漫★★★★.safetensors",
        "loras": [],
        "steps": 25,
        "cfg": 2.5,
        "sampler_name": "er_sde",
        "scheduler": "simple",
        "slg_single_layers": "22",
        "use_spectrum": True,
    },
    "turbo_8step": {
        "description": "极速 8 步预览档（Moss_Turbo-winpic v1 int8）：快速试构图与抽卡预览",
        "unet_name": r"Moss_image\Moss_Turbo-winpic_v1_int8-8步★★.safetensors",
        "loras": [],
        "steps": 8,
        "cfg": 1.5,
        "sampler_name": "er_sde",
        "scheduler": "simple",
        "slg_single_layers": "",
        "use_spectrum": False,
    },
}

# Local MOSS LoRA recipes (ComfyUI/models/loras/Moss_image/) stackable on any MOSS checkpoint
MOSS_LORA_PRESETS: dict[str, dict[str, Any]] = {
    "none": {
        "description": "纯净主模型（不额外叠 LoRA）",
        "loras": [],
        "trigger": "",
    },
    "guanlan": {
        "description": "国风观澜（KOOK-MOSS-SFT-观澜）：强化国风古装、东方山水意境与画质层次",
        "loras": [{"name": r"Moss_image\KOOK-MOSS-SFT-观澜.safetensors", "strength_model": 0.85}],
        "trigger": "",
    },
    "retro_film": {
        "description": "复古电影胶片（TJFilm Style）：年代剧/港风/文艺电影颗粒与暖调胶片色",
        "loras": [{"name": r"Moss_image\复古电影胶片TJFilm Style_Moss_V1.safetensors", "strength_model": 0.8}],
        "trigger": "",
    },
    "canon_real": {
        "description": "佳能单反超写实（canon_moss，自动追加触发词 c2n0n）：纪实人像与自然风光相机质感",
        "loras": [{"name": r"Moss_image\佳能超现实0.7 canon_moss 触发词c2n0n.safetensors", "strength_model": 0.7}],
        "trigger": "c2n0n",
    },
    "ultra_real": {
        "description": "超现实材质光影（ultra_real_moss_v2）：强化皮肤纹理、布料材质与真实光影",
        "loras": [{"name": r"Moss_image\超现实  ultra_real_moss_v2.safetensors", "strength_model": 0.7}],
        "trigger": "",
    },
    "feverdream": {
        "description": "狂热梦境（feverdream）：奇幻/梦境/超现实意境风景与氛围大片",
        "loras": [{"name": r"Moss_image\狂热梦境（0.8-1.2）feverdream-epoch-07.safetensors", "strength_model": 0.85}],
        "trigger": "",
    },
    "realism_slider": {
        "description": "写实感增强滑块（Realism Slider +1.5）：在任意主模型上微调增强照片真实感",
        "loras": [{"name": r"Moss_image\真实感滑块-2+4.5  PornMaster_Moss_Realism_slider_V1.safetensors", "strength_model": 1.5}],
        "trigger": "",
    },
    "nice_portrait": {
        "description": "柔和清新人像（nicegirls_v2）：柔和自然的女性人物定妆照",
        "loras": [{"name": r"Moss_image\好女孩0.6 nicegirls_v2_moss.safetensors", "strength_model": 0.6}],
        "trigger": "",
    },
}

# Friendly aliases from legacy moss_yz style keys so existing project.json files migrate cleanly
STYLE_ALIASES: dict[str, str] = {
    "sft_8step_fast": "turbo_8step",
    "base_guanlan": "sft_guanlan",
    "anime_miaomiao": "anime_oneobsession",
}

DEFAULT_UPSCALE_MODEL_4K = "OmniSR_X2_DIV2K.safetensors"


def _compile_layout_draft_if_needed(layout_draft: dict | str) -> tuple[str, int | None, int | None]:
    """Compile a MOSS-Image spatial layout draft via moss-image-prompt-enhancer if available."""
    if isinstance(layout_draft, (str, Path)):
        draft_path = Path(layout_draft).expanduser().resolve()
        draft_obj = json.loads(draft_path.read_text(encoding="utf-8"))
    elif isinstance(layout_draft, dict):
        draft_obj = layout_draft
        draft_path = None
    else:
        raise ValueError("moss_layout_draft must be a dict or file path.")

    width = draft_obj.get("width")
    height = draft_obj.get("height")
    if not MOSS_PROMPT_COMPILER.is_file():
        raise FileNotFoundError(f"MOSS layout compiler not found at {MOSS_PROMPT_COMPILER}")

    with tempfile.TemporaryDirectory(prefix="moss_layout_") as tmp:
        in_json = draft_path or (Path(tmp) / "draft.json")
        if draft_path is None:
            in_json.write_text(json.dumps(draft_obj, ensure_ascii=False, indent=2), encoding="utf-8")
        out_txt = Path(tmp) / "compiled.txt"
        proc = subprocess.run(
            [sys.executable, str(MOSS_PROMPT_COMPILER), str(in_json), "--output", str(out_txt)],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if proc.returncode != 0:
            raise ValueError(f"MOSS layout draft validation failed:\n{proc.stderr or proc.stdout}")
        compiled = out_txt.read_text(encoding="utf-8").strip()
    return compiled, (int(width) if width else None), (int(height) if height else None)


class MossBackend(ImageBackend):
    backend_id = "moss"
    display_name = "MOSS-Image-Spectrum (25步加速 + ZIT局部修复)"
    workflow_filename = "MOSS-Image-Spectrum.json"
    strengths = (
        "MOSS-Image-Spectrum 主文生图流（PaxSinica V3 / SFT / 绮真 / 动漫，Comfy Kitchen Attention + "
        "SLG + Spectrum Adaptive 25步加速，统一 1080p / 2k / 4k 三档直出）；配套按需开启的 ZIT 高分局部修复工作流。"
    )

    def list_styles(self) -> dict[str, str]:
        out = {k: v["description"] for k, v in MOSS_SPECTRUM_STYLES.items()}
        out["_lora_presets"] = ", ".join(MOSS_LORA_PRESETS.keys())
        return out

    def normalize_and_validate(self, job: dict, clean_gpu_after: bool = False) -> dict:
        raw_style = str(job.get("style") or "paxsinica_v3").strip()
        style_name = STYLE_ALIASES.get(raw_style, raw_style)
        if style_name not in MOSS_SPECTRUM_STYLES:
            raise ValueError(
                f"Unknown moss style '{raw_style}'. Available: {list(MOSS_SPECTRUM_STYLES)}"
            )
        style = copy.deepcopy(MOSS_SPECTRUM_STYLES[style_name])

        save_as = str(job.get("save_as") or job.get("id") or "moss_anchor.png").strip()
        if not save_as.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            save_as += ".png"

        prompt = str(job.get("prompt") or "").strip()
        explicit_w = job.get("width")
        explicit_h = job.get("height")
        if job.get("moss_layout_draft") is not None:
            compiled_prompt, lw, lh = _compile_layout_draft_if_needed(job["moss_layout_draft"])
            prompt = compiled_prompt
            # When resolution preset is explicitly requested, honor the preset over draft canvas size
            if not job.get("resolution"):
                explicit_w = explicit_w or lw
                explicit_h = explicit_h or lh

        if not prompt:
            raise ValueError(f"Image asset '{save_as}' has an empty prompt.")

        aspect = str(job.get("aspect") or "16:9")
        resolution_preset = str(job.get("resolution") or "1080p").strip().lower()
        res_info = resolve_resolution_preset(
            resolution=resolution_preset if resolution_preset in IMAGE_RESOLUTION_PRESETS else None,
            aspect=aspect,
            megapixels=job.get("megapixels"),
            multiple=16,
            width=explicit_w,
            height=explicit_h,
        )

        unet_raw = str(job.get("unet_name") or style["unet_name"])
        clip_raw = str(job.get("clip_name") or "qwen3.5_9b_int8_convrot.safetensors")
        vae_raw = str(job.get("vae_name") or "flux2-vae_small.safetensors")

        found_unet, unet_name = resolve_model_relpath(["diffusion_models", "unet"], unet_raw)
        if not found_unet:
            raise FileNotFoundError(f"MOSS-Spectrum UNet '{unet_raw}' not found in models/diffusion_models")

        found_clip, clip_name = resolve_model_relpath(["text_encoders", "clip"], clip_raw)
        if not found_clip:
            # Fallback to heretic clip if primary not present
            found_clip, clip_name = resolve_model_relpath(
                ["text_encoders", "clip"], "qwen3.5_9b_ultra_uncensored_heretic_int8_convrot.safetensors"
            )
            if not found_clip:
                raise FileNotFoundError(f"MOSS-Spectrum CLIP '{clip_raw}' not found in models/text_encoders")

        found_vae, vae_name = resolve_model_relpath(["vae"], vae_raw)
        if not found_vae:
            found_vae, vae_name = resolve_model_relpath(["vae"], "flux2-vae.safetensors")
            if not found_vae:
                raise FileNotFoundError(f"MOSS-Spectrum VAE '{vae_raw}' not found in models/vae")

        loras = copy.deepcopy(job["loras"]) if isinstance(job.get("loras"), list) else copy.deepcopy(style["loras"])
        lora_preset_raw = str(job.get("lora_preset") or "none").strip()
        if lora_preset_raw and lora_preset_raw.lower() != "none":
            for lp_key in [x.strip() for x in lora_preset_raw.split(",") if x.strip()]:
                if lp_key not in MOSS_LORA_PRESETS:
                    raise ValueError(
                        f"Unknown moss lora_preset '{lp_key}'. Available: {list(MOSS_LORA_PRESETS)}"
                    )
                lp_info = MOSS_LORA_PRESETS[lp_key]
                loras.extend(copy.deepcopy(lp_info["loras"]))
                trig = str(lp_info.get("trigger") or "").strip()
                if trig and trig.lower() not in prompt.lower():
                    prompt = f"{trig}, {prompt}"

        norm_loras = []
        seen_loras: set[str] = set()
        for item in loras:
            if isinstance(item, str):
                item = {"name": item, "strength_model": 1.0}
            lname = str(item.get("name") or "").strip()
            if lname:
                found_l, resolved_l = resolve_model_relpath(["loras"], lname)
                if not found_l:
                    raise FileNotFoundError(f"MOSS-Spectrum LoRA '{lname}' not found in models/loras")
                if resolved_l.lower() in seen_loras:
                    continue
                seen_loras.add(resolved_l.lower())
                norm_loras.append({
                    "name": resolved_l,
                    "strength_model": float(item.get("strength_model", item.get("strength", 1.0))),
                })

        upscale_model_4k = ""
        if res_info["use_2x_upscale"]:
            up_req = str(job.get("upscale_model_4k") or DEFAULT_UPSCALE_MODEL_4K)
            found_up, resolved_up = resolve_model_relpath(["upscale_models"], up_req)
            if not found_up:
                raise FileNotFoundError(
                    f"4K upscale model '{up_req}' not found in models/upscale_models"
                )
            upscale_model_4k = resolved_up

        gen_mp = (res_info["gen_width"] * res_info["gen_height"]) / 1_000_000.0
        spectrum_cfg = copy.deepcopy(DEFAULT_SPECTRUM_PARAMS)
        if isinstance(job.get("spectrum"), dict):
            spectrum_cfg.update(job["spectrum"])
        # For high-MP 2K native generation (>2.5 MP), offload Spectrum cache to prevent 16GB VRAM spikes
        if gen_mp > 2.5 and not (isinstance(job.get("spectrum"), dict) and "cache_device" in job["spectrum"]):
            spectrum_cfg["cache_device"] = "offload_device"

        seed_val = job.get("seed")
        if seed_val is None:
            seed_val = random.randint(1, 2**48 - 1)
        else:
            seed_val = int(seed_val)

        stem = Path(save_as).stem
        return {
            "backend": self.backend_id,
            "style": style_name,
            "save_as": save_as,
            "filename_prefix": str(job.get("filename_prefix") or f"Moss_{stem}"),
            "prompt": prompt,
            "negative_prompt": str(
                job.get("negative_prompt") if job.get("negative_prompt") is not None else DEFAULT_NEGATIVE
            ),
            "aspect": aspect,
            "resolution": res_info["resolution_preset"],
            "gen_width": res_info["gen_width"],
            "gen_height": res_info["gen_height"],
            "width": res_info["width"],
            "height": res_info["height"],
            "megapixels": round(gen_mp, 2),
            "use_2x_upscale": res_info["use_2x_upscale"],
            "upscale_model_4k": upscale_model_4k,
            "tiled_vae": bool(job.get("tiled_vae", gen_mp > 2.5)),
            "unet_name": unet_name,
            "clip_name": clip_name,
            "vae_name": vae_name,
            "loras": norm_loras,
            "attention": str(job.get("attention") or "comfy kitchen attention"),
            "slg_double_layers": str(job.get("slg_double_layers", "")),
            "slg_single_layers": str(job.get("slg_single_layers", style.get("slg_single_layers", "22"))),
            "slg_start_percent": float(job.get("slg_start_percent", 0.0)),
            "slg_end_percent": float(job.get("slg_end_percent", 1.0)),
            "use_spectrum": bool(job.get("use_spectrum", style.get("use_spectrum", True))),
            "spectrum": spectrum_cfg,
            "steps": int(job.get("steps", style["steps"])),
            "cfg": float(job.get("cfg", style["cfg"])),
            "sampler_name": str(job.get("sampler_name", style["sampler_name"])),
            "scheduler": str(job.get("scheduler", style["scheduler"])),
            "denoise": float(job.get("denoise", 1.0)),
            "seed": seed_val,
            "clean_gpu_after": bool(clean_gpu_after),
        }

    def compile_api_prompt(self, cfg: dict) -> tuple[dict, str]:
        g: dict[str, Any] = {
            "28": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": cfg["unet_name"], "weight_dtype": "default"},
            },
            "29": {
                "class_type": "CLIPLoader",
                "inputs": {"clip_name": cfg["clip_name"], "type": "moss_image", "device": "default"},
            },
            "27": {
                "class_type": "VAELoader",
                "inputs": {"vae_name": cfg["vae_name"]},
            },
        }

        model_ref: list[Any] = ["28", 0]
        # Optional LoRA chain
        for idx, lora in enumerate(cfg.get("loras") or [], 1):
            lid = f"9{idx}"
            g[lid] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {
                    "model": model_ref,
                    "lora_name": lora["name"],
                    "strength_model": float(lora["strength_model"]),
                },
            }
            model_ref = [lid, 0]

        # #109 ModelAttentionBackend ("comfy kitchen attention")
        g["109"] = {
            "class_type": "ModelAttentionBackend",
            "inputs": {"model": model_ref, "attention": cfg["attention"]},
        }
        model_ref = ["109", 0]

        # #110 SkipLayerGuidanceDiTSimple
        if cfg.get("slg_single_layers") or cfg.get("slg_double_layers"):
            g["110"] = {
                "class_type": "SkipLayerGuidanceDiTSimple",
                "inputs": {
                    "model": model_ref,
                    "double_layers": str(cfg.get("slg_double_layers") or ""),
                    "single_layers": str(cfg.get("slg_single_layers") or ""),
                    "start_percent": float(cfg.get("slg_start_percent", 0.0)),
                    "end_percent": float(cfg.get("slg_end_percent", 1.0)),
                },
            }
            model_ref = ["110", 0]

        # #30 SpectrumMOSSImageAdaptive
        if cfg.get("use_spectrum", True):
            sp = cfg.get("spectrum") or DEFAULT_SPECTRUM_PARAMS
            g["30"] = {
                "class_type": "SpectrumMOSSImageAdaptive",
                "inputs": {
                    "model": model_ref,
                    "warmup_steps": int(sp.get("warmup_steps", 7)),
                    "detail_guard_steps": int(sp.get("detail_guard_steps", 1)),
                    "tail_actual_steps": int(sp.get("tail_actual_steps", 1)),
                    "post_guard_horizon_cap": int(sp.get("post_guard_horizon_cap", 2)),
                    "window_size": float(sp.get("window_size", 2.0)),
                    "flex_window": float(sp.get("flex_window", 0.5)),
                    "cache_device": str(sp.get("cache_device", "main_device")),
                    "error_tolerance": float(sp.get("error_tolerance", 1.0)),
                    "debug": bool(sp.get("debug", False)),
                    "warn_unverified_sampler": bool(sp.get("warn_unverified_sampler", False)),
                },
            }
            model_ref = ["30", 0]

        g["25"] = {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["29", 0], "text": cfg["prompt"]},
        }
        g["26"] = {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["29", 0], "text": cfg["negative_prompt"]},
        }
        g["22"] = {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": int(cfg["gen_width"]), "height": int(cfg["gen_height"]), "batch_size": 1},
        }
        g["16"] = {
            "class_type": "KSampler",
            "inputs": {
                "model": model_ref,
                "positive": ["25", 0],
                "negative": ["26", 0],
                "latent_image": ["22", 0],
                "seed": int(cfg["seed"]),
                "steps": int(cfg["steps"]),
                "cfg": float(cfg["cfg"]),
                "sampler_name": cfg["sampler_name"],
                "scheduler": cfg["scheduler"],
                "denoise": float(cfg.get("denoise", 1.0)),
            },
        }

        if cfg.get("tiled_vae"):
            g["23"] = {
                "class_type": "VAEDecodeTiled",
                "inputs": {
                    "samples": ["16", 0],
                    "vae": ["27", 0],
                    "tile_size": 512,
                    "overlap": 64,
                    "temporal_size": 64,
                    "temporal_overlap": 8,
                },
            }
        else:
            g["23"] = {
                "class_type": "VAEDecode",
                "inputs": {"samples": ["16", 0], "vae": ["27", 0]},
            }

        img_ref: list[Any] = ["23", 0]

        # 4K preset: fast, OOM-safe 2x upscale via OmniSR_X2_DIV2K + exact lanczos target fit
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

        # #208 easy cleanGpuUsed
        g["208"] = {
            "class_type": "easy cleanGpuUsed",
            "inputs": {"anything": img_ref},
        }
        img_ref = ["208", 0]

        # #124 SaveImage
        g["124"] = {
            "class_type": "SaveImage",
            "inputs": {"images": img_ref, "filename_prefix": cfg["filename_prefix"]},
        }
        return g, "124"

    def export_ui_workflow(self, cfg: dict, dest_path: Path) -> None:
        tpl_path = WORKFLOWS_DIR / self.workflow_filename
        if not tpl_path.is_file():
            api_graph, _ = self.compile_api_prompt(cfg)
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            dest_path.write_text(json.dumps(api_graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"[MOSS-Spectrum] UI template not found; exported API JSON -> {dest_path}")
            return

        wf = json.loads(tpl_path.read_text(encoding="utf-8"))
        aspect_label = RESOLUTION_SELECTOR_LABELS.get(cfg["aspect"], "16:9 (Widescreen)")
        for node in wf.get("nodes", []):
            nid = node.get("id")
            ntype = node.get("type")
            if nid == 28 and ntype == "UNETLoader":
                node["widgets_values"] = [cfg["unet_name"], "default"]
            elif nid == 29 and ntype == "CLIPLoader":
                node["widgets_values"] = [cfg["clip_name"], "moss_image", "default"]
            elif nid == 27 and ntype == "VAELoader":
                node["widgets_values"] = [cfg["vae_name"]]
            elif nid == 25 and ntype == "CLIPTextEncode":
                node["widgets_values"] = [cfg["prompt"]]
            elif nid == 26 and ntype == "CLIPTextEncode":
                node["widgets_values"] = [cfg["negative_prompt"]]
            elif nid == 19 and ntype == "ResolutionSelector":
                node["widgets_values"] = [aspect_label, cfg["megapixels"], 16]
            elif nid == 20 and ntype == "Seed (rgthree)":
                node["widgets_values"] = [int(cfg["seed"]), "", "", ""]
            elif nid == 16 and ntype == "KSampler":
                node["widgets_values"] = [
                    int(cfg["seed"]),
                    "fixed",
                    int(cfg["steps"]),
                    float(cfg["cfg"]),
                    cfg["sampler_name"],
                    cfg["scheduler"],
                    float(cfg.get("denoise", 1.0)),
                ]
            elif nid == 124 and ntype == "SaveImage":
                node["widgets_values"] = [cfg["filename_prefix"]]
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_text(json.dumps(wf, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Secondary On-Demand Workflow: ZIT Local Detail Repair ('高分局部修复Z')
# ---------------------------------------------------------------------------

def parse_bboxes(raw_bbox: str) -> list[tuple[float, float, float, float]]:
    """Parse one or more boxes 'x1,y1,x2,y2;x1,y1,x2,y2' (normalized 0..1 or pixel coordinates)."""
    boxes: list[tuple[float, float, float, float]] = []
    for chunk in str(raw_bbox or "").replace("|", ";").split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = [float(x.strip()) for x in chunk.split(",") if x.strip()]
        if len(parts) != 4:
            raise ValueError(f"Invalid bbox '{chunk}'. Expected 'x1,y1,x2,y2' (0..1 or pixels).")
        x1, y1, x2, y2 = parts
        if x2 <= x1 or y2 <= y1:
            raise ValueError(f"Invalid bbox '{chunk}': require x2 > x1 and y2 > y1.")
        boxes.append((x1, y1, x2, y2))
    if not boxes:
        raise ValueError("Empty bbox string.")
    return boxes


def create_mask_png_from_bboxes(image_path: Path, bboxes: list[tuple[float, float, float, float]], out_mask_path: Path) -> Path:
    """Create a clean binary RGB mask PNG (white=repair area, black=keep) matching image_path dimensions."""
    from PIL import Image, ImageDraw

    with Image.open(image_path) as im:
        w, h = im.size
    mask = Image.new("RGB", (w, h), (0, 0, 0))
    draw = ImageDraw.Draw(mask)
    for x1, y1, x2, y2 in bboxes:
        if x2 <= 1.001 and y2 <= 1.001 and x1 >= 0.0 and y1 >= 0.0:
            px1, py1, px2, py2 = int(round(x1 * w)), int(round(y1 * h)), int(round(x2 * w)), int(round(y2 * h))
        else:
            px1, py1, px2, py2 = int(round(x1)), int(round(y1)), int(round(x2)), int(round(y2))
        px1 = max(0, min(w - 1, px1))
        py1 = max(0, min(h - 1, py1))
        px2 = max(px1 + 1, min(w, px2))
        py2 = max(py1 + 1, min(h, py2))
        draw.rectangle([px1, py1, px2, py2], fill=(255, 255, 255))
    out_mask_path.parent.mkdir(parents=True, exist_ok=True)
    mask.save(out_mask_path)
    return out_mask_path


def normalize_external_mask_png(mask_src: Path, target_size: tuple[int, int], out_mask_path: Path) -> Path:
    """Normalize an external mask PNG (RGB grayscale or RGBA alpha) into standard white-on-black RGB mask."""
    from PIL import Image

    with Image.open(mask_src) as m:
        if m.mode in ("RGBA", "LA"):
            alpha = m.getchannel("A")
            extrema = alpha.getextrema()
            # If alpha channel carries a real mask (not solid opaque), invert/use alpha as mask
            if extrema[0] < 250:
                gray = alpha.point(lambda v: 255 - v if extrema[1] == 255 else v)
            else:
                gray = m.convert("L")
        else:
            gray = m.convert("L")
        if gray.size != target_size:
            gray = gray.resize(target_size, Image.BILINEAR)
        rgb = Image.merge("RGB", (gray, gray, gray))
        out_mask_path.parent.mkdir(parents=True, exist_ok=True)
        rgb.save(out_mask_path)
    return out_mask_path


def normalize_and_validate_zit_repair(job: dict[str, Any]) -> dict[str, Any]:
    """Validate models and inputs for the ZIT Local Detail Repair ('高分局部修复Z') workflow."""
    cfg = copy.deepcopy(DEFAULT_ZIT_PARAMS)
    for k, v in (job or {}).items():
        if v is not None:
            cfg[k] = v

    found_u, unet_name = resolve_model_relpath(["diffusion_models", "unet"], str(cfg["unet_name"]))
    if not found_u:
        raise FileNotFoundError(f"ZIT UNet '{cfg['unet_name']}' not found in models/diffusion_models")
    found_c, clip_name = resolve_model_relpath(["text_encoders", "clip"], str(cfg["clip_name"]))
    if not found_c:
        raise FileNotFoundError(f"ZIT CLIP '{cfg['clip_name']}' not found in models/text_encoders")
    found_v, vae_name = resolve_model_relpath(["vae"], str(cfg["vae_name"]))
    if not found_v:
        raise FileNotFoundError(f"ZIT VAE '{cfg['vae_name']}' not found in models/vae")

    cfg["unet_name"] = unet_name
    cfg["clip_name"] = clip_name
    cfg["vae_name"] = vae_name
    cfg["steps"] = int(cfg["steps"])
    cfg["cfg"] = float(cfg["cfg"])
    cfg["denoise"] = max(0.05, min(1.0, float(cfg["denoise"])))
    cfg["seed"] = int(cfg["seed"]) if cfg.get("seed") is not None else random.randint(1, 2**48 - 1)
    cfg["prompt"] = str(cfg.get("prompt") or "").strip()
    cfg["use_wd14"] = bool(cfg.get("use_wd14", True))
    cfg["filename_prefix"] = str(cfg.get("filename_prefix") or "ZFix_repaired")
    return cfg


# Backward-compatible class alias
MossSpectrumBackend = MossBackend


def compile_zit_repair_prompt(
    cfg: dict[str, Any],
    image_input_name: str,
    mask_input_name: str,
) -> tuple[dict[str, Any], str]:
    """Compile the exact '高分局部修复Z' workflow graph from MOSS-Image-Spectrum.json."""
    exp = float(cfg.get("expand_ratio", 1.2))
    g: dict[str, Any] = {
        "193": {
            "class_type": "LoadImage",
            "inputs": {"image": str(image_input_name)},
        },
        "194": {
            "class_type": "LoadImageMask",
            "inputs": {"image": str(mask_input_name), "channel": "red"},
        },
        "170": {
            "class_type": "GH_MaskCropV2",
            "inputs": {
                "图像": ["193", 0],
                "遮罩": ["194", 0],
                "遮罩填充": bool(cfg.get("fill_holes", True)),
                "扩展系数上": exp,
                "扩展系数下": exp,
                "扩展系数左": exp,
                "扩展系数右": exp,
                "输出尺寸": "原像素",
                "自定义宽": 1024,
                "自定义高": 1024,
                "倍数取整": 0,
            },
        },
        "166": {
            "class_type": "图像缩放范围孤海",
            "inputs": {
                "图像": ["170", 1],
                "限制模式": "长边",
                "最小尺寸": int(cfg.get("crop_min_edge", 1024)),
                "最大尺寸": int(cfg.get("crop_max_edge", 2048)),
                "整除数": int(cfg.get("crop_divisible", 32)),
            },
        },
        "178": {
            "class_type": "GetImageSize",
            "inputs": {"image": ["166", 0]},
        },
        "171": {
            "class_type": "图像缩放V2_孤海",
            "inputs": {
                "图像": ["170", 1],
                "遮罩": ["170", 2],
                "宽度": ["178", 0],
                "高度": ["178", 1],
                "缩放方法": "自定义宽高",
                "将边缩放到": 1024,
                "缩放插值": "Lanczos",
                "缩放模式": "拉伸",
                "固定方向": "居中",
                "执行条件": "总是",
                "填充颜色": "#364254",
                "整除数": 0,
            },
        },
        "134": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": cfg["clip_name"],
                "type": str(cfg.get("clip_type") or "lumina2"),
                "device": "default",
            },
        },
        "135": {
            "class_type": "VAELoader",
            "inputs": {"vae_name": cfg["vae_name"]},
        },
        "153": {
            "class_type": "UNETLoader",
            "inputs": {"unet_name": cfg["unet_name"], "weight_dtype": "default"},
        },
    }

    if cfg.get("use_wd14", True):
        g["150"] = {
            "class_type": "CR Prompt Text",
            "inputs": {"prompt": cfg["prompt"]},
        }
        g["151"] = {
            "class_type": "WD14Tagger|pysssss",
            "inputs": {
                "image": ["171", 0],
                "model": str(cfg.get("wd14_model") or "wd-vit-tagger-v3"),
                "threshold": float(cfg.get("wd14_threshold", 0.35)),
                "character_threshold": float(cfg.get("wd14_char_threshold", 0.85)),
                "replace_underscore": False,
                "trailing_comma": False,
                "exclude_tags": "",
            },
        }
        g["138"] = {
            "class_type": "CR Text Concatenate",
            "inputs": {
                "text1": ["150", 0],
                "text2": ["151", 0],
                "separator": ", " if cfg["prompt"] else "",
            },
        }
        text_ref: Any = ["138", 0]
    else:
        text_ref = cfg["prompt"] or "high resolution, sharp realistic detail"

    g["139"] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"clip": ["134", 0], "text": text_ref},
    }
    g["140"] = {
        "class_type": "ConditioningZeroOut",
        "inputs": {"conditioning": ["139", 0]},
    }
    g["137"] = {
        "class_type": "InpaintModelConditioning",
        "inputs": {
            "positive": ["139", 0],
            "negative": ["140", 0],
            "vae": ["135", 0],
            "pixels": ["171", 0],
            "mask": ["171", 3],
            "noise_mask": True,
        },
    }
    g["145"] = {
        "class_type": "KSampler",
        "inputs": {
            "model": ["153", 0],
            "positive": ["137", 0],
            "negative": ["137", 1],
            "latent_image": ["137", 2],
            "seed": int(cfg["seed"]),
            "steps": int(cfg["steps"]),
            "cfg": float(cfg["cfg"]),
            "sampler_name": cfg["sampler_name"],
            "scheduler": cfg["scheduler"],
            "denoise": float(cfg["denoise"]),
        },
    }
    g["146"] = {
        "class_type": "VAEDecode",
        "inputs": {"samples": ["145", 0], "vae": ["135", 0]},
    }
    g["162"] = {
        "class_type": "GH_CropRestore",
        "inputs": {
            "接缝": ["170", 0],
            "裁剪图像": ["146", 0],
            "遮罩扩展百分比": int(cfg.get("restore_expand_pct", 4)),
            "遮罩羽化百分比": int(cfg.get("restore_feather_pct", 5)),
            "颜色还原强度": float(cfg.get("color_restore_strength", 1.0)),
        },
    }
    g["206"] = {
        "class_type": "easy cleanGpuUsed",
        "inputs": {"anything": ["162", 0]},
    }
    g["131"] = {
        "class_type": "SaveImage",
        "inputs": {"images": ["206", 0], "filename_prefix": cfg["filename_prefix"]},
    }
    return g, "131"
