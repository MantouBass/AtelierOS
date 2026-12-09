"""Zero-code generic pluggable ComfyUI API Workflow T2I backend.

Allows both `ai-film-studio` and `ai-music-studio` to hot-swap ANY ComfyUI
API-format workflow JSON (Krea2, Qwen-Image-2.1, Flux, SDXL, etc.) simply by
specifying `backend: "custom_workflow"`, `workflow_json`, and `prompt_node_id`
inside `image_assets[]` or `cover_art` without writing Python code.
"""

from __future__ import annotations

import copy
import json
import random
from pathlib import Path
from typing import Any

from studio_config import WORKFLOWS_DIR, resolve_user_path

from .base import IMAGE_RESOLUTION_PRESETS, ImageBackend, resolve_resolution_preset


def _resolve_workflow_json(raw: str, base_dir: Path | None = None) -> Path:
    p = Path(raw).expanduser()
    if p.is_absolute() and p.is_file():
        return p.resolve()
    candidates: list[Path] = []
    if base_dir is not None:
        candidates.append(base_dir / p)
    candidates.append(WORKFLOWS_DIR / p)
    candidates.append(resolve_user_path(p, base_dir=base_dir))
    for c in candidates:
        if c.is_file():
            return c.resolve()
    raise FileNotFoundError(
        f"custom_workflow JSON not found: '{raw}'. Checked project dir, {WORKFLOWS_DIR}, and workspace root."
    )


def _detect_save_node_id(graph: dict[str, Any]) -> str | None:
    preferred_types = ("SaveImage", "ImageSave", "VHS_SaveImage", "PreviewImage")
    for target_cls in preferred_types:
        for nid, node in graph.items():
            if isinstance(node, dict) and str(node.get("class_type") or "") == target_cls:
                return str(nid)
    for nid, node in graph.items():
        if isinstance(node, dict) and "save" in str(node.get("class_type") or "").lower():
            return str(nid)
    return None


class CustomWorkflowBackend(ImageBackend):
    backend_id = "custom_workflow"
    display_name = "Custom ComfyUI API Workflow JSON (Zero-Code Pluggable)"
    workflow_filename = "<any ComfyUI API JSON>"
    strengths = (
        "Zero-code drop-in adapter for any exported ComfyUI API-format T2I/I2I workflow "
        "(Krea2, Qwen-Image-2.1, Flux, SDXL, etc.); shared by ai-film-studio and ai-music-studio."
    )

    def list_styles(self) -> dict[str, str]:
        return {
            "custom": "Pass workflow_json (ComfyUI Save API Format) + prompt_node_id (+ optional seed_node_id/size_node_id/save_node_id/overrides)."
        }

    def normalize_and_validate(self, job: dict, clean_gpu_after: bool = False) -> dict:
        save_as = str(job.get("save_as") or job.get("id") or "").strip()
        if not save_as:
            raise ValueError("custom_workflow job requires 'save_as' (e.g. 'hero_anchor.png').")
        if not Path(save_as).suffix:
            save_as = f"{save_as}.png"

        prompt_text = str(job.get("prompt") or "").strip()
        if not prompt_text:
            raise ValueError(f"custom_workflow job '{save_as}' requires non-empty 'prompt'.")

        wf_raw = str(job.get("workflow_json") or "").strip()
        if not wf_raw:
            raise ValueError(
                f"custom_workflow job '{save_as}' requires 'workflow_json' (ComfyUI API Format JSON path)."
            )

        base_dir_raw = job.get("_base_dir")
        base_dir = Path(base_dir_raw).resolve() if base_dir_raw else None
        wf_path = _resolve_workflow_json(wf_raw, base_dir=base_dir)
        wf_data = json.loads(wf_path.read_text(encoding="utf-8"))
        if not isinstance(wf_data, dict) or "nodes" in wf_data:
            raise ValueError(
                f"custom_workflow '{wf_path.name}' looks like a ComfyUI UI workflow (contains 'nodes'). "
                "Export it in ComfyUI via 'Save (API Format)' for custom_workflow mode."
            )

        prompt_node_id = str(job.get("prompt_node_id") or "").strip()
        if not prompt_node_id or prompt_node_id not in wf_data:
            raise ValueError(
                f"custom_workflow job '{save_as}': prompt_node_id '{prompt_node_id}' not found in '{wf_path.name}'."
            )

        aspect = str(job.get("aspect") or "16:9")
        res_preset = str(job.get("resolution") or "").strip().lower()
        megapixels = float(job.get("megapixels", 2.0))
        multiple = int(job.get("multiple", 16))
        res_info = resolve_resolution_preset(
            resolution=res_preset if res_preset in IMAGE_RESOLUTION_PRESETS else None,
            aspect=aspect,
            megapixels=megapixels,
            multiple=multiple,
            width=job.get("width"),
            height=job.get("height"),
        )
        width, height = res_info["width"], res_info["height"]

        save_node_id = str(job.get("save_node_id") or "").strip()
        if save_node_id and save_node_id not in wf_data:
            raise ValueError(
                f"custom_workflow job '{save_as}': save_node_id '{save_node_id}' not found in '{wf_path.name}'."
            )
        if not save_node_id:
            save_node_id = _detect_save_node_id(wf_data) or ""

        seed_val = job.get("seed")
        if seed_val is not None:
            seed_val = int(seed_val)
        else:
            seed_val = random.randint(1, 2**48 - 1)

        return {
            "backend": self.backend_id,
            "save_as": save_as,
            "prompt": prompt_text,
            "style": str(job.get("style") or wf_path.stem),
            "aspect": aspect,
            "megapixels": megapixels,
            "width": width,
            "height": height,
            "steps": int(job.get("steps", 0)),
            "seed": seed_val,
            "workflow_json": str(wf_path),
            "prompt_node_id": prompt_node_id,
            "prompt_field": str(job.get("prompt_field") or "text"),
            "negative_prompt": job.get("negative_prompt"),
            "negative_node_id": str(job.get("negative_node_id") or "").strip(),
            "negative_field": str(job.get("negative_field") or "text"),
            "seed_node_id": str(job.get("seed_node_id") or "").strip(),
            "seed_field": str(job.get("seed_field") or "seed"),
            "size_node_id": str(job.get("size_node_id") or "").strip(),
            "width_field": str(job.get("width_field") or "width"),
            "height_field": str(job.get("height_field") or "height"),
            "save_node_id": save_node_id,
            "filename_prefix": str(job.get("filename_prefix") or f"Custom_{Path(save_as).stem}"),
            "overrides": dict(job.get("overrides") or {}),
            "clean_gpu_after": bool(clean_gpu_after),
        }

    def compile_api_prompt(self, cfg: dict) -> tuple[dict, str]:
        wf_path = Path(cfg["workflow_json"])
        graph: dict[str, Any] = copy.deepcopy(json.loads(wf_path.read_text(encoding="utf-8")))

        pnode = str(cfg["prompt_node_id"])
        pfield = str(cfg.get("prompt_field") or "text")
        graph[pnode].setdefault("inputs", {})[pfield] = str(cfg["prompt"])

        neg_node = str(cfg.get("negative_node_id") or "").strip()
        if neg_node and neg_node in graph and cfg.get("negative_prompt") is not None:
            nfield = str(cfg.get("negative_field") or "text")
            graph[neg_node].setdefault("inputs", {})[nfield] = str(cfg["negative_prompt"])

        seed_node = str(cfg.get("seed_node_id") or "").strip()
        if seed_node and seed_node in graph:
            sfield = str(cfg.get("seed_field") or "seed")
            graph[seed_node].setdefault("inputs", {})[sfield] = int(cfg["seed"])

        size_node = str(cfg.get("size_node_id") or "").strip()
        if size_node and size_node in graph:
            if cfg.get("width"):
                graph[size_node].setdefault("inputs", {})[str(cfg.get("width_field") or "width")] = int(cfg["width"])
            if cfg.get("height"):
                graph[size_node].setdefault("inputs", {})[str(cfg.get("height_field") or "height")] = int(cfg["height"])

        overrides = cfg.get("overrides") or {}
        if isinstance(overrides, dict):
            for nid, kv in overrides.items():
                if str(nid) in graph and isinstance(kv, dict):
                    graph[str(nid)].setdefault("inputs", {}).update(kv)

        save_node = str(cfg.get("save_node_id") or "").strip() or (_detect_save_node_id(graph) or "")
        if save_node and save_node in graph:
            sinp = graph[save_node].setdefault("inputs", {})
            user_ovr = overrides.get(str(save_node)) if isinstance(overrides, dict) else None
            if (
                "filename_prefix" in sinp
                and cfg.get("filename_prefix")
                and not (isinstance(user_ovr, dict) and "filename_prefix" in user_ovr)
            ):
                sinp["filename_prefix"] = str(cfg["filename_prefix"])

        return graph, save_node

    def export_ui_workflow(self, cfg: dict, dest_path: Path) -> None:
        graph, _ = self.compile_api_prompt(cfg)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_text(json.dumps(graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
