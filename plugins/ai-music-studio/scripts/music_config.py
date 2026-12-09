"""Portable path & ComfyUI discovery for ai-music-studio."""

from __future__ import annotations

import json
import os
import shutil
import urllib.request
from pathlib import Path

_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def local_urlopen(url_or_req, timeout: float = 15.0):
    """Open local ComfyUI HTTP endpoints bypassing any system HTTP_PROXY/ALL_PROXY."""
    return _LOCAL_OPENER.open(url_or_req, timeout=timeout)


SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
CONFIG_FILE = SCRIPTS_DIR / "music_paths.json"


def _load_config() -> dict:
    if CONFIG_FILE.is_file():
        try:
            return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _detect_comfy_root(cfg: dict) -> Path:
    env_root = os.environ.get("COMFYUI_ROOT", "").strip()
    if env_root:
        p = Path(env_root).expanduser().resolve()
        if (p / "ComfyUI" / "main.py").is_file():
            return p

    for parent in Path(__file__).resolve().parents:
        if (parent / "ComfyUI" / "main.py").is_file():
            return parent

    cwd = Path.cwd().resolve()
    if (cwd / "ComfyUI" / "main.py").is_file():
        return cwd

    cfg_root = cfg.get("comfy_root")
    if cfg_root:
        p = Path(cfg_root).expanduser().resolve()
        if (p / "ComfyUI" / "main.py").is_file():
            return p

    raise FileNotFoundError(
        "Could not locate ComfyUI portable root. Set COMFYUI_ROOT or update "
        f"'comfy_root' in {CONFIG_FILE}."
    )


_CFG = _load_config()
PORTABLE_ROOT = _detect_comfy_root(_CFG)
COMFY_DIR = PORTABLE_ROOT / "ComfyUI"
PYTHON_EXE = Path(_CFG.get("python_exe") or (PORTABLE_ROOT / "python_embeded" / "python.exe"))
if not PYTHON_EXE.is_file():
    PYTHON_EXE = PORTABLE_ROOT / "python_embeded" / "python.exe"

MODELS_DIR = COMFY_DIR / "models"
CHECKPOINTS_DIR = MODELS_DIR / "checkpoints"
AUDIO_ENCODERS_DIR = MODELS_DIR / "audio_encoders"
LORAS_DIR = MODELS_DIR / "loras"
YUE2_LORAS_DIR = LORAS_DIR / "yue2"
INPUT_DIR = COMFY_DIR / "input"
OUTPUT_DIR = COMFY_DIR / "output"
MUSIC_OUTPUT_ROOT_NAME = (
    str(_CFG.get("studio_output_root") or "AI_Music_Studio").strip("/\\") or "AI_Music_Studio"
)
MUSIC_OUTPUT_DIR = OUTPUT_DIR / MUSIC_OUTPUT_ROOT_NAME
MUSIC_SUBDIRS: dict[str, str] = {
    "scores": "01_scores",
    "takes_raw": "02_takes_raw",
    "cover_art": "03_cover_art",
    "stems": "04_stems",
    "voice_swap": "05_voice_swap",
    "master": "06_master",
}
WORKFLOWS_DIR = COMFY_DIR / "user" / "default" / "workflows"
LEGACY_MUSIC_PROJECTS_DIR = COMFY_DIR / "user" / "default" / "yue2_projects"
MUSIC_PROJECTS_DIR = MUSIC_OUTPUT_DIR
def _detect_shared_image_scripts_dir(portable_root: Path) -> Path:
    candidates = [
        portable_root / ".agents" / "skills" / "ai-film-studio" / "scripts",
        portable_root / ".agents" / "skills" / "h3-8shot-video-studio" / "scripts",
    ]
    for c in candidates:
        if (c / "image_backends").is_dir():
            return c
    skills_root = portable_root / ".agents" / "skills"
    if skills_root.is_dir():
        for p in sorted(skills_root.glob("*/scripts/image_backends")):
            if p.is_dir():
                return p.parent
    return candidates[0]


H3_SCRIPTS_DIR = _detect_shared_image_scripts_dir(PORTABLE_ROOT)

_bundled_ffmpeg = PORTABLE_ROOT / "ffmpeg-8.0.1-full_build" / "bin" / "ffmpeg.exe"
_bundled_ffprobe = PORTABLE_ROOT / "ffmpeg-8.0.1-full_build" / "bin" / "ffprobe.exe"
FFMPEG_EXE = (
    Path(_CFG["ffmpeg_exe"])
    if _CFG.get("ffmpeg_exe") and Path(_CFG["ffmpeg_exe"]).is_file()
    else (_bundled_ffmpeg if _bundled_ffmpeg.is_file() else Path(shutil.which("ffmpeg") or "ffmpeg"))
)
FFPROBE_EXE = (
    Path(_CFG["ffprobe_exe"])
    if _CFG.get("ffprobe_exe") and Path(_CFG["ffprobe_exe"]).is_file()
    else (_bundled_ffprobe if _bundled_ffprobe.is_file() else Path(shutil.which("ffprobe") or "ffprobe"))
)

DEFAULT_HOST = str(_CFG.get("default_host") or "127.0.0.1")
DEFAULT_PORT = int(_CFG.get("default_port") or 8188)
DEFAULT_YUE2_CKPT = str(_CFG.get("default_yue2_checkpoint") or "yue2_3b_bf16.safetensors")
DEFAULT_SHEETSAGE_ENCODER = str(_CFG.get("default_sheetsage_encoder") or "sheetsage2_bf16.safetensors")
LOCKED_COVER_BACKEND = "krea2"
LOCKED_COVER_KREA2_MODE = "two_pass"
DEFAULT_COVER_BACKEND = str(_CFG.get("default_cover_backend") or LOCKED_COVER_BACKEND)

YUE2_CKPT_URL = (
    "https://huggingface.co/Comfy-Org/YuE2/resolve/main/checkpoints/"
    "yue2_3b_int8_convrot.safetensors"
)
YUE2_CKPT_BF16_URL = (
    "https://huggingface.co/Comfy-Org/YuE2/resolve/main/checkpoints/"
    "yue2_3b_bf16.safetensors"
)
SHEETSAGE_URL = (
    "https://huggingface.co/Comfy-Org/YuE2/resolve/main/audio_encoders/"
    "sheetsage2_bf16.safetensors"
)


def sanitize_output_segment(name: str, fallback: str = "Music_Project") -> str:
    """Sanitize a project_id/subfolder segment so ComfyUI & Windows paths stay clean."""
    import re
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(name or "").strip()).strip(". ")
    return cleaned or fallback


def music_output_prefix(project_id: str, category_subdir: str, leaf_prefix: str) -> str:
    """Build ComfyUI forward-slash filename_prefix under output/AI_Music_Studio/<project_id>/<subdir>/<leaf>."""
    pid = sanitize_output_segment(project_id, "AI_Music_Project")
    sub = sanitize_output_segment(category_subdir, "misc")
    leaf = sanitize_output_segment(leaf_prefix, "output")
    return f"{MUSIC_OUTPUT_ROOT_NAME}/{pid}/{sub}/{leaf}"


def music_output_dir(project_id: str, category_subdir: str | None = None) -> Path:
    """Build local output directory Path under ComfyUI/output/AI_Music_Studio/<project_id>/[<subdir>]."""
    pid = sanitize_output_segment(project_id, "AI_Music_Project")
    if category_subdir:
        sub = sanitize_output_segment(category_subdir, "misc")
        return (MUSIC_OUTPUT_DIR / pid / sub).resolve()
    return (MUSIC_OUTPUT_DIR / pid).resolve()


def music_output_path(project_id: str, category_subdir: str, filename: str) -> Path:
    """Build local output Path under ComfyUI/output/AI_Music_Studio/<project_id>/<subdir>/<filename>."""
    return (music_output_dir(project_id, category_subdir) / filename).resolve()


def ensure_music_output_dirs(project_id: str) -> dict[str, Path]:
    """Create and return the full typed output folder tree under ComfyUI/output/AI_Music_Studio/<project_id>/."""
    dirs: dict[str, Path] = {}
    for key, sub in MUSIC_SUBDIRS.items():
        d = music_output_dir(project_id, sub)
        d.mkdir(parents=True, exist_ok=True)
        dirs[key] = d
    return dirs


def resolve_user_path(raw: str | Path, base_dir: Path | None = None) -> Path:
    p = Path(raw).expanduser()
    if p.is_absolute():
        return p.resolve()
    if base_dir is not None and (base_dir / p).exists():
        return (base_dir / p).resolve()
    if (Path.cwd() / p).exists():
        return (Path.cwd() / p).resolve()
    if (PORTABLE_ROOT / p).exists():
        return (PORTABLE_ROOT / p).resolve()
    return ((base_dir or PORTABLE_ROOT) / p).resolve()


def list_yue2_checkpoints() -> list[str]:
    if not CHECKPOINTS_DIR.is_dir():
        return []
    found = []
    for p in sorted(CHECKPOINTS_DIR.rglob("*.safetensors")):
        if "yue2" in p.name.lower():
            found.append(p.relative_to(CHECKPOINTS_DIR).as_posix())
    return found


def list_sheetsage_encoders() -> list[str]:
    if not AUDIO_ENCODERS_DIR.is_dir():
        return []
    found = []
    for p in sorted(AUDIO_ENCODERS_DIR.rglob("*.safetensors")):
        if "sheetsage" in p.name.lower():
            found.append(p.relative_to(AUDIO_ENCODERS_DIR).as_posix())
    return found


def load_lora_catalog() -> list[dict]:
    cat_file = YUE2_LORAS_DIR / "catalog.json"
    if cat_file.is_file():
        try:
            data = json.loads(cat_file.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    if not YUE2_LORAS_DIR.is_dir():
        return []
    return [
        {
            "id": p.stem,
            "filename": f"yue2/{p.name}",
            "kind": "style",
            "name_zh": p.stem,
            "recommended_ar_scale": 1.0,
            "recommended_nar_scale": 0.0,
        }
        for p in sorted(YUE2_LORAS_DIR.glob("*.safetensors"))
    ]


def resolve_yue2_lora(name_or_id: str) -> tuple[str | None, dict | None]:
    """Resolve short ID ('yue2-slider-female') or relative path ('yue2/...') to ComfyUI lora_name."""
    raw = str(name_or_id or "").strip().replace("\\", "/")
    if not raw:
        return None, None
    catalog = load_lora_catalog()
    by_id = {str(c.get("id", "")).lower(): c for c in catalog}
    by_file = {str(c.get("filename", "")).lower(): c for c in catalog}

    # Exact catalog match by ID or filename
    key = raw.lower()
    if key in by_id:
        entry = by_id[key]
        if (LORAS_DIR / entry["filename"]).is_file():
            return entry["filename"], entry
    if key in by_file:
        entry = by_file[key]
        if (LORAS_DIR / entry["filename"]).is_file():
            return entry["filename"], entry

    # Try direct relative paths under ComfyUI/models/loras/
    candidates = [raw]
    if not raw.endswith(".safetensors"):
        candidates.append(f"{raw}.safetensors")
    if not raw.startswith("yue2/"):
        candidates.append(f"yue2/{raw}")
        if not raw.endswith(".safetensors"):
            candidates.append(f"yue2/{raw}.safetensors")

    for cand in candidates:
        p = LORAS_DIR / cand
        if p.is_file():
            rel = p.relative_to(LORAS_DIR).as_posix()
            return rel, by_file.get(rel.lower())
    return None, None


def resolve_yue2_checkpoint(requested: str | None = None) -> tuple[str, Path | None]:
    name = (requested or "").strip() or DEFAULT_YUE2_CKPT
    direct = CHECKPOINTS_DIR / name
    if direct.is_file():
        return name, direct
    installed = list_yue2_checkpoints()
    if not requested and installed:
        return installed[0], CHECKPOINTS_DIR / installed[0]
    return name, None


def resolve_sheetsage_encoder(requested: str | None = None) -> tuple[str, Path | None]:
    name = (requested or "").strip() or DEFAULT_SHEETSAGE_ENCODER
    direct = AUDIO_ENCODERS_DIR / name
    if direct.is_file():
        return name, direct
    installed = list_sheetsage_encoders()
    if not requested and installed:
        return installed[0], AUDIO_ENCODERS_DIR / installed[0]
    return name, None


def free_comfy_vram(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    url = f"http://{host}:{port}/free"
    data = json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with local_urlopen(req, timeout=20.0):
        pass


def check_comfy_online(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> bool:
    try:
        req = urllib.request.Request(f"http://{host}:{port}/system_stats")
        with local_urlopen(req, timeout=3.0):
            return True
    except Exception:
        return False
