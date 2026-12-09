#!/usr/bin/env python3
"""ComfyUI Album Cover Art bridge for ai-music-studio.

Locked strictly to the shared `krea2` backend (`▶▷Krea2-Lora双采极清USD放大.json`)
running in default `two_pass` (二采) mode ONLY — no `usd_upscale`, no `moss`,
no `qwen21`, no `custom_workflow`.
"""

from __future__ import annotations

import asyncio
import json
import os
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
    H3_SCRIPTS_DIR,
    LOCKED_COVER_BACKEND,
    LOCKED_COVER_KREA2_MODE,
    MUSIC_SUBDIRS,
    OUTPUT_DIR,
    free_comfy_vram,
    local_urlopen,
    music_output_prefix,
)

COVER_BACKEND_ALIASES: dict[str, str] = {
    "krea2": LOCKED_COVER_BACKEND,
    "kera2": LOCKED_COVER_BACKEND,
    "krea": LOCKED_COVER_BACKEND,
}


def _load_shared_image_backends():
    """Dynamically load shared ImageBackend registry from ai-film-studio."""
    if not H3_SCRIPTS_DIR.is_dir():
        return None
    h3_str = str(H3_SCRIPTS_DIR)
    if h3_str not in sys.path:
        sys.path.append(h3_str)
    try:
        import image_backends  # type: ignore
        return image_backends
    except Exception:
        return None


def list_cover_backends() -> list[dict[str, Any]]:
    """Return ONLY the locked `krea2` (two_pass) cover backend for ai-music-studio."""
    shared = _load_shared_image_backends()
    if shared is None:
        return []
    try:
        b = shared.get_backend(LOCKED_COVER_BACKEND)
        return [
            {
                "backend_id": b.backend_id,
                "display_name": "Krea2 双采极清 (ai-music-studio 锁定默认二采 two_pass，关闭 USD 放大)",
                "workflow_filename": b.workflow_filename,
                "krea2_mode": LOCKED_COVER_KREA2_MODE,
                "strengths": (
                    "专用于 1:1 专辑封面：锁定默认二采 (two_pass: Pass1 + 1.5x Latent双采精修)，"
                    "关闭 USD 放大，支持按曲风选配 10 套主模型与 10 套 LoRA。"
                ),
                "styles": b.list_styles(),
            }
        ]
    except Exception:
        return []


def validate_cover_art_config(
    cover_cfg: dict[str, Any],
    base_dir: Path | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Validate and normalize cover_art config (locked strictly to krea2 two_pass)."""
    _ = base_dir
    errors: list[str] = []
    cfg = dict(cover_cfg or {})

    raw_backend = str(cfg.get("backend") or LOCKED_COVER_BACKEND).strip().lower()
    canonical_backend = COVER_BACKEND_ALIASES.get(raw_backend, raw_backend)
    if canonical_backend != LOCKED_COVER_BACKEND:
        errors.append(
            f"ai-music-studio cover art is locked to '{LOCKED_COVER_BACKEND}' "
            f"(default '{LOCKED_COVER_KREA2_MODE}' mode only); backend '{raw_backend}' is disabled. "
            "Set cover_art.backend to 'krea2'."
        )
        return cfg, errors

    raw_mode = str(cfg.get("krea2_mode") or LOCKED_COVER_KREA2_MODE).strip().lower()
    if raw_mode != LOCKED_COVER_KREA2_MODE:
        errors.append(
            f"ai-music-studio cover art locks krea2_mode='{LOCKED_COVER_KREA2_MODE}' "
            f"(default 二采 only; '{raw_mode}' / USD upscale is disabled)."
        )
        return cfg, errors

    cfg["backend"] = LOCKED_COVER_BACKEND
    cfg["krea2_mode"] = LOCKED_COVER_KREA2_MODE
    cfg.setdefault("aspect", "1:1")
    cfg.setdefault("resolution", "1080p")
    cfg.setdefault("save_as", "album_cover.png")

    prompt_text = str(cfg.get("prompt") or "").strip()
    if not prompt_text:
        errors.append("cover_art.prompt is empty.")

    shared = _load_shared_image_backends()
    if shared is None:
        errors.append(
            f"Shared image_backends not available at {H3_SCRIPTS_DIR}; "
            "verify ai-film-studio installation."
        )
        return cfg, errors

    try:
        backend = shared.get_backend(LOCKED_COVER_BACKEND)
        job_in = {
            "save_as": cfg["save_as"],
            "prompt": prompt_text,
            "aspect": cfg["aspect"],
            "resolution": cfg["resolution"],
            "krea2_mode": LOCKED_COVER_KREA2_MODE,
            **{
                k: v
                for k, v in cfg.items()
                if k not in ("backend", "enabled", "krea2_mode", "_resolved_workflow_json")
            },
        }
        # Strip explicit width/height when caller relies on resolution preset only
        normalized = backend.normalize_and_validate(job_in, clean_gpu_after=True)
        normalized["backend"] = LOCKED_COVER_BACKEND
        normalized["krea2_mode"] = LOCKED_COVER_KREA2_MODE
        return normalized, errors
    except Exception as exc:
        errors.append(f"Cover art backend '{LOCKED_COVER_BACKEND}' validation failed: {exc}")
        return cfg, errors


async def _execute_cover_prompt_async(
    api_prompt: dict[str, Any],
    save_node_id: str | None,
    host: str,
    port: int,
    label: str,
) -> tuple[Path, float, str]:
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
                        f"ComfyUI rejected cover art job '{label}': {json.dumps(body, ensure_ascii=False)}"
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
                        f"Cover art execution error on '{label}': {json.dumps(data, ensure_ascii=False)}"
                    )

    req = urllib.request.Request(f"{base_http}/history/{prompt_id}")
    with local_urlopen(req, timeout=15.0) as hresp:
        hist = json.loads(hresp.read().decode("utf-8"))
    outputs = hist.get(prompt_id, {}).get("outputs", {})

    src_file: Path | None = None
    if save_node_id and save_node_id in outputs:
        for item in outputs[save_node_id].get("images") or []:
            if isinstance(item, dict) and item.get("filename"):
                sub = item.get("subfolder") or ""
                src_file = (OUTPUT_DIR / sub / item["filename"]).resolve()
                break
    if src_file is None:
        for nout in outputs.values():
            for item in nout.get("images") or []:
                if isinstance(item, dict) and item.get("filename") and item.get("type", "output") == "output":
                    sub = item.get("subfolder") or ""
                    src_file = (OUTPUT_DIR / sub / item["filename"]).resolve()
                    break
            if src_file is not None:
                break

    if src_file is None or not src_file.is_file():
        raise RuntimeError(f"ComfyUI produced no output cover image for prompt {prompt_id}.")

    return src_file, round(time.time() - t0, 2), prompt_id


def generate_cover_art(
    cover_cfg: dict[str, Any],
    out_dir: Path,
    base_dir: Path | None = None,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    free_after: bool = True,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Generate album cover via locked Krea2 (two_pass) backend and save into out_dir."""
    cfg_in = dict(cover_cfg or {})
    pid = project_id or out_dir.parent.name or "AI_Music_Project"
    save_stem = Path(str(cfg_in.get("save_as") or "album_cover.png")).stem
    if not cfg_in.get("filename_prefix"):
        cfg_in["filename_prefix"] = music_output_prefix(pid, MUSIC_SUBDIRS["cover_art"], f"Cover_{save_stem}")

    norm_cfg, errors = validate_cover_art_config(cfg_in, base_dir=base_dir)
    if errors:
        raise ValueError("Invalid cover_art config:\n- " + "\n- ".join(errors))

    shared = _load_shared_image_backends()
    backend = shared.get_backend(LOCKED_COVER_BACKEND)
    api_prompt, save_node_id = backend.compile_api_prompt(norm_cfg)
    display_name = "Krea2 双采极清 (two_pass)"

    print(
        f"[CoverArt] Generating '{norm_cfg['save_as']}' via {display_name} "
        f"(style={norm_cfg.get('style')}, lora_preset={norm_cfg.get('lora_preset') or 'none'}, "
        f"{norm_cfg.get('width')}x{norm_cfg.get('height')})...",
        flush=True,
    )
    try:
        src_file, elapsed, prompt_id = asyncio.run(
            _execute_cover_prompt_async(
                api_prompt, save_node_id=save_node_id, host=host, port=port, label=norm_cfg["save_as"]
            )
        )
    finally:
        if free_after:
            try:
                free_comfy_vram(host, port)
            except Exception as exc:
                print(f"[CoverArt] Warning: /free failed: {exc}", flush=True)

    out_dir.mkdir(parents=True, exist_ok=True)
    save_name = Path(norm_cfg["save_as"]).name
    if not Path(save_name).suffix:
        save_name = f"{save_name}{src_file.suffix or '.png'}"
    dst_file = (out_dir / save_name).resolve()
    if src_file.resolve() != dst_file:
        # Windows may briefly lock fresh ComfyUI outputs (indexer/preview); retry, then fall back to copy.
        last_exc: Exception | None = None
        done = False
        for _ in range(8):
            try:
                if dst_file.exists():
                    dst_file.unlink()
                if src_file.parent.resolve() == out_dir.resolve():
                    shutil.move(str(src_file), str(dst_file))
                else:
                    shutil.copy2(src_file, dst_file)
                done = True
                break
            except PermissionError as exc:
                last_exc = exc
                time.sleep(1.0)
        if not done:
            shutil.copyfile(src_file, dst_file)
            print(f"[CoverArt] Warning: source locked ({last_exc}); copied instead of moved.", flush=True)

    return {
        "backend": LOCKED_COVER_BACKEND,
        "krea2_mode": LOCKED_COVER_KREA2_MODE,
        "display_name": display_name,
        "prompt_id": prompt_id,
        "elapsed_sec": elapsed,
        "output_path": str(dst_file),
        "comfy_source": str(src_file),
    }
