"""Run contract commands and replay a bounded JSONL event history over SSE."""
import asyncio
from collections import deque
from contextlib import suppress
from io import BufferedReader
import json
import logging
import os
from pathlib import Path
import select
import subprocess
from tempfile import NamedTemporaryFile
from threading import Condition, Lock, Thread
from time import monotonic, sleep
from typing import Callable
from uuid import uuid4

from ...process_tree import ProcessTree
from .registry import Mounted, python_executable, relative_file

RESPONSE_LIMIT = 8 * 1024 * 1024
_QUERY_TIMEOUT = 30
_QUERY_CHUNK_SIZE = 64 * 1024
_INVALID_RESPONSE = "插件返回了无效或过大的 JSON 响应"
_DEFAULT_SUBPROCESS_RUN = subprocess.run
LINE_LIMIT = 256 * 1024
STDERR_LINE_LIMIT = 64
MAX_REPLAY_EVENTS = 256
REPLAY_BYTE_LIMIT = 4 * 1024 * 1024
EXIT_ERRORS = {1: "插件执行失败", 2: "插件参数或项目校验失败", 3: "插件前置依赖未就绪"}
logger = logging.getLogger(__name__)


if os.name == "nt":
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _peek_named_pipe = ctypes.WinDLL("kernel32", use_last_error=True).PeekNamedPipe
    _peek_named_pipe.argtypes = (
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    )


def _ProcessTree(command: list[str], **options) -> ProcessTree:
    return ProcessTree(command, popen=subprocess.Popen, **options)


def adapter_command(plugin: Mounted, operation: str, args: list[str], comfy_url: str) -> list[str]:
    script = relative_file(plugin.plugin_dir, plugin.manifest.adapter.script, ".py")
    command = [str(python_executable(plugin)), "-B", "-X", "utf8", str(script)]
    for option, value in (("--comfy-url", comfy_url),
                          ("--comfy-root", plugin.bindings.comfy_root_override),
                          ("--workspace-dir", plugin.bindings.workspace_dir_override)):
        if value:
            command.extend([option, value])
    return [*command, operation, *args]


def process_options(plugin: Mounted) -> dict:
    keys = {"systemroot", "windir", "path", "pathext", "temp", "tmp", "tmpdir", "comspec", "home", "userprofile", "systemdrive"}
    env = {key: value for key, value in os.environ.items() if key.lower() in keys}
    env["PYTHONUTF8"] = "1"
    return {"env": env, "cwd": plugin.plugin_dir, "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}


def _query_read_size(fd: int, size: int, deadline: float, command: list[str]) -> int:
    # Windows select() only handles sockets. Peek at the pipe so a quiet
    # adapter (or a descendant holding the writer open) cannot block the query.
    if os.name == "nt":
        handle = msvcrt.get_osfhandle(fd)
        available = wintypes.DWORD()
        while (remaining := deadline - monotonic()) > 0:
            if not _peek_named_pipe(handle, None, 0, None, ctypes.byref(available), None):
                error = ctypes.get_last_error()
                if error in (109, 233):  # ERROR_BROKEN_PIPE, ERROR_PIPE_NOT_CONNECTED
                    return 0
                raise ctypes.WinError(error)
            if available.value:
                return min(size, available.value)
            sleep(min(remaining, 0.01))
    else:
        remaining = deadline - monotonic()
        if remaining > 0 and select.select([fd], [], [], remaining)[0]:
            return size
    raise subprocess.TimeoutExpired(command, _QUERY_TIMEOUT)


def _query_process(command: list[str], options: dict) -> subprocess.CompletedProcess:
    deadline = monotonic() + _QUERY_TIMEOUT
    tree = _ProcessTree(
        command, **options, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
    )
    process = tree.process
    try:
        stdout = bytearray()
        while True:
            size = min(_QUERY_CHUNK_SIZE, RESPONSE_LIMIT + 1 - len(stdout))
            size = _query_read_size(process.stdout.fileno(), size, deadline, command)
            if not size or not (chunk := process.stdout.read(size)):
                break
            if len(stdout) + len(chunk) > RESPONSE_LIMIT:
                raise ValueError(_INVALID_RESPONSE)
            stdout.extend(chunk)
        return subprocess.CompletedProcess(
            command, process.wait(timeout=max(0, deadline - monotonic())), stdout,
        )
    finally:
        tree.cleanup()
        process.stdout.close()


def query(plugin: Mounted, operation: str, args: list[str], comfy_url: str = "") -> dict:
    command = adapter_command(plugin, operation, args, comfy_url)
    options = process_options(plugin)
    try:
        if subprocess.run is not _DEFAULT_SUBPROCESS_RUN:
            result = subprocess.run(
                command, **options, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=_QUERY_TIMEOUT, check=False,
            )
        else:
            result = _query_process(command, options)
    except subprocess.TimeoutExpired:
        raise ValueError("插件查询超时") from None
    except OSError:
        raise ValueError("无法启动插件适配器") from None
    if result.returncode not in (0, 2 if operation == "validate" else 3 if operation == "preflight" else 0):
        raise ValueError(EXIT_ERRORS.get(result.returncode, "插件查询失败"))
    try:
        if len(result.stdout) > RESPONSE_LIMIT:
            raise ValueError
        data = json.loads(result.stdout)
        if not isinstance(data, dict) or data.get("plugin_id", plugin.manifest.id) != plugin.manifest.id:
            raise ValueError
        return data
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError(_INVALID_RESPONSE) from None


class AdapterRun:
    def __init__(self, plugin_id: str, on_complete: Callable[[str], None] | None = None):
        self.plugin_id = plugin_id
        self._on_complete = on_complete
        self.id = uuid4().hex
        self.events = deque()
        self._event_sizes: deque[int] = deque()
        self._event_bytes = 0
        self.sequence = 0
        self.condition = Condition()
        self._async_waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []
        self.process = None
        self._process_tree: ProcessTree | None = None
        self.cancelled = False
        self.done = False
        self._finalizing = False
        self._terminal_emitted = False

    def _append(self, event: dict) -> None:
        if self._terminal_emitted:
            return
        is_terminal = event.get("event") == "result"
        size = len(json.dumps(event, ensure_ascii=False).encode("utf-8"))
        self.sequence += 1
        self.events.append((self.sequence, event))
        self._event_sizes.append(size)
        self._event_bytes += size
        while len(self.events) > MAX_REPLAY_EVENTS or (
            self._event_bytes > REPLAY_BYTE_LIMIT and len(self.events) > 1
        ):
            self.events.popleft()
            self._event_bytes -= self._event_sizes.popleft()
        self._terminal_emitted = is_terminal
        self._notify_all_locked()

    def _notify_all_locked(self) -> None:
        self.condition.notify_all()
        for loop, event in list(self._async_waiters):
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(event.set)

    def cancel(self) -> None:
        with self.condition:
            # wait() can set returncode before execute() reacquires this condition.
            if self.done or self._finalizing or getattr(self.process, "returncode", None) is not None:
                return
            self.cancelled = True
            tree = self._process_tree
            self._notify_all_locked()
        if tree is not None:
            tree.cleanup()

    def execute(self, command: list[str], options: dict, artifact: Callable[[dict], dict],
                params: bytes, use_params_file: bool, *, preserve_descendants: bool = False) -> None:
        tree = None
        params_path = None
        result = None
        exit_code = 1
        protocol_error = ""
        stderr_tail: deque[str] = deque(maxlen=5)
        stderr_thread: Thread | None = None

        def drain_stderr(stream) -> None:
            emitted = 0
            try:
                with stream:
                    while raw := stream.readline(LINE_LIMIT + 1):
                        text = raw[:LINE_LIMIT].decode("utf-8", errors="replace").strip()
                        if not text:
                            continue
                        stderr_tail.append(text)
                        if emitted < STDERR_LINE_LIMIT:
                            emitted += 1
                            with self.condition:
                                self._append({"event": "log", "stream": "stderr", "text": text})
            except (OSError, ValueError):
                return

        try:
            with self.condition:
                if self.cancelled:
                    return
            if use_params_file:
                with NamedTemporaryFile(prefix="st-studio-params-", suffix=".json", delete=False) as handle:
                    params_path = Path(handle.name)
                    handle.write(params)
                params_args = ["--params-file", str(params_path)]
            else:
                params_args = ["--params-json", params.decode("utf-8")]
            if preserve_descendants:
                options = {**options, "preserve_descendants": True}
            spawned_tree = _ProcessTree(
                [*command, *params_args], **options, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            process = spawned_tree.process
            with self.condition:
                tree = spawned_tree
                if self.cancelled:
                    return
                self._process_tree = tree
                self.process = process
            stderr_stream = getattr(process, "stderr", None)
            if stderr_stream is not None:
                stderr_thread = Thread(target=drain_stderr, args=(stderr_stream,), daemon=True)
                stderr_thread.start()
            with process.stdout:
                while raw := process.stdout.readline(LINE_LIMIT + 1):
                    if len(raw) > LINE_LIMIT:
                        raise ValueError("插件事件超出大小限制")
                    try:
                        event = json.loads(raw)
                    except (ValueError, UnicodeError):
                        text = raw.decode("utf-8", errors="replace").strip()
                        if text:
                            with self.condition:
                                self._append({"event": "log", "stream": "stdout", "text": text})
                        continue
                    if not isinstance(event, dict):
                        text = raw.decode("utf-8", errors="replace").strip()
                        if text:
                            with self.condition:
                                self._append({"event": "log", "stream": "stdout", "text": text})
                        continue
                    kind = event.get("event")
                    if kind == "result":
                        result = event
                    elif kind in ("start", "progress", "artifact", "log"):
                        if kind == "artifact":
                            event = artifact(event)
                        with self.condition:
                            self._append(event)
                    else:
                        raise ValueError(f"插件返回未知事件: {kind!r}")
            exit_code = process.wait()
        except (ValueError, OSError, UnicodeError, RecursionError) as exc:
            with self.condition:
                if not self.cancelled:
                    protocol_error = str(exc) or "插件输出解析失败"
                    self._append({"event": "log", "stream": "stderr", "text": protocol_error})
            result = None
        finally:
            if tree is not None:
                tree.cleanup()
            if stderr_thread is not None:
                stderr_thread.join(timeout=2)
            if params_path is not None:
                try:
                    params_path.unlink(missing_ok=True)
                except OSError:
                    logger.warning("无法清理 Studio 适配器临时参数文件")
            with self.condition:
                self._finalizing = True
                if self.cancelled:
                    final = {"event": "result", "ok": False, "cancelled": True, "summary": "本地适配器已取消"}
                else:
                    final = {**(result or {}), "event": "result", "exit_code": exit_code}
                    final["ok"] = exit_code == 0 and final.get("ok") is True and not protocol_error
                    if "summary" not in final:
                        if final["ok"]:
                            final["summary"] = "执行完成"
                        elif protocol_error:
                            final["summary"] = protocol_error
                        elif stderr_tail:
                            base = EXIT_ERRORS.get(exit_code, "插件执行失败")
                            final["summary"] = f"{base}: {stderr_tail[-1]}"
                        else:
                            final["summary"] = EXIT_ERRORS.get(exit_code, "插件未返回有效结果")
            # Subscribers can refresh exports as soon as they receive the result.
            try:
                if self._on_complete is not None:
                    self._on_complete(self.plugin_id)
            finally:
                with self.condition:
                    self._append(final)
                    self.done = True
                    self._notify_all_locked()

    async def astream(self, cursor: int):
        waiter = (asyncio.get_running_loop(), asyncio.Event())
        with self.condition:
            self._async_waiters.append(waiter)
        try:
            while True:
                with self.condition:
                    waiter[1].clear()
                    batch = [(seq, event) for seq, event in self.events if seq > cursor]
                    done = self.done
                    should_wait = not batch and not done
                if should_wait:
                    try:
                        await asyncio.wait_for(waiter[1].wait(), timeout=10.0)
                    except asyncio.TimeoutError:
                        pass
                    with self.condition:
                        batch = [(seq, event) for seq, event in self.events if seq > cursor]
                        done = self.done
                for seq, event in batch:
                    cursor = seq
                    yield f"id: {seq}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                if done:
                    return
                if not batch:
                    yield ": keepalive\n\n"
        finally:
            with self.condition:
                with suppress(ValueError):
                    self._async_waiters.remove(waiter)


class AdapterRunner:
    def __init__(self):
        self.lock = Lock()
        self.runs: dict[str, AdapterRun] = {}

    def start(self, plugin: Mounted, args: list[str], comfy_url: str, artifact: Callable[[dict], dict],
              *, action: str, params: bytes, on_complete: Callable[[str], None] | None = None) -> AdapterRun:
        command = adapter_command(plugin, "run", [*args, "--action", action], comfy_url)
        use_params_file = action == "save_document" or len(params) > 4000
        with self.lock:
            if any(run.plugin_id == plugin.manifest.id and not run.done for run in self.runs.values()):
                raise ValueError("该插件已有任务正在运行")
            for run_id in list(self.runs):
                if len(self.runs) < 32:
                    break
                if self.runs[run_id].done:
                    del self.runs[run_id]
            if len(self.runs) >= 32:
                raise ValueError("宿主正在处理过多插件任务")
            run = AdapterRun(plugin.manifest.id, on_complete)
            self.runs[run.id] = run
            Thread(target=run.execute, args=(command, process_options(plugin), artifact, params, use_params_file),
                   kwargs={"preserve_descendants": action == "start_comfyui"}, daemon=True).start()
            return run

    def get(self, plugin_id: str, run_id: str) -> AdapterRun:
        with self.lock:
            run = self.runs.get(run_id)
            if run is None or run.plugin_id != plugin_id:
                raise KeyError("插件任务不存在")
            return run

    def active(self, plugin_id: str) -> bool:
        return self.active_run(plugin_id) is not None

    def active_run(self, plugin_id: str) -> AdapterRun | None:
        with self.lock:
            return next((run for run in self.runs.values() if run.plugin_id == plugin_id and not run.done), None)
