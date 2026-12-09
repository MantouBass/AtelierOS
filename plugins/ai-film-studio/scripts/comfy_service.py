#!/usr/bin/env python3
"""Manage the local ComfyUI server and stage input media for H3 long-video runs."""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from studio_config import (  # noqa: E402
    COMFY_DIR,
    DEFAULT_HOST,
    DEFAULT_PORT,
    INPUT_DIR,
    LOG_FILE,
    PID_FILE,
    PORTABLE_ROOT,
    PYTHON_EXE,
    local_urlopen,
)

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
SAFE_COMFY_EXECUTABLES = {"python.exe", "pythonw.exe", "python3.exe", "python", "python3"}


def _http_json(url: str, method: str = "GET", payload: dict | None = None, timeout: float = 3.0):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with local_urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def get_status(host: str, port: int) -> dict | None:
    try:
        from studio_config import comfy_http_base

        base = comfy_http_base(host, port)
    except Exception:
        base = f"http://{host}:{port}"
    try:
        stats = _http_json(f"{base}/system_stats", timeout=2.5)
        queue = _http_json(f"{base}/queue", timeout=2.5)
        return {"online": True, "url": base, "system_stats": stats, "queue": queue}
    except Exception:
        return None


def _find_listening_pids(port: int) -> list[int]:
    """Find PID(s) listening on the given TCP port without requiring admin or WMI."""
    pids: list[int] = []
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["netstat", "-ano", "-p", "tcp"],
                creationflags=_NO_WINDOW,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            if proc.returncode == 0:
                port_suffix = f":{port}"
                for line in proc.stdout.splitlines():
                    parts = line.split()
                    if len(parts) < 5 or parts[0].upper() != "TCP":
                        continue
                    local_addr, state, pid_str = parts[1], parts[3].upper(), parts[4]
                    if local_addr.endswith(port_suffix) and state in {"LISTENING", "LISTEN"}:
                        if pid_str.isdigit():
                            pid = int(pid_str)
                            if pid > 0 and pid not in pids:
                                pids.append(pid)
        except Exception:
            pass
    else:
        for cmd in (["lsof", "-t", "-iTCP:%d" % port, "-sTCP:LISTEN"], ["fuser", f"{port}/tcp"]):
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
                if proc.returncode == 0:
                    for tok in re.findall(r"\d+", proc.stdout):
                        pid = int(tok)
                        if pid > 0 and pid not in pids:
                            pids.append(pid)
                    if pids:
                        break
            except Exception:
                pass
    return pids


def _get_process_name(pid: int) -> str | None:
    """Return executable image name if PID is alive, else None."""
    if pid <= 0:
        return None
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                creationflags=_NO_WINDOW,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            if proc.returncode == 0:
                for row in csv.reader(io.StringIO(proc.stdout.strip())):
                    if len(row) >= 2 and row[1].strip() == str(pid):
                        return row[0].strip()
        except Exception:
            pass
        return None
    try:
        os.kill(pid, 0)
        proc = subprocess.run(["ps", "-p", str(pid), "-o", "comm="], capture_output=True, text=True, timeout=5)
        return proc.stdout.strip() or "unknown"
    except Exception:
        return None


def _read_pid_file() -> dict | None:
    if not PID_FILE.is_file():
        return None
    try:
        data = json.loads(PID_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("pid"), int):
            return data
    except Exception:
        pass
    return None


def _write_pid_file(pid: int, host: str, port: int) -> None:
    try:
        PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        PID_FILE.write_text(
            json.dumps(
                {
                    "pid": pid,
                    "host": host,
                    "port": port,
                    "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except Exception:
        pass


def _remove_pid_file() -> None:
    try:
        if PID_FILE.is_file():
            PID_FILE.unlink()
    except Exception:
        pass


def _terminate_pid(pid: int) -> bool:
    if os.name == "nt":
        proc = subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            creationflags=_NO_WINDOW,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        return proc.returncode == 0
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except ProcessLookupError:
        return True
    except Exception:
        return False


def print_status(info: dict | None, host: str, port: int) -> int:
    if not info:
        print(f"STATUS: OFFLINE (http://{host}:{port} not reachable)")
        return 1
    stats = info["system_stats"]
    sys_info = stats.get("system", {})
    devices = stats.get("devices", [])
    q_run = len(info["queue"].get("queue_running", []))
    q_pend = len(info["queue"].get("queue_pending", []))
    ram_free = sys_info.get("ram_free", 0) / (1024 ** 3)
    ram_total = sys_info.get("ram_total", 0) / (1024 ** 3)
    pids = _find_listening_pids(port)
    pid_suffix = f" | PID: {', '.join(str(p) for p in pids)}" if pids else ""
    print(f"STATUS: ONLINE at {info['url']}{pid_suffix}")
    print(f"  ComfyUI: {sys_info.get('comfyui_version', 'unknown')} | PyTorch: {sys_info.get('pytorch_version', 'unknown')}")
    print(f"  System RAM: {ram_free:.1f} GB free / {ram_total:.1f} GB total")
    for dev in devices:
        v_free = dev.get("vram_free", 0) / (1024 ** 3)
        v_total = dev.get("vram_total", 0) / (1024 ** 3)
        print(f"  GPU: {dev.get('name')} | VRAM: {v_free:.2f} GB free / {v_total:.2f} GB total")
    print(f"  Queue: {q_run} running, {q_pend} pending")
    return 0


def _clean_comfy_subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    for key in (
        "PYTHONUTF8", "PYTHONIOENCODING", "CI", "SCRIPT_TOOLBOX_DATA_DIR",
        "LUMENX_DATA_DIR", "LUMENX_LOG_DIR", "SCRIPT_TOOLBOX_BACKEND_PORT",
        "SCRIPT_TOOLBOX_FRONTEND_PORT", "PORT",
    ):
        env.pop(key, None)
    if os.name == "nt":
        local_appdata = env.get("LOCALAPPDATA", "")
        user_temp = os.path.join(local_appdata, "Temp")
        for key in ("TEMP", "TMP"):
            value = env.get(key, "")
            normalized = value.replace("/", "\\").lower()
            if "script toolbox" in normalized or r"runtime\temp" in normalized or not value.isascii():
                env[key] = user_temp if local_appdata and os.path.isdir(user_temp) else r"C:\Windows\Temp"
        env.pop("TMPDIR", None)
    return env


def _is_tcp_port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    connect_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    try:
        with socket.create_connection((connect_host, port), timeout=timeout):
            return True
    except OSError:
        return False


def cmd_start(args: argparse.Namespace) -> int:
    if not getattr(args, "skip_precheck", False) and _is_tcp_port_open(args.host, args.port, timeout=0.25):
        existing = get_status(args.host, args.port)
        if existing:
            print("ComfyUI is already running.")
            return print_status(existing, args.host, args.port)

    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(PYTHON_EXE),
        "-s",
        str(COMFY_DIR / "main.py"),
        "--windows-standalone-build",
        "--listen",
        args.host,
        "--port",
        str(args.port),
        "--fast",
        "fp16_accumulation",
    ]
    if not args.open_browser:
        cmd.append("--disable-auto-launch")

    print(f"Starting ComfyUI: {' '.join(cmd)}")
    print(f"Log file: {LOG_FILE}")

    log_handle = open(LOG_FILE, "a", encoding="utf-8", errors="replace")
    log_handle.write(f"\n=== Agent Launch at {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
    log_handle.flush()

    creationflags = 0
    if os.name == "nt":
        creationflags = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )

    proc = subprocess.Popen(
        cmd,
        cwd=str(PORTABLE_ROOT),
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        creationflags=creationflags,
        close_fds=True,
        env=_clean_comfy_subprocess_env(),
    )
    log_handle.close()
    _write_pid_file(proc.pid, args.host, args.port)
    print(f"Spawned ComfyUI PID={proc.pid}; waiting up to {args.timeout}s for HTTP readiness...")

    deadline = time.time() + args.timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            _remove_pid_file()
            print(f"ERROR: ComfyUI exited early with code {proc.returncode}. Last log lines:")
            tail_log(40)
            return 1
        if not _is_tcp_port_open(args.host, args.port, timeout=0.25):
            time.sleep(0.4)
            continue
        status = get_status(args.host, args.port)
        if status:
            return print_status(status, args.host, args.port)
        time.sleep(0.4)

    print(f"TIMEOUT: ComfyUI did not respond within {args.timeout}s. Last log lines:")
    tail_log(30)
    return 1


def cmd_stop(args: argparse.Namespace) -> int:
    base = f"http://{args.host}:{args.port}"
    status = get_status(args.host, args.port)
    is_verified_comfy = bool(
        status and isinstance(status.get("system_stats"), dict)
        and ("system" in status["system_stats"] or "devices" in status["system_stats"])
    )

    listening_pids = _find_listening_pids(args.port)
    candidate_pids = list(listening_pids)
    pid_info = _read_pid_file()
    if pid_info and int(pid_info.get("port", args.port)) == args.port:
        saved_pid = int(pid_info["pid"])
        if saved_pid not in listening_pids:
            name = _get_process_name(saved_pid)
            if name and name.lower() in SAFE_COMFY_EXECUTABLES:
                candidate_pids.append(saved_pid)

    if not status and not candidate_pids:
        _remove_pid_file()
        print(f"STATUS: ALREADY OFFLINE (no ComfyUI process listening on {args.host}:{args.port})")
        return 0

    if not candidate_pids:
        print(
            f"ERROR: ComfyUI responded at {base}, but no local listening PID was found on port {args.port}. "
            "It may be running remotely or under a restricted session.",
            file=sys.stderr,
        )
        return 1

    # Verify process identities before terminating unless --force is passed
    targets: list[tuple[int, str]] = []
    for pid in candidate_pids:
        name = _get_process_name(pid)
        if not name:
            continue
        safe_name = name.lower() in SAFE_COMFY_EXECUTABLES
        if pid not in listening_pids and not safe_name:
            # The PID-file-only candidate may have been recycled since the first lookup.
            continue
        if is_verified_comfy or safe_name or args.force:
            targets.append((pid, name))
        else:
            print(
                f"REFUSED: PID {pid} ({name}) is listening on port {args.port}, but HTTP did not identify "
                "as ComfyUI and process name is not Python. Pass --force to override.",
                file=sys.stderr,
            )
            return 1

    if not targets:
        _remove_pid_file()
        print(f"STATUS: ALREADY OFFLINE (port {args.port} released)")
        return 0

    # Gracefully interrupt active queue (if any) and unload models to release GPU memory cleanly
    if is_verified_comfy and not args.no_free:
        q_run = len((status.get("queue") or {}).get("queue_running", []))
        if q_run > 0:
            try:
                _http_json(f"{base}/interrupt", method="POST", payload={}, timeout=3.0)
                print(f"Sent /interrupt to {q_run} running queue item(s).")
                time.sleep(0.8)
            except Exception:
                pass
        try:
            _http_json(
                f"{base}/free",
                method="POST",
                payload={"unload_models": True, "free_memory": True},
                timeout=6.0,
            )
            print("Unloaded ComfyUI models and freed VRAM via /free.")
            time.sleep(0.8)
        except Exception:
            pass

    stopped_desc: list[str] = []
    for pid, name in targets:
        ok = _terminate_pid(pid)
        if ok:
            stopped_desc.append(f"{pid} ({name})")
        else:
            print(f"WARNING: Failed to terminate PID {pid} ({name}).", file=sys.stderr)

    deadline = time.time() + max(1, args.timeout)
    while time.time() < deadline:
        remaining = [p for p in _find_listening_pids(args.port) if _get_process_name(p)]
        if not remaining and get_status(args.host, args.port) is None:
            _remove_pid_file()
            print(f"STATUS: STOPPED ComfyUI on {args.host}:{args.port} (terminated PID: {', '.join(stopped_desc)})")
            return 0
        time.sleep(0.5)

    # POSIX fallback SIGKILL if still alive
    if os.name != "nt":
        for pid, _ in targets:
            try:
                os.kill(pid, signal.SIGKILL)
            except Exception:
                pass
        time.sleep(0.5)
        if get_status(args.host, args.port) is None:
            _remove_pid_file()
            print(f"STATUS: STOPPED ComfyUI on {args.host}:{args.port} (force-killed PID: {', '.join(stopped_desc)})")
            return 0

    print(f"ERROR: ComfyUI port {args.port} is still active after {args.timeout}s.", file=sys.stderr)
    return 1


def tail_log(lines: int = 30) -> None:
    if not LOG_FILE.is_file():
        return
    content = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    for line in content[-lines:]:
        print("  ", line)


def cmd_free(args: argparse.Namespace) -> int:
    url = f"http://{args.host}:{args.port}/free"
    try:
        _http_json(url, method="POST", payload={"unload_models": True, "free_memory": True}, timeout=10.0)
        print("Requested ComfyUI model unload and VRAM cache cleanup.")
        time.sleep(1.0)
        return print_status(get_status(args.host, args.port), args.host, args.port)
    except urllib.error.URLError as exc:
        print(f"Failed to contact ComfyUI at {url}: {exc}")
        return 1


def cmd_stage(args: argparse.Namespace) -> int:
    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    staged = []
    for raw in args.files:
        src = Path(raw).expanduser().resolve()
        if not src.is_file():
            print(f"ERROR: Source file not found: {src}", file=sys.stderr)
            return 1
        dst_name = f"{args.prefix}_{src.name}" if args.prefix else src.name
        dst = INPUT_DIR / dst_name
        if src != dst.resolve():
            shutil.copy2(src, dst)
        staged.append({"source": str(src), "input_name": dst_name, "dest": str(dst)})
    print(json.dumps({"staged": staged}, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="ComfyUI local server helper for H3 8-Shot Studio")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    common_net = argparse.ArgumentParser(add_help=False)
    common_net.add_argument("--host", default=argparse.SUPPRESS)
    common_net.add_argument("--port", type=int, default=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser("status", parents=[common_net], help="Check ComfyUI HTTP status, VRAM/RAM, PID, and queue")

    p_start = sub.add_parser("start", parents=[common_net], help="Start ComfyUI in background if not running and wait until ready")
    p_start.add_argument("--timeout", type=int, default=180, help="Seconds to wait for server startup")
    p_start.add_argument("--open-browser", action="store_true", help="Allow ComfyUI to auto-open browser tab")
    p_start.add_argument("--skip-precheck", action="store_true", help="Skip the already-running check before spawning")

    p_stop = sub.add_parser("stop", parents=[common_net], help="Unload VRAM and cleanly shut down the local ComfyUI server")
    p_stop.add_argument("--timeout", type=int, default=15, help="Seconds to wait for ComfyUI port to close")
    p_stop.add_argument("--no-free", action="store_true", help="Skip /free VRAM unload before terminating")
    p_stop.add_argument("--force", action="store_true", help="Terminate listener even if process identity is unverified")

    sub.add_parser("free", parents=[common_net], help="Unload cached models and free VRAM via /free")

    p_log = sub.add_parser("logs", parents=[common_net], help="Show recent lines from comfyui_agent.log")
    p_log.add_argument("-n", "--lines", type=int, default=40)

    p_stage = sub.add_parser("stage", parents=[common_net], help="Copy external media files into ComfyUI/input/")
    p_stage.add_argument("files", nargs="+", help="Paths to images, videos, or audio files")
    p_stage.add_argument("--prefix", default="", help="Optional filename prefix in ComfyUI/input/")

    args = parser.parse_args()
    if args.action == "status":
        return print_status(get_status(args.host, args.port), args.host, args.port)
    if args.action == "start":
        return cmd_start(args)
    if args.action == "stop":
        return cmd_stop(args)
    if args.action == "free":
        return cmd_free(args)
    if args.action == "logs":
        tail_log(args.lines)
        return 0
    if args.action == "stage":
        return cmd_stage(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
