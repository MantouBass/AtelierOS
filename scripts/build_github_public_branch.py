"""Build the local public release branch from the allowlisted workspace files."""

import codecs
import fnmatch
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
PUBLIC_REF = "refs/heads/atelier-os-public"
COMMIT_MESSAGE = (
    "feat: initial public release of AtelierOS v0.5.0 "
    "(hot-pluggable local AI studio host)"
)
MAX_BLOB_SIZE = 5 * 1024 * 1024

ROOT_FILES = (
    ".dockerignore", ".env.example", ".gitattributes", ".gitignore",
    "AtelierOS.png", "CONTRIBUTING.md", "Dockerfile.backend",
    "Dockerfile.frontend", "LICENSE", "README.md", "README_EN.md",
    "build.spec.template", "build_mac.sh", "build_sidecar.sh",
    "build_tauri_mac.sh", "build_windows.ps1", "create_icon.sh", "dev.bat",
    "docker-compose.yml", "icon.icns", "icon.ico", "main.py", "package.json",
    "package-lock.json", "pyproject.toml", "requirements.txt",
    "requirements-core.txt", "requirements-dev.lock", "requirements-dev.txt",
    "requirements-docker.txt", "start_backend.sh", "start_frontend.sh",
    "打开 AtelierOS.cmd", "关闭 AtelierOS.cmd",
)
ACTIVE_DIRS = (
    ".github", ".pyinstaller-hooks", "docker",
    "docs/skills/comfyui-to-st-plugin", "frontend", "resources",
    "scripts", "src", "src-tauri", "tests",
)
SKIP_PATTERNS = (
    "__pycache__", "*.pyc", "*.pyo", "node_modules", ".next", ".next-*", "out",
    "target", ".pytest_cache", ".batch-1b-openapi*", ".env", "config.env",
    "*.log", "*.db", "*.sqlite3", "*.sha256",
)
SKIP_RELATIVE_PATHS = ("src/vendor", "tests/test_agent_command_limits.py")
FORBIDDEN = tuple(
    (label, re.compile(pattern))
    for label, pattern in (
        ("local account name", "HOU" + "QI"),
        ("local ComfyUI name", "ComfyUI" + " G314"),
        ("local Windows path", re.escape("D:" + chr(92)) + "+" + "编程"),
        ("local path with forward slashes", "D:/" + "编程"),
        ("private checkout name", "lumenx-" + "main"),
        ("API key pattern", "sk-" + r"[A-Za-z0-9]{20,}"),
        ("vendored mantou import", r"vendor\.mantou"),
    )
)
TEXT_BOMS = (
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)


def unlinked_stat(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode):
        return None
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return None
    return info


def walk(directory):
    for path in sorted(directory.iterdir()):
        if any(fnmatch.fnmatchcase(path.name.lower(), p) for p in SKIP_PATTERNS):
            continue
        relative_path = path.relative_to(ROOT).as_posix()
        if any(relative_path == entry or relative_path.startswith(f"{entry}/")
               for entry in SKIP_RELATIVE_PATHS):
            continue
        info = unlinked_stat(path)
        if info is None:
            continue
        if stat.S_ISDIR(info.st_mode):
            yield from walk(path)
        elif stat.S_ISREG(info.st_mode):
            yield path


def allowlisted_files():
    for name in ROOT_FILES:
        path = ROOT / name
        info = unlinked_stat(path)
        if info is not None and stat.S_ISREG(info.st_mode):
            yield path

    for name in ACTIVE_DIRS:
        directory = ROOT
        for component in Path(name).parts:
            directory = directory / component
            info = unlinked_stat(directory)
            if info is None or not stat.S_ISDIR(info.st_mode):
                break
        else:
            yield from walk(directory)


def read_public_file(path):
    relative_path = path.relative_to(ROOT).as_posix()
    info = unlinked_stat(path)
    if info is None or not stat.S_ISREG(info.st_mode):
        raise ValueError(f"{relative_path}: file disappeared or changed type")
    if info.st_size > MAX_BLOB_SIZE:
        raise ValueError(
            f"{relative_path}: {info.st_size} bytes exceeds {MAX_BLOB_SIZE} bytes"
        )
    with path.open("rb") as source:
        data = source.read(MAX_BLOB_SIZE + 1)
    if len(data) > MAX_BLOB_SIZE:
        raise ValueError(f"{relative_path}: exceeds {MAX_BLOB_SIZE} bytes")

    for bom, encoding in TEXT_BOMS:
        if data.startswith(bom):
            content = data.decode(encoding, errors="replace")
            break
    else:
        if b"\0" in data:
            return info, data
        try:
            content = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            content = data.decode("gb18030", errors="replace")
    for label, pattern in FORBIDDEN:
        if pattern.search(content):
            raise ValueError(f"{relative_path}: forbidden {label}")
    return info, data


def git(*args, env=None, data=None, allow_missing=False):
    result = subprocess.run(
        ["git", "-c", "core.quotePath=false", *args],
        cwd=ROOT,
        env=env,
        input=data,
        encoding="utf-8" if data is None else None,
        capture_output=True,
    )
    if allow_missing and result.returncode == 1:
        return ""
    if result.returncode:
        error = result.stderr
        if isinstance(error, bytes):
            error = error.decode("utf-8", errors="replace")
        raise RuntimeError(f"git {args[0]} exited {result.returncode}: {error.strip()}")
    output = result.stdout
    return (output.decode("utf-8") if isinstance(output, bytes) else output).strip()


def commit_environment(env, name, email):
    commit_env = env.copy()
    for role in ("AUTHOR", "COMMITTER"):
        for field, configured, fallback in (
            ("NAME", name, "AtelierOS"),
            ("EMAIL", email, "atelier-os@users.noreply.github.com"),
        ):
            key = f"GIT_{role}_{field}"
            commit_env.pop(key, None)
            if not configured:
                commit_env[key] = fallback
    return commit_env


def build_public_branch():
    name = git("config", "--get", "user.name", allow_missing=True)
    email = git("config", "--get", "user.email", allow_missing=True)

    files = list(allowlisted_files())
    if not files:
        raise ValueError("The release allowlist has no files")
    for path in files:
        read_public_file(path)

    with tempfile.TemporaryDirectory(prefix="atelier-os-public-") as temporary:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(temporary) / "index")}
        batch = []
        batch_length = 0
        max_blob = (-1, "")
        for path in files:
            # Rescan the exact bytes sent to Git, in case a file changed after preflight.
            info, data = read_public_file(path)
            relative_path = path.relative_to(ROOT).as_posix()
            blob = git("hash-object", "-w", "--no-filters", "--stdin", env=env, data=data)
            mode = "100755" if info.st_mode & stat.S_IXUSR else "100644"
            cacheinfo = f"{mode},{blob},{relative_path}"
            # Leave room for command-line quoting and the Git executable on Windows.
            argument_length = 2 * len(cacheinfo) + 32
            if batch and batch_length + argument_length > 16000:
                git("update-index", "--add", *batch, env=env)
                batch.clear()
                batch_length = 0
            batch.extend(("--cacheinfo", cacheinfo))
            batch_length += argument_length
            max_blob = max(max_blob, (len(data), relative_path))
        git("update-index", "--add", *batch, env=env)

        tree = git("write-tree", env=env)
        commit = git(
            "commit-tree", tree, "-m", COMMIT_MESSAGE,
            env=commit_environment(env, name, email),
        )
        # Ignore repository hooks and update only the named ref, even if it is symbolic.
        git(
            "-c", f"core.hooksPath={Path(temporary).as_posix()}",
            "update-ref", "--no-deref", PUBLIC_REF, commit, env=env,
        )

    size, path = max_blob
    print(f"Branch commit SHA: {commit}")
    print(f"Tree file count: {len(files)}")
    print(f"Max blob size: {size} bytes ({path})")


if __name__ == "__main__":
    try:
        build_public_branch()
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Public branch build failed: {error}", file=sys.stderr)
        sys.exit(1)
