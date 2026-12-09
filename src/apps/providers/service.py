import base64
from io import BytesIO
from typing import Literal
import webbrowser

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from . import network
from .runtime import ProviderModel, error_message, profile
from ..playground.connections import ConnectionInput, ConnectionStore, ConnectionConflict, TEXT_PROTOCOLS, credential_destination
from ..playground.comfy import check_workflow
from ..playground.online import check_connection
from .presets import apply_preset_values, provider_presets_payload, provider_preset_key_url
from .llm_client import ModelRuntime


class ProviderForm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = ""
    expected_revision: str | None = Field(default=None, max_length=80)
    preset_id: str = ""
    name: str = Field(default="", max_length=80)
    kind: Literal["online", "local", "comfyui"] = "online"
    base_url: str = ""
    api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    request_format: Literal[
        "openai_chat", "codex_responses", "gemini", "claude", "comfyui", "moss_audio",
        "ollama", "lm_studio", "llama_cpp", "unsloth",
    ] = "openai_chat"
    model: str = Field(default="", max_length=200)
    selected_models: list[str] = Field(default_factory=list, max_length=200)
    context_window: int | None = Field(default=None, ge=1, le=1048576)
    max_output_tokens: int | None = Field(default=None, ge=1, le=1048576)
    temperature: float | None = Field(default=None, ge=0, le=2)
    reasoning_effort: str = "auto"
    supports_images: bool | None = None
    enabled: bool = True
    clear_key: bool = False
    network: str = "direct"
    proxy_url: str = ""
    timeout: int = 900
    text_stream: bool = True
    image_protocol: str | None = None
    video_protocol: str | None = None
    model_catalog: list[dict] = Field(default_factory=list, max_length=1000)


def clean_selected_models(models):
    normalized_models = (item.strip()[:200] for item in models if isinstance(item, str))
    return list(dict.fromkeys(item for item in normalized_models if item))[:200]


def clean_catalog(models):
    return [{k: row[k] for k in ("id", "name", "context_window", "max_output_tokens", "supports_images") if k in row} for row in models if isinstance(row, dict) and isinstance(row.get("id"), str)][:1000]


class ProviderService:
    def __init__(self, connections=None):
        self.connections = connections or ConnectionStore()

    def options(self):
        return {"presets": [row for row in provider_presets_payload()
                            if row.get("kind") in ("online", "local") and row.get("request_format") in TEXT_PROTOCOLS]}

    def open_preset(self, preset_id):
        if preset_id not in {row['id'] for row in self.options()['presets']}:
            raise ValueError('此供应商模板已移除，请选择在线 API 模板')
        url = provider_preset_key_url(preset_id)
        if not url:
            raise ValueError("此模板没有注册页地址")
        if not webbrowser.open(url):
            raise ValueError("无法调起系统浏览器，请手动访问模板中的注册页")
        return {"ok": True, "url": url}

    def resolve(self, form, *, require_model=False):
        if form.request_format == 'moss_audio' or form.preset_id == 'moss-audio':
            raise ValueError('MOSS专用配置、模型与连接测试已退役；旧记录保留，未读取密钥或发送请求')
        if form.id:
            try:
                stored = self.connections.get(form.id, secret=False)
            except ValueError:
                if form.expected_revision is not None:
                    raise ConnectionConflict('供应商已删除或不可用，请重新读取并核对草稿；未发送请求') from None
                raise
            if stored.get('protocol') == 'moss_audio':
                raise ValueError('此MOSS连接已退役，旧配置保留；不能借编辑或测试重新启用')
        if form.video_protocol:
            raise ValueError("在线视频 API 已停用，视频请使用本地 ComfyUI")
        if form.kind in ("online", "local") and form.preset_id and form.preset_id not in {row['id'] for row in self.options()['presets']}:
            raise ValueError("此供应商模板已移除，请选择可用模板")
        values = form.model_dump(exclude={"api_key", "id"}, exclude_unset=True)
        if form.kind in ("online", "local"):
            selected_models = values.pop("selected_models", form.selected_models)
            values = apply_preset_values(values)
            values["selected_models"] = selected_models
        protocol = values.pop("request_format", form.request_format)
        values.setdefault("kind", form.kind)
        values.pop("local_backend", None)
        if values["kind"] not in ("online", "local", "comfyui"):
            raise ValueError("请选择有效的供应商类型")
        if protocol not in TEXT_PROTOCOLS | {"comfyui"}:
            raise ValueError("请选择有效的请求格式")
        key = form.api_key.get_secret_value().strip()
        try:
            old = self.connections.get(form.id, secret=True) if form.id else None
        except ValueError:
            if form.expected_revision is not None:
                raise ConnectionConflict('供应商已删除或不可用，请重新读取并核对草稿；未发送请求') from None
            raise
        if old and form.expected_revision is not None:
            self.connections.check_revision(old, form.expected_revision)
        if old and not key and not form.clear_key:
            if credential_destination(old) != credential_destination({'base_url':values.get('base_url',''), 'protocol':protocol}) and old.get("api_key"):
                raise ValueError("API URL 已改变，请重新输入密钥或清除原密钥；不会将已存密钥发往新地址")
            key = old.get("api_key", "")
        if form.clear_key:
            key = ""
        if require_model and protocol != "comfyui" and not values.get("model", "").strip():
            raise ValueError("请选择或手动填写模型名称")
        # Model-list checks are valid before the model/name have been selected.
        values.update(
            name=values.get("name") or "供应商",
            model=values.get("model") or ("" if protocol == "comfyui" else "__catalog__"),
            protocol=protocol,
            api_key=key,
            model_catalog=clean_catalog(values.get("model_catalog", [])),
            selected_models=clean_selected_models(values.get("selected_models", [])),
        )
        try:
            validated = ConnectionInput(**values)
        except ValidationError as exc:
            # Internal validation must not stringify the raw form containing a key.
            raise ValueError("；".join(item["msg"] for item in exc.errors(include_input=False))) from None
        connection = validated.model_dump(exclude={"api_key", "clear_key", "expected_revision"})
        connection.update(api_key=key, has_key=bool(key), request_format=protocol, id=form.id)
        return connection, validated

    def save(self, form):
        if not form.name.strip() and not form.preset_id:
            raise ValueError("请填写供应商名称")
        connection, validated = self.resolve(form, require_model=True)
        # A blank edit retains DPAPI ciphertext. A new typed key may replace it.
        validated.api_key = form.api_key
        return self.connections.save(validated, form.id or None, require_revision=True, ensure_default=True)

    def models(self, form):
        connection, _ = self.resolve(form)

        if connection["kind"] == "comfyui":
            return {"models": [], "message": check_connection(connection)["message"]}
        if connection["kind"] == "online" and not connection["api_key"]:
            raise ValueError("请先填写 API URL 和 API Key")
        try:
            with network.using(connection):
                models = ModelRuntime.list_online_models(profile(connection))
            return {"models": clean_catalog(models), "message": "模型目录可访问；请继续点击“测试连接”验证实际推理。"}
        except Exception as exc:
            raise ValueError(error_message(exc, connection)) from None

    def test(self, form):
        connection, _ = self.resolve(form, require_model=True)
        if connection["kind"] == "comfyui":
            return check_connection(connection)
        if connection["kind"] == "online" and not connection["api_key"]:
            raise ValueError("在线 API 尚未配置密钥")
        model = ProviderModel(connection)
        result = model.complete({}, [{"role": "system", "content": "你是连接测试助手。直接回答，不要调用工具。"}, {"role": "user", "content": "只回复 OK"}], {"temperature": 0, "max_tokens": 128, "connection_test": True, "lock_label": "连接测试"}, lambda _: None)
        supports = connection.get("supports_images")
        source, confirmed = "explicit", True
        if supports is None:
            selected = next((m for m in connection["model_catalog"] if m["id"] == connection["model"]), {})
            supports = selected.get("supports_images")
            source = "model_catalog"
        if supports is None:
            # Probe unknown visual capability with a minimal real image.
            sample = BytesIO()
            Image.new("RGB", (16, 16), "red").save(sample, format="PNG")
            content = [{"type": "text", "text": "请识别图片的主要颜色。只回答颜色名称。"}, {"type": "image", "media_type": "image/png", "data": base64.b64encode(sample.getvalue()).decode()}]
            try:
                reply = model.complete({}, [{"role": "user", "content": content}], {"max_tokens": 64, "temperature": 0, "connection_test": True}, lambda _: None)
                supports = any(word in reply.lower() for word in ("红", "red"))
                source, confirmed = "image_probe", True
            except ValueError:
                supports, source, confirmed = False, "image_probe_unconfirmed", False
        with network.using(connection):
            proxy = network.proxy_state()
        return {"ok": True, "response": result, "supports_images": bool(supports), "capability_confirmed": confirmed, "capability_source": source, "proxy_state": proxy}

