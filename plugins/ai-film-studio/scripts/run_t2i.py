#!/usr/bin/env python3
"""Generate character/scene/keyframe anchor images via pluggable ComfyUI T2I backends
and automatically stage them into ComfyUI/input/ for H3 8-shot video generation."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import sys
import time
import urllib.request
import uuid
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from image_backends import DEFAULT_BACKEND, IMAGE_RESOLUTION_PRESETS, KREA2_MODES, get_backend, list_backends_info
from image_backends.base import resolve_resolution_preset
from image_backends.moss import (
    compile_zit_repair_prompt,
    create_mask_png_from_bboxes,
    normalize_and_validate_zit_repair,
    normalize_external_mask_png,
    parse_bboxes,
)
from studio_config import (
    INPUT_DIR,
    OUTPUT_DIR,
    PORTABLE_ROOT,
    local_urlopen,
    resolve_user_path,
    studio_output_path,
    studio_output_prefix,
)


def _flatten_moss_layout_to_prompt(layout_draft: dict | str) -> str:
    """Convert a MOSS spatial layout draft into cohesive prose when hot-swapping to krea2/qwen21/custom_workflow."""
    if isinstance(layout_draft, (str, Path)):
        p = Path(layout_draft).expanduser().resolve()
        obj = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    elif isinstance(layout_draft, dict):
        obj = layout_draft
    else:
        return ""
    parts: list[str] = []
    summary = obj.get("summary")
    if isinstance(summary, dict) and str(summary.get("caption") or "").strip():
        parts.append(str(summary["caption"]).strip())
    for item in obj.get("items") or []:
        if isinstance(item, dict):
            lbl = str(item.get("label") or "").strip()
            cap = str(item.get("caption") or "").strip()
            if cap:
                parts.append(f"{lbl}: {cap}" if lbl else cap)
    return " ".join(parts).strip()


_REGION_WESTERN_RE = re.compile(
    r"\b(?:caucasian|european|american|hollywood|victorian|medieval\s+europe|"
    r"london|paris|new\s+york|english\s+street|"
    r"western\s+(?:man|men|woman|women|actor|actors|face|faces|family|city|town|street|architecture|country|drama)|"
    r"blonde|blue\s+eyes)\b",
    re.I,
)
_REGION_CHINESE_RE = re.compile(
    r"\b(?:chinese|east\s+asian|northern\s+chinese|southern\s+chinese|republic-era|"
    r"qing\s+dynasty|ming\s+dynasty|tang\s+dynasty|han\s+dynasty|song\s+dynasty|"
    r"guofeng|wuxia|xianxia|china|beijing|shanghai|chang'an)\b",
    re.I,
)
_REGION_JAPANESE_RE = re.compile(r"\b(?:japanese|japan|tokyo|kyoto|edo|samurai)\b", re.I)
_REGION_KOREAN_RE = re.compile(r"\b(?:korean|korea|seoul|joseon)\b", re.I)
_PANEL_ETHNICITY_RE = re.compile(
    r"\b(?:chinese|east\s+asian|asian|japanese|korean|western|european|american|caucasian)\b",
    re.I,
)


def _strip_anchor_boilerplate(text: str, category: str) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return ""
    if category == "character":
        clean = re.sub(
            r"^(?:(?:horizontal|vertical|photorealistic|cinematic|realistic|35mm\s+cinema|\d+:\d+)\s+)*"
            r"four-view\s+character\s+turnaround\s+sheet\s+of\s+(?:the\s+exact\s+same\s+)?",
            "",
            clean,
            flags=re.I,
        )
        clean = re.sub(
            r"\s*arranged\s+neatly\s+in\s+four\s+equal\s+vertical\s+columns.*?(?:back\s+view\.\s*|backdrop[^.]*\.\s*)",
            "; ",
            clean,
            flags=re.I,
        )
    else:
        clean = re.sub(
            r"^(?:(?:horizontal|vertical|atmospheric|intimate|realistic|cinematic|photorealistic|reverse-angle|35mm\s+cinema|\d+:\d+)\s+)*"
            r"(?:interior\s+|exterior\s+)?still\s+of\s+",
            "",
            clean,
            flags=re.I,
        )
    clean = re.sub(r"\b(?:photorealistic|35mm\s+cinema)\b", "", clean, flags=re.I)
    clean = re.sub(r"\b(?:completely\s+empty\s+with\s+no\s+people|zero\s+people|zero\s+text|zero\s+labels|zero\s+borders|zero\s+watermarks)\b[^.]*\.?", "", clean, flags=re.I)
    clean = re.sub(r"\s+", " ", clean).strip(" ,.;:")
    return clean[:140].rsplit(" ", 1)[0] if len(clean) > 140 else clean


def _extract_storyboard_context(raw_assets: list[dict], spec: dict) -> dict[str, str]:
    """Infer cast, setting, and regional cues from project character/scene assets for storyboard consistency."""
    char_prompts: list[str] = []
    scene_prompts: list[str] = []
    panel_labels: list[str] = []
    for asset in raw_assets or []:
        if not isinstance(asset, dict):
            continue
        cat = str(asset.get("category") or "scene").strip().lower()
        prompt = str(asset.get("prompt") or "").strip()
        if cat == "character" and prompt:
            char_prompts.append(prompt)
        elif cat == "scene" and prompt:
            scene_prompts.append(prompt)
        elif cat == "storyboard":
            panels = asset.get("panels")
            if isinstance(panels, list):
                for p in panels:
                    if isinstance(p, dict) and p.get("label"):
                        panel_labels.append(str(p["label"]))

    combined_asset_text = "\n".join([*char_prompts, *scene_prompts])
    cjk_text = "\n".join([str((spec or {}).get("title") or ""), *panel_labels])
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", cjk_text))
    has_west = bool(_REGION_WESTERN_RE.search(combined_asset_text))
    has_zh = bool(_REGION_CHINESE_RE.search(combined_asset_text))
    has_jp = bool(_REGION_JAPANESE_RE.search(combined_asset_text))
    has_kr = bool(_REGION_KOREAN_RE.search(combined_asset_text))

    if has_west and not (has_zh or has_jp or has_kr):
        region_kind = "western"
        region_cue = ""
        negative_region = ""
        panel_prefix = ""
    elif has_zh or (has_cjk and not (has_jp or has_kr)):
        region_kind = "east_asian_chinese"
        region_cue = "East Asian Chinese characters, authentic Chinese architectural settings and everyday props"
        negative_region = "Western Caucasian faces, European actors, European street architecture, Hollywood movie still"
        panel_prefix = "East Asian Chinese characters and setting; "
    elif has_jp:
        region_kind = "japanese"
        region_cue = "Japanese East Asian characters and Japanese settings"
        negative_region = "Western Caucasian faces, European architecture"
        panel_prefix = "Japanese East Asian characters and setting; "
    elif has_kr:
        region_kind = "korean"
        region_cue = "Korean East Asian characters and Korean settings"
        negative_region = "Western Caucasian faces, European architecture"
        panel_prefix = "Korean East Asian characters and setting; "
    else:
        region_kind = "neutral"
        region_cue = ""
        negative_region = ""
        panel_prefix = ""

    cast_bits = [b for b in (_strip_anchor_boilerplate(p, "character") for p in char_prompts[:4]) if b]
    scene_bits = [b for b in (_strip_anchor_boilerplate(p, "scene") for p in scene_prompts[:3]) if b]
    cast_summary = "; ".join(cast_bits)[:240].rstrip(" ;,")
    scene_summary = "; ".join(scene_bits)[:180].rstrip(" ;,")
    return {
        "region_kind": region_kind,
        "region_cue": region_cue,
        "negative_region": negative_region,
        "panel_prefix": panel_prefix,
        "cast_summary": cast_summary,
        "scene_summary": scene_summary,
    }


def build_storyboard_layout_draft(
    raw_asset: dict,
    video_aspect: str = "16:9",
    project_context: dict | None = None,
) -> tuple[dict, dict]:
    """Build the MOSS draft and a separate crop map; labels never go on the generated canvas."""
    panels_raw = raw_asset.get("panels")
    panels = [] if panels_raw is None else panels_raw
    if not isinstance(panels, list) or any(not isinstance(p, dict) for p in panels[:8]):
        raise ValueError("storyboard panels must be a list of objects")
    count_raw = raw_asset.get("panel_count")
    n = len(panels) if panels else (4 if count_raw is None else int(count_raw))
    if n <= 0:
        raise ValueError("storyboard panel count must be positive")
    n = min(n, 8)
    portrait = str(video_aspect).strip() in {"9:16", "3:4"}
    if n <= 4:
        cols, rows = 2, 2
    elif n <= 6:
        cols, rows = 3, 2
    else:
        cols, rows = (4, 2) if portrait else (2, 4)
    grid = str(raw_asset.get("grid") or "auto").strip().lower()
    if grid != "auto":
        m = re.fullmatch(r"(\d+)\s*[x×]\s*(\d+)", grid)
        if not m:
            raise ValueError(f"Invalid storyboard grid {grid!r}; expected COLSxROWS")
        cols, rows = map(int, m.groups())
        if not n <= cols * rows <= 8:
            raise ValueError(f"Grid {grid} must accommodate {n} panels and have at most 8 cells")
    sheet_aspect = str(raw_asset.get("aspect") or "auto").strip().lower()
    if sheet_aspect in ("", "auto"):
        if portrait:
            sheet_aspect = "9:16" if cols <= rows else ("16:9" if cols >= 2 * rows else "1:1")
        else:
            sheet_aspect = "9:16" if rows >= 2 * cols else "16:9"
    res = resolve_resolution_preset(resolution="1080p", aspect=sheet_aspect, multiple=16)
    width, height = res["width"], res["height"]
    margin = gutter = 16
    usable_w = width - 2 * margin - (cols - 1) * gutter
    usable_h = height - 2 * margin - (rows - 1) * gutter

    ctx = dict(project_context or {})
    inline_ctx = raw_asset.get("storyboard_context")
    if isinstance(inline_ctx, dict):
        ctx.update({k: v for k, v in inline_ctx.items() if v})
    elif isinstance(inline_ctx, str) and inline_ctx.strip():
        ctx["region_cue"] = inline_ctx.strip()

    context_clauses: list[str] = []
    if ctx.get("region_cue"):
        context_clauses.append(f"Consistent cultural grounding: {ctx['region_cue']}.")
    if ctx.get("cast_summary"):
        context_clauses.append(f"Cast reference: {ctx['cast_summary']}.")
    if ctx.get("scene_summary"):
        context_clauses.append(f"Setting reference: {ctx['scene_summary']}.")
    context_text = (" " + " ".join(context_clauses)) if context_clauses else ""

    summary = {
        "meta": [
            "storyboard",
            "hand-drawn pencil and ink sketch",
            "non-photorealistic",
            "monochrome line art",
            "cinematic blocking",
        ],
        "canvas": "multi_panel",
        "caption": (
            f"A crisp non-photorealistic 2D hand-drawn black-and-white pencil and ink cinematic storyboard sheet on matte white paper, "
            f"arranged in a clean {cols}x{rows} rectangular grid of {n} sequential panels in strict left-to-right, top-to-bottom reading order, "
            "separated by thin dark inked grid borders. Hand-drawn graphite contour outlines and light monochrome crosshatching ONLY—"
            "zero photography, zero live-action film still realism, strictly pure monochrome grayscale with zero color, "
            "zero text, zero numbers, zero letters, zero captions, zero speech bubbles, zero watermarks."
            f"{context_text}"
        ),
    }
    panel_prefix = str(ctx.get("panel_prefix") or "")
    items, cells = [], []
    for pos in range(n):
        idx = pos + 1
        panel = panels[pos] if pos < len(panels) else {}
        row, col = divmod(pos, cols)
        left, top = margin + col * gutter, margin + row * gutter
        bbox = [left + col * usable_w // cols, top + row * usable_h // rows,
                left + (col + 1) * usable_w // cols, top + (row + 1) * usable_h // rows]
        desc = str(panel.get("visual") or panel.get("prompt") or "empty clean monochrome storyboard panel").strip().rstrip(".")
        active_prefix = panel_prefix if (panel_prefix and not _PANEL_ETHNICITY_RE.search(desc)) else ""
        items.append({
            "label": "object",
            "caption": (
                f"Hand-drawn black-and-white pencil and ink storyboard line sketch panel {idx} on matte white paper "
                f"(strictly non-photorealistic 2D line art): {active_prefix}{desc}. "
                "Clean inked contour outlines and light graphite shading only, zero photography, zero color, "
                "strictly zero text, zero numbers, zero labels."
            ),
            "bbox": bbox,
        })
        cells.append({"index": idx, "seq_id": panel.get("seq_id") or "",
                      "label": str(panel.get("label") or panel.get("seq_id") or ""), "bbox": bbox.copy()})
    draft = {"width": width, "height": height, "bbox_coord_space": "abs", "bbox_format": "xyxy",
             "summary": summary, "items": items}
    meta = {"width": width, "height": height, "cols": cols, "rows": rows,
            "sheet_aspect": sheet_aspect, "cells": cells}
    return draft, meta


def _manual_storyboard_meta(asset: dict, video_aspect: str) -> dict | None:
    """Use the artist's actual panel rectangles, not guessed uniform crops of a custom layout."""
    draft = asset["moss_layout_draft"]
    if isinstance(draft, (str, Path)):
        path = Path(draft).expanduser()
        if not path.is_absolute() and asset.get("_base_dir"):
            relative = Path(asset["_base_dir"]) / path
            if relative.is_file():
                path = relative
        asset["moss_layout_draft"] = str(path.resolve())
        draft = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(draft, dict) or draft.get("bbox_format", "xyxy") != "xyxy":
        return None
    _, meta = build_storyboard_layout_draft(asset, video_aspect)
    width, height = int(draft.get("width") or meta["width"]), int(draft.get("height") or meta["height"])
    boxes = [it["bbox"] for it in draft.get("items") or [] if isinstance(it, dict) and it.get("bbox")]
    if len(boxes) != len(meta["cells"]) or min(width, height) < 1:
        return None
    space = draft.get("bbox_coord_space", "abs")
    for cell, box in zip(meta["cells"], boxes):
        if not isinstance(box, (tuple, list)) or len(box) != 4:
            return None
        if space == "abs":
            coords = list(map(round, box))
        elif space in ("norm", "normalized") and all(0 <= v <= 1 for v in box):
            coords = [round(v * size) for v, size in zip(box, (width, height, width, height))]
        else:
            return None
        x1, y1, x2, y2 = coords
        if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
            return None
        cell["bbox"] = coords
    meta.update(width=width, height=height)
    if str(asset.get("aspect") or "auto").strip().lower() in ("", "auto"):
        ratios = {"16:9": 16/9, "9:16": 9/16, "1:1": 1, "4:3": 4/3, "3:4": 3/4}
        meta["sheet_aspect"] = min(ratios, key=lambda a: abs(ratios[a] - width / height))
    return meta


def _format_storyboard_panel_title(cell: dict) -> str:
    """Format storyboard review label using real seq_id, avoiding duplicated or page-local S01 prefixes."""
    seq_id = str(cell.get("seq_id") or "").strip()
    label = str(cell.get("label") or "").strip()
    if label:
        has_prefix = (
            (seq_id and bool(re.match(rf"^{re.escape(seq_id)}(?:\b|[\s:：\-_])", label, re.I)))
            or bool(re.match(r"^S\d+(?:\b|[\s:：\-_])", label, re.I))
        )
        if seq_id and not has_prefix:
            return f"{seq_id} {label}"
        return label
    if seq_id:
        return seq_id
    return f"S{int(cell.get('index') or 0):02d}"


def postprocess_storyboard_grid(image_path: Path, meta: dict, storyboard_dir: Path) -> dict:
    from PIL import Image, ImageDraw, ImageFont

    save_as = str(meta.get("save_as") or "").strip()
    save_stem = Path(save_as).stem if save_as else ""
    if (
        not save_as
        or not save_stem
        or save_stem in {".", ".."}
        or Path(save_as).anchor
        or ".." in Path(save_as).parts
        or any(ch in save_stem for ch in "/\\:")
    ):
        raise ValueError(f"Invalid storyboard save_as {save_as!r}")
    meta_w = int(meta.get("width") or 0)
    meta_h = int(meta.get("height") or 0)
    cols = int(meta.get("cols") or 0)
    rows = int(meta.get("rows") or 0)
    cells = meta.get("cells")
    if meta_w <= 0 or meta_h <= 0 or cols <= 0 or rows <= 0:
        raise ValueError("Storyboard meta width, height, cols, and rows must be positive integers.")
    if not isinstance(cells, list) or not (1 <= len(cells) <= cols * rows):
        raise ValueError("Storyboard meta cells must be a non-empty list fitting cols * rows.")

    storyboard_dir.mkdir(parents=True, exist_ok=True)
    crops, tiles = [], []
    crop_prefix = f"{save_stem}_shot" if meta.get("multi_page") else "shot"
    with Image.open(image_path) as image:
        needs_gray_save = image.mode != "L"
        gray_src = image.convert("L").convert("RGB")
        aw, ah = gray_src.size
        sx, sy = aw / meta_w, ah / meta_h
        for cell in cells:
            if not isinstance(cell, dict) or not isinstance(cell.get("bbox"), (list, tuple)) or len(cell["bbox"]) != 4:
                raise ValueError(f"Invalid storyboard cell metadata: {cell!r}")
            idx = int(cell["index"])
            a, b, c, d = (float(v) for v in cell["bbox"])
            if not (0 <= a < c <= meta_w and 0 <= b < d <= meta_h):
                raise ValueError(f"Invalid storyboard cell bbox {cell['bbox']!r} for {meta_w}x{meta_h}")
            x1, y1 = max(0, min(aw - 1, round(a * sx))), max(0, min(ah - 1, round(b * sy)))
            x2, y2 = max(x1 + 1, min(aw, round(c * sx))), max(y1 + 1, min(ah, round(d * sy)))
            w, h = x2 - x1, y2 - y1
            dx, dy = min((w - 1) // 2, round(w * .02)), min((h - 1) // 2, round(h * .02))
            tile = gray_src.crop((x1 + dx, y1 + dy, x2 - dx, y2 - dy)).convert("RGB")
            crop_path = storyboard_dir / f"{crop_prefix}_{idx:02d}.png"
            tile.save(crop_path)
            tiles.append(tile)
            crops.append({
                "index": idx,
                "seq_id": cell.get("seq_id") or "",
                "label": cell.get("label") or "",
                "path": str(crop_path),
                "crop_rel": f"storyboard/{crop_path.name}",
            })
    if needs_gray_save:
        gray_src.save(image_path)

    for font_name in ("msyh.ttc", "simhei.ttf"):
        try:
            font = ImageFont.truetype(str(Path(r"C:\Windows\Fonts") / font_name), 23)
            break
        except OSError:
            continue
    else:
        font = ImageFont.load_default()
    tile_w, tile_h = max(t.width for t in tiles), max(t.height for t in tiles)
    band_h = 38
    sheet = Image.new("RGB", (cols * tile_w, rows * (tile_h + band_h)), "white")
    for pos, (tile, cell) in enumerate(zip(tiles, crops)):
        row, col = divmod(pos, cols)
        x, y = col * tile_w, row * (tile_h + band_h)
        sheet.paste(tile, (x + (tile_w - tile.width) // 2, y))
        band = Image.new("RGB", (tile_w, band_h), "white")
        draw = ImageDraw.Draw(band)
        title = _format_storyboard_panel_title(cell)
        try:
            draw.text((5, 4), title, fill="black", font=font)
        except UnicodeEncodeError:  # Legacy PIL bitmap fallback without CJK glyphs
            draw.text((5, 4), title.encode("latin-1", "replace").decode("latin-1"), fill="black", font=font)
        sheet.paste(band, (x, y + tile_h))
    sheet_path = storyboard_dir / f"{save_stem}_sheet.png"
    sheet.save(sheet_path)
    return {"storyboard_dir": str(storyboard_dir), "sheet_path": str(sheet_path), "crops": crops}


def prepare_image_jobs(
    spec: dict,
    only_ids: set[str] | None = None,
    reuse_existing: bool = False,
    base_dir: Path | None = None,
    resolution_override: str | None = None,
    backend_override: str | None = None,
    krea2_mode_override: str | None = None,
    style_override: str | None = None,
    lora_preset_override: str | None = None,
    only_categories: set[str] | None = None,
) -> tuple[list[dict], list[str]]:
    raw_assets = spec.get("image_assets") or []
    if not isinstance(raw_assets, list):
        raise ValueError("spec['image_assets'] must be a list of image job dicts.")

    project_id = str(spec.get("project_id") or "").strip()
    storyboard_assets = [
        a for a in raw_assets
        if isinstance(a, dict) and str(a.get("category") or "scene").strip().lower() == "storyboard"
    ]
    storyboard_multi_page = len(storyboard_assets) > 1
    storyboard_context = _extract_storyboard_context(raw_assets, spec) if storyboard_assets else {}
    default_backend = str(backend_override or spec.get("image_backend") or DEFAULT_BACKEND)
    default_aspect = str(spec.get("aspect") or "16:9")
    default_resolution = str(resolution_override or spec.get("image_resolution") or "1080p").strip().lower()
    prepared: list[dict] = []
    skipped: list[str] = []

    input_root = INPUT_DIR.resolve()
    filtered = []
    for raw in raw_assets:
        if not isinstance(raw, dict):
            continue
        save_as = str(raw.get("save_as") or raw.get("id") or "").strip()
        if save_as and (
            save_as in {".", ".."}
            or Path(save_as).anchor
            or ".." in Path(save_as).parts
            or ":" in save_as
            or not (INPUT_DIR / save_as).resolve().is_relative_to(input_root)
        ):
            raise ValueError(f"Invalid image asset save_as {save_as!r}: path must stay inside ComfyUI/input/.")
        category_raw = str(raw.get("category") or "scene").strip().lower()
        if only_categories is not None and category_raw not in only_categories:
            continue
        if only_ids and not only_ids.intersection({save_as, Path(save_as).stem, str(raw.get("id") or "").strip()}):
            continue
        panels_val = raw.get("panels")
        if panels_val is not None and not isinstance(panels_val, list):
            raise ValueError("storyboard panels must be a list of objects")
        expected_n = (
            len(panels_val)
            if panels_val is not None
            else (0 if raw.get("panel_count") is None else int(raw.get("panel_count")))
        )
        if category_raw == "storyboard" and (panels_val is not None or raw.get("panel_count") is not None) and expected_n <= 0:
            raise ValueError("storyboard panel count must be positive")
        if reuse_existing and save_as and (INPUT_DIR / save_as).is_file():
            if category_raw == "storyboard" and project_id:
                sb_dir = studio_output_path(project_id, "01_images", "storyboard")
                sheet_ok = (sb_dir / f"{Path(save_as).stem}_sheet.png").is_file()
                crop_prefix = f"{Path(save_as).stem}_shot" if storyboard_multi_page else "shot"
                check_n = expected_n if (panels_val or raw.get("moss_layout_draft") is None) else 0
                crops_ok = (check_n == 0) or all((sb_dir / f"{crop_prefix}_{i:02d}.png").is_file() for i in range(1, check_n + 1))
                if not (sheet_ok and crops_ok):
                    filtered.append(raw)
                    continue
                for i in range(1, check_n + 1):
                    cname = f"{crop_prefix}_{i:02d}.png"
                    c_src = sb_dir / cname
                    c_dst = (INPUT_DIR / "storyboard" / cname).resolve()
                    if c_src.is_file() and c_dst.is_relative_to(input_root) and not c_dst.is_file():
                        c_dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(c_src, c_dst)
            skipped.append(save_as)
            continue
        filtered.append(raw)
    filtered.sort(key=lambda a: str(a.get("category") or "scene").strip().lower() != "storyboard")

    for idx, raw in enumerate(filtered):
        merged = dict(raw)
        for null_key in ("_base_dir", "backend", "krea2_mode", "resolution", "aspect", "megapixels"):
            if merged.get(null_key) is None:
                merged.pop(null_key, None)
        category = str(merged.get("category") or "scene").strip().lower()
        merged["category"] = category
        if base_dir is not None and "_base_dir" not in merged:
            merged["_base_dir"] = str(base_dir)
        if backend_override:
            merged["backend"] = backend_override
            # When switching backend via CLI, drop incompatible per-asset style unless user passed --image-style
            if not style_override and raw.get("backend") and str(raw.get("backend")).lower() != str(backend_override).lower():
                merged.pop("style", None)
                merged.pop("lora_preset", None)
        else:
            merged.setdefault("backend", default_backend)
        if style_override:
            merged["style"] = style_override
        if lora_preset_override:
            merged["lora_preset"] = lora_preset_override
        if krea2_mode_override:
            merged["krea2_mode"] = krea2_mode_override
        elif spec.get("krea2_mode"):
            merged.setdefault("krea2_mode", spec["krea2_mode"])
        if resolution_override:
            merged["resolution"] = resolution_override.strip().lower()
            merged.pop("width", None)
            merged.pop("height", None)
        else:
            merged.setdefault("resolution", default_resolution)
        # Storyboard sheets stay unconditionally locked to MOSS paxsinica_v3 Spectrum grayscale 1080p.
        locked = category == "storyboard" or bool(merged.get("lock_backend"))
        if category == "storyboard" or (locked and not (only_ids and backend_override)):
            merged.update(backend="moss", style="paxsinica_v3", resolution="1080p", lora_preset="none")
            for key in ("steps", "krea2_mode", "width", "height", "loras", "unet_name", "megapixels"):
                merged.pop(key, None)

        if category == "storyboard":
            neg_parts = [p.strip() for p in str(merged.get("negative_prompt") or "").split(",") if p.strip()]
            extra_neg = [
                "photorealistic",
                "photograph",
                "live-action movie still",
                "film still",
                "3D render",
                "color",
                "blue tint",
                "warm tint",
                "sepia",
                "text",
                "letters",
                "numbers",
                "captions",
                "speech bubbles",
                "watermarks",
            ]
            if storyboard_context.get("negative_region"):
                extra_neg.extend(x.strip() for x in storyboard_context["negative_region"].split(",") if x.strip())
            seen_neg = {p.casefold() for p in neg_parts}
            for item in extra_neg:
                if item.casefold() not in seen_neg:
                    neg_parts.append(item)
                    seen_neg.add(item.casefold())
            merged["negative_prompt"] = ", ".join(neg_parts)

        meta = None
        if category == "storyboard" and (merged.get("panels") or merged.get("panel_count") is not None):
            if merged.get("moss_layout_draft") is None:
                draft, meta = build_storyboard_layout_draft(
                    merged, video_aspect=default_aspect, project_context=storyboard_context
                )
                merged.update(moss_layout_draft=draft, aspect=meta["sheet_aspect"], width=draft["width"],
                              height=draft["height"], prompt=draft["summary"]["caption"])
            elif merged.get("panels"):
                meta = _manual_storyboard_meta(merged, default_aspect)
        if category == "storyboard" and str(merged.get("aspect") or "auto").strip().lower() in ("", "auto"):
            merged["aspect"] = meta["sheet_aspect"] if meta else default_aspect
        if project_id and not merged.get("filename_prefix"):
            save_stem = Path(str(merged.get("save_as") or f"asset_{idx+1:02d}")).stem
            merged["filename_prefix"] = studio_output_prefix(project_id, "01_images", f"Anchor_{save_stem}")
        if category == "character":
            merged.setdefault("aspect", "16:9")
            merged.setdefault("megapixels", 2.0)
        elif category == "prop":
            merged.setdefault("aspect", "1:1")
            merged.setdefault("megapixels", 1.0)
        elif category in ("vehicle", "creature_sheet"):
            merged.setdefault("aspect", "16:9")
            merged.setdefault("megapixels", 2.0)
        else:
            # scene, style_motif, keyframe, creature -> inherit video aspect by default
            merged.setdefault("aspect", default_aspect)
            merged.setdefault("megapixels", 2.0)
        backend = get_backend(merged["backend"])
        if (
            backend.backend_id != "moss"
            and not str(merged.get("prompt") or "").strip()
            and merged.get("moss_layout_draft") is not None
        ):
            merged["prompt"] = _flatten_moss_layout_to_prompt(merged["moss_layout_draft"])
        is_last = idx == len(filtered) - 1
        cfg = backend.normalize_and_validate(merged, clean_gpu_after=is_last)
        cfg["category"] = category
        if meta is not None:
            cfg["_storyboard_meta"] = dict(meta, project_id=project_id, save_as=cfg["save_as"], multi_page=storyboard_multi_page)
        prepared.append(cfg)

    return prepared, skipped


def free_comfy_vram(host: str, port: int) -> None:
    url = f"http://{host}:{port}/free"
    data = json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with local_urlopen(req, timeout=15.0):
        pass


async def execute_image_jobs(
    host: str,
    port: int,
    jobs: list[dict],
    free_after: bool = True,
) -> list[dict]:
    import aiohttp

    if not jobs:
        return []

    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    client_id = str(uuid.uuid4())
    from studio_config import comfy_http_base, comfy_ws_url

    base_http = comfy_http_base(host, port)
    ws_url = comfy_ws_url(host, port, client_id)
    results: list[dict] = []

    timeout = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=None)
    try:
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
            async with session.ws_connect(ws_url, heartbeat=25.0) as ws:
                for idx, cfg in enumerate(jobs, 1):
                    backend = get_backend(cfg["backend"])
                    api_prompt, save_node_id = backend.compile_api_prompt(cfg)
                    print(
                        f"[T2I {idx}/{len(jobs)}] '{cfg['save_as']}' via {backend.display_name} "
                        f"({cfg['style']}, {cfg.get('resolution', 'custom')}: {cfg['width']}x{cfg['height']}, {cfg['steps']} steps)...",
                        flush=True,
                    )
                    t0 = time.time()
                    async with session.post(
                        f"{base_http}/prompt",
                        json={"prompt": api_prompt, "client_id": client_id},
                    ) as resp:
                        body = await resp.json()
                        if resp.status != 200 or "prompt_id" not in body:
                            raise RuntimeError(
                                f"ComfyUI rejected T2I job '{cfg['save_as']}': "
                                f"{json.dumps(body, ensure_ascii=False)}"
                            )
                        prompt_id = body["prompt_id"]

                    async for msg in ws:
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            continue
                        packet = json.loads(msg.data)
                        mtype = packet.get("type")
                        data = packet.get("data") or {}
                        if data.get("prompt_id") and data.get("prompt_id") != prompt_id:
                            continue
                        if mtype == "executing" and data.get("node") is None:
                            break
                        if mtype == "execution_error":
                            raise RuntimeError(
                                f"T2I execution error on '{cfg['save_as']}': "
                                f"{json.dumps(data, ensure_ascii=False)}"
                            )

                    req = urllib.request.Request(f"{base_http}/history/{prompt_id}")
                    with local_urlopen(req, timeout=10.0) as hresp:
                        hist = json.loads(hresp.read().decode("utf-8"))
                    outputs = hist.get(prompt_id, {}).get("outputs", {})

                    src_file: Path | None = None
                    node_out = outputs.get(save_node_id) or {}
                    for item in node_out.get("images") or []:
                        if isinstance(item, dict) and item.get("filename"):
                            sub = item.get("subfolder") or ""
                            src_file = (OUTPUT_DIR / sub / item["filename"]).resolve()
                            break
                    if src_file is None:
                        for nout in outputs.values():
                            for item in nout.get("images") or []:
                                if isinstance(item, dict) and item.get("filename") and item.get("type") == "output":
                                    sub = item.get("subfolder") or ""
                                    src_file = (OUTPUT_DIR / sub / item["filename"]).resolve()
                                    break
                    if src_file is None or not src_file.is_file():
                        raise FileNotFoundError(
                            f"Could not locate output image for '{cfg['save_as']}' (prompt_id={prompt_id})"
                        )

                    post = None
                    if cfg.get("category") == "storyboard" and cfg.get("_storyboard_meta"):
                        post = postprocess_storyboard_grid(src_file, cfg["_storyboard_meta"], src_file.parent / "storyboard")
                    staged_dst = (INPUT_DIR / cfg["save_as"]).resolve()
                    staged_dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_file, staged_dst)
                    if post:
                        for crop in post.get("crops") or []:
                            c_src = Path(crop["path"])
                            if c_src.is_file():
                                c_dst = (INPUT_DIR / crop["crop_rel"]).resolve()
                                c_dst.parent.mkdir(parents=True, exist_ok=True)
                                shutil.copy2(c_src, c_dst)
                    elapsed = round(time.time() - t0, 1)
                    print(f"  -> Saved {src_file.name} & staged to input/{cfg['save_as']} ({elapsed}s)", flush=True)
                    entry = {
                        "save_as": cfg["save_as"],
                        "backend": cfg["backend"],
                        "style": cfg["style"],
                        "resolution": f"{cfg['width']}x{cfg['height']}",
                        "output_path": str(src_file),
                        "staged_input_path": str(staged_dst),
                        "elapsed_seconds": elapsed,
                    }
                    if post:
                        entry.update(storyboard_sheet=post["sheet_path"], storyboard_crops=post["crops"])
                    results.append(entry)
    finally:
        if free_after:
            try:
                free_comfy_vram(host, port)
                print("Released T2I models from VRAM/RAM via /free.", flush=True)
            except Exception as exc:
                print(f"Warning: /free cleanup call failed: {exc}", file=sys.stderr)

    return results


def _resolve_target_image_path(target: str, base_dir: Path | None = None) -> tuple[Path, str]:
    raw = str(target or "").strip()
    if not raw:
        raise ValueError("Target image name/path is empty.")
    input_root = INPUT_DIR.resolve()
    raw_path = Path(raw)
    if not raw_path.is_absolute():
        cand_input = (INPUT_DIR / raw).resolve()
        if cand_input.is_file() and cand_input.is_relative_to(input_root):
            return cand_input, cand_input.relative_to(input_root).as_posix()
    cand_user = resolve_user_path(raw, base_dir=base_dir)
    if cand_user.is_file():
        return cand_user.resolve(), cand_user.name
    raise FileNotFoundError(
        f"Target image '{raw}' not found in {INPUT_DIR} or at '{cand_user}'."
    )


async def execute_zit_repair(
    host: str,
    port: int,
    *,
    target_image: str,
    project_id: str = "AI_Film_Project",
    bbox: str | None = None,
    mask_path: str | None = None,
    prompt: str = "",
    denoise: float = 0.5,
    use_wd14: bool = True,
    seed: int | None = None,
    base_dir: Path | None = None,
    dry_run: bool = False,
    free_after: bool = True,
) -> dict:
    """Run on-demand ZIT Local Detail Repair ('高分局部修复Z') from MOSS-Image-Spectrum.json."""
    import aiohttp
    from PIL import Image

    if not bbox and not mask_path:
        raise ValueError("ZIT local repair requires either --bbox 'x1,y1,x2,y2' or --mask <mask.png>.")

    src_path, save_as = _resolve_target_image_path(target_image, base_dir=base_dir)
    stem = Path(save_as).stem
    cfg = normalize_and_validate_zit_repair({
        "prompt": prompt,
        "denoise": denoise,
        "use_wd14": use_wd14,
        "seed": seed,
        "filename_prefix": studio_output_prefix(project_id, "01_images", f"ZFix_{stem}"),
    })

    boxes = parse_bboxes(bbox) if bbox else None
    resolved_mask_src = resolve_user_path(mask_path, base_dir=base_dir) if mask_path else None
    if resolved_mask_src is not None and not resolved_mask_src.is_file():
        raise FileNotFoundError(f"Mask image not found: {resolved_mask_src}")

    with Image.open(src_path) as im:
        img_size = im.size

    if dry_run:
        api_prompt, save_node = compile_zit_repair_prompt(cfg, save_as, f"_tmp_zmask_{stem}.png")
        return {
            "validation": "OK",
            "mode": "zit_local_repair",
            "target_image": str(src_path),
            "save_as": save_as,
            "image_size": f"{img_size[0]}x{img_size[1]}",
            "bboxes": boxes,
            "mask_source": str(resolved_mask_src) if resolved_mask_src else None,
            "zit_config": cfg,
            "node_count": len(api_prompt),
            "save_node_id": save_node,
        }

    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    input_root = INPUT_DIR.resolve()
    staged_dst = (INPUT_DIR / save_as).resolve()
    if not staged_dst.is_relative_to(input_root):
        raise ValueError(f"Refusing to write ZIT repair output outside ComfyUI/input: {staged_dst}")

    run_uid = uuid.uuid4().hex[:8]
    tmp_src_name = f"_tmp_zsrc_{stem}_{run_uid}{src_path.suffix or '.png'}"
    tmp_src_path = (INPUT_DIR / tmp_src_name).resolve()
    tmp_mask_name = f"_tmp_zmask_{stem}_{run_uid}.png"
    tmp_mask_path = (INPUT_DIR / tmp_mask_name).resolve()
    backup_dst = studio_output_path(project_id, "01_images", f"BeforeZFix_{stem}_{int(time.time())}{src_path.suffix or '.png'}")
    try:
        shutil.copy2(src_path, tmp_src_path)
        if boxes:
            create_mask_png_from_bboxes(tmp_src_path, boxes, tmp_mask_path)
        else:
            assert resolved_mask_src is not None
            normalize_external_mask_png(resolved_mask_src, img_size, tmp_mask_path)

        api_prompt, save_node_id = compile_zit_repair_prompt(cfg, tmp_src_name, tmp_mask_name)
        print(
            f"[ZIT Repair] '{save_as}' ({img_size[0]}x{img_size[1]}, denoise={cfg['denoise']}, "
            f"wd14={'ON' if cfg['use_wd14'] else 'OFF'}, steps={cfg['steps']})...",
            flush=True,
        )
        t0 = time.time()
        client_id = str(uuid.uuid4())
        from studio_config import comfy_http_base, comfy_ws_url

        base_http = comfy_http_base(host, port)
        ws_url = comfy_ws_url(host, port, client_id)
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
                            f"ComfyUI rejected ZIT repair job '{save_as}': "
                            f"{json.dumps(body, ensure_ascii=False)}"
                        )
                    prompt_id = body["prompt_id"]

                async for msg in ws:
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        continue
                    packet = json.loads(msg.data)
                    mtype = packet.get("type")
                    data = packet.get("data") or {}
                    if data.get("prompt_id") and data.get("prompt_id") != prompt_id:
                        continue
                    if mtype == "executing" and data.get("node") is None:
                        break
                    if mtype == "execution_error":
                        raise RuntimeError(
                            f"ZIT repair execution error on '{save_as}': "
                            f"{json.dumps(data, ensure_ascii=False)}"
                        )

        req = urllib.request.Request(f"{base_http}/history/{prompt_id}")
        with local_urlopen(req, timeout=10.0) as hresp:
            hist = json.loads(hresp.read().decode("utf-8"))
        outputs = hist.get(prompt_id, {}).get("outputs", {})

        repaired_file: Path | None = None
        for item in (outputs.get(save_node_id) or {}).get("images") or []:
            if isinstance(item, dict) and item.get("filename"):
                sub = item.get("subfolder") or ""
                repaired_file = (OUTPUT_DIR / sub / item["filename"]).resolve()
                break
        if repaired_file is None or not repaired_file.is_file():
            raise FileNotFoundError(
                f"Could not locate ZIT repaired output for '{save_as}' (prompt_id={prompt_id})"
            )

        # Only after repair succeeds: back up previous destination (or source) and atomically replace staged_dst
        backup_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(staged_dst if staged_dst.is_file() else src_path, backup_dst)
        staged_dst.parent.mkdir(parents=True, exist_ok=True)
        tmp_replace = staged_dst.with_name(f".{staged_dst.name}.{run_uid}.tmp")
        shutil.copy2(repaired_file, tmp_replace)
        os.replace(tmp_replace, staged_dst)
        elapsed = round(time.time() - t0, 1)
        print(
            f"  -> Saved ZIT repair {repaired_file.name} & updated input/{save_as} "
            f"(backup: {backup_dst.name}, {elapsed}s)",
            flush=True,
        )
    finally:
        for tmp_f in (tmp_mask_path, tmp_src_path):
            try:
                if tmp_f.is_file():
                    tmp_f.unlink()
            except Exception:
                pass
        if free_after:
            try:
                free_comfy_vram(host, port)
                print("Released ZIT repair models from VRAM/RAM via /free.", flush=True)
            except Exception as exc:
                print(f"Warning: /free cleanup call failed: {exc}", file=sys.stderr)

    return {
        "status": "repaired",
        "mode": "zit_local_repair",
        "save_as": save_as,
        "output_path": str(repaired_file),
        "staged_input_path": str(staged_dst),
        "backup_path": str(backup_dst),
        "denoise": cfg["denoise"],
        "seed": cfg["seed"],
        "elapsed_seconds": elapsed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Pluggable ComfyUI T2I anchor image & ZIT local repair runner")
    parser.add_argument("--list-backends", action="store_true", help="List registered T2I backends & styles")
    parser.add_argument("--spec", help="Path to spec JSON containing 'image_assets'")
    parser.add_argument("--storyboard-only", action="store_true", help="Generate only storyboard sheets")
    parser.add_argument("--only", default=None, help="Comma-separated save_as IDs to generate/re-roll")
    parser.add_argument("--image-res", default=None, choices=list(IMAGE_RESOLUTION_PRESETS.keys()), help="Target image resolution preset: 1080p (default), 2k, or 4k")
    parser.add_argument("--image-backend", default=None, help="Hot-swap T2I backend: moss (default), krea2, qwen21, or custom_workflow")
    parser.add_argument("--krea2-mode", default=None, choices=list(KREA2_MODES), help="With krea2 backend: two_pass (default 2-pass) or usd_upscale (optional UltimateSDUpscale)")
    parser.add_argument("--image-style", default=None, help="Override checkpoint style preset for the selected backend")
    parser.add_argument("--lora-preset", default=None, help="Override LoRA preset(s) (comma-separated) for moss or krea2")
    parser.add_argument("--repair-image", default=None, help="Run on-demand ZIT local detail repair on an existing anchor image (e.g. char_shen_4view.png)")
    parser.add_argument("--bbox", default=None, help="With --repair-image: repair region(s) 'x1,y1,x2,y2' (0..1 normalized or pixels; separate multiple with ';')")
    parser.add_argument("--mask", default=None, help="With --repair-image: path to external mask PNG (white=repair area)")
    parser.add_argument("--repair-prompt", default="", help="With --repair-image: optional extra prompt guidance for the repaired region")
    parser.add_argument("--denoise", type=float, default=0.5, help="With --repair-image: ZIT inpaint denoise strength (default: 0.5)")
    parser.add_argument("--no-wd14", action="store_true", help="With --repair-image: disable automatic WD14 tagger prompt assist")
    parser.add_argument("--reuse-existing", action="store_true", help="Skip assets already in ComfyUI/input/")
    parser.add_argument("--dry-run", action="store_true", help="Validate jobs without submitting to ComfyUI")
    parser.add_argument("--save-ui-dir", default=None, help="Directory to export UI workflow JSONs per asset")
    parser.add_argument("--no-free", action="store_true", help="Keep T2I models loaded in VRAM after finishing")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8188)
    args = parser.parse_args()

    if args.list_backends:
        print(json.dumps({
            "resolution_presets": IMAGE_RESOLUTION_PRESETS,
            "backends": list_backends_info(),
        }, ensure_ascii=False, indent=2))
        return 0

    if args.repair_image:
        pid = "AI_Film_Project"
        base_dir = None
        if args.spec:
            sp = resolve_user_path(args.spec)
            base_dir = sp.parent
            spec_obj = json.loads(sp.read_text(encoding="utf-8"))
            pid = str(spec_obj.get("project_id") or spec_obj.get("title") or pid).strip()
        rep_res = asyncio.run(
            execute_zit_repair(
                args.host,
                args.port,
                target_image=args.repair_image,
                project_id=pid,
                bbox=args.bbox,
                mask_path=args.mask,
                prompt=args.repair_prompt,
                denoise=args.denoise,
                use_wd14=(not args.no_wd14),
                base_dir=base_dir,
                dry_run=args.dry_run,
                free_after=(not args.no_free),
            )
        )
        print(json.dumps(rep_res, ensure_ascii=False, indent=2))
        return 0

    if not args.spec:
        parser.error("--spec is required unless --list-backends or --repair-image is set.")

    spec_path = resolve_user_path(args.spec)
    spec = json.loads(spec_path.read_text(encoding="utf-8"))

    only_ids = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None
    jobs, skipped = prepare_image_jobs(
        spec,
        only_ids=only_ids,
        only_categories={"storyboard"} if args.storyboard_only else None,
        reuse_existing=args.reuse_existing,
        base_dir=spec_path.parent,
        resolution_override=args.image_res,
        backend_override=args.image_backend,
        krea2_mode_override=args.krea2_mode,
        style_override=args.image_style,
        lora_preset_override=args.lora_preset,
    )

    print(f"Validated {len(jobs)} T2I anchor job(s)" + (f" (reusing {len(skipped)} existing)" if skipped else ""))
    for j in jobs:
        print(
            f"  - {j['save_as']} [{j['backend']}:{j['style']}] "
            f"{j.get('resolution', 'custom')}:{j['width']}x{j['height']} ({j['steps']} steps)"
        )

    if args.save_ui_dir:
        ui_dir = resolve_user_path(args.save_ui_dir)
        for j in jobs:
            out_wf = ui_dir / f"{Path(j['save_as']).stem}_{j['backend']}.json"
            get_backend(j["backend"]).export_ui_workflow(j, out_wf)
            print(f"  Saved T2I UI workflow: {out_wf}")

    if args.dry_run:
        print(json.dumps({"validation": "OK", "jobs": len(jobs), "skipped": skipped}, ensure_ascii=False, indent=2))
        return 0

    results = asyncio.run(execute_image_jobs(args.host, args.port, jobs, free_after=not args.no_free))
    print(json.dumps({"status": "completed", "generated_images": results}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
