"""Portable path resolution for ai-film-studio (全自动 AI 影棚) across any Agent or CWD.

Works identically whether this skill lives inside:
- <COMFY_ROOT>/.agents/skills/ai-film-studio/
- ~/.codex/skills/ai-film-studio/
- ~/.agents/skills/ai-film-studio/
- ~/.workbuddy/skills/ai-film-studio/
- ~/.gemini/config/skills/ai-film-studio/
"""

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
CONFIG_FILE = SCRIPTS_DIR / "studio_paths.json"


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

    # Walk parents in case skill lives inside <COMFY_ROOT>/.agents/skills/...
    for parent in Path(__file__).resolve().parents:
        if (parent / "ComfyUI" / "main.py").is_file():
            return parent

    # Check current working directory
    cwd = Path.cwd().resolve()
    if (cwd / "ComfyUI" / "main.py").is_file():
        return cwd

    # Fallback to studio_paths.json
    cfg_root = cfg.get("comfy_root")
    if cfg_root:
        p = Path(cfg_root).expanduser().resolve()
        if (p / "ComfyUI" / "main.py").is_file():
            return p

    raise FileNotFoundError(
        "Could not locate ComfyUI portable root. Set COMFYUI_ROOT environment variable "
        f"or update 'comfy_root' in {CONFIG_FILE}."
    )


_CFG = _load_config()
PORTABLE_ROOT = _detect_comfy_root(_CFG)
COMFY_DIR = PORTABLE_ROOT / "ComfyUI"
PYTHON_EXE = Path(_CFG.get("python_exe") or (PORTABLE_ROOT / "python_embeded" / "python.exe"))
if not PYTHON_EXE.is_file():
    PYTHON_EXE = PORTABLE_ROOT / "python_embeded" / "python.exe"

MODELS_DIR = COMFY_DIR / "models"
INPUT_DIR = COMFY_DIR / "input"
OUTPUT_DIR = COMFY_DIR / "output"
STUDIO_SKILL_NAME = "ai-film-studio"
STUDIO_SKILL_VERSION = (SKILL_DIR / "VERSION").read_text(encoding="utf-8").strip()
STUDIO_OUTPUT_ROOT_NAME = str(_CFG.get("studio_output_root") or "AI_Film_Studio").strip("/\\") or "AI_Film_Studio"
STUDIO_OUTPUT_DIR = OUTPUT_DIR / STUDIO_OUTPUT_ROOT_NAME
STUDIO_SUBDIRS: dict[str, str] = {
    "images": "01_images",
    "audio": "02_audio",
    "clips_raw": "03_clips_raw",
    "clips_upscaled": "04_clips_upscaled",
    "master": "05_master",
    "jianying_draft": "06_jianying_draft",
}
MUSIC_OUTPUT_DIR = OUTPUT_DIR / "AI_Music_Studio"
WORKFLOWS_DIR = COMFY_DIR / "user" / "default" / "workflows"
LEGACY_PROJECTS_DIR = COMFY_DIR / "user" / "default" / "h3_projects"
PROJECTS_DIR = STUDIO_OUTPUT_DIR
LOG_FILE = COMFY_DIR / "user" / "comfyui_agent.log"
PID_FILE = COMFY_DIR / "user" / "comfyui_agent.pid"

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

def _detect_moss_compiler(cfg: dict) -> Path:
    env_p = os.environ.get("MOSS_PROMPT_COMPILER", "").strip()
    candidates = [
        Path(env_p).expanduser() if env_p else None,
        Path(cfg["moss_prompt_compiler"]).expanduser() if cfg.get("moss_prompt_compiler") else None,
        PORTABLE_ROOT / ".agents" / "skills" / "moss-image-prompt-enhancer" / "scripts" / "compile_prompt.py",
        Path.home() / ".gemini" / "config" / "skills" / "moss-image-prompt-enhancer" / "scripts" / "compile_prompt.py",
        Path.home() / ".agents" / "skills" / "moss-image-prompt-enhancer" / "scripts" / "compile_prompt.py",
    ]
    for c in candidates:
        if c is not None and c.is_file():
            return c.resolve()
    return (
        Path.home() / ".gemini" / "config" / "skills" / "moss-image-prompt-enhancer" / "scripts" / "compile_prompt.py"
    )


MOSS_PROMPT_COMPILER = _detect_moss_compiler(_CFG)

DEFAULT_HOST = str(_CFG.get("default_host") or "127.0.0.1")
DEFAULT_PORT = int(_CFG.get("default_port") or 8188)

DEFAULT_TTS_ENGINE = "voxcpm2"
VOXCPM_ROOT_DIR = MODELS_DIR / "voxcpm"
VOXCPM2_MODEL_DIR = (
    Path(_CFG["voxcpm2_model_dir"]).expanduser()
    if _CFG.get("voxcpm2_model_dir")
    else (VOXCPM_ROOT_DIR / "VoxCPM2")
)
VOXCPM2_CACHE_DIR = VOXCPM_ROOT_DIR / "_cache"


def resolve_model_relpath(subdirs: list[str], rel_name: str) -> tuple[Path | None, str]:
    """Locate a ComfyUI model by relative path, falling back to basename search across subdirs."""
    norm_rel = str(rel_name or "").replace("/", os.sep).replace("\\", os.sep).strip()
    if not norm_rel:
        return None, ""
    for sub in subdirs:
        candidate = MODELS_DIR / sub / norm_rel
        if candidate.is_file():
            return candidate, norm_rel
    target_name = Path(norm_rel).name.lower()
    for sub in subdirs:
        base = MODELS_DIR / sub
        if not base.is_dir():
            continue
        for root, dirnames, filenames in os.walk(base):
            dirnames.sort()
            filenames.sort()
            for fname in filenames:
                if fname.lower() == target_name:
                    found = Path(root) / fname
                    return found, str(found.relative_to(base)).replace("/", os.sep)
    return None, norm_rel


def find_model(subdirs: list[str], rel_name: str) -> Path | None:
    found, _ = resolve_model_relpath(subdirs, rel_name)
    return found


def sanitize_output_segment(name: str, fallback: str = "Project") -> str:
    """Sanitize a project_id/subfolder segment so ComfyUI & Windows paths stay clean."""
    import re
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(name or "").strip()).strip(". ")
    return cleaned or fallback


def studio_output_prefix(project_id: str, category_subdir: str, leaf_prefix: str) -> str:
    """Build ComfyUI forward-slash filename_prefix under output/AI_Film_Studio/<project_id>/<subdir>/<leaf>."""
    pid = sanitize_output_segment(project_id, "AI_Film_Project")
    sub = sanitize_output_segment(category_subdir, "misc")
    leaf = sanitize_output_segment(leaf_prefix, "output")
    return f"{STUDIO_OUTPUT_ROOT_NAME}/{pid}/{sub}/{leaf}"


def studio_output_dir(project_id: str, category_subdir: str | None = None) -> Path:
    """Build local output directory Path under ComfyUI/output/AI_Film_Studio/<project_id>/[<subdir>]."""
    pid = sanitize_output_segment(project_id, "AI_Film_Project")
    if category_subdir:
        sub = sanitize_output_segment(category_subdir, "misc")
        return (STUDIO_OUTPUT_DIR / pid / sub).resolve()
    return (STUDIO_OUTPUT_DIR / pid).resolve()


def studio_output_path(project_id: str, category_subdir: str, filename: str) -> Path:
    """Build local output Path under ComfyUI/output/AI_Film_Studio/<project_id>/<subdir>/<filename>."""
    base_dir = studio_output_dir(project_id, category_subdir)
    safe_name = Path(str(filename or "output.bin")).name
    target = (base_dir / safe_name).resolve()
    if not target.is_relative_to(base_dir.resolve()):
        raise ValueError(f"Output path escapes isolated studio output directory: {filename}")
    return target


def ensure_studio_output_dirs(project_id: str) -> dict[str, Path]:
    """Create and return the typed output folder tree under ComfyUI/output/AI_Film_Studio/<project_id>/."""
    dirs: dict[str, Path] = {}
    for key, sub in STUDIO_SUBDIRS.items():
        d = studio_output_dir(project_id, sub)
        d.mkdir(parents=True, exist_ok=True)
        dirs[key] = d
    return dirs


def normalize_comfy_url(raw_url: str | None, default_host: str = DEFAULT_HOST, default_port: int = DEFAULT_PORT) -> tuple[str, str, int]:
    """Normalize ComfyUI URL preserving scheme (http/https) and reverse-proxy path prefix."""
    from urllib.parse import urlsplit

    raw = str(raw_url or "").strip()
    if not raw:
        return f"http://{default_host}:{default_port}", default_host, default_port
    parsed = urlsplit(raw if "://" in raw else f"http://{raw}")
    scheme = parsed.scheme.lower() if parsed.scheme.lower() in ("http", "https") else "http"
    host = parsed.hostname or default_host
    port = parsed.port or (443 if scheme == "https" else 80 if parsed.scheme else default_port)
    path = (parsed.path or "").rstrip("/")
    default_for_scheme = 443 if scheme == "https" else 80
    netloc = f"[{host}]" if ":" in host else host
    if parsed.port is not None or port != default_for_scheme:
        netloc = f"{netloc}:{port}"
    return f"{scheme}://{netloc}{path}", host, port


def comfy_http_base(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> str:
    env_url = os.environ.get("STUDIO_COMFY_URL", "").strip()
    if env_url:
        base, e_host, e_port = normalize_comfy_url(env_url, host, port)
        if e_host == host and e_port == port:
            return base
    return f"http://{host}:{port}"


def comfy_ws_url(host: str, port: int, client_id: str) -> str:
    base = comfy_http_base(host, port)
    ws_base = "wss://" + base[len("https://"):] if base.startswith("https://") else "ws://" + base[len("http://"):]
    return f"{ws_base}/ws?clientId={client_id}"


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


def resolve_bgm_path(raw: str | Path, base_dir: Path | None = None) -> Path:
    """Resolve an external BGM/OST audio file or an ai-music-studio project_id."""
    text = str(raw).strip()
    if not text:
        raise FileNotFoundError("Empty BGM audio path.")

    direct = resolve_user_path(text, base_dir=base_dir)
    if direct.is_file():
        return direct

    # Support passing an ai-music-studio project_id (e.g. 'pojian_war_rock') or master directory
    music_dirs = [
        direct / "06_master" if direct.is_dir() else None,
        direct if direct.is_dir() else None,
        MUSIC_OUTPUT_DIR / text / "06_master",
        MUSIC_OUTPUT_DIR / text,
        INPUT_DIR,
    ]
    audio_exts = (".flac", ".wav", ".mp3", ".m4a", ".ogg")
    for cand_dir in music_dirs:
        if cand_dir is None or not cand_dir.is_dir():
            continue
        exact = cand_dir / text
        if exact.is_file():
            return exact.resolve()
        # Prefer lossless *_MASTER.flac -> *_MASTER.wav -> *_MASTER.mp3 -> any audio (newest first)
        for pattern in ("*_MASTER.flac", "*_MASTER.wav", "*_MASTER.mp3", "*.flac", "*.wav", "*.mp3"):
            matches = sorted(
                (p for p in cand_dir.glob(pattern) if p.is_file()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if matches:
                return matches[0].resolve()
    if MUSIC_OUTPUT_DIR.is_dir():
        low = text.lower()
        for p in sorted(MUSIC_OUTPUT_DIR.rglob("*")):
            if p.is_file() and p.suffix.lower() in audio_exts:
                if p.name.lower() == low or p.stem.lower() == low:
                    return p.resolve()

    raise FileNotFoundError(
        f"BGM audio not found: '{raw}'. Pass an audio file path or an ai-music-studio project_id "
        f"under {MUSIC_OUTPUT_DIR}."
    )
