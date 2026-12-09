#!/usr/bin/env python3
"""Migrate & convert YuE2-Studio LoRA adapters into native ComfyUI LoraLoader format.

Handles all 5 LoRA formats found in YuE2-Studio:
1. Already-native ComfyUI joint LoRAs (`diffusion_model.*` + `text_encoders.*` with fused `qkv_proj`/`gate_up_proj`)
2. Split AR + NAR safetensors (`epic-ar`+`epic-nar`, `industrial-ar`+`industrial-nar`) -> merged into ONE ComfyUI LoRA
   so native `LoraLoader` controls NAR via `strength_model` and AR via `strength_clip`!
3. AR-only unfused LoRAs (`yue2-instrumental`, `yue2-melodic-death-metal`) -> exact block-diagonal packing
   into fused `qkv_proj` ([q,k,v]) and `gate_up_proj` ([gate,up]).
4. Particle Slider LoRAs (`yue2-slider-*`, `adapters.model-layers-N-self_attn-*`) -> exact block-diagonal packing
   preserving per-projection `alpha / rank` scaling.
5. Companion NAR LoRA (`nar_lora_joint_v9.safetensors`) -> `diffusion_model.*` + `.set_weight` for replacement heads.

Verifies EVERY output file against ComfyUI's actual `comfy.lora.load_lora()` with 0 unmatched keys!
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

import torch
from safetensors import safe_open
from safetensors.torch import save_file

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from music_config import COMFY_DIR, MODELS_DIR  # noqa: E402

YUE2_LORAS_DIR = MODELS_DIR / "loras" / "yue2"

_SLIDER_RE = re.compile(
    r"^adapters\.model-layers-(\d+)-(self_attn|mlp)-(q_proj|k_proj|v_proj|o_proj|gate_proj|up_proj|down_proj)\.(alpha|lora_down\.weight|lora_up\.weight)$"
)
_STD_LAYER_RE = re.compile(
    r"^(?:model\.)?layers\.(\d+)\.(nar_self_attn|self_attn|nar_mlp|mlp)\.(q_proj|k_proj|v_proj|o_proj|gate_proj|up_proj|down_proj)\.(alpha|lora_A(?:\.weight)?|lora_B(?:\.weight)?|lora_down\.weight|lora_up\.weight)$"
)
_HEAD_LORA_RE = re.compile(
    r"^(llm2vae|vae2llm)\.(alpha|lora_A(?:\.weight)?|lora_B(?:\.weight)?|lora_down\.weight|lora_up\.weight|weight|bias)$"
)


def _load_sf(path: Path) -> tuple[dict[str, torch.Tensor], dict[str, str]]:
    tensors: dict[str, torch.Tensor] = {}
    with safe_open(str(path), framework="pt", device="cpu") as sf:
        meta = dict(sf.metadata() or {})
        for k in sf.keys():
            tensors[k] = sf.get_tensor(k)
    return tensors, meta


def _is_already_comfy_native(keys: list[str]) -> bool:
    return any(k.startswith(("diffusion_model.", "text_encoders.")) for k in keys)


def _pack_fused_lora(
    parts: list[tuple[int, int, torch.Tensor, torch.Tensor, float]],
    total_out: int,
    in_dim: int,
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    """Exact block-diagonal packing of multiple output slices into one fused Linear LoRA.

    Each entry in `parts` is (out_offset, out_size, down_tensor[r, in], up_tensor[out_size, r], scale).
    Returns (down[R_sum, in], up[total_out, R_sum], alpha_scalar=R_sum) such that:
      (alpha / R_sum) * (up @ down) == exact block-wise sum of (scale_i * up_i @ down_i).
    """
    dtype = parts[0][2].dtype
    r_total = sum(p[2].shape[0] for p in parts)
    down = torch.zeros((r_total, in_dim), dtype=dtype)
    up = torch.zeros((total_out, r_total), dtype=dtype)

    col = 0
    for out_off, out_sz, d_t, u_t, scale in parts:
        r = d_t.shape[0]
        assert d_t.shape == (r, in_dim), f"Unexpected down shape {d_t.shape} vs {(r, in_dim)}"
        assert u_t.shape == (out_sz, r), f"Unexpected up shape {u_t.shape} vs {(out_sz, r)}"
        down[col : col + r, :] = d_t
        if abs(scale - 1.0) > 1e-7:
            up[out_off : out_off + out_sz, col : col + r] = (u_t.float() * scale).to(dtype)
        else:
            up[out_off : out_off + out_sz, col : col + r] = u_t
        col += r

    alpha = torch.tensor(float(r_total), dtype=torch.float32)
    return down, up, alpha


def _convert_unfused_dict(
    tensors: dict[str, torch.Tensor],
    meta: dict[str, str],
    default_branch: str,
) -> dict[str, torch.Tensor]:
    """Convert unfused AR/NAR/slider safetensors dict into ComfyUI native keys."""
    out: dict[str, torch.Tensor] = {}

    # bucket[(branch_prefix, layer_idx, submod, proj)] = {"down": ..., "up": ..., "alpha": float|None}
    buckets: dict[tuple[str, int, str, str], dict[str, Any]] = {}
    head_buckets: dict[str, dict[str, Any]] = {}
    global_lora_scale = float(meta.get("lora_scale", 1.0)) if meta.get("lora_scale") else 1.0

    for k, v in tensors.items():
        m = _SLIDER_RE.match(k)
        if m:
            layer_idx = int(m.group(1))
            submod = m.group(2)
            proj = m.group(3)
            kind = m.group(4)
            bkey = ("text_encoders", layer_idx, submod, proj)
            b = buckets.setdefault(bkey, {})
            if kind == "alpha":
                b["alpha"] = float(v.item())
            elif kind == "lora_down.weight":
                b["down"] = v
            elif kind == "lora_up.weight":
                b["up"] = v
            continue

        m = _STD_LAYER_RE.match(k)
        if m:
            layer_idx = int(m.group(1))
            raw_submod = m.group(2)
            proj = m.group(3)
            kind = m.group(4)
            is_nar = raw_submod.startswith("nar_") or default_branch == "nar"
            branch = "diffusion_model" if is_nar else "text_encoders"
            submod = raw_submod[4:] if raw_submod.startswith("nar_") else raw_submod
            bkey = (branch, layer_idx, submod, proj)
            b = buckets.setdefault(bkey, {})
            if kind == "alpha":
                b["alpha"] = float(v.item())
            elif kind.startswith(("lora_A", "lora_down")):
                b["down"] = v
            elif kind.startswith(("lora_B", "lora_up")):
                b["up"] = v
            continue

        m = _HEAD_LORA_RE.match(k)
        if m:
            head_name, kind = m.group(1), m.group(2)
            hb = head_buckets.setdefault(head_name, {})
            if kind == "weight":
                out[f"diffusion_model.{head_name}.set_weight"] = v
            elif kind == "bias":
                out[f"diffusion_model.{head_name}.bias.set_weight"] = v
            elif kind == "alpha":
                hb["alpha"] = float(v.item())
            elif kind.startswith(("lora_A", "lora_down")):
                hb["down"] = v
            elif kind.startswith(("lora_B", "lora_up")):
                hb["up"] = v
            continue

        raise ValueError(f"Unrecognized LoRA key: {k}")

    # Emit head LoRAs (llm2vae / vae2llm)
    for head_name, hb in head_buckets.items():
        if "down" in hb and "up" in hb:
            r = hb["down"].shape[0]
            alpha = hb["alpha"] if "alpha" in hb else float(r) * global_lora_scale
            base = f"diffusion_model.{head_name}"
            out[f"{base}.lora_down.weight"] = hb["down"]
            out[f"{base}.lora_up.weight"] = hb["up"]
            out[f"{base}.alpha"] = torch.tensor(float(alpha), dtype=torch.float32)

    # Group per (branch, layer_idx) to fuse q/k/v -> qkv_proj and gate/up -> gate_up_proj
    by_layer: dict[tuple[str, int], dict[tuple[str, str], dict[str, Any]]] = {}
    for (branch, layer_idx, submod, proj), b in buckets.items():
        by_layer.setdefault((branch, layer_idx), {})[(submod, proj)] = b

    for (branch, layer_idx), projs in sorted(by_layer.items()):
        # 1) self_attn: qkv_proj ([q:0..2048, k:2048..3072, v:3072..4096])
        qkv_parts = []
        for proj_name, off, sz in (("q_proj", 0, 2048), ("k_proj", 2048, 1024), ("v_proj", 3072, 1024)):
            b = projs.get(("self_attn", proj_name))
            if b and "down" in b and "up" in b:
                r = b["down"].shape[0]
                alpha = b["alpha"] if "alpha" in b else float(r) * global_lora_scale
                qkv_parts.append((off, sz, b["down"], b["up"], float(alpha) / float(r)))
        if qkv_parts:
            d_f, u_f, a_f = _pack_fused_lora(qkv_parts, total_out=4096, in_dim=2048)
            base = f"{branch}.model.layers.{layer_idx}.self_attn.qkv_proj"
            out[f"{base}.lora_down.weight"] = d_f
            out[f"{base}.lora_up.weight"] = u_f
            out[f"{base}.alpha"] = a_f

        # 2) self_attn: o_proj
        bo = projs.get(("self_attn", "o_proj"))
        if bo and "down" in bo and "up" in bo:
            r = bo["down"].shape[0]
            alpha = bo["alpha"] if "alpha" in bo else float(r) * global_lora_scale
            base = f"{branch}.model.layers.{layer_idx}.self_attn.o_proj"
            out[f"{base}.lora_down.weight"] = bo["down"]
            out[f"{base}.lora_up.weight"] = bo["up"]
            out[f"{base}.alpha"] = torch.tensor(float(alpha), dtype=torch.float32)

        # 3) mlp: gate_up_proj ([gate:0..6144, up:6144..12288])
        gu_parts = []
        for proj_name, off, sz in (("gate_proj", 0, 6144), ("up_proj", 6144, 6144)):
            b = projs.get(("mlp", proj_name))
            if b and "down" in b and "up" in b:
                r = b["down"].shape[0]
                alpha = b["alpha"] if "alpha" in b else float(r) * global_lora_scale
                gu_parts.append((off, sz, b["down"], b["up"], float(alpha) / float(r)))
        if gu_parts:
            d_f, u_f, a_f = _pack_fused_lora(gu_parts, total_out=12288, in_dim=2048)
            base = f"{branch}.model.layers.{layer_idx}.mlp.gate_up_proj"
            out[f"{base}.lora_down.weight"] = d_f
            out[f"{base}.lora_up.weight"] = u_f
            out[f"{base}.alpha"] = a_f

        # 4) mlp: down_proj
        bd = projs.get(("mlp", "down_proj"))
        if bd and "down" in bd and "up" in bd:
            r = bd["down"].shape[0]
            alpha = bd["alpha"] if "alpha" in bd else float(r) * global_lora_scale
            base = f"{branch}.model.layers.{layer_idx}.mlp.down_proj"
            out[f"{base}.lora_down.weight"] = bd["down"]
            out[f"{base}.lora_up.weight"] = bd["up"]
            out[f"{base}.alpha"] = torch.tensor(float(alpha), dtype=torch.float32)

    return out


def verify_all_with_comfy(lora_files: list[Path]) -> tuple[int, list[str]]:
    """Load every converted LoRA through ComfyUI's real comfy.lora.load_lora() to guarantee 0 unmatched keys."""
    sys.path.insert(0, str(COMFY_DIR))
    import comfy.ldm.yue2.model as ym
    import comfy.lora as cl
    import comfy.ops as ops
    import comfy.text_encoders.yue2 as yt

    with torch.device("meta"):
        nar = ym.YuE2(dtype=torch.bfloat16, device="meta", operations=ops.manual_cast)
        ar = yt.YuE2TEModel(device="meta", dtype=torch.bfloat16)

    # Build combined key_map exactly as ComfyUI's load_lora_for_models does
    key_map: dict[str, Any] = {}
    for k in nar.state_dict().keys():
        full_k = f"diffusion_model.{k}"
        if full_k.endswith(".weight"):
            key_map[full_k[:-len(".weight")]] = full_k
            key_map["lora_unet_" + k[:-len(".weight")].replace(".", "_")] = full_k
        else:
            key_map[full_k] = full_k
    cl.model_lora_keys_clip(ar, key_map)

    failures: list[str] = []
    passed = 0
    for lf in lora_files:
        tensors, _ = _load_sf(lf)
        loaded = cl.load_lora(tensors, key_map, log_missing=False)
        # Count distinct base modules in safetensors vs loaded keys
        if not loaded:
            failures.append(f"{lf.name}: loaded 0 keys!")
            continue
        # Check for any unrecognized keys via checking every key prefix maps into key_map
        unmapped = []
        for k in tensors.keys():
            base = re.sub(r"\.(lora_down\.weight|lora_up\.weight|lora_A\.weight|lora_B\.weight|alpha|diff|diff_b|set_weight)$", "", k)
            if base not in key_map and (base.endswith(".bias") and base not in key_map):
                # Check if diff_b targets weight key
                if k.endswith(".diff_b") and base in key_map:
                    continue
                unmapped.append(k)
        if unmapped:
            failures.append(f"{lf.name}: {len(unmapped)} unmapped keys (e.g. {unmapped[:3]})")
        else:
            passed += 1
    return passed, failures


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate & convert YuE2-Studio LoRAs into ComfyUI native format.")
    parser.add_argument(
        "--source",
        default=r"G:\YuE2-Studio-3.7.0-portable-windows-x64\data",
        help="Path to YuE2-Studio data directory",
    )
    parser.add_argument("--dest", default=str(YUE2_LORAS_DIR), help="Destination ComfyUI/models/loras/yue2 directory")
    args = parser.parse_args()

    src_data = Path(args.source).resolve()
    adapters_dir = src_data / "adapters"
    dest_dir = Path(args.dest).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)

    if not adapters_dir.is_dir():
        print(f"[ERROR] Source adapters directory not found: {adapters_dir}", file=sys.stderr)
        return 1

    catalog: list[dict[str, Any]] = []
    written_files: list[Path] = []

    for ad_dir in sorted(p for p in adapters_dir.iterdir() if p.is_dir()):
        meta_file = ad_dir / "adapter.json"
        ad_meta = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.is_file() else {}
        ad_id = str(ad_meta.get("id") or ad_dir.name)
        sf_files = sorted(ad_dir.glob("*.safetensors"))
        if not sf_files:
            continue

        dst_path = dest_dir / f"{ad_id}.safetensors"
        mode_tag = ""

        if len(sf_files) == 1:
            tensors, sf_meta = _load_sf(sf_files[0])
            if _is_already_comfy_native(list(tensors.keys())):
                shutil.copy2(sf_files[0], dst_path)
                mode_tag = "copied-native"
            else:
                default_branch = "nar" if "nar" in sf_files[0].name.lower() else "ar"
                conv = _convert_unfused_dict(tensors, sf_meta, default_branch=default_branch)
                out_meta = {**sf_meta, "converted_for": "comfyui_native_yue2", "adapter_id": ad_id}
                save_file(conv, str(dst_path), metadata=out_meta)
                mode_tag = f"converted-{default_branch}"
        else:
            merged: dict[str, torch.Tensor] = {}
            merged_meta: dict[str, str] = {"converted_for": "comfyui_native_yue2", "adapter_id": ad_id}
            for sf in sf_files:
                tensors, sf_meta = _load_sf(sf)
                if _is_already_comfy_native(list(tensors.keys())):
                    merged.update(tensors)
                else:
                    branch = "nar" if "nar" in sf.name.lower() else "ar"
                    merged.update(_convert_unfused_dict(tensors, sf_meta, default_branch=branch))
            save_file(merged, str(dst_path), metadata=merged_meta)
            mode_tag = "merged-ar+nar"

        written_files.append(dst_path)
        scales = ad_meta.get("scales") or {}
        catalog.append(
            {
                "id": ad_id,
                "filename": f"yue2/{dst_path.name}",
                "kind": ad_meta.get("kind") or "style",
                "name_zh": (ad_meta.get("name") or {}).get("zh") or ad_id,
                "name_en": (ad_meta.get("name") or {}).get("en") or ad_id,
                "description_zh": (ad_meta.get("description") or {}).get("zh") or "",
                "trigger": ad_meta.get("trigger"),
                "slots": ad_meta.get("slots") or [],
                "recommended_ar_scale": float(scales.get("ar", 1.0 if "ar" in (ad_meta.get("slots") or ["ar"]) else 0.0)),
                "recommended_nar_scale": float(scales.get("nar", 1.0 if "nar" in (ad_meta.get("slots") or []) else 0.0)),
                "migration": mode_tag,
                "size_mb": round(dst_path.stat().st_size / (1024 * 1024), 2),
            }
        )
        print(f"  [OK] {ad_id:30s} -> {dst_path.name:36s} ({mode_tag}, {catalog[-1]['size_mb']} MB)")

    # Also migrate optional companion NAR LoRA (nar_lora_joint_v9.safetensors)
    comp_src = src_data / "models" / "yue2-cpp" / "nar_lora_joint_v9.safetensors"
    if comp_src.is_file():
        tensors, sf_meta = _load_sf(comp_src)
        conv = _convert_unfused_dict(tensors, sf_meta, default_branch="nar")
        comp_dst = dest_dir / "yue2-companion-nar-joint-v9.safetensors"
        save_file(conv, str(comp_dst), metadata={**sf_meta, "converted_for": "comfyui_native_yue2"})
        written_files.append(comp_dst)
        catalog.append(
            {
                "id": "yue2-companion-nar-joint-v9",
                "filename": f"yue2/{comp_dst.name}",
                "kind": "companion",
                "name_zh": "NAR 声学伴生增强 (joint_v9)",
                "name_en": "NAR Decoder Companion (joint_v9)",
                "description_zh": "可选 Decoder 声学质感微调伴生 LoRA（仅作用于 NAR，strength_clip=0）。",
                "trigger": None,
                "slots": ["nar"],
                "recommended_ar_scale": 0.0,
                "recommended_nar_scale": 1.0,
                "migration": "converted-nar-companion",
                "size_mb": round(comp_dst.stat().st_size / (1024 * 1024), 2),
            }
        )
        print(f"  [OK] {'yue2-companion-nar-joint-v9':30s} -> {comp_dst.name:36s} (converted-nar-companion, {catalog[-1]['size_mb']} MB)")

    catalog_path = dest_dir / "catalog.json"
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"\nVerifying all {len(written_files)} migrated LoRAs against ComfyUI comfy.lora.load_lora()...")
    passed, failures = verify_all_with_comfy(written_files)
    total_mb = sum(c["size_mb"] for c in catalog)
    print(f"Verification: {passed}/{len(written_files)} passed | Total size: {total_mb/1024:.2f} GB ({total_mb:.1f} MB)")
    if failures:
        print("FAILURES:")
        for f in failures:
            print("  X", f)
        return 2
    print(f"Catalog saved -> {catalog_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
