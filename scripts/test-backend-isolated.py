"""Run backend tests without touching the application's runtime or media."""
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
WORK = (ROOT / "work" / "backend-tests").resolve()
if not WORK.is_relative_to(ROOT / "work"):
    raise RuntimeError("Test data must stay in work/")
WORK.mkdir(parents=True, exist_ok=True)
os.environ.update(SCRIPT_TOOLBOX_DATA_DIR=str(WORK / "runtime"), SCRIPT_TOOLBOX_PRELOAD_DEMUCS="false", PYTHONUTF8="1")
os.chdir(WORK)
sys.path.insert(0, str(ROOT))
import pytest
raise SystemExit(pytest.main([str(ROOT / "tests"), "-q", "--tb=short", *sys.argv[1:]]))
