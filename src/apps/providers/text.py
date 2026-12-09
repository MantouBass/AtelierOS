"""Request-local text routing shared by every project AI operation."""
from contextvars import ContextVar
from dataclasses import dataclass
import base64
from io import BytesIO
import ipaddress
import socket
from urllib.parse import urlsplit
from urllib.request import Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from PIL import Image

from ..playground.connections import ConnectionStore, TEXT_PROTOCOLS
from .runtime import ProviderModel
from . import network
from .text_operations import current as current_operation, TextCancelled


TEXT_API_CONTRACT_VERSION = 2


class TextSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: str = Field(default="", max_length=80)
    model: str = Field(default="", max_length=200)

    @model_validator(mode="before")
    @classmethod
    def ignore_legacy_output_limit(cls, value):
        # Older projects and migration packages store a separate output cap.
        # Accept those records, but always use the current supplier's setting.
        if isinstance(value, dict) and "max_output_tokens" in value:
            return {key: item for key, item in value.items() if key != "max_output_tokens"}
        return value


selection = ContextVar("project_text_selection", default=None)
prompt_guidance = ContextVar('project_prompt_skill_guidance', default='')


def public_connection(settings=None, store=None, *, secret=False):
    settings = settings or selection.get() or TextSelection()
    store = store or ConnectionStore()
    if settings.connection_id:
        row = store.get(settings.connection_id, secret=True) if secret else store.get(settings.connection_id)
    else:
        rows = [
            r for r in store.list()
            if r["kind"] in ("online", "local") and r["protocol"] in TEXT_PROTOCOLS
            and not r.get("image_protocol") and r["enabled"]
        ]
        defaults = [r for r in rows if r.get("is_default")]
        candidates = defaults if len(defaults) == 1 else rows
        if len(candidates) != 1:
            raise ValueError("请在剧本页选择文本 API 供应商；接口在设置 → API供应商中配置")
        row = store.get(candidates[0]["id"], secret=True) if secret else store.get(candidates[0]["id"])
    if row["kind"] not in ("online", "local") or row["protocol"] not in TEXT_PROTOCOLS or not row["enabled"]:
        raise ValueError("所选文本 API 已停用或不支持文本，请重新选择 API供应商")
    if row.get("image_protocol"):
        raise ValueError("此供应商用于出图，请选择剧本文本 API供应商")
    if row["kind"] == "online" and not row.get("has_key"):
        raise ValueError("所选 API供应商缺少密钥，请在设置中配置")
    if settings.model.strip():
        row = {**row, "model": settings.model.strip()}
    if not row.get("model"):
        raise ValueError("请为 API供应商填写文本模型")
    row = {**row, "max_output_tokens": row.get("max_output_tokens")}
    return row


def resolve_connection(settings=None, store=None):
    store = store or ConnectionStore()
    return public_connection(settings, store, secret=True)


def describe_connection(settings=None, store=None):
    """Resolve the same route for display without decrypting keys or calling a model."""
    try:
        row = public_connection(settings, store)
        return {'configured': True, 'connection_id': row['id'], 'name': row['name'], 'model': row['model'], 'protocol': row['protocol'], 'base_url': row['base_url'], 'max_output_tokens': row['max_output_tokens'], 'output_limit_source': 'provider', 'reasoning_effort': row.get('reasoning_effort', 'auto')}
    except ValueError as exc:
        return {'configured': False, 'error': str(exc)}


@dataclass(frozen=True)
class TextResult:
    text: str
    finish_reason: str
    max_output_tokens: int | None
    source: dict


@dataclass(frozen=True)
class TextTurnResult:
    text: str
    tool_calls: list[dict]
    reasoning: str
    finish_reason: str
    max_output_tokens: int | None
    source: dict
    usage: dict


def chat_turn_result(messages, settings=None, *, tools=None) -> TextTurnResult:
    operation = current_operation.get()
    if operation:
        operation.check()
    row = resolve_connection(settings)
    normalized = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, list):
            parts = [part for part in content if isinstance(part, dict)]
            for part in parts:
                if part.get("type") == "image_url":
                    image_obj = part.get("image_url")
                    url = image_obj.get("url") if isinstance(image_obj, dict) else None
                    if not isinstance(url, str) or not url.strip():
                        raise ValueError("图片参数 image_url 格式无效")
            if any(part.get("type") in ("image", "image_url") for part in parts) and row.get("supports_images") is not True:
                raise ValueError("此供应商尚未确认支持视觉，请选择支持图片的文本模型或去掉参考图")
            content = [
                image_part(part["image_url"]["url"].strip(), row)
                if part.get("type") == "image_url"
                else part
                for part in parts
            ]
        normalized.append({**message, "content": content})
    guidance = prompt_guidance.get()
    if guidance:
        system = next((message for message in normalized if message.get('role') == 'system' and isinstance(message.get('content'), str)), None)
        if system:
            system['content'] += '\n\n' + guidance
        else:
            normalized.insert(0, {'role': 'system', 'content': guidance})
    options = {"stream": row.get("text_stream", True)}
    if tools is not None:
        options["tools"] = tools
    model = ProviderModel(row, cancel=operation.event if operation else None)
    try:
        result = model.complete({}, normalized, options, lambda _: None)
    except Exception:
        if operation and operation.event.is_set():
            raise TextCancelled() from None
        raise
    if operation:
        operation.check()
    tool_calls = getattr(model, "last_tool_calls", []) or []
    if not (isinstance(result, str) and result.strip()) and not tool_calls:
        raise ValueError("文本接口未返回有效内容；未自动重试")
    return TextTurnResult(
        text=result if isinstance(result, str) else "",
        tool_calls=tool_calls,
        reasoning=str(getattr(model, "last_reasoning", "") or ""),
        finish_reason=str(getattr(model, "last_finish_reason", "") or ""),
        max_output_tokens=row["max_output_tokens"],
        source={key: row[key] for key in ("id", "name", "model", "protocol")},
        usage=dict(getattr(model, "last_usage", {}) or {}),
    )


def chat_result(messages, settings=None):
    result = chat_turn_result(messages, settings)
    if not result.text.strip():
        raise ValueError("文本接口未返回有效内容；未自动重试")
    return TextResult(
        text=result.text,
        finish_reason=result.finish_reason,
        max_output_tokens=result.max_output_tokens,
        source=result.source,
    )


def chat(messages, settings=None):
    return chat_result(messages, settings).text


def _validate_remote_image_url(url: str) -> tuple[str, tuple[str, ...]]:
    parsed = urlsplit(url)
    if (
        parsed.scheme not in ("https", "http")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("参考图地址无效，请使用项目图片或 http(s) 图片链接")

    hostname = parsed.hostname.rstrip(".").lower()
    if hostname == "localhost" or hostname.endswith(".localhost"):
        raise ValueError("参考图地址不允许访问本机或内网地址")

    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except (OSError, ValueError):
        raise ValueError("参考图读取失败：无法解析图片地址；未调用模型") from None
    if not infos:
        raise ValueError("参考图读取失败：无法解析图片地址；未调用模型")

    validated_ips: list[str] = []
    for _, _, _, _, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise ValueError("参考图地址不允许访问本机或内网地址")
        ip_text = str(ip)
        if ip_text not in validated_ips:
            validated_ips.append(ip_text)

    return hostname, tuple(validated_ips)


def image_part(url, connection):
    if url.startswith("data:image/") and ";base64," in url:
        header, data = url.split(";base64,", 1)
        return {"type": "image", "media_type": header[5:], "data": data}
    # Native protocols need inline images. Fetch only the user's supplied image,
    # with the selected proxy policy and without any supplier authorization.
    hostname, validated_ips = _validate_remote_image_url(url)
    try:
        with network.using(connection), network.pin_host(hostname, validated_ips):
            with network.open(Request(url, headers={"Accept": "image/*"}), timeout=15) as response:
                raw = response.read(10 * 1024 * 1024 + 1)
        if len(raw) > 10 * 1024 * 1024:
            raise ValueError("图片过大")
        with Image.open(BytesIO(raw)) as picture:
            mime = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif"}.get(picture.format)
            picture.verify()
        if not mime:
            raise ValueError("图片类型不支持")
        return {"type": "image", "media_type": mime, "data": base64.b64encode(raw).decode("ascii")}
    except Exception:
        raise ValueError("参考图读取失败：请使用可访问的 PNG/JPEG/WebP/GIF 图片（最多10MB）；未调用模型") from None
