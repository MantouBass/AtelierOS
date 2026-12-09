"""Local-session protected HTTP interface for Studio Plugin Contract v1."""
import asyncio
import copy
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import asdict, dataclass, field, is_dataclass, replace
from pathlib import Path
from threading import Lock
from time import monotonic, time
from typing import Annotated, Literal
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from fastapi import APIRouter, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from ..providers.runtime import TextProviderError
from ..providers.text import TextSelection, TextTurnResult, chat_result, chat_turn_result
from . import runner, shelf
from .attachments import (
    MAX_CHARS_PER_FILE,
    MAX_FILE_BYTES,
    MAX_FILES_PER_REQUEST,
    MAX_IMAGE_BASE64_CHARS,
    MAX_IMAGES_PER_REQUEST,
    MAX_TOTAL_UPLOAD_BYTES,
    extract_image_parts,
    format_attachments_for_prompt,
    parse_attachment,
    sanitize_attachment_name,
)
from .director_agent import AgentRunResult, run_director_agent
from .media import media_path, media_response, media_roots, media_url, public_payload
from .registry import (
    Bindings, KEY, Mounted, PluginRegistry, Role, effective_model_role_ids, project_key, read_guide_doc, relative_file,
)

_DEFAULT_CHAT_RESULT = chat_result

router = APIRouter(tags=["studio-plugins"])
registry = PluginRegistry()
runs = runner.AdapterRunner()
artifact_cache = shelf.ArtifactCache()
# Admission state is protected by registry.lock; slow preparation/deletion runs outside it.
_deleting_plugins: set[str] = set()
_preparing_runs: dict[str, int] = {}
UPLOAD_ALLOWED_SUFFIXES = {
    "audio": {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac", ".opus"},
    "image": {".png", ".jpg", ".jpeg", ".webp"},
    "video": {".mp4", ".webm"},
}
UPLOAD_MAX_BYTES = {
    "audio": 50 * 1024 * 1024,
    "image": 20 * 1024 * 1024,
    "video": 100 * 1024 * 1024,
}
_COMFY_CONTROL_LOCK = threading.Lock()
_SUBPROCESS_TIMEOUT_EXPIRED = subprocess.TimeoutExpired
_DEFAULT_COMFYUI_URL = "http://127.0.0.1:8188"
_COMFYUI_PROBE_TIMEOUT = 3.0  # Windows loopback can take ~2.05s to return WinError 10061.
_directory_picker_lock = Lock()
_DIRECTORY_PICKER_SCRIPT = """
import json
import os
import sys
import tkinter as tk
from tkinter import filedialog

title, initial_dir = sys.argv[1:]
options = {"title": title, "mustexist": True}
if initial_dir and os.path.isdir(initial_dir):
    options["initialdir"] = initial_dir
root = tk.Tk()
try:
    root.withdraw()
    root.attributes("-topmost", True)
    path = filedialog.askdirectory(parent=root, **options)
    print(json.dumps(path or ""))
finally:
    root.destroy()
"""
_WINDOWS_DIRECTORY_PICKER_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$title = [string]$env:ATELIEROS_PICKER_TITLE
$initialDir = [string]$env:ATELIEROS_PICKER_INITIAL_DIR
$startFolder = ''
if ([System.IO.Directory]::Exists($initialDir)) {
    $startFolder = $initialDir
}

try {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

public static class AtelierOSDirectoryPicker
{
    private static readonly Guid CLSID_FileOpenDialog = new Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7");
    private const uint FOS_PICKFOLDERS = 0x00000020;
    private const uint FOS_FORCEFILESYSTEM = 0x00000040;
    private const uint FOS_PATHMUSTEXIST = 0x00000800;
    private const uint SIGDN_FILESYSPATH = 0x80058000;
    private const int CancelledHResult = unchecked((int)0x800704C7);

    // Keep inherited methods in COM vtable order through GetResult.
    [ComImport, Guid("42f85136-db7e-439c-85f1-e4075d135fc8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IFileOpenDialog
    {
        [PreserveSig] int Show(IntPtr owner);
        void SetFileTypes(uint count, IntPtr filterSpec);
        void SetFileTypeIndex(uint index);
        void GetFileTypeIndex(out uint index);
        void Advise(IntPtr events, out uint cookie);
        void Unadvise(uint cookie);
        void SetOptions(uint options);
        void GetOptions(out uint options);
        void SetDefaultFolder(IShellItem folder);
        void SetFolder(IShellItem folder);
        void GetFolder(out IShellItem folder);
        void GetCurrentSelection(out IShellItem item);
        void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string name);
        void GetFileName(out IntPtr name);
        void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
        void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
        void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
        void GetResult(out IShellItem item);
    }

    [ComImport, Guid("43826d1e-e718-42ee-bc55-a1e261c37bfe"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IShellItem
    {
        void BindToHandler(IntPtr bindContext, ref Guid handler, ref Guid iid, out IntPtr result);
        void GetParent(out IShellItem parent);
        void GetDisplayName(uint kind, out IntPtr name);
    }

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int SHCreateItemFromParsingName(
        string path, IntPtr bindContext, ref Guid iid, out IShellItem item);

    [DllImport("user32.dll")]
    private static extern IntPtr GetForegroundWindow();

    public static string Pick(string title, string initialDir)
    {
        object dialogObject = Activator.CreateInstance(Type.GetTypeFromCLSID(CLSID_FileOpenDialog, true));
        IShellItem initialFolder = null;
        IShellItem selectedFolder = null;
        IntPtr displayName = IntPtr.Zero;
        try
        {
            IFileOpenDialog dialog = (IFileOpenDialog)dialogObject;
            uint options;
            dialog.GetOptions(out options);
            dialog.SetOptions(options | FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST);
            dialog.SetTitle(title);
            if (!String.IsNullOrEmpty(initialDir))
            {
                Guid iid = typeof(IShellItem).GUID;
                Marshal.ThrowExceptionForHR(SHCreateItemFromParsingName(initialDir, IntPtr.Zero, ref iid, out initialFolder));
                dialog.SetFolder(initialFolder);
            }

            // GetForegroundWindow returns IntPtr.Zero when there is no foreground window.
            int result = dialog.Show(GetForegroundWindow());
            if (result == CancelledHResult)
                return String.Empty;
            Marshal.ThrowExceptionForHR(result);

            dialog.GetResult(out selectedFolder);
            selectedFolder.GetDisplayName(SIGDN_FILESYSPATH, out displayName);
            return Marshal.PtrToStringUni(displayName);
        }
        finally
        {
            if (displayName != IntPtr.Zero)
                Marshal.FreeCoTaskMem(displayName);
            if (selectedFolder != null)
                Marshal.ReleaseComObject(selectedFolder);
            if (initialFolder != null)
                Marshal.ReleaseComObject(initialFolder);
            Marshal.ReleaseComObject(dialogObject);
        }
    }
}
'@
    $selected = [AtelierOSDirectoryPicker]::Pick($title, $startFolder)
}
catch {
    Add-Type -AssemblyName System.Windows.Forms
    $owner = New-Object System.Windows.Forms.Form
    $dialog = $null
    try {
        $owner.ShowInTaskbar = $false
        $owner.Opacity = 0
        $owner.TopMost = $true
        $owner.Show()
        $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
        $dialog.Description = $title
        if ($startFolder) {
            $dialog.SelectedPath = $startFolder
        }
        $selected = ''
        if ($dialog.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {
            $selected = $dialog.SelectedPath
        }
    }
    finally {
        if ($null -ne $dialog) {
            $dialog.Dispose()
        }
        $owner.Dispose()
    }
}
ConvertTo-Json -Compress ([string]$selected)
"""
_DIRECTORY_PICKER_UNAVAILABLE = "无法打开文件夹选择窗口，请重试或手动填写路径。"


class MountRequest(BaseModel):
    directory: str = Field(min_length=1, max_length=800)


class PickDirectoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="选择插件文件夹", max_length=120)
    initial_dir: str = Field(default="", max_length=800)


class PickDirectoryResult(BaseModel):
    path: str
    cancelled: bool


class ProjectRequest(BaseModel):
    project: str = Field(min_length=1, max_length=160)


class OpenFolderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project: str = Field(default="", max_length=160)
    subdir: str = Field(default="", max_length=160)


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project: str = Field(default="", max_length=160)
    action: str = Field(pattern=KEY)
    params: dict = Field(default_factory=dict, max_length=80)
    confirm_comfy_control: bool = False


class AssistAttachment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    kind: Literal["text", "image", "file"] = "text"
    content: str = Field(default="", max_length=MAX_CHARS_PER_FILE)
    media_type: str = Field(default="", max_length=120)
    data: str = Field(default="", max_length=MAX_IMAGE_BASE64_CHARS)
    truncated: bool = False


class ParsedAttachment(BaseModel):
    name: str
    kind: Literal["text", "image", "file"] = "text"
    content: str = ""
    media_type: str = ""
    data: str = ""
    width: int = 0
    height: int = 0
    char_count: int = 0
    original_chars: int = 0
    truncated: bool = False
    size_bytes: int = 0


class SkippedAttachment(BaseModel):
    name: str
    reason: str


class ParseAttachmentsResponse(BaseModel):
    attachments: list[ParsedAttachment]
    skipped: list[SkippedAttachment]


class StudioUploadResponse(BaseModel):
    name: str
    relative_path: str
    url: str | None = None
    kind: Literal["audio", "image", "video"]
    size_bytes: int


class AssistRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role
    model: str = Field(default="", max_length=200)
    prompt: str = Field(min_length=1, max_length=16000)
    project: str = Field(default="", max_length=160)
    stage: str = Field(default="", max_length=80)
    include_skill: bool = True
    document_id: str = Field(default="", max_length=120)
    document_content: str = Field(default="", max_length=32000)
    diagnostics: list[str] = Field(default_factory=list, max_length=40)
    compile_context: str = Field(default="", max_length=1024 * 1024)
    attachments: list[AssistAttachment] = Field(default_factory=list, max_length=MAX_FILES_PER_REQUEST)


def checked(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(404, exc.args[0]) from None
    except ValueError as exc:
        # Keep raw malformed registry/manifest JSON and filesystem details out of HTTP errors.
        message = str(exc) if (type(exc) is ValueError or isinstance(exc, TextProviderError)) else "插件数据不符合 Studio 契约"
        raise HTTPException(400, message) from None
    except (OSError, RuntimeError, RecursionError):
        raise HTTPException(500, "读取或保存插件数据失败") from None


def _preferred_comfyui_connection(rows: list[dict]) -> tuple[str, str]:
    first = None
    for row in rows:
        if row.get("kind") != "comfyui" or not row.get("enabled"):
            continue
        base_url = (row.get("base_url") or "").strip()
        if not base_url:
            continue
        candidate = (row.get("id") or "", base_url.rstrip("/"))
        if row.get("is_default"):
            return candidate
        if first is None:
            first = candidate
    return first or ("", "")


def _default_global_comfyui_url() -> str:
    list_fn = getattr(registry.connections, "list", None)
    if not callable(list_fn):
        return ""
    return _preferred_comfyui_connection(list_fn())[1]


def compute_url(plugin: Mounted) -> str:
    ident = plugin.bindings.compute_connection_id
    if not ident:
        return _default_global_comfyui_url()
    row = registry.connections.get(ident)
    if row["kind"] != "comfyui" or not row["enabled"]:
        raise ValueError("绑定的 ComfyUI 连接已停用或类型已变化")
    return row["base_url"]


_ADAPTER_QUERY_SLOTS = threading.Semaphore(4)


def _adapter_query(plugin, name, args, url):
    with _ADAPTER_QUERY_SLOTS:
        return runner.query(plugin, name, args, url)


def query(plugin, name, args=(), *, url=None):
    return _adapter_query(plugin, name, list(args), compute_url(plugin) if url is None else url)


class _PreflightCache:
    def __init__(self, max_entries: int = 64):
        self._max_entries = max_entries
        self._lock = Lock()
        self._entries = {}
        self._flights = {}
        self._invalidated = set()

    def get_or_load(self, plugin_id, snapshot, url):
        key = (plugin_id, snapshot, url)
        while True:
            with self._lock:
                entry = self._entries.pop(key, None)
                if entry is not None and monotonic() < entry[0]:
                    self._entries[key] = entry
                    return entry[1]

                flight = self._flights.get(key)
                if flight is None:
                    flight = self._flights[key] = Lock()
                    flight.acquire()
                    break

            with flight:
                pass

        try:
            result = _adapter_query(Mounted.model_validate_json(snapshot), "preflight", [], url)
            with self._lock:
                if flight not in self._invalidated:
                    self._entries[key] = (monotonic() + 60, result)
                    if len(self._entries) > self._max_entries:
                        del self._entries[next(iter(self._entries))]
            return result
        finally:
            with self._lock:
                del self._flights[key]
                self._invalidated.discard(flight)
                flight.release()

    def invalidate(self, plugin_id: str) -> None:
        with self._lock:
            for key in list(self._entries):
                if key[0] == plugin_id:
                    del self._entries[key]
            self._invalidated.update(
                flight for key, flight in self._flights.items() if key[0] == plugin_id
            )

    def cache_clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._invalidated.update(self._flights.values())


cached_preflight = _PreflightCache()


class _CapabilitiesCache:
    """Read-only adapter capabilities, isolated by registration and compute URL."""

    def __init__(self, max_entries: int = 64):
        self._max_entries = max_entries
        self._lock = Lock()
        self._entries = {}
        self._flights = {}
        self._invalidated = set()

    def get_or_load(self, plugin_id, snapshot, url):
        key = (plugin_id, snapshot, url)
        while True:
            with self._lock:
                entry = self._entries.pop(key, None)
                if entry is not None and monotonic() < entry[0]:
                    self._entries[key] = entry
                    return entry[1]
                flight = self._flights.get(key)
                if flight is None:
                    flight = self._flights[key] = Lock()
                    flight.acquire()
                    break
            with flight:
                pass
        try:
            result = _adapter_query(Mounted.model_validate_json(snapshot), "capabilities", [], url)
            with self._lock:
                if flight not in self._invalidated:
                    self._entries[key] = (monotonic() + 60, result)
                    if len(self._entries) > self._max_entries:
                        del self._entries[next(iter(self._entries))]
            return result
        finally:
            with self._lock:
                del self._flights[key]
                self._invalidated.discard(flight)
                flight.release()

    def invalidate(self, plugin_id: str) -> None:
        with self._lock:
            for key in list(self._entries):
                if key[0] == plugin_id:
                    del self._entries[key]
            self._invalidated.update(
                flight for key, flight in self._flights.items() if key[0] == plugin_id
            )

    def cache_clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._invalidated.update(self._flights.values())


cached_capabilities = _CapabilitiesCache()


def capabilities_data(plugin, *, url=None):
    return cached_capabilities.get_or_load(
        plugin.manifest.id, plugin.model_dump_json(), compute_url(plugin) if url is None else url,
    )


def preflight_data(plugin, *, url=None):
    return cached_preflight.get_or_load(
        plugin.manifest.id,
        plugin.model_dump_json(),
        compute_url(plugin) if url is None else url,
    )


def with_media(plugin, name, args=(), *, url=None):
    return public_payload(query(plugin, name, args, url=url), plugin, media_roots(plugin, preflight_data(plugin, url=url)))


def project_args(project, stage=""):
    return ["--project", project_key(project), *(["--stage", stage] if stage else [])]


def stage_info(plugin, stage):
    if not stage:
        return None
    for item in plugin.manifest.stages:
        if item.id == stage:
            return item
    raise ValueError("阶段不属于当前插件")


class _AdapterReadCache:
    """Bounded TTL reads; invalidated in-flight results are retried, never cached."""

    def __init__(self, max_entries: int = 64, ttl: float = 30):
        self._max_entries = max_entries
        self._ttl = ttl
        self._lock = Lock()
        self._entries = {}
        self._flights = {}
        self._invalidated = set()

    def _get_or_load(self, key, load):
        while True:
            with self._lock:
                entry = self._entries.pop(key, None)
                if entry is not None and monotonic() < entry[0]:
                    self._entries[key] = entry
                    return entry[1]
                flight = self._flights.get(key)
                owner = flight is None
                if owner:
                    flight = self._flights[key] = Lock()
                    flight.acquire()
            if not owner:
                with flight:
                    pass
                continue
            try:
                result = load()
                with self._lock:
                    invalidated = flight in self._invalidated
                    if not invalidated:
                        self._entries[key] = (monotonic() + self._ttl, result)
                        if len(self._entries) > self._max_entries:
                            del self._entries[next(iter(self._entries))]
            finally:
                with self._lock:
                    del self._flights[key]
                    self._invalidated.discard(flight)
                    flight.release()
            if not invalidated:
                return result

    def invalidate(self, plugin_id: str) -> None:
        with self._lock:
            for key in list(self._entries):
                if key[0] == plugin_id:
                    del self._entries[key]
            self._invalidated.update(
                flight for key, flight in self._flights.items() if key[0] == plugin_id
            )

    def cache_clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._invalidated.update(self._flights.values())


class _ProjectsCache(_AdapterReadCache):
    def get_or_load(self, plugin_id, snapshot, url):
        return self._get_or_load(
            (plugin_id, snapshot, url),
            lambda: with_media(Mounted.model_validate_json(snapshot), "projects", url=url),
        )


class _ManifestCache(_AdapterReadCache):
    def get_or_load(self, plugin_id, snapshot, url, project, stage):
        return self._get_or_load(
            (plugin_id, snapshot, url, project, stage),
            lambda: with_media(Mounted.model_validate_json(snapshot), "manifest", project_args(project, stage), url=url),
        )

    def invalidate_target(self, plugin_id: str, project: str, stage: str) -> None:
        with self._lock:
            for key in list(self._entries):
                if key[0] == plugin_id and key[3] == project and key[4] == stage:
                    del self._entries[key]
            self._invalidated.update(
                flight for key, flight in self._flights.items()
                if key[0] == plugin_id and key[3] == project and key[4] == stage
            )


cached_projects = _ProjectsCache()
cached_manifest = _ManifestCache()


def invalidate_plugin_caches(plugin_id: str, *, include_preflight: bool = False) -> None:
    if include_preflight:
        cached_preflight.invalidate(plugin_id)
        cached_capabilities.invalidate(plugin_id)
    cached_projects.invalidate(plugin_id)
    cached_manifest.invalidate(plugin_id)
    # Publish the new shelf generation only after clearing its inputs.
    artifact_cache.invalidate(plugin_id)


@router.get("")
def list_plugins():
    return checked(registry.list_plugins, True)


def _directory_picker_python() -> str:
    if not getattr(sys, "frozen", False):
        return sys.executable
    # A packaged backend is not a Python interpreter and cannot handle -c.
    backend = Path(sys.executable).resolve()
    configured = Path(os.environ.get("STUDIO_PYTHON", ""))
    if configured.is_absolute() and configured.is_file() and configured.resolve() != backend:
        return str(configured)
    for name in ("python3", "python"):
        executable = shutil.which(name)
        if executable and Path(executable).is_absolute() and Path(executable).resolve() != backend:
            return executable
    raise OSError("No Python interpreter available for the directory picker")


def _windows_powershell() -> str:
    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    executable = system_root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if executable.is_file():
        return str(executable)
    if found := shutil.which("powershell.exe") or shutil.which("powershell"):
        return found
    raise OSError("PowerShell executable not available for directory picker")


def _pick_directory_windows_native(title: str, initial_dir: str) -> str:
    env = {**os.environ, "ATELIEROS_PICKER_TITLE": title, "ATELIEROS_PICKER_INITIAL_DIR": initial_dir}
    result = subprocess.run(
        [_windows_powershell(), "-NoProfile", "-NonInteractive", "-STA", "-Command", _WINDOWS_DIRECTORY_PICKER_SCRIPT],
        shell=False, timeout=180, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
        env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    path = json.loads(result.stdout.decode("utf-8-sig"))
    if not isinstance(path, str):
        raise ValueError("Invalid directory picker result")
    return path


def _pick_directory(title: str, initial_dir: str) -> str:
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        return _pick_directory_windows_native(title, initial_dir)

    try:
        result = subprocess.run(
            [_directory_picker_python(), "-c", _DIRECTORY_PICKER_SCRIPT, title, initial_dir],
            shell=False, timeout=180, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        path = json.loads(result.stdout)
        if not isinstance(path, str):
            raise ValueError("Invalid directory picker result")
        return path
    except (OSError, subprocess.CalledProcessError, ValueError):
        if sys.platform != "win32":
            raise
        return _pick_directory_windows_native(title, initial_dir)


@router.post("/pick-directory")
def pick_directory(request: PickDirectoryRequest) -> PickDirectoryResult:
    if not _directory_picker_lock.acquire(blocking=False):
        raise HTTPException(409, "正在选择文件夹，请先完成或关闭当前选择窗口。")
    try:
        path = _pick_directory(request.title, request.initial_dir)
        return PickDirectoryResult(path=path, cancelled=not path)
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "选择文件夹超时，请重新选择或手动填写路径。") from None
    except (OSError, subprocess.CalledProcessError, ValueError, RuntimeError):
        raise HTTPException(503, _DIRECTORY_PICKER_UNAVAILABLE) from None
    finally:
        _directory_picker_lock.release()


@router.post("/mount", status_code=201)
def mount(request: MountRequest):
    plugin = checked(registry.mount_local_plugin, request.directory)
    invalidate_plugin_caches(plugin.manifest.id, include_preflight=True)
    return plugin


@router.post("/assist/attachments/parse", response_model=ParseAttachmentsResponse)
async def parse_assist_attachments(files: list[UploadFile] = File(...)) -> ParseAttachmentsResponse:
    attachments: list[ParsedAttachment] = []
    skipped: list[SkippedAttachment] = []
    total_bytes = 0
    image_count = 0
    try:
        if not files:
            raise HTTPException(400, "请至少选择一个附件文件")
        if len(files) > MAX_FILES_PER_REQUEST:
            raise HTTPException(400, f"单次最多上传 {MAX_FILES_PER_REQUEST} 个附件")

        for upload in files:
            raw = await upload.read(MAX_FILE_BYTES + 1)
            total_bytes += len(raw)
            if total_bytes > MAX_TOTAL_UPLOAD_BYTES:
                raise HTTPException(400, "附件总大小超过 14MB 上限，请分批上传")
            if len(raw) > MAX_FILE_BYTES:
                skipped.append(SkippedAttachment(
                    name=sanitize_attachment_name(upload.filename or "未命名文件"),
                    reason="单个附件不能超过 10MB",
                ))
                continue
            try:
                parsed = await asyncio.to_thread(
                    parse_attachment, raw, upload.filename or "", upload.content_type or "",
                )
            except ValueError as exc:
                skipped.append(SkippedAttachment(
                    name=sanitize_attachment_name(upload.filename or "未命名文件"),
                    reason=str(exc),
                ))
                continue
            if parsed["kind"] == "image":
                if image_count >= MAX_IMAGES_PER_REQUEST:
                    skipped.append(SkippedAttachment(
                        name=parsed["name"], reason=f"单次最多上传 {MAX_IMAGES_PER_REQUEST} 张图片",
                    ))
                    continue
                image_count += 1
            attachments.append(ParsedAttachment(**parsed))
    finally:
        for upload in files:
            with suppress(Exception):
                await upload.close()

    if not attachments:
        if len(skipped) == 1:
            raise HTTPException(400, skipped[0].reason)
        raise HTTPException(400, "没有可读取的附件：" + "；".join(
            f"{item.name}（{item.reason}）" for item in skipped[:3]
        ))
    return ParseAttachmentsResponse(attachments=attachments, skipped=skipped)


class ComfyControlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: bool = False


def _probe_comfyui_online(url: str, timeout: float = _COMFYUI_PROBE_TIMEOUT) -> bool:
    return _probe_comfyui_state_raw(url, timeout) == "online"


_DEFAULT_PROBE_COMFYUI_ONLINE = _probe_comfyui_online
_cached_comfyui_state = _AdapterReadCache(ttl=15.0)


def _probe_comfyui_state_raw(url: str, timeout: float = _COMFYUI_PROBE_TIMEOUT) -> str:
    url = url.strip().rstrip("/")

    def probe():
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(url + "/system_stats", timeout=timeout) as response:
                return "online" if response.status == 200 else "error"
        except Exception as exc:
            reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            if isinstance(reason, (TimeoutError, socket.timeout)):
                return "timeout"
            if isinstance(reason, ConnectionRefusedError) or (
                isinstance(reason, OSError)
                and (reason.errno in (10061, 111, 61) or getattr(reason, "winerror", None) == 10061)
            ):
                return "offline"
            return "error"

    return _cached_comfyui_state._get_or_load((url,), probe)


def _probe_comfyui_state(url: str, timeout: float = _COMFYUI_PROBE_TIMEOUT) -> str:
    if _probe_comfyui_online is not _DEFAULT_PROBE_COMFYUI_ONLINE:
        return "online" if bool(_probe_comfyui_online(url)) else "offline"
    return _probe_comfyui_state_raw(url, timeout)


def _resolve_local_comfyui() -> dict:
    target_conn_id, url = "", ""
    with suppress(Exception):
        target_conn_id, url = _preferred_comfyui_connection(registry.connections.list())
    url = url or _DEFAULT_COMFYUI_URL

    parsed = urlsplit(url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80 if parsed.scheme == "http" else 8188)
    is_loopback = parsed.hostname in (None, "localhost", "127.0.0.1", "::1")

    plugins = []
    with suppress(Exception):
        plugins = list(registry.list_plugins())

    matched_plugins = []
    if target_conn_id:
        matched_plugins = [
            plugin for plugin in plugins
            if getattr(plugin.bindings, "compute_connection_id", "") == target_conn_id
        ]
    if not matched_plugins:
        for plugin in plugins:
            if not target_conn_id and not getattr(plugin.bindings, "compute_connection_id", ""):
                matched_plugins.append(plugin)
                continue
            with suppress(Exception):
                if compute_url(plugin).rstrip("/") == url:
                    matched_plugins.append(plugin)

    comfy_root = start_py = stop_py = start_cmd = stop_cmd = None
    python_exe = sys.executable
    for plugin in matched_plugins:
        override = plugin.bindings.comfy_root_override
        if override and Path(override).is_dir():
            comfy_root = Path(override).absolute()
            break

    for plugin in matched_plugins:
        plugin_dir = Path(plugin.plugin_dir).absolute()
        plugin_start = plugin_dir / "scripts" / "start_comfyui.py"
        plugin_stop = plugin_dir / "scripts" / "stop_comfyui.py"
        if start_py is None and plugin_start.is_file():
            start_py = plugin_start
        if stop_py is None and plugin_stop.is_file():
            stop_py = plugin_stop
        if comfy_root is None:
            for candidate in (plugin_dir, *plugin_dir.parents):
                if (candidate / "ComfyUI" / "main.py").is_file() or (candidate / "start_comfyui.cmd").is_file():
                    comfy_root = candidate
                    break

    if comfy_root is None:
        env_root = os.environ.get("COMFYUI_ROOT")
        if env_root and Path(env_root).is_dir():
            comfy_root = Path(env_root).absolute()

    if comfy_root is not None:
        root_start = comfy_root / "start_comfyui.cmd"
        root_stop = comfy_root / "stop_comfyui.cmd"
        start_cmd = root_start if root_start.is_file() else None
        stop_cmd = root_stop if root_stop.is_file() else None
        skill_scripts = comfy_root / ".agents" / "skills" / "ai-film-studio" / "scripts"
        skill_start = skill_scripts / "start_comfyui.py"
        skill_stop = skill_scripts / "stop_comfyui.py"
        if start_py is None and skill_start.is_file():
            start_py = skill_start
        if stop_py is None and skill_stop.is_file():
            stop_py = skill_stop
        embedded_python = comfy_root / "python_embeded" / "python.exe"
        if embedded_python.is_file():
            python_exe = str(embedded_python)

    can_control = bool(is_loopback and (start_py or start_cmd or stop_py or stop_cmd))
    probe_state = _probe_comfyui_state(url)
    return {
        "online": probe_state == "online",
        "probe_state": probe_state,
        "url": url,
        "host": host,
        "port": port,
        "is_loopback": is_loopback,
        "comfy_root": str(comfy_root) if comfy_root else "",
        "can_control": can_control,
        "start_py": start_py,
        "stop_py": stop_py,
        "start_cmd": start_cmd,
        "stop_cmd": stop_cmd,
        "python_exe": python_exe,
    }


def _invalidate_comfyui_preflights(target_url: str = "", *, exclude_plugin_id: str = "") -> None:
    target_url = target_url.strip().rstrip("/")
    if target_url:
        _cached_comfyui_state.invalidate(target_url)
    else:
        _cached_comfyui_state.cache_clear()
    with suppress(Exception):
        plugins = list(registry.list_plugins())
        if target_url:
            with suppress(Exception):
                plugins = [
                    plugin for plugin in plugins
                    if (compute_url(plugin).strip().rstrip("/") or _DEFAULT_COMFYUI_URL) == target_url
                ]
        for plugin in plugins:
            plugin_id = getattr(plugin, "id", None) or getattr(getattr(plugin, "manifest", None), "id", "")
            if plugin_id and plugin_id != exclude_plugin_id:
                with suppress(Exception):
                    invalidate_plugin_caches(plugin_id, include_preflight=True)


# A poll never invokes an adapter, starts a process, or refreshes exports.
_telemetry_cache = _AdapterReadCache(ttl=60.0)
_WEEK = 7 * 24 * 3600
_POINTS = 8


def _week_bin(stamp: float, now: float) -> int | None:
    if not now - _WEEK <= stamp <= now:
        return None
    return min(_POINTS - 1, int((stamp - (now - _WEEK)) * _POINTS / _WEEK))


@dataclass
class _RunClock:
    started: float = field(default_factory=lambda: monotonic())
    elapsed: float = 0.0
    finished: float = 0.0

    def stop(self):
        self.elapsed = monotonic() - self.started
        self.finished = time()


class _StudioSamples:
    """Most recent 256 gate/assist completions; no payloads or persistent writes."""

    def __init__(self):
        self.lock = Lock()
        self.samples = deque(maxlen=256)
        self.pending = {}

    def _append(self, clock, failed_or_retried, usage):
        tokens = usage.get("output_tokens", usage.get("completion_tokens")) if isinstance(usage, dict) else None
        if type(tokens) is not int or not 0 <= tokens <= sys.maxsize:
            tokens = None  # A configured token *limit* is never usage.
        self.samples.append((clock.finished, clock.elapsed, failed_or_retried, tokens))

    def add(self, clock, failed_or_retried, usage=None):
        with self.lock:
            self._append(clock, failed_or_retried, usage)

    def _collect_locked(self):
        # on_complete precedes result publication. Consume each real terminal result
        # once, after done, not at SSE delivery and not by polling/waiting in a worker.
        for ident, (run, clock) in list(self.pending.items()):
            with run.condition:
                if not run.done:
                    continue
                final = run.events[-1][1]
                if not final.get("cancelled") and final.get("event") == "result":
                    self._append(clock, final.get("ok") is not True, final.get("usage"))
            del self.pending[ident]

    def track(self, run, clock):
        with self.lock:
            self._collect_locked()
            self.pending[run.id] = (run, clock)

    def snapshot(self, now):
        with self.lock:
            self._collect_locked()
            samples = list(self.samples)
        counts, failures = [0] * _POINTS, [0] * _POINTS
        seconds = [0.0] * _POINTS
        token_count = measured_seconds = 0
        for stamp, elapsed, failed, tokens in samples:
            i = _week_bin(stamp, now)
            if i is not None:
                counts[i] += 1
                failures[i] += int(failed)
                seconds[i] += elapsed
                if tokens is not None and elapsed > 0:
                    token_count += tokens
                    measured_seconds += elapsed
        total = sum(counts)
        minutes = [round(s / n / 60, 1) if n else 0 for s, n in zip(seconds, counts)]
        retry = [round(100 * f / n, 1) if n else 0 for f, n in zip(failures, counts)]
        return (
            _kpi(round(sum(seconds) / total / 60, 1) if total else 0.0, "min", minutes, lower_better=True),
            _kpi(round(100 * sum(failures) / total, 1) if total else 0.0, "%", retry, lower_better=True),
            round(token_count / measured_seconds, 1) if measured_seconds else 0.0,
        )


_studio_samples = _StudioSamples()


def _studio_chat(messages, selection, *, retry=False, tools=None):
    clock = _RunClock()
    try:
        if tools is not None and chat_result is _DEFAULT_CHAT_RESULT:
            result = chat_turn_result(messages, selection, tools=tools)
        else:
            result = chat_result(messages, selection)
    except Exception:
        clock.stop()
        _studio_samples.add(clock, True)
        raise
    clock.stop()
    usage = result.get("usage") if isinstance(result, dict) else getattr(result, "usage", None)
    _studio_samples.add(clock, retry, usage)
    return result


@router.get("/comfyui/status")
def comfyui_status():
    info = _resolve_local_comfyui()
    return {
        "online": info["online"],
        "url": info["url"],
        "comfy_root": info["comfy_root"],
        "can_control": info["can_control"],
        "message": "ComfyUI 在线" if info["online"] else "ComfyUI 离线",
    }


_TELEMETRY_MANIFEST_LIMIT = 8 * 1024 * 1024


@router.get("/telemetry")
def telemetry():
    try:
        return _telemetry_cache._get_or_load(("telemetry",), _load_telemetry)
    except Exception:
        return _empty_telemetry()


def _kpi(value, unit, spark, *, lower_better=False):
    change = spark[-1] - spark[-2]
    if unit == "个":
        delta = f"{change:+d}"
    elif unit == "镜":
        delta = f"{change / spark[-2]:+.0%}" if spark[-2] else "+0%"
    else:
        delta = f"{change:+.1f}" if change else "0.0"
    return {"value": value, "unit": unit, "delta": delta,
            "up": change <= 0 if lower_better else change >= 0, "spark": spark}


def _empty_telemetry():
    return {
        "voxcpm2": {"ready": False, "model_dir": "", "label": "VOXCPM2 48K"},
        "throughput_tps": 0.0,
        "kpis": {
            "active_projects": _kpi(0, "个", [0] * _POINTS),
            "weekly_shots": _kpi(0, "镜", [0] * _POINTS),
            "avg_gate_minutes": _kpi(0.0, "min", [0] * _POINTS, lower_better=True),
            "retry_rate_pct": _kpi(0.0, "%", [0] * _POINTS, lower_better=True),
        },
    }


def _telemetry_local_dir(path: Path) -> bool:
    # Do not walk UNC paths, drive roots, symlinks or Windows junctions.
    try:
        return (path.is_absolute() and path != path.parent and not str(path).startswith(("\\\\", "//"))
                and path.resolve(strict=True) == path and path.is_dir())
    except (OSError, RuntimeError, ValueError):
        return False


def _telemetry_manifest(path: Path) -> tuple[float, int | None] | None:
    try:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_size > _TELEMETRY_MANIFEST_LIMIT
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return None
        with path.open("rb") as handle:
            raw = handle.read(info.st_size + 1)
        if len(raw) != info.st_size:
            return None
        data = json.loads(raw)
        if isinstance(data, dict):
            units = [data[k] for k in ("shots", "tracks") if isinstance(data.get(k), (list, dict))]
            if units:
                return info.st_mtime, sum(map(len, units))
            for key in ("rendered_takes", "takes", "outputs", "artifacts", "exports", "sequences"):
                if isinstance(rows := data.get(key), (list, dict)):
                    return info.st_mtime, len(rows)
            return info.st_mtime, None
    except (OSError, ValueError, RecursionError):
        pass  # A missing or partially written manifest must not hide other projects.
    return None


def _telemetry_projects(root: Path, *, allow_group=True):
    if not _telemetry_local_dir(root):
        return
    with suppress(OSError):
        for project in root.iterdir():
            if not _telemetry_local_dir(project):
                continue
            records = [record for name in ("render_manifest.json", "project.json")
                       if (record := _telemetry_manifest(project / name)) is not None]
            if records:
                yield project, records
            elif allow_group and (root.name == "AI_Image_Lab" or project.name == "projects"):
                # Some studios group projects by backend. Never recurse into project assets.
                yield from _telemetry_projects(project, allow_group=False)


def _telemetry_project_kpis(comfy_dir: Path | None, kpis: dict) -> None:
    roots = set()
    if comfy_dir is not None:
        roots.update(comfy_dir / "output" / name for name in ("AI_Film_Studio", "AI_Music_Studio", "AI_Image_Lab"))
    with suppress(Exception):
        for plugin in registry.list_plugins():
            workspace = plugin.bindings.workspace_dir_override
            roots.add(Path(workspace) if workspace else plugin.plugin_dir / "projects")

    now = time()
    active, shots = [0] * _POINTS, [0] * _POINTS
    baseline = previous_shots = 0
    seen = set()
    for root in roots:
        for project, records in _telemetry_projects(root):
            if project in seen:
                continue
            seen.add(project)
            # Inventory counts each valid project; activity uses its latest manifest mtime.
            updated = max(stamp for stamp, _ in records)
            if (index := _week_bin(updated, now)) is not None:
                active[index] += 1
            elif updated < now - _WEEK:
                baseline += 1
            # Render manifest (when available) takes precedence over an edited plan.
            counted = next((r for r in records if r[1] is not None), None)
            if counted is not None:
                stamp, count = counted
                if (index := _week_bin(stamp, now)) is not None:
                    shots[index] += count
                elif now - 2 * _WEEK <= stamp < now - _WEEK:
                    previous_shots += count
    cumulative = baseline
    for i, count in enumerate(active):
        cumulative += count
        active[i] = cumulative
    kpis["active_projects"] = _kpi(len(seen), "个", active)
    kpis["active_projects"]["delta"] = f"{cumulative - baseline:+d}"
    weekly = sum(shots)
    kpis["weekly_shots"] = _kpi(weekly, "镜", shots)
    if previous_shots:
        change = (weekly - previous_shots) / previous_shots
        kpis["weekly_shots"].update(delta=f"{change:+.0%}", up=change >= 0)
    elif weekly:
        kpis["weekly_shots"].update(delta="—", up=True)  # No percentage without a baseline.


def _load_telemetry():
    result = _empty_telemetry()
    comfy_dir = None
    with suppress(Exception):
        raw_root = _resolve_local_comfyui()["comfy_root"]
        if raw_root and _telemetry_local_dir(root := Path(raw_root)):
            # The resolver may return a portable install's parent instead of the ComfyUI directory.
            portable = root / "ComfyUI"
            comfy_dir = portable if _telemetry_local_dir(portable) and (portable / "main.py").is_file() else root
            model_dir = comfy_dir / "models" / "voxcpm" / "VoxCPM2"
            result["voxcpm2"]["model_dir"] = str(model_dir)
            if _telemetry_local_dir(model_dir):
                # model.safetensors or a non-empty sharded install; never open a weight file.
                with os.scandir(model_dir) as entries:
                    result["voxcpm2"]["ready"] = next(entries, None) is not None

    with suppress(Exception):
        _telemetry_project_kpis(comfy_dir, result["kpis"])
    with suppress(Exception):
        gate, retry, result["throughput_tps"] = _studio_samples.snapshot(time())
        result["kpis"].update(avg_gate_minutes=gate, retry_rate_pct=retry)
    return result


def _clean_comfy_control_env() -> dict[str, str]:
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


def _comfy_cmd_command(script: Path) -> list[str]:
    path = str(script)
    if any(char in path for char in "&|^<>()%!\r\n"):
        raise HTTPException(400, "ComfyUI 脚本路径包含不安全字符")
    return ["cmd", "/c", path]


def _comfy_proc_error_detail(proc) -> str:
    lines = []
    for stream in ("stderr", "stdout"):
        output = getattr(proc, stream, "")
        if isinstance(output, str):
            for line in output.splitlines():
                if line := line.strip():
                    lines.append(line)
    if not lines:
        return ""

    detail = lines[-1]
    for line in reversed(lines):
        if re.search(r"error|timeout|traceback|failed", line, re.IGNORECASE):
            detail = line
            break
    return " ".join(detail.split())[:160]


@router.post("/comfyui/start")
def comfyui_start(request: ComfyControlRequest):
    started = monotonic()
    if request.confirm is not True:
        raise HTTPException(400, "只有显式确认时可以启停本机 ComfyUI")
    with _COMFY_CONTROL_LOCK:
        _cached_comfyui_state.cache_clear()
        info = _resolve_local_comfyui()
        if not info["is_loopback"]:
            raise HTTPException(400, "只有显式确认时可以启停本机 ComfyUI")
        if info["online"]:
            elapsed_sec = round(monotonic() - started, 1)
            return {
                "ok": True, "online": True, "url": info["url"],
                "message": "本机 ComfyUI 已在运行", "elapsed_sec": elapsed_sec,
            }

        start_py = info["start_py"]
        start_cmd = info["start_cmd"]
        script = start_py or start_cmd
        if script is None:
            raise HTTPException(400, "未找到本机 ComfyUI 启动脚本")
        if start_py:
            command = [
                str(info["python_exe"]), "-X", "utf8", str(start_py),
                "--host", info["host"], "--port", str(info["port"]), "--timeout", "120",
                "--skip-precheck",
            ]
        else:
            command = _comfy_cmd_command(start_cmd)
        try:
            proc = subprocess.run(
                command, cwd=str(info["comfy_root"] or script.parent),
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=135,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env=_clean_comfy_control_env(),
            )
        except (_SUBPROCESS_TIMEOUT_EXPIRED, OSError):
            proc = None
        finally:
            _invalidate_comfyui_preflights(info["url"])

        online = _probe_comfyui_state(info["url"]) == "online"
        elapsed_sec = round(monotonic() - started, 1)
        if proc is None:
            return {
                "ok": False, "online": online, "url": info["url"],
                "message": "本机 ComfyUI 启动超时或失败", "elapsed_sec": elapsed_sec,
            }
        ok = bool(online and proc.returncode == 0)
        message = "本机 ComfyUI 已启动" if ok else "本机 ComfyUI 启动失败"
        if not ok and (detail := _comfy_proc_error_detail(proc)):
            message = f"{message}：{detail}"
        return {"ok": ok, "online": online, "url": info["url"], "message": message, "elapsed_sec": elapsed_sec}


@router.post("/comfyui/stop")
def comfyui_stop(request: ComfyControlRequest):
    if request.confirm is not True:
        raise HTTPException(400, "只有显式确认时可以启停本机 ComfyUI")
    with _COMFY_CONTROL_LOCK:
        _cached_comfyui_state.cache_clear()
        info = _resolve_local_comfyui()
        if not info["is_loopback"]:
            raise HTTPException(400, "只有显式确认时可以启停本机 ComfyUI")
        if info["probe_state"] == "offline":
            return {"ok": True, "online": False, "url": info["url"], "message": "本机 ComfyUI 当前未运行"}

        stop_py = info["stop_py"]
        stop_cmd = info["stop_cmd"]
        script = stop_py or stop_cmd
        if script is None:
            raise HTTPException(400, "未找到本机 ComfyUI 停止脚本")
        if stop_py:
            command = [
                str(info["python_exe"]), "-X", "utf8", str(stop_py),
                "--host", info["host"], "--port", str(info["port"]),
            ]
        else:
            command = _comfy_cmd_command(stop_cmd)
        try:
            proc = subprocess.run(
                command, cwd=str(info["comfy_root"] or script.parent),
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (_SUBPROCESS_TIMEOUT_EXPIRED, OSError):
            proc = None
        finally:
            _invalidate_comfyui_preflights(info["url"])

        post_state = _probe_comfyui_state(info["url"])
        online = post_state == "online"
        ok = bool(proc is not None and proc.returncode == 0 and post_state == "offline")
        message = "本机 ComfyUI 已停止" if ok else "本机 ComfyUI 停止失败"
        if not ok:
            if proc is None:
                message = "本机 ComfyUI 停止超时或失败"
            elif proc.returncode == 0:
                message = f"{message}（停止后状态探测为 {post_state}）"
            elif detail := _comfy_proc_error_detail(proc):
                message = f"{message}：{detail}"
        return {"ok": ok, "online": online, "url": info["url"], "message": message}


def _check_project_delete_conflict(plugin_id: str) -> None:
    # Call with registry.lock held.
    if plugin_id in _deleting_plugins:
        raise HTTPException(409, "该工坊正在删除项目，请稍候")


@router.delete("/{plugin_id}")
def unmount(plugin_id: str):
    with registry.lock:
        _check_project_delete_conflict(plugin_id)
        if runs.active(plugin_id):
            raise HTTPException(409, "请先等待或取消该插件的任务")
        checked(registry.unmount_plugin, plugin_id)
        invalidate_plugin_caches(plugin_id, include_preflight=True)
    return {"ok": True}


@router.put("/{plugin_id}/bindings")
def bindings(plugin_id: str, request: Bindings):
    with registry.lock:
        _check_project_delete_conflict(plugin_id)
        if runs.active(plugin_id):
            raise HTTPException(409, "请先等待或取消该插件的任务")
        plugin = checked(registry.update_plugin_bindings, plugin_id, request)
        invalidate_plugin_caches(plugin_id, include_preflight=True)
        return plugin


@router.get("/{plugin_id}/guide")
def guide(plugin_id: str):
    plugin = checked(registry.get, plugin_id, True)
    return {
        "plugin_id": plugin_id,
        "name": plugin.manifest.name,
        "guide_steps": plugin.manifest.guide_steps,
        "stages": [{"id": stage.id, "title": stage.title, "guide_steps": stage.guide_steps}
                   for stage in plugin.manifest.stages],
        "markdown": checked(read_guide_doc, plugin),
    }


@router.get("/{plugin_id}/preflight")
def preflight(plugin_id: str, refresh: bool = True):
    if refresh:
        cached_preflight.invalidate(plugin_id)
    return checked(preflight_data, checked(registry.get, plugin_id))


@router.get("/{plugin_id}/capabilities")
def capabilities(plugin_id: str):
    return checked(capabilities_data, checked(registry.get, plugin_id, True))


def _enrich_projects_payload(plugin: Mounted, payload: dict) -> dict:
    if not isinstance(payload, dict) or not isinstance(payload.get("projects"), list):
        return payload

    stages = plugin.manifest.stages
    stages_by_id = {stage.id: (stage, index) for index, stage in enumerate(stages, start=1)}

    def _studio_media_url(*candidates: object) -> str | None:
        for candidate in candidates:
            if isinstance(candidate, str) and candidate.startswith("/studio-plugins/"):
                return candidate
        return None

    enriched_projects = []
    for item in payload["projects"]:
        if not isinstance(item, dict):
            enriched_projects.append(item)
            continue

        raw_total = item.get("stages_total")
        stages_total = len(stages)
        if isinstance(raw_total, int) and not isinstance(raw_total, bool) and raw_total > 0:
            stages_total = raw_total

        current_stage = item.get("current_stage")
        match = stages_by_id.get(current_stage) if isinstance(current_stage, str) else None
        current_stage_title = ""
        current_stage_order = 0
        if match is not None:
            stage, current_stage_order = match
            current_stage_title = stage.title
            order = stage.order
            if isinstance(order, int) and not isinstance(order, bool) and order > 0:
                current_stage_order = order

        enriched_projects.append({
            **item,
            "stages_total": stages_total,
            "current_stage_title": current_stage_title,
            "current_stage_order": current_stage_order,
            "cover_url": _studio_media_url(
                item.get("cover_url"), item.get("thumbnail_path"), item.get("thumbnail"), item.get("cover_path")
            ),
            "preview_audio": _studio_media_url(
                item.get("preview_audio"), item.get("master_mp3"), item.get("master_flac")
            ),
            "status_label": "已交付" if item.get("has_master") is True else (current_stage_title or "创作中"),
        })

    return {**payload, "projects": enriched_projects}


@router.get("/{plugin_id}/projects")
def projects(plugin_id: str, refresh: bool = False):
    plugin = checked(registry.get, plugin_id, True)
    if refresh:
        cached_projects.invalidate(plugin_id)
    payload = checked(cached_projects.get_or_load, plugin_id, plugin.model_dump_json(), checked(compute_url, plugin))
    return _enrich_projects_payload(plugin, payload)


@router.delete("/{plugin_id}/projects/{project_id}")
def delete_project(plugin_id: str, project_id: str):
    with registry.lock:
        plugin = checked(registry.get, plugin_id)
        _check_project_delete_conflict(plugin_id)
        if _preparing_runs.get(plugin_id) or runs.active_run(plugin_id) is not None:
            raise HTTPException(409, "该工坊当前有任务正在运行，请先停止或等待完成后再删除项目")
        _deleting_plugins.add(plugin_id)
    try:
        return _delete_project(plugin, project_id)
    finally:
        with registry.lock:
            _deleting_plugins.remove(plugin_id)


def _delete_project(plugin: Mounted, project_id: str):
    pid = checked(project_key, project_id)
    url = checked(compute_url, plugin)
    pf = checked(preflight_data, plugin, url=url)
    roots = media_roots(plugin, pf)
    unc_prefixes = ("\\\\", "//")
    plugin_dir = plugin.plugin_dir.resolve()
    forbidden_roots: set[Path] = {plugin_dir}
    candidates: list[Path] = []

    try:
        project_data = query(plugin, "manifest", project_args(pid), url=url).get("project", {})
    except Exception:
        project_data = {}
    if isinstance(project_data, dict):
        project_dir = project_data.get("project_dir")
        if isinstance(project_dir, str) and project_dir.strip() and not project_dir.startswith(unc_prefixes):
            project_path = Path(project_dir)
            if project_path.is_absolute():
                candidates.append(project_path)

    for key in ("workspace_dir", "output_root", "legacy_workspace_dir"):
        root_dir = pf.get(key)
        if isinstance(root_dir, str) and root_dir.strip() and not root_dir.startswith(unc_prefixes):
            root_path = Path(root_dir)
            forbidden_roots.add(root_path.resolve())
            candidates.append(root_path / pid)

    targets: list[Path] = []
    for candidate in candidates:
        if candidate.is_symlink():
            raise HTTPException(400, "拒绝删除符号链接目录")
        if not candidate.exists() or not candidate.is_dir():
            continue
        resolved = candidate.resolve()
        if (
            str(resolved).startswith(unc_prefixes)
            or not any(resolved != root and resolved.is_relative_to(root) for root in roots)
            or resolved == plugin_dir or resolved.is_relative_to(plugin_dir)
            or plugin_dir.is_relative_to(resolved)
            or resolved in forbidden_roots
            or resolved.name.lower() != pid.lower()
        ):
            continue
        if resolved not in targets:
            targets.append(resolved)

    if not targets:
        raise HTTPException(404, f"找不到可删除的项目目录：{pid}")

    deleted_count = 0
    try:
        for target in targets:
            shutil.rmtree(target)
            deleted_count += 1
    except OSError as exc:
        raise HTTPException(500, f"删除项目目录失败：{exc}") from None
    finally:
        # Even the first removal attempt may have changed files before failing.
        invalidate_plugin_caches(plugin.manifest.id)
    return {"ok": True, "project_id": pid, "deleted_count": deleted_count}


@router.post("/{plugin_id}/validate")
def validate(plugin_id: str, request: ProjectRequest):
    return checked(query, checked(registry.get, plugin_id), "validate", checked(project_args, request.project))


@router.get("/{plugin_id}/manifest")
def manifest(plugin_id: str, project: str = Query(max_length=160), stage: str = Query("", max_length=80), refresh: bool = False):
    plugin = checked(registry.get, plugin_id, True)
    checked(stage_info, plugin, stage)
    args = checked(project_args, project, stage)
    if refresh:
        cached_manifest.invalidate_target(plugin_id, args[1], stage)
    return checked(cached_manifest.get_or_load, plugin_id, plugin.model_dump_json(), checked(compute_url, plugin), args[1], stage)


@router.get("/{plugin_id}/media")
def media(plugin_id: str, path: str = Query(max_length=2048), v: str | None = None):
    plugin = checked(registry.get, plugin_id)
    return checked(media_response, plugin, media_roots(plugin, checked(preflight_data, plugin)), path, cache_inline=bool(v))


def _upload_filename(filename: str, kind: str) -> str:
    segment = filename.replace("\\", "/").rsplit("/", 1)[-1]
    clean_name = "".join(char for char in segment if char.isalnum() or char in " _-.").rstrip(" .")
    stem, dot, extension = clean_name.rpartition(".")
    suffix = dot + extension
    if suffix.lower() not in UPLOAD_ALLOWED_SUFFIXES[kind]:
        allowed = "、".join(sorted(UPLOAD_ALLOWED_SUFFIXES[kind]))
        raise HTTPException(400, f"不支持此上传文件格式，允许的扩展名为 {allowed}")

    stem = stem.rstrip(" .")
    if re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[1-9¹²³]", stem.partition(".")[0].rstrip().upper()):
        stem = "_" + stem
    stem = stem[:120 - len(suffix)]
    if os.name != "nt":
        # Leave room for the extension on filesystems with a 255-byte filename limit.
        stem = stem.encode("utf-8")[:255 - len(suffix)].decode("utf-8", errors="ignore")
    return (stem.rstrip(" .") or "upload") + suffix


def _existing_plugin_base(
    value: object, roots: tuple[Path, ...], *, project: str = "", absolute: bool = False,
) -> tuple[Path | None, bool]:
    if not isinstance(value, str) or not value:
        return None, False
    if value.replace("\\", "/").startswith("//"):
        return None, True
    try:
        path = Path(value)
        if absolute and not path.is_absolute():
            return None, False
        directory = path.resolve()
        if project:
            directory = (directory / project).resolve()
        if str(directory).startswith(("\\\\", "//")) or not any(
            directory.is_relative_to(root) for root in roots
        ):
            return None, True
        if directory.is_dir():
            return directory, False
    except (OSError, ValueError, RuntimeError):
        pass
    return None, False


def _resolve_plugin_target_dir(
    plugin: Mounted, url: str, pf: dict, roots: tuple[Path, ...], project_id: str,
) -> tuple[Path | None, bool, str | None]:
    """Resolve the primary directory; the manifest output hint is still untrusted."""
    output_hint = None
    keys = ("workspace_dir", "output_root")
    outside_roots = False
    if project_id:
        try:
            project_data = query(plugin, "manifest", project_args(project_id), url=url).get("project", {})
        except Exception:
            # Adapters without a usable manifest can still provide a preflight workspace.
            project_data = {}
        if isinstance(project_data, dict):
            output = project_data.get("output_dir")
            if isinstance(output, str):
                output_hint = output
            base_dir, outside_roots = _existing_plugin_base(project_data.get("project_dir"), roots, absolute=True)
            if base_dir is not None:
                return base_dir, False, output_hint
        keys += ("legacy_workspace_dir",)

    for key in keys:
        base_dir, outside = _existing_plugin_base(pf.get(key), roots, project=project_id)
        if base_dir is not None:
            return base_dir, False, output_hint
        outside_roots = outside_roots or outside
    return None, outside_roots, output_hint


def _upload_directory(plugin: Mounted, project: str) -> tuple[tuple[Path, ...], Path]:
    pid = checked(project_key, project) if project else ""
    url = checked(compute_url, plugin)
    pf = checked(preflight_data, plugin, url=url)
    roots = media_roots(plugin, pf)
    base_dir, _, _ = _resolve_plugin_target_dir(plugin, url, pf, roots, pid)
    if base_dir is None:
        if pid:
            raise HTTPException(400, "找不到对应的项目目录，无法保存上传文件")
        raise HTTPException(400, "插件未提供可写入的工作目录")

    upload_dir = (base_dir / "uploads").resolve()
    if upload_dir == base_dir or not upload_dir.is_relative_to(base_dir) or not any(
        upload_dir.is_relative_to(root) for root in roots
    ):
        raise HTTPException(400, "上传目录超出插件允许范围")
    upload_dir.mkdir(parents=True, exist_ok=True)
    return roots, upload_dir


def _open_local_directory(target: Path) -> None:
    if sys.platform == "win32":
        command = "explorer.exe"
    elif sys.platform == "darwin":
        command = "open"
    else:
        command = "xdg-open"
    subprocess.Popen([command, str(target)], close_fds=True)


@router.post("/{plugin_id}/open-folder")
def open_folder(plugin_id: str, request: OpenFolderRequest):
    plugin = checked(registry.get, plugin_id, True)
    url = checked(compute_url, plugin)
    pf = checked(preflight_data, plugin, url=url)
    roots = media_roots(plugin, pf)
    project_id = checked(project_key, request.project) if request.project else ""

    subdir = request.subdir.strip()
    parts = re.split(r"[/\\]", subdir) if subdir else []
    if (
        len(parts) > 3
        or any(part.rstrip(" ") in ("", ".", "..") or ":" in part for part in parts)
        or re.search(r"[\x00-\x1f\x7f-\x9f]", request.subdir)
    ):
        raise HTTPException(400, "子目录路径无效")

    missing_detail = f"目录尚未生成：{subdir}" if subdir else "目录尚未生成"
    base_dir, outside_roots, output_hint = _resolve_plugin_target_dir(plugin, url, pf, roots, project_id)
    if outside_roots:
        raise HTTPException(400, "目录超出插件允许范围")
    if base_dir is None:
        raise HTTPException(404, missing_detail)

    def checked_subdir(directory: Path) -> Path:
        try:
            candidate = (directory / Path(*parts)).resolve()
        except (OSError, ValueError, RuntimeError):
            raise HTTPException(400, "子目录路径无效") from None
        if candidate == directory or not candidate.is_relative_to(directory) or not any(
            candidate.is_relative_to(root) for root in roots
        ):
            raise HTTPException(400, "目录超出插件允许范围")
        return candidate

    target = checked_subdir(base_dir) if parts else base_dir
    if parts and not target.is_dir():
        output_dir, outside = _existing_plugin_base(output_hint, roots, absolute=True)
        if outside:
            raise HTTPException(400, "目录超出插件允许范围")
        if output_dir is not None:
            candidate = checked_subdir(output_dir)
            if candidate.is_dir():
                target = candidate
    if not target.is_dir():
        raise HTTPException(404, missing_detail)

    try:
        _open_local_directory(target)
    except OSError:
        raise HTTPException(500, "无法打开本地目录") from None
    return {"ok": True, "opened": True, "folder_name": target.name}


_upload_dest_lock = threading.Lock()


@router.post("/{plugin_id}/uploads", response_model=StudioUploadResponse)
async def upload(
    plugin_id: str,
    file: UploadFile = File(...),
    project: str = Form(""),
    kind: Literal["audio", "image", "video"] = Form("audio"),
    overwrite: bool = Form(False),
) -> StudioUploadResponse:
    temporary = None

    def open_temporary():
        nonlocal temporary
        temporary = tempfile.NamedTemporaryFile(dir=upload_dir, delete=False, suffix=".tmp")

    def commit_upload(name: str, destination: Path) -> tuple[str, Path]:
        with _upload_dest_lock:
            if not overwrite and destination.exists():
                original = Path(name)
                suffix = 2
                while True:
                    name = f"{original.stem}_{suffix}{original.suffix}"
                    candidate = upload_dir / name
                    if not candidate.exists():
                        break
                    suffix += 1
                destination = candidate.resolve()
                if destination == upload_dir or not destination.is_relative_to(upload_dir):
                    raise HTTPException(400, "上传文件路径超出插件允许范围")
            os.replace(temporary.name, destination)
        return name, destination

    async def disk_io(operation, *args, **kwargs):
        worker = asyncio.create_task(asyncio.to_thread(operation, *args, **kwargs))
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            # Cleanup must wait for the worker to finish using the temporary file.
            with suppress(Exception):
                await worker
            raise

    try:
        safe_name = _upload_filename(file.filename or "", kind)
        plugin = await asyncio.to_thread(checked, registry.get, plugin_id)
        roots, upload_dir = await asyncio.to_thread(checked, _upload_directory, plugin, project.strip())
        dest = await asyncio.to_thread((upload_dir / safe_name).resolve)
        if dest == upload_dir or not dest.is_relative_to(upload_dir):
            raise HTTPException(400, "上传文件路径超出插件允许范围")

        max_bytes = UPLOAD_MAX_BYTES[kind]
        total_bytes = 0
        try:
            await disk_io(open_temporary)
            while chunk := await file.read(min(1024 * 1024, max_bytes - total_bytes + 1)):
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    megabytes, remainder = divmod(max_bytes, 1024 * 1024)
                    limit = f"{max_bytes} 字节" if remainder else f"{megabytes} MB"
                    raise HTTPException(400, f"上传文件超过大小限制（上限 {limit}）")
                await disk_io(temporary.write, chunk)
        finally:
            if temporary is not None:
                await disk_io(temporary.close)
        if total_bytes == 0:
            raise HTTPException(400, "上传文件不能为空")
        safe_name, dest = await disk_io(commit_upload, safe_name, dest)
        temporary = None
        return StudioUploadResponse(
            name=safe_name,
            relative_path=f"uploads/{safe_name}",
            url=await asyncio.to_thread(media_url, plugin, roots, str(dest)),
            kind=kind,
            size_bytes=total_bytes,
        )
    except (OSError, RuntimeError):
        raise HTTPException(500, "保存上传文件失败") from None
    finally:
        if temporary is not None:
            with suppress(OSError):
                await disk_io(Path(temporary.name).unlink, missing_ok=True)
        with suppress(Exception):
            await file.close()


def get_export(plugin, project, item, kind, *, url, manifests):
    roots = media_roots(plugin, preflight_data(plugin, url=url))
    key = (plugin.manifest.id, project_key(project))
    if key not in manifests:
        manifests[key] = query(plugin, "manifest", project_args(project), url=url)
    data = manifests[key]
    surfaces = data.get("surfaces") if isinstance(data, dict) else None
    shelf = surfaces.get("artifact_shelf") if isinstance(surfaces, dict) else None
    exported = shelf.get("exports") if isinstance(shelf, dict) else None
    if not isinstance(exported, list):
        raise ValueError("素材引用已不可用")
    matches = [row for row in exported if isinstance(row, dict) and row.get("id") == item and row.get("kind") == kind]
    if len(matches) != 1 or not isinstance(matches[0].get("path"), str):
        raise ValueError("素材引用已不可用")
    return str(media_path(plugin, roots, matches[0]["path"]))


def resolve_references(value, snapshots, manifests=None):
    if manifests is None:
        manifests = {}
    if isinstance(value, list):
        return [resolve_references(item, snapshots, manifests) for item in value]
    if isinstance(value, dict):
        if set(value) == {"artifact_ref"}:
            ref = value["artifact_ref"]
            if not isinstance(ref, dict) or set(ref) != {"plugin_id", "project_id", "id", "kind"} or not all(
                isinstance(item, str) for item in ref.values()
            ) or ref["kind"] not in ("image", "audio", "video"):
                raise ValueError("素材引用无效")
            ident = ref["plugin_id"]
            if ident not in snapshots:
                plugin = registry.get(ident)
                snapshots[ident] = (plugin, compute_url(plugin))
            plugin, url = snapshots[ident]
            return get_export(plugin, ref["project_id"], ref["id"], ref["kind"], url=url, manifests=manifests)
        return {key: resolve_references(item, snapshots, manifests) for key, item in value.items()}
    return value


def collect_shelf_exports(plugin):
    rows = []
    try:
        plugin_id = plugin.manifest.id
        snapshot = plugin.model_dump_json()
        url = compute_url(plugin)
        roots = media_roots(plugin, preflight_data(plugin, url=url))
        projects_data = cached_projects.get_or_load(plugin_id, snapshot, url).get("projects")
    except (ValueError, OSError):
        return rows, False
    if not isinstance(projects_data, list):
        return rows, False
    # Plugins load in parallel; don't fan out another set of subprocesses per project.
    complete = True
    for project in projects_data:
        if not isinstance(project, dict):
            continue
        project_id = project.get("id") or project.get("project_id")
        if not isinstance(project_id, str):
            continue
        try:
            data = cached_manifest.get_or_load(plugin_id, snapshot, url, project_id, "")
            rows.extend(shelf.exports(plugin, roots, project_id, data))
        except (ValueError, OSError):
            complete = False
    return rows, complete


def shelf_items(kind, refresh):
    with registry.lock:
        plugins = registry.list_plugins()
        if refresh:
            for plugin in plugins:
                invalidate_plugin_caches(plugin.manifest.id)
        snapshots = [(plugin, artifact_cache.version(plugin.manifest.id)) for plugin in plugins]

    def load_items(snapshot):
        plugin, version = snapshot
        plugin_id = plugin.manifest.id
        items = artifact_cache.get_or_load(plugin_id, version, lambda: collect_shelf_exports(plugin))
        if items is None:
            # A mutation raced the load. Retry once with the current registration.
            with registry.lock:
                try:
                    plugin = registry.get(plugin_id)
                except KeyError:
                    return []
                version = artifact_cache.version(plugin_id)
            items = artifact_cache.get_or_load(plugin_id, version, lambda: collect_shelf_exports(plugin))
        return items or []

    if len(snapshots) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(snapshots))) as executor:
            results = list(executor.map(load_items, snapshots))
    else:
        results = [load_items(snapshot) for snapshot in snapshots]
    return [row for items in results for row in items if not kind or row["kind"] == kind]


@router.get("/artifact-shelf")
def artifact_shelf(kind: Literal["image", "audio", "video"] | None = None, refresh: bool = False):
    return {"items": checked(shelf_items, kind, refresh)}


def _validate_raw_params(params: dict, *, limit: int, max_depth: int = 32) -> None:
    def check_depth(value, depth):
        if isinstance(value, dict):
            children = value.values()
        elif isinstance(value, (list, tuple)):
            children = value
        else:
            return
        if depth > max_depth:
            raise ValueError("操作参数嵌套层级过深")
        for child in children:
            check_depth(child, depth + 1)

    check_depth(params, 1)
    if len(json.dumps(params, ensure_ascii=False, allow_nan=False).encode("utf-8")) > limit:
        raise ValueError("操作参数超过适配器允许大小")


def start_run(plugin_id, request):
    with registry.lock:
        plugin = registry.get(plugin_id, True)
        _check_project_delete_conflict(plugin_id)
        if runs.active(plugin_id):
            raise ValueError("该插件已有任务正在运行")
        _preparing_runs[plugin_id] = _preparing_runs.get(plugin_id, 0) + 1
    try:
        return _prepare_and_start_run(plugin, request)
    finally:
        with registry.lock:
            count = _preparing_runs[plugin_id] - 1
            if count:
                _preparing_runs[plugin_id] = count
            else:
                del _preparing_runs[plugin_id]


_COMFY_GPU_ACTIONS = frozenset({
    "generate_storyboard", "generate_images", "repair_image_zit",
    "audition_voices", "synth_audio", "render_videos",
    "render_music_and_cover", "swap_voice", "generate_abc",
})


def _requires_comfy_gpu(action: str, params: dict) -> bool:
    params = params or {}
    return action in _COMFY_GPU_ACTIONS or (
        action == "finish_master"
        and str(params.get("upscale_preset") or "").strip().lower() != "none"
        and str(params.get("finish_mode") or "").strip().lower() != "direct_master"
    )


def _prepare_and_start_run(plugin: Mounted, request: RunRequest):
    plugin_id = plugin.manifest.id
    url = compute_url(plugin)
    snapshots = {plugin_id: (plugin, url)}
    if request.action in {"start_comfyui", "stop_comfyui"}:
        host = urlsplit(url).hostname
        if not request.confirm_comfy_control or host not in (None, "localhost", "127.0.0.1", "::1"):
            raise ValueError("只有显式确认时可以启停本机 ComfyUI")
    elif not request.project and request.action != "create_project" and plugin.manifest.layout_mode != "workbench":
        raise ValueError("请先选择插件项目")
    data = capabilities_data(plugin, url=url)
    actions = {item.get("id") for item in data.get("actions", []) if isinstance(item, dict)}
    actions.update(action for stage in plugin.manifest.stages for action in stage.primary_actions)
    if request.action not in actions:
        raise ValueError("插件未声明此操作")
    args = project_args(request.project) if request.project else []
    limit = 524288 if request.action == "save_document" else 16000
    _validate_raw_params(request.params, limit=limit)
    params = json.dumps(
        resolve_references(request.params, snapshots), ensure_ascii=False, allow_nan=False,
    ).encode("utf-8")
    if len(params) > limit:
        raise ValueError("操作参数超过适配器允许大小")

    needs_gpu = _requires_comfy_gpu(request.action, request.params)
    action_states = data.get("action_states")
    state = action_states.get(request.action) if isinstance(action_states, dict) else None
    if not isinstance(state, dict) and request.project and needs_gpu:
        manifest_data = None
        with suppress(Exception):
            manifest_data = cached_manifest.get_or_load(plugin_id, plugin.model_dump_json(), url, request.project, "")
        if isinstance(manifest_data, dict):
            action_states = manifest_data.get("action_states")
            state = action_states.get(request.action) if isinstance(action_states, dict) else None
    if isinstance(state, dict) and state.get("enabled") is False:
        raise ValueError(str(state.get("reason") or "当前操作前置条件未就绪"))

    if needs_gpu and any(
        profile.connection_kind == "comfyui" for profile in plugin.manifest.compute_profiles
    ):
        if _probe_comfyui_state(url) != "online":
            raise ValueError("ComfyUI 服务未在线，请先启动后再执行生成任务")

    roots = media_roots(plugin, preflight_data(plugin, url=url))

    # Administrative actions are not production gates.
    measured = request.action not in {"start_comfyui", "stop_comfyui", "save_document", "create_project"}

    def on_complete(ident: str) -> None:
        clock.stop()
        if request.action in {"start_comfyui", "stop_comfyui"}:
            _invalidate_comfyui_preflights(url or _DEFAULT_COMFYUI_URL, exclude_plugin_id=ident)
            invalidate_plugin_caches(ident, include_preflight=True)
        else:
            invalidate_plugin_caches(ident, include_preflight=False)

    with registry.lock:
        for ident, (snapshot, snapshot_url) in snapshots.items():
            # Match the preparation view: live target manifest, mounted snapshots for references.
            current = registry.get(ident, with_current_guides=(ident == plugin_id))
            if current != snapshot or compute_url(current) != snapshot_url:
                raise ValueError("准备期间插件配置或连接已变化，请重新发起操作")
        if runs.active(plugin_id):
            raise ValueError("该插件已有任务正在运行")
        clock = _RunClock()
        task = runs.start(plugin, args, url, lambda event: public_payload(event, plugin, roots),
                          action=request.action, params=params, on_complete=on_complete)
        if measured and isinstance(task, runner.AdapterRun):
            _studio_samples.track(task, clock)
    return {"run_id": task.id}


@router.post("/{plugin_id}/runs", status_code=202)
def run(plugin_id: str, request: RunRequest):
    return checked(start_run, plugin_id, request)


@router.get("/{plugin_id}/runs/active")
def active_run(plugin_id: str):
    checked(registry.get, plugin_id)
    task = runs.active_run(plugin_id)
    return {"active": task is not None, "run_id": task.id if task is not None else None}


@router.get("/{plugin_id}/runs/{run_id}/events")
def events(plugin_id: str, run_id: str, last_id: Annotated[str, Header(alias="Last-Event-ID")] = ""):
    task = checked(runs.get, plugin_id, run_id)
    cursor = int(last_id) if last_id.isascii() and last_id.isdigit() and len(last_id) < 12 else 0
    return StreamingResponse(task.astream(cursor), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.post("/{plugin_id}/runs/{run_id}/cancel")
def cancel(plugin_id: str, run_id: str):
    task = checked(runs.get, plugin_id, run_id)
    checked(task.cancel)
    return {"ok": True}


_THINK_BLOCK_RE = re.compile(r"<think(?:ing)?>[\s\S]*?</think(?:ing)?>", re.IGNORECASE)
_FENCED_BLOCK_RE = re.compile(r"```(?:jsonc?|JSONC?)?[ \t]*\r?\n?([\s\S]*?)```", re.IGNORECASE)


def _strip_trailing_json_commas(text: str) -> str:
    """Remove trailing commas before `}` or `]` outside JSON string literals."""
    out: list[str] = []
    in_string = False
    escaped = False
    i = 0
    length = len(text)
    while i < length:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == ",":
            j = i + 1
            while j < length and text[j] in " \t\r\n":
                j += 1
            if j < length and text[j] in "}]":
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _try_parse_json_object(candidate: str) -> str | None:
    cleaned = candidate.strip()
    if not cleaned:
        return None
    for variant in (cleaned, _strip_trailing_json_commas(cleaned)):
        try:
            parsed = json.loads(variant)
        except Exception:
            continue
        if isinstance(parsed, dict):
            return json.dumps(parsed, ensure_ascii=False, indent=2)
    return None


def _extract_json_object_text(raw: str) -> str | None:
    """Extract a valid JSON object from noisy LLM output without unwrapping top-level JSON arrays."""
    stripped = _THINK_BLOCK_RE.sub("", raw.lstrip("\ufeff")).strip()
    if not stripped:
        return None
    try:
        direct = json.loads(stripped)
        if isinstance(direct, dict):
            return stripped
        # Preserve top-level arrays/primitives as invalid object replies.
        return None
    except Exception:
        pass
    repaired_direct = _try_parse_json_object(stripped)
    if repaired_direct is not None:
        return repaired_direct

    best: str | None = None
    for match in _FENCED_BLOCK_RE.finditer(stripped):
        candidate = _try_parse_json_object(match.group(1))
        if candidate is not None and (best is None or len(candidate) > len(best)):
            best = candidate
    if best is not None:
        return best

    if stripped.startswith("["):
        return None

    # Scan balanced top-level `{ ... }` spans outside strings and pick the largest valid JSON object.
    in_string = False
    escaped = False
    depth = 0
    start = -1
    for idx, ch in enumerate(stripped):
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
            continue
        if ch == "{":
            if depth == 0:
                start = idx
            depth += 1
        elif ch == "}" and depth > 0:
            depth -= 1
            if depth == 0 and start >= 0:
                candidate = _try_parse_json_object(stripped[start:idx + 1])
                if candidate is not None and (best is None or len(candidate) > len(best)):
                    best = candidate
                start = -1
    return best


_VOICE_NEGATION_RE = re.compile(r"(?:非|不要|不带|无|避免|切忌)[^，,。；;\s]{1,10}(?:腔|音|声|感)")
_VOICE_CUE_RE = re.compile(
    r"叹气|轻叹|叹息|气声|喘息|抽泣|哽咽|咳嗽|清嗓|哼声|大笑|轻笑|"
    r"\b(?:sigh|gasp|breathy|pant|sob|cough|laugh)(?:ing|s)?\b",
    re.IGNORECASE,
)
_VOICE_SAMPLE_FIELDS = ("sample_text", "audition_text", "audition_sentence", "reference_text", "sample", "test_text")
_MALE_VOICE_HINT = re.compile(r"男|大叔|少年|老翁|(?<![a-z])male(?![a-z])", re.IGNORECASE)
_MALE_AUDITION_SAMPLE = "夜风拂过石阶与长廊，远处灯火明灭不定，今天我们放慢脚步，把这段尘封的往事从头细细讲给你听。"
_DEFAULT_AUDITION_SAMPLE = "冬夜微风轻轻拂过庭院，灯火在窗前静静摇曳，今天我们不急不缓，把这段故事从头慢慢讲给你听。"


def _sanitize_prosody_instruct(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = re.sub(r'“[^”]*”|"[^"]*"|「[^」]*」|『[^』]*』', "", value)
    characters: list[str] = []
    openings: list[tuple[str, int]] = []
    closing = {")": "(", "）": "（"}
    for char in text:
        if char in "(（":
            openings.append((char, len(characters)))
        elif char in closing:
            if openings and openings[-1][0] == closing[char]:
                _, start = openings.pop()
                del characters[start:]
        else:
            characters.append(char)

    text = "".join(characters)
    text = re.sub(r"(?:(?:微停|停顿|各停|停)\s*)?\d+(?:\.\d+)?\s*秒", "", text)
    text = re.sub(r"(?:将|把)?[^，,。；;]{0,12}(?:读准|读成|咬字为|重读去声|点题)[^，,。；;]*", "", text)
    text = " ".join(text.split())
    text = re.sub(r"\s*([，,。；;、：:！？!?])(?:\s*[，,。；;、：:！？!?])*\s*", r"\1", text)
    edge_punctuation = " ，,。．.；;、：:！？!?…—–-\"“”「」『』"
    text = text.strip(edge_punctuation)
    if len(text) > 28:
        prefix = text[:28]
        boundary = max(prefix.rfind(mark) for mark in "，。；、：！？")
        text = (prefix[:boundary] if boundary > 0 else prefix).rstrip(edge_punctuation)
    return text if sum(char.isalpha() for char in text) >= 2 else ""


def _is_storyboard_image_asset(asset) -> bool:
    return isinstance(asset, dict) and str(asset.get("category") or "").strip().lower() == "storyboard"


def _sanitize_compiled_project_json(data: dict) -> dict:
    sanitized, _ = _sanitize_compiled_project_json_with_warnings(data)
    return sanitized


def _sanitize_compiled_project_json_with_warnings(data: dict) -> tuple[dict, list[str]]:
    import logging

    sanitized = copy.deepcopy(data)
    warnings: list[str] = []
    pid = str(sanitized.get("project_id") or sanitized.get("title") or "H3_Project").strip() or "H3_Project"
    storyboard_sheets: set[str] = set()
    image_assets = sanitized.get("image_assets")
    if isinstance(image_assets, list):
        for img in image_assets:
            if not isinstance(img, dict):
                continue
            if not (isinstance(img.get("save_as"), str) and img["save_as"].strip()):
                img_id = str(img.get("id") or "").strip()
                if img_id:
                    if Path(img_id).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                        img["save_as"] = img_id
                    else:
                        img["save_as"] = f"{img_id}.png"
            if _is_storyboard_image_asset(img):
                for field in ("id", "save_as"):
                    name = str(img.get(field) or "").strip().replace("\\", "/").lower()
                    if name:
                        storyboard_sheets.update((name, Path(name).name))

    storyboard_prefixes = ("storyboard_grid", "storyboard_page", "storyboard_sheet")
    prompt_fields = (
        "integrated_multimodal_description", "overall_soundscape", "detailed_description",
        "non_diegetic_music", "subject_definitions", "retention_analysis",
    )
    sequences = sanitized.get("sequences")
    if isinstance(sequences, list):
        for sequence in sequences:
            if not isinstance(sequence, dict):
                continue
            segments = sequence.get("segments")
            for entry in (sequence, *(segments if isinstance(segments, list) else ())):
                if not isinstance(entry, dict):
                    continue
                images = entry.get("images")
                if isinstance(images, list):
                    kept_images = []
                    removed_sheets = []
                    for ref in images:
                        name = str(ref).strip().replace("\\", "/").lower()
                        filename = Path(name).name
                        if name in storyboard_sheets or filename in storyboard_sheets or filename.startswith(storyboard_prefixes):
                            removed_sheets.append(str(ref))
                        else:
                            kept_images.append(ref)
                    if removed_sheets:
                        entry["images"] = kept_images
                        warning = "0K-6：已从 H3 图片参考移除整页故事板：" + "、".join(removed_sheets)
                        warnings.append(warning)
                        logging.getLogger(__name__).warning("%s", warning)
                prompts = [
                    prompt for prompt in (entry.get("prompt"), entry.get("h3_prompt"))
                    if isinstance(prompt, dict)
                ]
                if any(field in entry for field in prompt_fields) or (entry is not sequence and not prompts):
                    prompts.append(entry)
                for prompt in prompts:
                    prompt["non_diegetic_music"] = "N/A"

                for field in ("narration", "dialogue_tts"):
                    lines = entry.get(field)
                    for line in lines if isinstance(lines, list) else [lines]:
                        if isinstance(line, dict):
                            for key in ("prosody_instruct", "style_prompt", "emotion_description"):
                                if key in line:
                                    line[key] = _sanitize_prosody_instruct(line[key])

    voice_assets = sanitized.get("voice_assets")
    if isinstance(voice_assets, list):
        for item in voice_assets:
            if not isinstance(item, dict):
                continue
            if not (isinstance(item.get("save_as"), str) and item["save_as"].strip()):
                vid = str(item.get("id") or "").strip()
                if vid:
                    item["save_as"] = f"Voice_{pid}_{vid}.wav"
            for key in ("instruct", "voice_design_prompt", "voice_prompt", "voice_description"):
                value = item.get(key)
                if isinstance(value, str):
                    value = _VOICE_NEGATION_RE.sub("", value)
                    value = _VOICE_CUE_RE.sub("", value)
                    value = re.sub(r"\s+", " ", value)
                    value = re.sub(r"([，,；;、])(?: *[，,；;、])+", r"\1", value)
                    value = re.sub(r"[，,；;、] *。", "。", value)
                    item[key] = value.strip("，,；;、 ")
            if not item.get("reuse_from") and not any(
                isinstance(item.get(key), str) and item[key].strip() for key in _VOICE_SAMPLE_FIELDS
            ):
                male = any(_MALE_VOICE_HINT.search(str(item.get(key) or "")) for key in ("instruct", "role", "id"))
                item["sample_text"] = _MALE_AUDITION_SAMPLE if male else _DEFAULT_AUDITION_SAMPLE
    return sanitized, warnings


def _extract_assistance_json(result) -> str | None:
    raw_text = result.get("text") if isinstance(result, dict) else getattr(result, "text", None)
    return _extract_json_object_text(raw_text) if isinstance(raw_text, str) else None


def _validate_compiled_json(plugin, payload_text: str) -> dict | None:
    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_json = Path(tmp_dir) / "project.json"
            tmp_json.write_text(payload_text, encoding="utf-8")
            report = query(plugin, "validate", ["--project", str(tmp_json)])
            return report if isinstance(report, dict) else None
    except Exception:
        return None


def _compiled_validation_status(report: dict | None) -> tuple[bool, list[str]]:
    if isinstance(report, dict) and report.get("passed") is True:
        return True, []
    errors = report.get("errors") if isinstance(report, dict) else None
    messages = [
        str(error.get("message") or error).strip() if isinstance(error, dict) else str(error).strip()
        for error in (errors if isinstance(errors, list) else [errors])
        if error is not None
    ]
    return False, [message for message in messages if message] or ["校验未能执行或返回异常"]


def _repair_compiled_project_json(plugin, compiled_json: str, selection: TextSelection) -> str:
    payload, _, _ = _repair_compiled_project_json_with_status(plugin, compiled_json, selection)
    return payload


def _repair_compiled_project_json_with_status(
    plugin, compiled_json: str, selection: TextSelection, *, sanitize_warnings: list[str] | None = None,
) -> tuple[str, bool, list[str]]:
    report = _validate_compiled_json(plugin, compiled_json)
    passed, validation_errors = _compiled_validation_status(report)
    original = compiled_json, passed, validation_errors
    if not isinstance(report, dict) or report.get("passed") is not False:
        return original
    errors = report.get("errors")
    if not isinstance(errors, list) or not errors:
        return original

    original_data = json.loads(compiled_json)
    error_lines = "\n".join(f"- {message}" for message in validation_errors)
    repair_messages = [
        {"role": "system", "content": (
            "仅修复列出的校验错误，保留原 JSON 的所有字段、镜头序列及顺序，保持无关内容不变。"
            "只输出一个完整、合法的纯 JSON 对象，严禁附加说明、Markdown 或代码围栏。"
        )},
        {"role": "user", "content": f"校验错误：\n{error_lines}\n\n完整 project.json：\n{compiled_json}"},
    ]
    try:
        repaired_result = _studio_chat(repair_messages, selection, retry=True)
    except Exception:
        return original
    repaired = _extract_assistance_json(repaired_result)
    if repaired is None:
        return original
    try:
        repaired_raw = json.loads(repaired)
    except ValueError:
        return original
    if not isinstance(repaired_raw, dict) or not repaired_raw:
        return original

    if isinstance(original_data, dict):
        for field in ("sequences", "image_assets", "voice_assets"):
            original_entries = original_data.get(field)
            repaired_entries = repaired_raw.get(field)
            if isinstance(original_entries, list) and original_entries and not (
                isinstance(repaired_entries, list) and repaired_entries
            ):
                return original

        original_images = original_data.get("image_assets")
        if isinstance(original_images, list) and original_images:
            repaired_storyboards = [
                asset.get("id") or asset.get("save_as")
                for asset in repaired_raw["image_assets"] if _is_storyboard_image_asset(asset)
            ]
            for asset in original_images:
                if _is_storyboard_image_asset(asset):
                    identifier = asset.get("id") or asset.get("save_as")
                    if identifier not in repaired_storyboards:
                        return original
                    repaired_storyboards.remove(identifier)

    repaired_sanitized, repaired_warnings = _sanitize_compiled_project_json_with_warnings(repaired_raw)
    repaired_text = json.dumps(repaired_sanitized, ensure_ascii=False, indent=2)
    repaired_report = _validate_compiled_json(plugin, repaired_text)
    if isinstance(repaired_report, dict):
        repaired_errors = repaired_report.get("errors")
        if repaired_report.get("passed") is True or (
            repaired_report.get("passed") is False
            and isinstance(repaired_errors, list)
            and len(repaired_errors) < len(errors)
        ):
            if sanitize_warnings is not None:
                sanitize_warnings.extend(repaired_warnings)
            return repaired_text, *_compiled_validation_status(repaired_report)
    return original


def _save_project_document_sync(plugin, project_id, doc_id, content):
    if not isinstance(project_id, str) or not project_id.strip():
        raise ValueError("请先选择插件项目")
    args = project_args(project_id)
    if not isinstance(doc_id, str) or not doc_id.strip() or "\x00" in doc_id:
        raise ValueError("无效的项目文档 ID")
    document_path = Path(doc_id)
    if document_path.anchor or not document_path.parts or ".." in document_path.parts:
        raise ValueError("无效的项目文档 ID")
    if not isinstance(content, str):
        raise ValueError("项目文档内容必须为文本")

    params = json.dumps(
        {"document_id": doc_id, "content": content}, ensure_ascii=False, allow_nan=False,
    ).encode("utf-8")
    if len(params) > 524288:
        raise ValueError("操作参数超过适配器允许大小")

    command = runner.adapter_command(
        plugin, "run", [*args, "--action", "save_document"], compute_url(plugin),
    )
    run = runner.AdapterRun(plugin.manifest.id)
    run.execute(command, runner.process_options(plugin), lambda event: event, params, True)
    final = next((event for _, event in reversed(run.events) if event.get("event") == "result"), None)
    if not final or not final.get("ok"):
        raise ValueError(str((final or {}).get("summary") or "保存项目文档失败"))
    invalidate_plugin_caches(plugin.manifest.id, include_preflight=False)


def assistance(plugin, request):
    role_connection_id = getattr(plugin.bindings, f"{request.role}_connection_id")
    role_model = getattr(plugin.bindings, f"{request.role}_model", "")
    effective_model = request.model.strip() or role_model.strip()
    selection = TextSelection(connection_id=role_connection_id, model=effective_model)
    if not selection.connection_id or request.role not in effective_model_role_ids(plugin.manifest):
        raise ValueError("请先绑定该插件的模型槽位")
    stage = stage_info(plugin, request.stage)
    if stage and stage.model_role != request.role:
        raise ValueError("此阶段未声明所选模型槽位")
    context = [f"工坊：{plugin.manifest.name}"]
    if stage:
        context.append(f"当前阶段：{stage.title}（{stage.stage_group}）")
    manifest_data = {}
    info = {}
    if request.project:
        manifest_data = query(plugin, "manifest", project_args(request.project, request.stage))
        info = manifest_data.get("project", {})
        context.append("当前项目：" + str(info.get("title") or request.project)[:500])
    if request.include_skill and (plugin.plugin_dir / plugin.manifest.adapter.skill_doc).is_file():
        document: Path = relative_file(plugin.plugin_dir, plugin.manifest.adapter.skill_doc, ".md")
        with document.open(encoding="utf-8-sig") as handle:
            excerpt = handle.read(24000).strip()
        if excerpt:
            context.append("插件 SKILL.md 摘要（节选）：\n" + excerpt)
    if request.document_id:
        context.append(f"当前目标文档：{request.document_id}")
    if request.document_content:
        context.append("当前文档内容（节选）：\n" + request.document_content[:16000])
    if request.diagnostics:
        context.append("当前校验错误：\n" + "\n".join(f"- {message}" for message in request.diagnostics))
    document_id = request.document_id.lower()
    compiling_project = document_id == "project.json" and bool(request.compile_context)
    if request.compile_context:
        if not compiling_project:
            raise ValueError("编译上下文仅用于 project.json")
        context.append("编译输入（最新策划文档和原配置）：\n" + request.compile_context)
    non_image_attachments = [item for item in request.attachments if item.kind != "image"]
    image_attachments = [item for item in request.attachments if item.kind == "image"]
    if non_image_attachments:
        formatted = format_attachments_for_prompt(non_image_attachments)
        if formatted:
            context.append(formatted)
    if document_id.endswith(".json"):
        context.append("用户正在编辑 JSON 配置文件，请直接输出完整、合法的纯 JSON 对象，不要附加解释文字")
        if compiling_project:
            context.append(
                "【最高优先级编译模式覆盖】当前正在自动编译 project.json，本规则覆盖上方 SKILL.md 中所有"
                "“输出 Markdown / 闸口汇报 / 分脑交接 / STOP 等待用户确认”等对话指令。"
                "严禁输出任何开场白、解释文字、Markdown 标题、命令行代码块或注释；"
                "请只输出一个从 `{` 开始到 `}` 结束的完整、严格合法的纯 JSON 对象（无尾逗号）。"
                "\n硬性校验规则：voice_assets[] 中除设置 reuse_from 的项外，id、role、save_as、instruct、"
                "sample_text 均必填且非空。instruct 只能包含正向声学描述，严禁非/不要/不带/无/避免/切忌"
                "开头并以腔/音/声/感结尾的否定短语（如无机械播音腔），以及叹气、轻叹、气声、喘息、轻笑"
                "等副语言动作。voice_assets[].sample_text 必须单独撰写为中性的中文试听句，可朗读 6–10 秒"
                "（约 25–42 字），不得照抄开场旁白或台词。"
                "\n每个镜头和片段的 narration.prosody_instruct 和 dialogue_tts.prosody_instruct 只描述语气和节奏，"
                "不超过 24 字，如“语气笃定沉稳、节奏明快、尾音微扬”。"
                "严禁括号 ()（）、拼音注音、引用剧本原句或标注秒数（如 0.25秒）。"
                '\n每个镜头和片段均须设置 non_diegetic_music: "N/A"，画面不得出现任何字幕或叠加文字。'
                "纯旁白镜头须明确要求所有可见角色全程保持嘴唇闭合。"
                "\n【0I-5/0I-6 对白起声零滞后与话后闭唇】dialogue_tts 默认 lead_in_sec 仅 0.4s，严禁在 <d> 前写多步静默前置动作"
                "（如 first...then...、先拿起贴耳听再开口）；须开镜即说并伴随并发手势，或将 lead_in_sec 设为 1.5–2.5s，"
                "并在尾音结束后写明说话人立即闭唇（After the final syllable, closes lips cleanly）。"
                "\n【0J 180° 空间轴线】必须明确每个 scene 锚点的机位朝向；角色背对镜头走出店铺离开时须用反机位外景（朝向巷口），"
                "严禁把远处店铺正门锚点与背对镜头离开写在同一个镜头里或混淆朝向镜头与朝向远处地标。"
                "\n【0K 影视运镜与短剧自动调度】根据剧本题材与情绪，自动决定景别阶梯、前景遮挡/视差、机位高低反差及 H3 短剧调度，无需向用户额外追问。"
                "在动作触发处前置 H3 Motion Type + Amplitude + Speed，逐项写明运镜类型、幅度和速度（如 smoothly dollies in 30 cm at a slow pace、"
                "gentle lateral tracking across half a step at a steady pace、slow crane up by 20 cm），严禁只在末尾追加弱运镜 drifts subtly。"
                "对白场交替使用双人定场、过肩（OTS）、反打中近景及手部/道具大特写插入，避免连续平铺双人镜头。"
                "≥7s 的无台词/反应节拍可用片内 [Shot 2] 切镜，大幅空间转场可用 FL2VA/L2VA。"
                "单镜头严禁 dolly zoom、whip pan、360° orbit 或叠加 3 条及以上相互冲突的运动轴线。"
                "\n【MOSS 手绘黑白分镜宫格】为闸口③快速视觉预演，自动在 image_assets 加入分镜锚点，按序列顺序填写 panels，每序列一格。"
                '{"id": "storyboard_grid", "category": "storyboard", "save_as": "storyboard_grid.png", "backend": "moss", '
                '"style": "paxsinica_v3", "panels": [{"seq_id": "seq01", "label": "S01 景别·运镜概括", '
                '"visual": "Non-photorealistic 2D hand-drawn black-and-white pencil and ink linework, '
                'with character ethnicity, wardrobe and regional setting details, zero text"}]}。'
                "label 仅作元数据。每格 visual 必须用英文描述非照片写实的 2D 手绘黑白铅笔/墨线构图，画面不含文字。"
                "必须明确写出角色族裔、服装及场景地域特征，与本项目 character 和 scene 资产一致。"
                "中国或东亚故事须体现对应地域与文化细节，避免西式人物、服饰或场景偏移。"
                "相邻正反打分镜须沿既定轴线切换视角，避免重复相同构图。"
                "超过 8 个序列时按顺序拆为每页 4–8 格，"
                "必要时调整前页格数，各页用独立 id（storyboard_grid_p1 等）与对应文件名（storyboard_grid_p1.png 等）。"
                "可选字段 panel_count 和 grid 分别声明故事板每页格数和宫格布局。"
                "音频可选字段 audio_denoise_strength 设置人声音频降噪强度，drive_audio_ordinal 指定 H3 音频驱动槽位序号。"
                "【0K-6】严禁将整页故事板（含 storyboard_grid*、storyboard_page*、storyboard_sheet*）放入 H3 镜头或片段的 images。"
                "\n根据剧本题材和视觉需求，参照 SKILL.md 与 image-backends-guide.md 的各引擎配方，"
                "同时输出 defaults.image_backend、defaults.image_style、defaults.lora_preset 和 "
                "defaults.image_recommendation。image_backend 从 moss、krea2、qwen21 中选择一个，"
                "并与 recommended_backend 一致；image_style 和 lora_preset 使用所选引擎的 style 和 "
                "lora_preset。image_recommendation 必须包含三个引擎的预设，结构如下："
                '{"recommended_backend": "moss|krea2|qwen21", "reason": "简短中文推荐理由", '
                '"engine_presets": {"moss": {"style": "...", "lora_preset": "...", "note": "..."}, '
                '"krea2": {"style": "...", "lora_preset": "...", "note": "..."}, '
                '"qwen21": {"style": "...", "lora_preset": "", "note": "..."}}}。'
                "recommended_backend 填写实际选中的单个引擎，三个预设均按本剧题材填写，"
                "qwen21 的 lora_preset 固定为空字符串。"
            )
    if image_attachments:
        image_names, image_parts = extract_image_parts(image_attachments)
        user_text = f"{request.prompt}\n\n（本轮随附 {len(image_names)} 张参考图片：{'、'.join(image_names)}）"
        user_content: str | list[dict] = [{"type": "text", "text": user_text}, *image_parts]
    else:
        user_content = request.prompt
    use_agent = not compiling_project and not document_id.endswith(".json") and chat_result is _DEFAULT_CHAT_RESULT
    if use_agent:
        context.append(
            "你还可以使用内置本地工具（list_directory、read_local_file、search_local_files、inspect_file_info、"
            "list_project_files、read_project_document、write_project_document）来查看本地文件/目录或读写当前项目文档。"
        )
    messages = [
        {"role": "system", "content": "\n\n".join(context)},
        {"role": "user", "content": user_content},
    ]
    if use_agent:
        project_dir = str(info.get("project_dir") or info.get("directory") or "").strip() or None
        workbench = (manifest_data.get("surfaces") or {}).get("document_workbench") or {}
        editable_doc_ids = {
            str(document["id"])
            for document in workbench.get("documents") or []
            if isinstance(document, dict) and document.get("id")
            and not document.get("read_only") and document.get("editable", True)
        }
        if not editable_doc_ids and request.document_id:
            editable_doc_ids.add(request.document_id)

        def save_doc_fn(doc_id, content):
            _save_project_document_sync(plugin, request.project, doc_id, content)

        agent_result: AgentRunResult = run_director_agent(
            messages, selection,
            chat_turn_fn=lambda conv, sel, tools=None: _studio_chat(conv, sel, tools=tools),
            project_dir=project_dir,
            editable_doc_ids=editable_doc_ids,
            save_doc_fn=save_doc_fn if request.project else None,
        )
        return asdict(agent_result)

    result = _studio_chat(messages, selection)
    if compiling_project:
        response = asdict(result) if is_dataclass(result) else dict(result)
        extracted = _extract_assistance_json(result)
        sanitize_warnings = []
        validation_passed, validation_errors = _compiled_validation_status(None)
        if extracted is not None:
            sanitized, sanitize_warnings = _sanitize_compiled_project_json_with_warnings(json.loads(extracted))
            extracted = json.dumps(sanitized, ensure_ascii=False, indent=2)
            response["text"], validation_passed, validation_errors = _repair_compiled_project_json_with_status(
                plugin, extracted, selection, sanitize_warnings=sanitize_warnings,
            )
        response["validation_passed"] = validation_passed
        response["validation_errors"] = validation_errors
        if sanitize_warnings:
            response["warnings"] = sanitize_warnings
        return response
    if document_id.endswith(".json"):
        extracted = _extract_assistance_json(result)
        if extracted is not None:
            if isinstance(result, dict) and extracted != result.get("text"):
                return {**result, "text": extracted}
            if is_dataclass(result) and extracted != result.text:
                return replace(result, text=extracted)
    return result


@router.post("/{plugin_id}/assist")
def assist(plugin_id: str, request: AssistRequest):
    return checked(assistance, checked(registry.get, plugin_id, True), request)
