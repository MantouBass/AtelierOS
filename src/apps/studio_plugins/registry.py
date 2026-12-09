"""Validate local plugin declarations and atomically store host-side bindings."""
from collections import OrderedDict
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path, PureWindowsPath
import re
import sys
from tempfile import NamedTemporaryFile
from threading import RLock
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...runtime import get_data_dir
from ..playground.connections import ConnectionStore

logger = logging.getLogger(__name__)

KEY = r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}$"
Surface = Literal[
    "document_workbench", "parameter_form", "image_gallery", "audio_deck",
    "video_review", "live_progress", "preflight_panel", "artifact_shelf",
]
Role = Literal["director", "executor"]
INTERPRETERS = ("env:STUDIO_PYTHON", "comfy_portable", "system_python")
_MAX_CACHED_MANIFESTS = 64


class Adapter(BaseModel):
    type: Literal["python_cli"]
    script: str
    skill_doc: str = "SKILL.md"
    guide_doc: str = "GUIDE.md"
    python_discovery: list[Literal["env:STUDIO_PYTHON", "comfy_portable", "system_python"]] = Field(
        default_factory=lambda: list(INTERPRETERS), min_length=1, max_length=3,
    )


class Stage(BaseModel):
    id: str = Field(pattern=KEY)
    order: int
    title: str
    stage_group: Literal["creative", "execution"]
    model_role: Role | None = None
    approval_required: bool = False
    surfaces: list[Surface]
    primary_actions: list[str] = Field(default_factory=list)
    controls: list[dict] = Field(default_factory=list)
    guide_steps: list[str] = Field(default_factory=list, max_length=8)


class ComputeProfile(BaseModel):
    id: str = Field(pattern=KEY)
    label: str
    connection_kind: Literal["comfyui", "online"]
    default: bool = False


class ModelRole(BaseModel):
    id: Role
    label: str
    required: bool = False
    recommended_tier: str = ""


class Manifest(BaseModel):
    model_config = ConfigDict(extra="allow")
    contract_version: Literal["1.0.0"]
    id: str = Field(pattern=KEY)
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    layout_mode: Literal["pipeline", "workbench"]
    adapter: Adapter
    stages: list[Stage] = Field(default_factory=list)
    surfaces: list[Surface] = Field(default_factory=list)
    guide_steps: list[str] = Field(default_factory=list, max_length=8)
    compute_profiles: list[ComputeProfile] = Field(default_factory=list)
    model_roles: list[ModelRole] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_layout(self):
        if self.layout_mode == "pipeline" and not self.stages:
            raise ValueError("流程插件需要声明阶段")
        if self.layout_mode == "workbench" and (self.stages or not self.surfaces):
            raise ValueError("单工具插件需要声明顶层组件")
        for entries in (self.stages, self.compute_profiles, self.model_roles):
            if len({item.id for item in entries}) != len(entries):
                raise ValueError("插件清单 ID 重复")
        if len({stage.order for stage in self.stages}) != len(self.stages):
            raise ValueError("阶段顺序重复")
        return self


def effective_model_role_ids(manifest: Manifest) -> set[str]:
    declared = {item.id for item in manifest.model_roles}
    if manifest.layout_mode == "workbench" and not declared:
        return {"director"}
    return declared


class Bindings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    director_connection_id: str = Field(default="", max_length=80)
    director_model: str = Field(default="", max_length=200)
    executor_connection_id: str = Field(default="", max_length=80)
    executor_model: str = Field(default="", max_length=200)
    compute_connection_id: str = Field(default="", max_length=80)
    comfy_root_override: str = Field(default="", max_length=800)
    workspace_dir_override: str = Field(default="", max_length=800)


class Mounted(BaseModel):
    manifest: Manifest
    plugin_dir: Path
    source_type: Literal["local"] = "local"
    bindings: Bindings = Field(default_factory=Bindings)


@dataclass
class _RegistryCache:
    signature: tuple[int, int, bytes]
    entries: list
    plugins: list[Mounted] | None = None


def _is_unc_path(path: Path) -> bool:
    return str(path).startswith(("\\\\", "//"))


def relative_file(root: Path, value: str, suffix: str) -> Path:
    portable = PureWindowsPath(value)
    if portable.anchor or ".." in portable.parts or any(":" in part for part in portable.parts):
        raise ValueError("插件入口必须是插件内的相对路径")
    path = root.joinpath(*portable.parts).resolve()
    if _is_unc_path(path) or not path.is_relative_to(root) or path.suffix.lower() != suffix or not path.is_file():
        raise ValueError("插件入口不存在或不在插件目录内")
    return path


def read_guide_doc(plugin: Mounted) -> str:
    value = plugin.manifest.adapter.guide_doc
    portable = PureWindowsPath(value)
    if portable.anchor or ".." in portable.parts or any(":" in part for part in portable.parts):
        raise ValueError("插件使用指引必须是插件内的相对路径")
    candidate = plugin.plugin_dir.joinpath(*portable.parts).resolve()
    if _is_unc_path(candidate) or not candidate.is_relative_to(plugin.plugin_dir) or candidate.suffix.lower() != ".md":
        raise ValueError("插件使用指引必须是插件目录内的 Markdown 文件")
    try:
        candidate.stat()
    except FileNotFoundError:
        return ""
    path = relative_file(plugin.plugin_dir, value, ".md")
    try:
        with path.open("rb") as stream:
            content = stream.read(64 * 1024 + 1)
    except FileNotFoundError:
        return ""
    if len(content) > 64 * 1024:
        raise ValueError("插件使用指引超过 64 KB 限制")
    try:
        return content.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError:
        raise ValueError("插件使用指引必须使用 UTF-8 编码") from None


def local_directory(value: str) -> Path:
    path = Path(value)
    if not value or not path.is_absolute() or _is_unc_path(path):
        raise ValueError("请选择本机绝对目录")
    path = path.resolve()
    if _is_unc_path(path):
        raise ValueError("请选择本机绝对目录")
    if not path.is_dir() or path.parent == path:
        raise ValueError("本机目录不存在或范围过大")
    return path


def external_directory(value: str) -> Path:
    path = local_directory(value)
    runtime = get_data_dir().resolve()
    if path.is_relative_to(runtime) or runtime.is_relative_to(path):
        raise ValueError("插件目录不能包含 ST 数据目录或位于其中")
    return path


def project_key(value: str) -> str:
    if not value or not re.fullmatch(r"[\w.-]{1,160}", value) or value.startswith((".", "-")):
        raise ValueError("请选择有效的插件项目 ID")
    return value


def python_executable(plugin: Mounted) -> Path:
    for method in plugin.manifest.adapter.python_discovery:
        if method == "env:STUDIO_PYTHON":
            configured = os.environ.get("STUDIO_PYTHON")
            candidates = [Path(configured)] if configured else []
        elif method == "comfy_portable":
            candidates = [parent / "python_embeded" / "python.exe" for parent in
                          (plugin.plugin_dir, *plugin.plugin_dir.parents)]
        else:
            candidates = [] if getattr(sys, "frozen", False) else [Path(sys.executable)]
        for path in candidates:
            if path.is_absolute() and path.is_file():
                return path.resolve()
    raise ValueError("找不到插件 Python，请配置 STUDIO_PYTHON 或便携版 Python")


class PluginRegistry:
    _manifest_lock = RLock()
    _manifest_cache: OrderedDict[str, tuple[tuple[int, int, bytes], Manifest]] = OrderedDict()

    def __init__(self, root: Path | None = None, connections: ConnectionStore | None = None):
        self.root = root or get_data_dir() / "studio_plugins"
        self.path = self.root / "registry.json"
        self.connections = connections or ConnectionStore()
        self.lock = RLock()
        self._registry_cache: _RegistryCache | None = None

    def _read_raw(self) -> list:
        with self.lock:
            return deepcopy(self._load_registry_locked().entries)

    def _load_registry_locked(self) -> _RegistryCache:
        with self.path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            content = stream.read()
        # A same-size rewrite can leave the timestamp unchanged.
        signature = (stat.st_mtime_ns, stat.st_size, content)
        cached = self._registry_cache
        if cached is not None and cached.signature == signature:
            return cached

        entries = json.loads(content.decode("utf-8"))
        if not isinstance(entries, list):
            raise ValueError("插件注册表文件格式无效")
        cached = _RegistryCache(signature, entries)
        self._registry_cache = cached
        return cached

    @staticmethod
    def _valid_entries(entries: list) -> Iterator[tuple[int, Mounted]]:
        for index, entry in enumerate(entries):
            try:
                plugin = Mounted.model_validate(entry)
            except ValueError as exc:
                logger.warning("跳过损坏的插件注册表条目 #%d: %s", index, exc)
            else:
                yield index, plugin

    def list_plugins(self, with_current_guides: bool = False) -> list[Mounted]:
        with self.lock:
            if not self.path.is_file():
                self._registry_cache = None
                return []
            cached = self._load_registry_locked()
            if cached.plugins is None:
                cached.plugins = [plugin for _, plugin in self._valid_entries(cached.entries)]
            plugins = [plugin.model_copy(deep=True) for plugin in cached.plugins]
        if with_current_guides:
            # Refresh manifest and role visibility on returned copies only.
            for plugin in plugins:
                try:
                    manifest = self._read_manifest(plugin.plugin_dir)
                except (OSError, ValueError):
                    continue
                if manifest.id == plugin.manifest.id:
                    plugin.manifest = manifest
                    roles = effective_model_role_ids(manifest)
                    for role in ("director", "executor"):
                        if role not in roles:
                            setattr(plugin.bindings, f"{role}_connection_id", "")
                            setattr(plugin.bindings, f"{role}_model", "")
        return plugins

    def get(self, plugin_id: str, with_current_guides: bool = False) -> Mounted:
        for plugin in self.list_plugins(with_current_guides):
            if plugin.manifest.id == plugin_id:
                return plugin
        raise KeyError("插件未挂载")

    def _save(self, entries: list[Mounted]) -> None:
        self._save_raw([entry.model_dump(mode="json") for entry in entries])

    def _save_raw(self, raw_entries: list) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        data = json.dumps(raw_entries, ensure_ascii=False, indent=2)
        with self.lock, NamedTemporaryFile(dir=self.root, delete=False, suffix=".tmp") as handle:
            temporary = Path(handle.name)
            try:
                handle.write(data.encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
                handle.close()
                for attempt in range(5):
                    try:
                        temporary.replace(self.path)
                        break
                    except PermissionError:
                        if os.name != "nt" or attempt == 4:
                            raise
                        time.sleep(0.02)
                self._registry_cache = None
            finally:
                handle.close()
                temporary.unlink(missing_ok=True)

    @classmethod
    def _read_manifest(cls, root: Path) -> Manifest:
        manifest_file = relative_file(root, "studio.plugin.json", ".json")
        key = str(manifest_file)
        with cls._manifest_lock:
            with manifest_file.open("rb") as stream:
                stat = os.fstat(stream.fileno())
                content = stream.read(512 * 1024 + 1)
            if len(content) > 512 * 1024:
                raise ValueError("插件清单超过允许大小")

            signature = (stat.st_mtime_ns, stat.st_size, content)
            cached = cls._manifest_cache.get(key)
            if cached is None or cached[0] != signature:
                cached = (signature, Manifest.model_validate_json(content))
                cls._manifest_cache[key] = cached
            cls._manifest_cache.move_to_end(key)
            if len(cls._manifest_cache) > _MAX_CACHED_MANIFESTS:
                cls._manifest_cache.popitem(last=False)
            return cached[1].model_copy(deep=True)

    def mount_local_plugin(self, value: str) -> Mounted:
        root = external_directory(value)
        manifest = self._read_manifest(root)
        relative_file(root, manifest.adapter.script, ".py")
        if manifest.adapter.skill_doc != "SKILL.md" or (root / "SKILL.md").exists():
            relative_file(root, manifest.adapter.skill_doc, ".md")
        plugin = Mounted(plugin_dir=root, manifest=manifest)
        with self.lock:
            entries = self._read_raw() if self.path.is_file() else []
            if any(
                entry.manifest.id == manifest.id or entry.plugin_dir == root
                for _, entry in self._valid_entries(entries)
            ):
                raise ValueError("此插件已挂载")
            entries.append(plugin.model_dump(mode="json"))
            self._save_raw(entries)
        return plugin

    def unmount_plugin(self, plugin_id: str) -> None:
        with self.lock:
            if not self.path.is_file():
                raise KeyError("插件未挂载")
            entries = self._read_raw()
            remaining = [
                item for item in entries
                if not (
                    isinstance(item, dict)
                    and isinstance(item.get("manifest"), dict)
                    and item["manifest"].get("id") == plugin_id
                )
            ]
            if len(remaining) == len(entries):
                raise KeyError("插件未挂载")
            self._save_raw(remaining)

    def update_plugin_bindings(self, plugin_id: str, bindings: Bindings) -> Mounted:
        with self.lock:
            if not self.path.is_file():
                raise KeyError("插件未挂载")
            entries = self._read_raw()
            matches = [
                (index, plugin) for index, plugin in self._valid_entries(entries)
                if plugin.manifest.id == plugin_id
            ]
            if not matches:
                raise KeyError("插件未挂载")
            plugin = matches[0][1]
            if (plugin.plugin_dir / "studio.plugin.json").is_file():
                try:
                    manifest = self._read_manifest(plugin.plugin_dir)
                except (OSError, ValueError):
                    pass
                else:
                    if manifest.id == plugin.manifest.id:
                        plugin.manifest = manifest
            roles = effective_model_role_ids(plugin.manifest)
            for role in ("director", "executor"):
                connection_id = getattr(bindings, f"{role}_connection_id")
                if role not in roles:
                    if connection_id:
                        raise ValueError("此槽位需要插件声明且连接支持文本")
                    setattr(bindings, f"{role}_model", "")
                elif connection_id:
                    row = self.connections.get(connection_id)
                    if not row["enabled"] or not row["text_capable"]:
                        raise ValueError("此槽位需要插件声明且连接支持文本")
            if bindings.compute_connection_id:
                row = self.connections.get(bindings.compute_connection_id)
                if not row["enabled"] or row["kind"] != "comfyui" or not any(
                    profile.connection_kind == row["kind"] for profile in plugin.manifest.compute_profiles
                ):
                    raise ValueError("请选择该插件支持的 ComfyUI 连接")
            for field in ("comfy_root_override", "workspace_dir_override"):
                value = getattr(bindings, field)
                if value:
                    setattr(bindings, field, str(external_directory(value)))
            plugin.bindings = bindings
            updated = plugin.model_dump(mode="json")
            for index, _ in matches:
                entries[index] = updated
            self._save_raw(entries)
            return plugin
