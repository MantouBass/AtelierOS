"""System dependency checker for the application."""
import subprocess
import shutil
import platform
import os
import sys
from typing import Dict, List, Tuple
import logging
import json
import importlib.util
from pathlib import Path

logger = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def get_ffmpeg_path() -> str:
    """
    Get path to ffmpeg binary, preferring bundled version.

    For packaged applications (PyInstaller, etc.), this will first look for
    a bundled ffmpeg in the application directory, then fall back to system PATH,
    then check common installation paths (especially useful on Windows).

    Returns:
        Path to ffmpeg executable, or None if not found
    """
    from ..runtime import get_data_dir, PROJECT_ROOT
    settings_path = get_data_dir() / 'tools' / 'ffmpeg.json'
    try:
        saved = json.loads(settings_path.read_text(encoding='utf-8')).get('path', '')
    except (OSError, ValueError, AttributeError):
        saved = ''
    configured = (saved or os.environ.get("SCRIPT_TOOLBOX_FFMPEG", "")).strip().strip('"')
    if configured:
        if os.path.isfile(configured):
            return configured
        logger.warning("The configured FFmpeg executable does not exist.")
        # Keep searching project-provided binaries after a machine migration.

    ffmpeg_name = 'ffmpeg.exe' if platform.system() == 'Windows' else 'ffmpeg'
    for directory in (get_data_dir() / 'tools' / 'ffmpeg', PROJECT_ROOT / 'bin', PROJECT_ROOT / 'tools' / 'ffmpeg' / 'bin'):
        candidate = directory / ffmpeg_name
        if candidate.is_file():
            return str(candidate)
    # imageio-ffmpeg wheels include a binary. Locate it without importing a
    # downloader, executing FFmpeg, or modifying the machine's global PATH.
    binary_dirs = [get_data_dir() / 'tools' / 'python' / 'imageio_ffmpeg' / 'binaries']
    spec = importlib.util.find_spec('imageio_ffmpeg')
    if spec and spec.origin:
        binary_dirs.append(Path(spec.origin).parent / 'binaries')
    for directory in binary_dirs:
        pattern = '*win*.exe' if platform.system() == 'Windows' else '*mac*' if platform.system() == 'Darwin' else '*linux*'
        for candidate in sorted(directory.glob('ffmpeg-' + pattern)):
            if candidate.is_file():
                return str(candidate)

    # For PyInstaller or similar packagers
    if getattr(sys, 'frozen', False):
        # Running in a bundle
        bundle_dir = getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))

        # Try common bundle locations
        ffmpeg_name = 'ffmpeg.exe' if platform.system() == 'Windows' else 'ffmpeg'
        possible_paths = [
            os.path.join(bundle_dir, 'bin', ffmpeg_name),
            os.path.join(bundle_dir, 'ffmpeg', ffmpeg_name),
            os.path.join(bundle_dir, ffmpeg_name),
        ]

        for path in possible_paths:
            if os.path.exists(path) and os.access(path, os.X_OK):
                logger.info(f"Using bundled ffmpeg at: {path}")
                return path

    # Fall back to system ffmpeg via PATH
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        logger.info(f"Using system ffmpeg at: {system_ffmpeg}")
        return system_ffmpeg

    # On Windows, shutil.which() may fail if PATH wasn't refreshed after install.
    # Check common Windows installation paths as fallback.
    if platform.system() == "Windows":
        common_windows_paths = [
            os.path.join(os.environ.get("ProgramFiles", "C:\\Program Files"), "ffmpeg", "bin", "ffmpeg.exe"),
            os.path.join(os.environ.get("ProgramFiles(x86)", "C:\\Program Files (x86)"), "ffmpeg", "bin", "ffmpeg.exe"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "ffmpeg", "bin", "ffmpeg.exe"),
            os.path.join(os.environ.get("USERPROFILE", ""), "ffmpeg", "bin", "ffmpeg.exe"),
            os.path.join(os.environ.get("USERPROFILE", ""), "Desktop", "ffmpeg", "bin", "ffmpeg.exe"),
            os.path.join(os.environ.get("USERPROFILE", ""), "Downloads", "ffmpeg", "bin", "ffmpeg.exe"),
            # Scoop package manager
            os.path.join(os.environ.get("USERPROFILE", ""), "scoop", "shims", "ffmpeg.exe"),
            # Chocolatey package manager
            os.path.join(os.environ.get("ChocolateyInstall", "C:\\ProgramData\\chocolatey"), "bin", "ffmpeg.exe"),
            # winget / common manual installs
            "C:\\ffmpeg\\bin\\ffmpeg.exe",
            "C:\\tools\\ffmpeg\\bin\\ffmpeg.exe",
        ]
        for path in common_windows_paths:
            if path and os.path.isfile(path):
                logger.info(f"Using ffmpeg found at common Windows path: {path}")
                return path

        logger.warning(
            "FFmpeg not found in PATH or common Windows paths. "
            "If FFmpeg is installed, ensure its 'bin' folder is in the system PATH "
            "and restart the application."
        )

    return None


def check_ffmpeg() -> Tuple[bool, str]:
    """
    Check if ffmpeg is available and get version info.
    
    Returns:
        Tuple of (is_available, message)
    """
    ffmpeg_path = get_ffmpeg_path()
    if not ffmpeg_path:
        return False, "FFmpeg not found in bundle or system PATH"
    
    try:
        result = subprocess.run(
            [ffmpeg_path, "-version"],
            creationflags=_NO_WINDOW,
            capture_output=True,
            text=True,
            timeout=5
        )
        if result.returncode == 0:
            version_line = result.stdout.split('\n')[0] if result.stdout else "Unknown version"
            return True, f"Found at {ffmpeg_path}: {version_line}"
        else:
            return False, f"FFmpeg found at {ffmpeg_path} but returned error code {result.returncode}"
    except subprocess.TimeoutExpired:
        return False, f"FFmpeg at {ffmpeg_path} timed out"
    except Exception as e:
        # Log details server-side; don't expose exception text to API callers
        logger.warning(f"FFmpeg check failed at {ffmpeg_path}: {e}")
        return False, f"FFmpeg found at {ffmpeg_path} but not working ({type(e).__name__})"


def get_system_info() -> Dict[str, str]:
    """Get basic system information for debugging."""
    return {
        "platform": platform.system(),
        "platform_version": platform.version(),
        "platform_release": platform.release(),
        "python_version": platform.python_version(),
        "machine": platform.machine(),
        "processor": platform.processor(),
    }


def run_system_checks() -> Dict[str, any]:
    """
    Run all system checks and return results.
    
    Returns:
        Dictionary with system info and dependency check results
    """
    ffmpeg_ok, ffmpeg_msg = check_ffmpeg()
    
    return {
        "system_info": get_system_info(),
        "dependencies": {
            "ffmpeg": {
                "available": ffmpeg_ok,
                "message": ffmpeg_msg,
                "path": get_ffmpeg_path()
            }
        },
        "status": "ok" if ffmpeg_ok else "warning"
    }


def get_ffmpeg_install_instructions() -> str:
    """
    Get platform-specific installation instructions for ffmpeg.
    
    Note: For bundled applications, this is mainly for fallback scenarios.
    """
    system = platform.system()
    
    if system == "Windows":
        return (
            "请打开“设置 → 关于 → 视频合并组件”，点击安装项目内组件，或填写已有 ffmpeg.exe 的完整路径。\n"
            "组件仅保存在本项目 runtime/tools，不占显存，不下载模型，无需修改系统 PATH 或重启。\n"
            "也可将 ffmpeg.exe 放入 runtime/tools/ffmpeg/ 后再次合并。"
        )
    elif system == "Darwin":  # macOS
        return (
            "FFmpeg Installation (macOS):\n"
            "1. Install Homebrew if not already installed: https://brew.sh/\n"
            "2. Open Terminal and run: brew install ffmpeg\n"
            "3. Restart the application\n\n"
            "Alternatively, download from: https://ffmpeg.org/download.html"
        )
    elif system == "Linux":
        return (
            "FFmpeg Installation (Linux):\n"
            "Ubuntu/Debian: sudo apt-get update && sudo apt-get install ffmpeg\n"
            "Fedora: sudo dnf install ffmpeg\n"
            "Arch Linux: sudo pacman -S ffmpeg\n\n"
            "Or download from: https://ffmpeg.org/download.html"
        )
    else:
        return (
            "FFmpeg Installation:\n"
            "Please visit https://ffmpeg.org/download.html for installation instructions\n"
            "for your operating system."
        )
