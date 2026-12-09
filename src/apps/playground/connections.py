"""Independent provider settings. Secrets never leave the local backend."""
from __future__ import annotations

import base64
import copy
import hashlib
import ctypes
import json
import time
import ipaddress
import os
from pathlib import Path
import threading
import tempfile
from typing import Literal
from urllib.parse import urlsplit
import uuid

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from ...runtime import get_data_dir

PROTOCOLS = {
    "moss_audio": {"name":"MOSS官方声音API","modes":[]},
    "openai_images": {"name": "图像 API（OpenAI 兼容）", "modes": ["t2i", "i2i"]},
    "openai_video": {"name": "视频 API（OpenAI Videos 兼容）", "modes": ["t2v", "i2v"]},
    "dashscope_images": {"name": "阿里云图像 API（DashScope 原生）", "modes": ["t2i", "i2i"]},
    "openai_chat": {"name": "文本 API（OpenAI Chat 兼容）", "modes": []},
    "comfyui": {"name": "本地 ComfyUI", "modes": ["t2i", "i2i", "i2v", "r2v", "t2a"]},
}
LOCAL_TEXT_PROTOCOLS = {"ollama", "lm_studio", "llama_cpp", "unsloth"}
TEXT_PROTOCOLS = {"openai_chat", "codex_responses", "gemini", "claude"} | LOCAL_TEXT_PROTOCOLS
for _protocol in TEXT_PROTOCOLS - {"openai_chat"}:
    PROTOCOLS[_protocol] = {"name": _protocol, "modes": []}


def local_text_endpoint(value: str) -> bool:
    try:
        host = (urlsplit(value).hostname or '').rstrip('.').lower()
        if host == 'localhost' or host.endswith('.localhost'):
            return True
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def credential_destination(row):
    header = {'gemini': 'x-goog-api-key', 'claude': 'x-api-key', 'comfyui': ''}.get(row['protocol'], 'authorization')
    return row['base_url'].strip().rstrip('/'), header


def generation_connection(connection: dict, mode: str) -> dict:
    """One provider/key may serve text, images and video, with explicit protocols."""
    if connection["kind"] == "comfyui":
        return connection
    if mode in ("t2v", "i2v", "r2v", "v2v"):
        raise ValueError("视频生成仅使用本地 ComfyUI，不允许在线视频 API")
    protocol = connection.get("video_protocol") if "v" in mode else connection.get("image_protocol")
    if not protocol:
        protocol = connection["protocol"] if mode in PROTOCOLS[connection["protocol"]]["modes"] else ""
    if not protocol or mode not in PROTOCOLS[protocol]["modes"]:
        raise ValueError("此供应商未配置当前生成接口，请在设置 → API供应商中设置图像/视频接入")
    base_url = connection["base_url"]
    if protocol == "dashscope_images" and base_url.endswith("/compatible-mode/v1"):
        base_url = base_url[:-len("/compatible-mode/v1")]
    return {**connection, "protocol": protocol, "base_url": base_url}

# Connection templates, not a promise that a remote account can use a model.
PRESETS = [
    {"id": "custom-image", "name": "自定义图像 API", "kind": "online", "protocol": "openai_images", "base_url": "", "model": ""},
    {"id": "openai-image", "name": "OpenAI 图像", "kind": "online", "protocol": "openai_images", "base_url": "https://api.openai.com/v1", "model": "gpt-image-2"},
    {"id": "qwen-image", "name": "阿里云 Qwen 图像", "kind": "online", "protocol": "dashscope_images", "base_url": "https://dashscope.aliyuncs.com", "model": "qwen-image-2.0-pro"},
    {"id": "custom-video", "name": "自定义视频 API", "kind": "online", "protocol": "openai_video", "base_url": "", "model": ""},
    {"id": "qwen-text", "name": "通义千问文本", "kind": "online", "protocol": "openai_chat", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus"},
    {"id": "custom-text", "name": "自定义文本 API", "kind": "online", "protocol": "openai_chat", "base_url": "", "model": ""},
    {"id": "comfyui", "name": "本机 ComfyUI", "kind": "comfyui", "protocol": "comfyui", "base_url": "http://127.0.0.1:8188", "model": ""},
]


def validate_url(value: str, *, optional: bool = False) -> str:
    value = value.strip().rstrip("/")
    if not value and optional:
        return ""
    parsed = urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("地址必须是 http(s) 接口根地址，不能含账号、密钥、查询参数或片段")
    if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        # Local ComfyUI on a LAN is valid; cloud credentials require TLS below.
        pass
    return value


class ConnectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["online", "local", "comfyui"]
    protocol: Literal[
        "openai_images", "openai_video", "dashscope_images", "openai_chat",
        "comfyui", "codex_responses", "gemini", "claude", "moss_audio",
        "ollama", "lm_studio", "llama_cpp", "unsloth",
    ]
    base_url: str
    model: str = Field(default="", max_length=200)
    selected_models: list[str] = Field(default_factory=list, max_length=200)
    api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    clear_key: bool = False
    expected_revision: str | None = Field(default=None, max_length=80)
    enabled: bool = True
    network: Literal["direct", "system", "proxy"] = "direct"
    proxy_url: str = ""
    timeout: int = Field(default=900, ge=30, le=3600)
    text_stream: bool = True
    preset_id: str = ""
    context_window: int | None = Field(default=None, ge=1, le=1048576)
    max_output_tokens: int | None = Field(default=None, ge=1, le=1048576)
    temperature: float | None = Field(default=None, ge=0, le=2)
    reasoning_effort: Literal["auto", "off", "low", "medium", "high"] = "auto"
    supports_images: bool | None = None
    image_protocol: Literal["openai_images", "dashscope_images"] | None = None
    video_protocol: Literal["openai_video"] | None = None
    model_catalog: list[dict] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def validate_fields(self):
        self.name = self.name.strip()
        self.model = self.model.strip()
        normalized_models = (item.strip()[:200] for item in self.selected_models)
        self.selected_models = list(dict.fromkeys(item for item in normalized_models if item))
        if (
            self.kind != "comfyui"
            and self.model
            and self.model != "__catalog__"
            and self.selected_models
            and self.model not in self.selected_models
        ):
            self.selected_models = [self.model, *self.selected_models[:199]]
        catalog_ids = {
            item.get("id") for item in self.model_catalog
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        }
        missing_models = [
            {"id": model_id, "name": model_id}
            for model_id in self.selected_models
            if model_id not in catalog_ids
        ]
        self.model_catalog.extend(missing_models[:1000 - len(self.model_catalog)])
        self.base_url = validate_url(self.base_url)
        if os.getenv("SCRIPT_TOOLBOX_DEMO") == "1":
            if self.network != "direct":
                raise ValueError("模拟体验只使用本机直连，不允许代理")
            parsed = urlsplit(self.base_url)
            if parsed.hostname != "127.0.0.1" or parsed.port != int(os.getenv("SCRIPT_TOOLBOX_MOCK_PORT", "17659")):
                raise ValueError("模拟体验只接受本机模拟服务地址，请在普通版配置真实 API")
            if self.api_key.get_secret_value() not in ("", "demo-not-a-key"):
                raise ValueError("模拟体验请勿输入真实密钥，示例密钥为 demo-not-a-key")
        if not self.name:
            raise ValueError("请填写连接名称")
        if self.kind == "local" and (self.protocol not in TEXT_PROTOCOLS or not local_text_endpoint(self.base_url)):
            raise ValueError("本地文本 API 必须使用文本协议和本机回环地址")
        if (self.kind == "comfyui") != (self.protocol == "comfyui"):
            raise ValueError("本地来源必须使用 ComfyUI 协议")
        if self.kind != "comfyui" and not self.model:
            raise ValueError("请填写默认模型名称")
        if self.kind == 'online' and self.protocol in TEXT_PROTOCOLS and local_text_endpoint(self.base_url) and os.getenv('SCRIPT_TOOLBOX_DEMO') != '1':
            raise ValueError("请将本机文本 API 配置为本地供应商")
        if self.kind == "online" and urlsplit(self.base_url).scheme != "https" and urlsplit(self.base_url).hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("在线 API 必须使用 HTTPS（本机模拟服务除外）")
        if self.network == "proxy":
            self.proxy_url = validate_url(self.proxy_url)
        else:
            self.proxy_url = ""
        return self


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_ulong), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _crypt(raw: bytes, *, decrypt: bool = False) -> bytes:
    """Current-user Windows DPAPI, UI forbidden; never fall back to plaintext."""
    if os.name != "nt":
        raise ValueError("当前版本的密钥保险库需要 Windows DPAPI")
    buffer = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    source = _Blob(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    result = _Blob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    function = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
    function.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_Blob)]
    function.restype = ctypes.c_int
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ValueError("Windows 密钥保护失败，请重新输入密钥；不会保存明文")
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree(ctypes.cast(result.pbData, ctypes.c_void_p))


class ConnectionConflict(ValueError):
    pass


_STORE_LOCKS = {}
_STORE_LOCK_GUARD = threading.Lock()


class ConnectionStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or get_data_dir() / "connections.json").resolve()
        with _STORE_LOCK_GUARD:
            self._lock = _STORE_LOCKS.setdefault(os.path.normcase(str(self.path)), threading.RLock())
        self._read_cache: tuple[tuple[int, int, int], bytes, list[dict]] | None = None

    def _read(self) -> list[dict]:
        with self._lock:
            try:
                with self.path.open("rb") as stream:
                    stat = os.fstat(stream.fileno())
                    raw_bytes = stream.read()
            except FileNotFoundError:
                self._read_cache = None
                return []

            key = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
            if self._read_cache is not None:
                cached_key, cached_raw_bytes, cached_rows = self._read_cache
                if key == cached_key and raw_bytes == cached_raw_bytes:
                    return copy.deepcopy(cached_rows)

            rows = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(rows, list):
                raise ValueError("连接配置格式错误，请恢复备份")
            self._read_cache = (key, raw_bytes, rows)
            return copy.deepcopy(rows)

    def _write(self, rows: list[dict]):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=self.path.name + '.', suffix='.tmp', dir=self.path.parent)
        temp = Path(name)
        # Windows scanners can briefly hold a freshly written target; retry the
        # atomic rename only, never repeat the whole write.
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(rows, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            for attempt in range(4):
                try:
                    with self._lock:
                        os.replace(temp, self.path)
                        self._read_cache = None
                    return
                except PermissionError:
                    if attempt == 3:
                        raise
                    time.sleep(0.05 * (attempt + 1))
        finally:
            temp.unlink(missing_ok=True)

    @staticmethod
    def revision(row):
        return row.get('revision') or hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    @classmethod
    def check_revision(cls, row, expected, required=False):
        if (required and not expected) or (expected is not None and (row is None or expected != cls.revision(row))):
            raise ConnectionConflict('供应商配置已变化或已删除，请重新读取并核对草稿后保存；未覆盖配置')

    @staticmethod
    def available(row: dict) -> bool:
        kind = row.get("kind")
        protocol = row.get("protocol")
        if kind not in ("online", "local", "comfyui") or protocol not in PROTOCOLS:
            return False
        if kind == "local":
            return protocol in TEXT_PROTOCOLS and local_text_endpoint(row.get("base_url", ""))
        if (kind == "comfyui") != (protocol == "comfyui"):
            return False
        if kind == 'online' and protocol in TEXT_PROTOCOLS and os.getenv('SCRIPT_TOOLBOX_DEMO') != '1':
            return not local_text_endpoint(row.get('base_url', ''))
        return True

    @staticmethod
    def public(row: dict) -> dict:
        row = {**row, 'revision': ConnectionStore.revision(row)}
        image = row.get("image_protocol") or (row["protocol"] if row["protocol"] in ("openai_images", "dashscope_images") else None)
        video = None
        modes = PROTOCOLS[row["protocol"]]["modes"] if row["kind"] == "comfyui" else list(dict.fromkeys([*PROTOCOLS.get(image, {}).get("modes", []), *PROTOCOLS.get(video, {}).get("modes", [])]))
        return {
            **{k: v for k, v in row.items() if k != "protected_key"},
            "selected_models": list(row.get("selected_models") or []),
            "has_key": bool(row.get("protected_key")),
            "modes": modes,
            "image_protocol": image,
            "video_protocol": video,
            "text_capable": row["kind"] in ("online", "local") and row["protocol"] in TEXT_PROTOCOLS and not image,
            "request_format": row["protocol"] if row["protocol"] in TEXT_PROTOCOLS | {'moss_audio'} else "openai_chat",
        }

    def credential_scope(self,ident):
        """Opaque scope invalidated conservatively when the stored key changes."""
        with self._lock:
            row=next((row for row in self._read() if row['id']==ident),None)
            if not row:raise ValueError('声音连接已删除')
            return hashlib.sha256((ident+'\0'+row['base_url']+'\0'+row.get('protected_key','')).encode()).hexdigest()

    def list(self) -> list[dict]:
        with self._lock:
            return [self.public(row) for row in self._read() if self.available(row)]

    def get(self, ident: str, *, secret: bool = False) -> dict:
        with self._lock:
            row = next((r for r in self._read() if r["id"] == ident), None)
            if row is None:
                raise ValueError("连接已删除，请重新选择来源")
            if not self.available(row):
                raise ValueError("连接配置不可用，请重新选择来源")
            result = self.public(row)
            if secret:
                result["api_key"] = _crypt(base64.b64decode(row["protected_key"]), decrypt=True).decode("utf-8") if row.get("protected_key") else ""
            return result

    def save(self, data: ConnectionInput, ident: str | None = None, *, require_revision=False, ensure_default=False) -> dict:
        with self._lock:
            rows = self._read()
            old = next((r for r in rows if r["id"] == ident), None)
            if ident:
                self.check_revision(old, data.expected_revision, require_revision)
            if ident and old is None:
                raise ValueError("连接已删除，请刷新列表")
            if old and not self.available(old):
                raise ValueError("原连接配置不可用，请新建供应商配置")
            key = data.api_key.get_secret_value().strip()
            if old and old.get("protected_key") and credential_destination(old) != credential_destination(data.model_dump()) and not key and not data.clear_key:
                raise ValueError("接口地址已改变，请重新输入密钥或勾选清除密钥")
            row = data.model_dump(exclude={"api_key", "clear_key", "expected_revision"})
            row["id"] = ident or str(uuid.uuid4())
            row["revision"] = str(uuid.uuid4())
            default_kinds = ("comfyui",) if data.kind == "comfyui" else ("online", "local")
            row["is_default"] = (old or {}).get("is_default", False)
            if not row["is_default"] or (old and old["kind"] not in default_kinds):
                row["is_default"] = (ensure_default or row["is_default"]) and not any(
                    r.get("is_default") and r["kind"] in default_kinds for r in rows
                )
            row["protected_key"] = "" if data.clear_key else (old or {}).get("protected_key", "")
            if key and not data.clear_key:
                row["protected_key"] = base64.b64encode(_crypt(key.encode("utf-8"))).decode("ascii")
            rows = [row if r["id"] == row["id"] else r for r in rows] if old else [*rows, row]
            self._write(rows)
            return self.public(row)

    def default(self, ident: str):
        with self._lock:
            rows = self._read()
            selected = next((r for r in rows if r["id"] == ident), None)
            if selected is None:
                raise ValueError("供应商不存在")
            if not self.available(selected):
                raise ValueError("原连接配置不可用，请重新选择供应商")
            default_kinds = ("comfyui",) if selected["kind"] == "comfyui" else ("online", "local")
            for row in rows:
                if row["kind"] in default_kinds:
                    chosen = row["id"] == ident
                    if bool(row.get('is_default')) != chosen:
                        row["is_default"] = chosen
                        row['revision'] = str(uuid.uuid4())
            self._write(rows)
            return self.public(selected)

    def delete(self, ident: str, expected_revision=None, *, require_revision=False):
        with self._lock:
            rows = self._read()
            old = next((r for r in rows if r['id'] == ident), None)
            self.check_revision(old, expected_revision, require_revision)
            if not any(r["id"] == ident for r in rows):
                raise ValueError("连接不存在")
            self._write([r for r in rows if r["id"] != ident])
