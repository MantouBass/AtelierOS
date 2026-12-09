# SPDX-License-Identifier: MIT
"""Defaults and registration links for online and local provider presets."""

from collections.abc import Mapping
from typing import Any

__all__ = [
    "PROVIDER_PRESETS",
    "provider_preset",
    "provider_presets_payload",
    "provider_preset_key_url",
    "apply_preset_values",
]

PROVIDER_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "abbr": "DS",
        "kind": "online",
        "base_url": "https://api.deepseek.com",
        "request_format": "openai_chat",
        "model": "deepseek-chat",
        "key_url": "https://platform.deepseek.com/",
        "key_required": True,
        "hint": "在 DeepSeek 开放平台创建 API 密钥，填入后即可使用默认对话模型。",
    },
    {
        "id": "kimi",
        "name": "Kimi（月之暗面）",
        "abbr": "K",
        "kind": "online",
        "base_url": "https://api.moonshot.cn/v1",
        "request_format": "openai_chat",
        "model": "kimi-k2-0905-preview",
        "key_url": "https://platform.moonshot.cn/",
        "key_required": True,
        "hint": "使用月之暗面开放平台的 API 密钥，模型可改为账户已开通的型号。",
    },
    {
        "id": "zhipu",
        "name": "智谱 GLM",
        "abbr": "GLM",
        "kind": "online",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "request_format": "openai_chat",
        "model": "glm-4.6",
        "key_url": "https://open.bigmodel.cn/",
        "key_required": True,
        "hint": "在智谱开放平台创建 API 密钥，并确认账户已开通所选 GLM 模型。",
    },
    {
        "id": "qwen",
        "name": "通义千问（阿里云百炼）",
        "abbr": "Q",
        "kind": "online",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "request_format": "openai_chat",
        "model": "qwen-plus",
        "key_url": "https://bailian.console.aliyun.com/",
        "key_required": True,
        "hint": "在阿里云百炼创建 API 密钥，并选用与接口地址同地域的密钥。",
    },
    {
        "id": "ark",
        "name": "火山方舟（豆包）",
        "abbr": "方舟",
        "kind": "online",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "request_format": "openai_chat",
        "model": "doubao-seed-1-6",
        "key_url": "https://www.volcengine.com/product/ark",
        "key_required": True,
        "hint": "使用火山方舟的 API 密钥。如果通过推理接入点调用，请填写对应的接入点 ID。",
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "abbr": "OA",
        "kind": "online",
        "base_url": "https://api.openai.com/v1",
        "request_format": "openai_chat",
        "model": "gpt-5-mini",
        "key_url": "https://platform.openai.com/",
        "key_required": True,
        "hint": "在 OpenAI 平台创建项目 API 密钥，并确认该项目可访问所选模型。",
    },
    {
        "id": "claude",
        "name": "Claude（Anthropic）",
        "abbr": "C",
        "kind": "online",
        "base_url": "https://api.anthropic.com",
        "request_format": "claude",
        "model": "claude-sonnet-4-5",
        "key_url": "https://console.anthropic.com/",
        "key_required": True,
        "hint": "在 Anthropic 控制台创建 API 密钥，使用 Claude 原生接口格式。",
    },
    {
        "id": "gemini",
        "name": "Gemini（Google）",
        "abbr": "G",
        "kind": "online",
        "base_url": "https://generativelanguage.googleapis.com",
        "request_format": "gemini",
        "model": "gemini-2.5-flash",
        "key_url": "https://aistudio.google.com/",
        "key_required": True,
        "hint": "在 Google AI Studio 创建 Gemini API 密钥，再填入此处。",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "abbr": "OR",
        "kind": "online",
        "base_url": "https://openrouter.ai/api/v1",
        "request_format": "openai_chat",
        "model": "openai/gpt-5-mini",
        "key_url": "https://openrouter.ai/",
        "key_required": True,
        "hint": "使用 OpenRouter API 密钥，填写模型目录中带供应商前缀的完整模型 ID。",
    },
    {
        "id": "siliconflow",
        "name": "硅基流动（SiliconFlow）",
        "abbr": "SF",
        "kind": "online",
        "base_url": "https://api.siliconflow.cn/v1",
        "request_format": "openai_chat",
        "model": "deepseek-ai/DeepSeek-V3",
        "key_url": "https://cloud.siliconflow.cn/",
        "key_required": True,
        "hint": "在硅基流动控制台创建 API 密钥，并从模型列表复制完整模型 ID。",
    },
    {
        "id": "custom",
        "name": "自定义（OpenAI 兼容或其他）",
        "abbr": "…",
        "kind": "online",
        "base_url": "",
        "request_format": "openai_chat",
        "model": "",
        "key_url": "",
        "key_required": True,
        "hint": "按供应商文档填写接口地址、请求格式、模型 ID 和 API 密钥。",
    },
    {
        "id": "ollama",
        "name": "本机 Ollama",
        "abbr": "OI",
        "kind": "local",
        "base_url": "http://127.0.0.1:11434/v1",
        "request_format": "ollama",
        "model": "",
        "key_url": "",
        "key_required": False,
        "hint": "需先在本机运行 Ollama 服务（默认端口 11434）。",
    },
    {
        "id": "lm_studio",
        "name": "本机 LM Studio",
        "abbr": "LM",
        "kind": "local",
        "base_url": "http://127.0.0.1:1234/v1",
        "request_format": "lm_studio",
        "model": "",
        "key_url": "",
        "key_required": False,
        "hint": "需先在 LM Studio 启动 Local Server（默认端口 1234）。",
    },
    {
        "id": "llama_cpp",
        "name": "本机 llama.cpp",
        "abbr": "LC",
        "kind": "local",
        "base_url": "http://127.0.0.1:8080/v1",
        "request_format": "llama_cpp",
        "model": "",
        "key_url": "",
        "key_required": False,
        "hint": "需先启动本机 llama-server（默认端口 8080）。",
    },
    {
        "id": "unsloth",
        "name": "本机 Unsloth",
        "abbr": "UN",
        "kind": "local",
        "base_url": "http://127.0.0.1:8000",
        "request_format": "unsloth",
        "model": "",
        "key_url": "",
        "key_required": False,
        "hint": "需先启动本机 Unsloth / OpenAI 兼容服务（默认端口 8000）。",
    },
)


def provider_preset(preset_id: str) -> dict[str, Any] | None:
    for item in PROVIDER_PRESETS:
        if item["id"] == preset_id:
            return dict(item)
    return None


def provider_presets_payload() -> list[dict[str, Any]]:
    return [dict(item) for item in PROVIDER_PRESETS]


def provider_preset_key_url(preset_id: str) -> str:
    preset = provider_preset(preset_id)
    return preset["key_url"] if preset is not None else ""


def apply_preset_values(values: Mapping[str, Any]) -> dict[str, Any]:
    resolved = dict(values)
    preset_id = resolved.get("preset_id")
    if preset_id is None or preset_id == "":
        return resolved

    preset = provider_preset(preset_id)
    if preset is None:
        raise ValueError(f"未知的供应商预设：{preset_id}")

    for field in ("kind", "name", "base_url", "request_format", "model"):
        value = resolved.get(field)
        if value is None or value == "":
            resolved[field] = preset[field]
    if preset["kind"] == "local" and not resolved.get("local_backend"):
        resolved["local_backend"] = preset["id"]
    return resolved
