"""Base interface and shared helpers for pluggable ComfyUI T2I backends."""

from __future__ import annotations

import math
import os
import sys
from abc import ABC, abstractmethod
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from studio_config import (  # noqa: E402
    COMFY_DIR,
    INPUT_DIR,
    MODELS_DIR,
    OUTPUT_DIR,
    PORTABLE_ROOT,
    WORKFLOWS_DIR,
    find_model,
    resolve_model_relpath,
)

ASPECT_MAP: dict[str, tuple[int, int]] = {
    "1:1": (1, 1),
    "2:3": (2, 3),
    "3:2": (3, 2),
    "3:4": (3, 4),
    "4:3": (4, 3),
    "9:16": (9, 16),
    "16:9": (16, 9),
    "21:9": (21, 9),
}

RESOLUTION_SELECTOR_LABELS: dict[str, str] = {
    "1:1": "1:1 (Square)",
    "2:3": "2:3 (Portrait Photo)",
    "3:2": "3:2 (Photo)",
    "3:4": "3:4 (Portrait Standard)",
    "4:3": "4:3 (Standard)",
    "9:16": "9:16 (Portrait Widescreen)",
    "16:9": "16:9 (Widescreen)",
    "21:9": "21:9 (Ultrawide)",
}

# Unified T2I resolution presets shared by all pluggable backends (moss, krea2, qwen21, custom_workflow)
IMAGE_RESOLUTION_PRESETS: dict[str, dict] = {
    "1080p": {
        "label": "1080p (默认推荐：16:9 1920x1088 / 9:16 1088x1920 / 1:1 1440x1440，原生直出)",
        "max_long_edge": 1920,
        "max_mp": 2.15,
        "use_2x_upscale": False,
    },
    "2k": {
        "label": "2K (16:9 2560x1440 / 9:16 1440x2560 / 1:1 1920x1920，自动分块 VAE 防爆显存)",
        "max_long_edge": 2560,
        "max_mp": 3.70,
        "use_2x_upscale": False,
    },
    "4k": {
        "label": "4K (16:9 3840x2160 / 9:16 2160x3840 / 1:1 2880x2880，1080p 底图 + 2x OmniSR 超清零 OOM)",
        "max_long_edge": 3840,
        "max_mp": 8.35,
        "use_2x_upscale": True,
    },
}


# resolve_model_relpath and find_model are imported from studio_config above.


def round_to_multiple(val: float, multiple: int) -> int:
    return max(multiple, int(round(val / multiple)) * multiple)


def _dims_for_long_edge_and_mp(
    aspect: str,
    max_long_edge: int,
    max_mp: float,
    multiple: int = 16,
) -> tuple[int, int]:
    w_ratio, h_ratio = ASPECT_MAP.get(aspect, (16, 9))
    ratio = w_ratio / h_ratio
    if ratio >= 1.0:
        w = float(max_long_edge)
        h = w / ratio
    else:
        h = float(max_long_edge)
        w = h * ratio
    max_pixels = max_mp * 1_000_000.0
    if w * h > max_pixels:
        scale = math.sqrt(max_pixels / (w * h))
        w *= scale
        h *= scale
    return round_to_multiple(w, multiple), round_to_multiple(h, multiple)


def resolve_resolution_preset(
    resolution: str | None = None,
    aspect: str = "16:9",
    megapixels: float | None = None,
    multiple: int = 16,
    width: int | None = None,
    height: int | None = None,
) -> dict:
    """Resolve generation and final output dimensions for 1080p / 2k / 4k or explicit megapixels/width/height."""
    if width is not None and height is not None:
        w, h = resolve_dimensions(aspect=aspect, megapixels=megapixels or 2.0, multiple=multiple, width=width, height=height)
        return {
            "resolution_preset": str(resolution or "custom").lower(),
            "gen_width": w,
            "gen_height": h,
            "width": w,
            "height": h,
            "use_2x_upscale": False,
        }

    res_key = str(resolution or "").strip().lower()
    if res_key in IMAGE_RESOLUTION_PRESETS:
        spec = IMAGE_RESOLUTION_PRESETS[res_key]
        out_w, out_h = _dims_for_long_edge_and_mp(aspect, spec["max_long_edge"], spec["max_mp"], multiple=multiple)
        if spec["use_2x_upscale"]:
            base_spec = IMAGE_RESOLUTION_PRESETS["1080p"]
            gen_w, gen_h = _dims_for_long_edge_and_mp(
                aspect, base_spec["max_long_edge"], base_spec["max_mp"], multiple=multiple
            )
            return {
                "resolution_preset": res_key,
                "gen_width": gen_w,
                "gen_height": gen_h,
                "width": out_w,
                "height": out_h,
                "use_2x_upscale": True,
            }
        return {
            "resolution_preset": res_key,
            "gen_width": out_w,
            "gen_height": out_h,
            "width": out_w,
            "height": out_h,
            "use_2x_upscale": False,
        }

    w, h = resolve_dimensions(aspect=aspect, megapixels=float(megapixels or 2.0), multiple=multiple)
    return {
        "resolution_preset": "custom",
        "gen_width": w,
        "gen_height": h,
        "width": w,
        "height": h,
        "use_2x_upscale": False,
    }


def resolve_dimensions(
    aspect: str = "9:16",
    megapixels: float = 2.0,
    multiple: int = 16,
    width: int | None = None,
    height: int | None = None,
) -> tuple[int, int]:
    if width is not None and height is not None:
        w, h = int(width), int(height)
        if w % multiple != 0 or h % multiple != 0:
            raise ValueError(f"Explicit dimensions {w}x{h} must be multiples of {multiple}.")
        return w, h
    w_ratio, h_ratio = ASPECT_MAP.get(aspect, (9, 16))
    ratio = w_ratio / h_ratio
    total_pixels = max(0.1, float(megapixels)) * 1_000_000.0
    raw_w = math.sqrt(total_pixels * ratio)
    raw_h = math.sqrt(total_pixels / ratio)
    return round_to_multiple(raw_w, multiple), round_to_multiple(raw_h, multiple)


class ImageBackend(ABC):
    backend_id: str = ""
    display_name: str = ""
    workflow_filename: str = ""
    strengths: str = ""

    @abstractmethod
    def list_styles(self) -> dict[str, str]:
        """Return available sub-styles/presets mapped to brief descriptions."""

    @abstractmethod
    def normalize_and_validate(self, job: dict, clean_gpu_after: bool = False) -> dict:
        """Validate model existence and normalize a single T2I job dictionary."""

    @abstractmethod
    def compile_api_prompt(self, cfg: dict) -> tuple[dict, str]:
        """Return (api_prompt_graph, final_save_node_id) for ComfyUI /prompt."""

    @abstractmethod
    def export_ui_workflow(self, cfg: dict, dest_path: Path) -> None:
        """Export a synchronized ComfyUI UI workflow JSON for manual inspection."""
