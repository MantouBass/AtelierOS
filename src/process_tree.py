"""Own a subprocess and clean up its descendants on Windows and POSIX."""
from contextlib import suppress
import logging
import os
from pathlib import Path
import signal
import subprocess
from threading import Lock

__all__ = ["ProcessTree"]

_DEFAULT_SUBPROCESS_POPEN = subprocess.Popen
_DEFAULT_SUBPROCESS_RUN = subprocess.run
logger = logging.getLogger(__name__)


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000

    class _JobBasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _JobIocounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]

    class _JobExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JobBasicLimits),
            ("IoInfo", _JobIocounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32 = ctypes.windll.kernel32
    _kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    )
    _kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    def _assign_windows_job(process_handle):
        job = _kernel32.CreateJobObjectW(None, None)
        if job:
            limits = _JobExtendedLimits()
            limits.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if _kernel32.SetInformationJobObject(
                job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits), ctypes.sizeof(limits),
            ) and _kernel32.AssignProcessToJobObject(job, process_handle):
                return job
            _kernel32.CloseHandle(job)
        return None


class ProcessTree:
    def __init__(self, command: list[str], *, popen=_DEFAULT_SUBPROCESS_POPEN,
                 preserve_descendants: bool = False, **options):
        self._preserve_descendants = bool(preserve_descendants)
        if os.name == "posix":
            options["start_new_session"] = True
        self.process = popen(command, **options)
        self._lock = Lock()
        self._terminated = False
        process_handle = getattr(self.process, "_handle", None)
        self._job = (
            _assign_windows_job(process_handle)
            if os.name == "nt" and process_handle and not self._preserve_descendants else None
        )

    def terminate(self) -> None:
        with self._lock:
            if self._terminated:
                return
            self._terminated = True
            was_alive = self.process.poll() is None
            if self._preserve_descendants and not was_alive:
                # A completed launcher no longer owns its daemon's lifetime.
                return
            pid = getattr(self.process, "pid", None)
            is_real_process = type(self.process) is _DEFAULT_SUBPROCESS_POPEN
            valid_pid = isinstance(pid, int) and not isinstance(pid, bool) and pid > 0
            if os.name == "nt":
                terminated = not was_alive
                if self._job:
                    try:
                        terminated = _kernel32.TerminateJobObject(self._job, 1) or terminated
                    finally:
                        _kernel32.CloseHandle(self._job)
                        self._job = None
                if is_real_process and valid_pid and (was_alive or not terminated or self.process.poll() is None):
                    try:
                        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
                        _DEFAULT_SUBPROCESS_RUN(
                            [str(taskkill), "/F", "/T", "/PID", str(pid)], timeout=1.5, check=False,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW,
                        )
                    except (OSError, subprocess.TimeoutExpired):
                        logger.warning("无法使用 taskkill 终止子进程树")
            elif os.name == "posix" and is_real_process and valid_pid:
                with suppress(OSError, TypeError, ValueError):
                    os.killpg(pid, signal.SIGKILL)

            if self.process.poll() is None:
                with suppress(OSError, ProcessLookupError):
                    self.process.terminate()

    def cleanup(self) -> None:
        try:
            self.terminate()
            if self.process.poll() is None:
                try:
                    self.process.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=0.5)
        except (OSError, subprocess.TimeoutExpired):
            logger.warning("无法确认子进程退出")
