from pathlib import Path
import os
import sys

from src.runtime import PROJECT_ROOT, get_config_path, get_data_dir, prepare_runtime
from src.utils import get_log_dir, get_user_data_dir


def test_default_profile_never_uses_inherited_lumenx_paths(monkeypatch, tmp_path):
    monkeypatch.delenv("SCRIPT_TOOLBOX_DATA_DIR", raising=False)
    monkeypatch.setenv("LUMENX_DATA_DIR", str(tmp_path / "legacy"))
    monkeypatch.setenv("LUMENX_LOG_DIR", str(tmp_path / "legacy" / "logs"))
    assert get_data_dir() == PROJECT_ROOT / "runtime"
    assert Path(get_user_data_dir()) == PROJECT_ROOT / "runtime"
    assert not (tmp_path / "legacy").exists()


def test_paths_support_unicode_and_explicit_test_profiles(monkeypatch, tmp_path):
    profile = tmp_path / "独立 Script Toolbox 数据"
    legacy = tmp_path / "original"
    monkeypatch.setenv("SCRIPT_TOOLBOX_DATA_DIR", str(profile))
    monkeypatch.setenv("LUMENX_DATA_DIR", str(legacy))
    assert prepare_runtime() == profile
    assert get_config_path() == profile / "config.env"
    assert Path(get_log_dir()) == profile / "logs"
    assert os.environ["LUMENX_DATA_DIR"] == str(profile)
    assert not legacy.exists()


def test_configured_ffmpeg_does_not_fall_through_to_another_app(monkeypatch, tmp_path):
    from src.utils.system_check import get_ffmpeg_path
    from src.runtime import PROJECT_ROOT
    monkeypatch.setenv("SCRIPT_TOOLBOX_FFMPEG", str(tmp_path / "missing.exe"))
    found = get_ffmpeg_path()
    # A stale configured path is never returned. Resolution continues through
    # project-provided binaries only (repo bin/, runtime tools, the venv's
    # imageio wheel); nothing outside the project may be borrowed silently.
    assert found != str(tmp_path / "missing.exe")
    if found is not None:
        resolved = Path(found).resolve()
        allowed_roots = (PROJECT_ROOT.resolve(), Path(sys.prefix).resolve())
        assert any(resolved.is_relative_to(root) for root in allowed_roots), found
