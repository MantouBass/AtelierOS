"""AtelierOS paths, independent of other applications and user profiles."""
from pathlib import Path
import os
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_ID = "script-toolbox"
APP_NAME = "AtelierOS"
APP_VERSION = "0.5.0"
DEFAULT_BACKEND_PORT = 17651
DEFAULT_FRONTEND_PORT = 3068


def get_data_dir() -> Path:
    configured = (os.environ.get("ATELIEROS_DATA_DIR") or os.environ.get("SCRIPT_TOOLBOX_DATA_DIR") or "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    root = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else PROJECT_ROOT
    return root / "runtime"


def get_config_path() -> Path:
    return get_data_dir() / "config.env"


def get_logs_dir() -> Path:
    return get_data_dir() / "logs"


def prepare_runtime() -> Path:
    root = get_data_dir()
    (root / "logs").mkdir(parents=True, exist_ok=True)
    # Legacy modules may still consult these names; never inherit another app's profile.
    os.environ["LUMENX_DATA_DIR"] = str(root)
    os.environ["LUMENX_LOG_DIR"] = str(root / "logs")
    return root
