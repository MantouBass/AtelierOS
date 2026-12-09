# SPDX-License-Identifier: MIT
"""Helpers for accessing online and local model providers."""

from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass, field
from http.client import HTTPException
from typing import Any
from uuid import uuid4

from . import network


_CHAT_FORMATS = frozenset({"openai_chat", "ollama", "lm_studio", "llama_cpp", "unsloth"})
_ALLOWED_FORMATS = _CHAT_FORMATS | {"codex_responses", "gemini", "claude"}
_REASONING_EFFORTS = frozenset({"minimal", "low", "medium", "high", "xhigh"})
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _nonneg_int(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _split_root_base(base_url: str) -> tuple[str, str]:
    base = base_url.strip().rstrip("/")
    root = re.sub(r"/v1(?:beta)?$", "", base)
    return root, base


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _as_text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _normalized_reason(value: Any) -> str:
    return value.strip().lower() if isinstance(value, str) else ""


def _extract_http_error(exc: urllib.error.HTTPError) -> str:
    raw = exc.read(4096).decode("utf-8", errors="replace").strip()
    try:
        payload = _as_dict(json.loads(raw))
    except json.JSONDecodeError:
        payload = {}

    error = payload.get("error")
    messages = (_as_dict(error).get("message"), error, payload.get("message"), payload.get("detail"))
    for value in messages:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return raw or str(exc.reason or "")


def _headers_for(request_format: str, api_key: str) -> dict[str, str]:
    headers = {"User-Agent": _USER_AGENT}
    if request_format == "gemini":
        if api_key:
            headers["x-goog-api-key"] = api_key
    elif request_format == "claude":
        headers["anthropic-version"] = "2023-06-01"
        if api_key:
            headers["x-api-key"] = api_key
    elif api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _models_url(request_format: str, base_url: str) -> str:
    root, base = _split_root_base(base_url)
    if request_format == "gemini":
        return f"{root}/v1beta/models"
    if request_format == "claude":
        base = base.removesuffix("/messages")
    else:
        base = re.sub(r"/(?:chat/completions|responses)$", "", base)
    if re.search(r"/v\d+$", base):
        return f"{base}/models"
    return f"{base}/v1/models"


def _completion_url(request_format: str, base_url: str, model: str, stream: bool) -> str:
    root, base = _split_root_base(base_url)
    if request_format == "gemini":
        url = f"{root}/v1beta/models/{urllib.parse.quote(model, safe='')}:streamGenerateContent"
        return f"{url}?alt=sse" if stream else url

    endpoint = "/chat/completions" if request_format in _CHAT_FORMATS else {
        "codex_responses": "/responses",
        "claude": "/messages",
    }.get(request_format)
    if endpoint is None:
        raise ValueError("Unsupported request_format")
    if base.endswith(endpoint):
        return base
    if re.search(r"/v\d+$", base):
        return f"{base}{endpoint}"
    return f"{base}/v1{endpoint}"


def _normalize_parts(content: Any) -> list[dict[str, str]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    if not isinstance(content, list):
        return []

    parts = []
    for item in content:
        if isinstance(item, str):
            parts.append({"type": "text", "text": item})
            continue
        part = _as_dict(item)
        part_type = part.get("type")
        if part_type == "text":
            parts.append({"type": "text", "text": str(part.get("text", ""))})
        elif part_type == "image" and "data" in part:
            parts.append({
                "type": "image",
                "media_type": str(part.get("media_type") or "image/png"),
                "data": str(part["data"]),
            })
        elif part_type == "image_url":
            url = _as_dict(part.get("image_url")).get("url")
            if not isinstance(url, str) or not url:
                continue
            data_uri = re.fullmatch(r"data:([^;,]+);base64,(.*)", url, re.IGNORECASE | re.DOTALL)
            if data_uri:
                media_type, data = data_uri.groups()
                parts.append({"type": "image", "media_type": media_type, "data": data})
            else:
                parts.append({"type": "image_url", "url": url})
    return parts


def _tool_arguments(value: Any, *, preserve_raw: bool = False) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (ValueError, RecursionError):
            parsed = None
        if preserve_raw and not isinstance(parsed, dict) and value.strip():
            return {"_raw": value}
        return _as_dict(parsed)
    return _as_dict(value)


def _wire_arguments(call: dict[str, Any]) -> str:
    value = call.get("arguments")
    return value if isinstance(value, str) else json.dumps(value or {}, ensure_ascii=False)


def _build_payload(
    request_format: str,
    model: str,
    messages: list[dict[str, Any]],
    profile: dict[str, Any],
    params: dict[str, Any],
    stream: bool,
) -> dict[str, Any]:
    temperature = params.get("temperature")
    max_tokens = params.get("max_tokens")
    has_max_tokens = type(max_tokens) is int and max_tokens > 0
    reasoning_enabled = params.get("reasoning_enabled", True)
    effort = profile.get("reasoning_effort")
    valid_effort = (
        effort
        if isinstance(effort, str) and effort in _REASONING_EFFORTS and reasoning_enabled
        else None
    )
    declarations = [
        {
            "name": tool["name"],
            "description": tool.get("description", ""),
            "parameters": tool.get("parameters") or {"type": "object", "properties": {}},
        }
        for tool in _as_list(params.get("tools"))
    ]

    def image_url(part: dict[str, str]) -> str:
        if part["type"] == "image_url":
            return part["url"]
        return f"data:{part['media_type']};base64,{part['data']}"

    def chat_part(part: dict[str, str]) -> dict[str, Any]:
        if part["type"] == "text":
            return part
        return {"type": "image_url", "image_url": {"url": image_url(part)}}

    def response_part(part: dict[str, str], is_assistant: bool) -> dict[str, Any]:
        if part["type"] == "text":
            return {"type": "output_text" if is_assistant else "input_text", "text": part["text"]}
        return {"type": "input_image", "image_url": image_url(part)}

    payload: dict[str, Any]
    is_chat = request_format in _CHAT_FORMATS
    if is_chat or request_format == "codex_responses":
        instructions: list[str] = []
        rows = []
        for message in messages:
            role = message.get("role", "user")
            content = message.get("content")
            parts = _normalize_parts(content)
            if role == "tool":
                text = "".join(part["text"] for part in parts if part["type"] == "text")
                call_id = message.get("tool_call_id", "")
                if is_chat:
                    rows.append({"role": "tool", "tool_call_id": call_id, "content": text})
                else:
                    rows.append({"type": "function_call_output", "call_id": call_id, "output": text})
                continue

            calls = _as_list(message.get("tool_calls")) if role == "assistant" else []
            reasoning = _as_text(message.get("reasoning_content")) or _as_text(message.get("reasoning"))
            if is_chat:
                if not isinstance(content, str):
                    content = [chat_part(part) for part in parts]
                row = {"role": role, "content": content}
                if calls:
                    if not content:
                        row["content"] = None
                    row["tool_calls"] = [
                        {
                            "id": call["id"],
                            "type": "function",
                            "function": {"name": call["name"], "arguments": _wire_arguments(call)},
                        }
                        for call in calls
                    ]
                    if reasoning_enabled:
                        row["reasoning_content"] = reasoning or "(no reasoning content)"
                rows.append(row)
                continue

            if role in ("system", "developer"):
                instructions.extend(part["text"] for part in parts if part["type"] == "text" and part["text"])
                continue
            if calls and reasoning:
                rows.append({"type": "reasoning", "summary": [{"type": "summary_text", "text": reasoning}]})
            if parts or not calls:
                rows.append({"role": role, "content": [response_part(part, role == "assistant") for part in parts]})
            rows.extend(
                {
                    "type": "function_call",
                    "call_id": call["id"],
                    "name": call["name"],
                    "arguments": _wire_arguments(call),
                }
                for call in calls
            )

        payload = {"model": model, "stream": stream, "messages" if is_chat else "input": rows}
        if declarations:
            if is_chat:
                payload["tools"] = [{"type": "function", "function": tool} for tool in declarations]
            else:
                payload["tools"] = [{"type": "function", **tool, "strict": False} for tool in declarations]
        if is_chat and stream:
            payload["stream_options"] = {"include_usage": True}
        if instructions:
            payload["instructions"] = "\n\n".join(instructions)
        if temperature is not None:
            payload["temperature"] = temperature
        if has_max_tokens:
            payload["max_tokens" if is_chat else "max_output_tokens"] = max_tokens
        if valid_effort is not None:
            if is_chat:
                payload["reasoning_effort"] = valid_effort
            else:
                payload["reasoning"] = {"effort": valid_effort}
        return payload

    if request_format not in {"gemini", "claude"}:
        raise ValueError("Unsupported request_format")

    system_text: list[str] = []
    conversation: list[dict[str, Any]] = []
    is_gemini = request_format == "gemini"
    block_key = "parts" if is_gemini else "content"
    previous_was_tool = False
    for message in messages:
        role = message.get("role", "user")
        parts = _normalize_parts(message.get("content"))
        if role in {"system", "developer"}:
            system_text.extend(part["text"] for part in parts if part["type"] == "text")
            continue
        if role == "tool":
            text = "".join(part["text"] for part in parts if part["type"] == "text")
            if is_gemini:
                block = {"functionResponse": {
                    "name": message.get("name") or message.get("tool_name") or "tool",
                    "response": {"result": text},
                }}
            else:
                block = {
                    "type": "tool_result",
                    "tool_use_id": message.get("tool_call_id", ""),
                    "content": text,
                }
            if previous_was_tool:
                conversation[-1][block_key].append(block)
            else:
                conversation.append({"role": "user", block_key: [block]})
            previous_was_tool = True
            continue
        previous_was_tool = False

        blocks = []
        for part in parts:
            if is_gemini:
                if part["type"] == "text":
                    blocks.append({"text": part["text"]})
                elif part["type"] == "image":
                    blocks.append({"inlineData": {"mimeType": part["media_type"], "data": part["data"]}})
                else:
                    blocks.append({"fileData": {"fileUri": part["url"]}})
            elif part["type"] == "text":
                blocks.append(part)
            elif part["type"] == "image":
                blocks.append({
                    "type": "image",
                    "source": {"type": "base64", "media_type": part["media_type"], "data": part["data"]},
                })
            else:
                blocks.append({"type": "image", "source": {"type": "url", "url": part["url"]}})

        native_role = "user"
        if role == "assistant":
            native_role = "model" if is_gemini else "assistant"
            for call in _as_list(message.get("tool_calls")):
                arguments = _tool_arguments(call.get("arguments"))
                if is_gemini:
                    blocks.append({"functionCall": {"name": call["name"], "args": arguments}})
                else:
                    blocks.append({"type": "tool_use", "id": call["id"], "name": call["name"], "input": arguments})
        conversation.append({"role": native_role, block_key: blocks})

    if is_gemini:
        payload = {"contents": conversation}
        if declarations:
            payload["tools"] = [{"functionDeclarations": declarations}]
        if system_text:
            payload["systemInstruction"] = {"parts": [{"text": text} for text in system_text]}
        generation_config = {}
        if temperature is not None:
            generation_config["temperature"] = temperature
        if has_max_tokens:
            generation_config["maxOutputTokens"] = max_tokens
        if generation_config:
            payload["generationConfig"] = generation_config
        return payload

    payload = {"model": model, "messages": conversation, "stream": stream, "max_tokens": max_tokens if has_max_tokens else 4096}
    if declarations:
        payload["tools"] = [
            {"name": tool["name"], "description": tool["description"], "input_schema": tool["parameters"]}
            for tool in declarations
        ]
    if system_text:
        payload["system"] = "\n\n".join(system_text)
    if temperature is not None:
        payload["temperature"] = temperature
    return payload


def _extract_chunk_deltas(request_format: str, chunk: dict[str, Any], is_sse: bool) -> tuple[str, str]:
    if request_format in _CHAT_FORMATS:
        choices = _as_list(chunk.get("choices"))
        if not choices:
            return "", ""
        choice = _as_dict(choices[0])
        node = _as_dict(choice.get("delta")) or _as_dict(choice.get("message"))
        content = node.get("content")
        if isinstance(content, list):
            text = "".join(_as_text(_as_dict(block).get("text")) for block in content)
        else:
            text = _as_text(content)
        reasoning = node.get("reasoning_content") or node.get("reasoning") or node.get("reasoning_text")
        return text, _as_text(reasoning)

    if request_format == "codex_responses":
        chunk_type = chunk.get("type")
        if chunk_type == "response.output_text.delta":
            return _as_text(chunk.get("delta")), ""
        if chunk_type in ("response.reasoning_summary_text.delta", "response.reasoning_text.delta", "response.reasoning.delta"):
            return "", _as_text(chunk.get("delta"))
        if chunk_type and is_sse:
            return "", ""

        response = _as_dict(chunk.get("response")) or chunk
        output_text = _as_text(response.get("output_text"))
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        for output_item in _as_list(response.get("output")):
            item = _as_dict(output_item)
            if not output_text:
                for content_block in _as_list(item.get("content")):
                    block = _as_dict(content_block)
                    if block.get("type") in ("output_text", "text"):
                        text_parts.append(_as_text(block.get("text")))
            for summary_block in _as_list(item.get("summary")):
                block = _as_dict(summary_block)
                if block.get("type") == "summary_text":
                    reasoning_parts.append(_as_text(block.get("text")))
        return output_text or "".join(text_parts), "".join(reasoning_parts)

    if request_format == "gemini":
        candidates = _as_list(chunk.get("candidates"))
        if not candidates:
            return "", ""
        content = _as_dict(_as_dict(candidates[0]).get("content"))
        text_parts = []
        reasoning_parts = []
        for content_part in _as_list(content.get("parts")):
            part = _as_dict(content_part)
            parts = reasoning_parts if part.get("thought") is True else text_parts
            parts.append(_as_text(part.get("text")))
        return "".join(text_parts), "".join(reasoning_parts)

    if request_format == "claude":
        chunk_type = chunk.get("type")
        if chunk_type == "content_block_delta":
            delta = _as_dict(chunk.get("delta"))
            return _as_text(delta.get("text")), _as_text(delta.get("thinking"))
        if chunk_type == "content_block_start":
            block = _as_dict(chunk.get("content_block"))
            return _as_text(block.get("text")), _as_text(block.get("thinking"))
        if not is_sse:
            text_parts = []
            reasoning_parts = []
            for content_block in _as_list(chunk.get("content")):
                block = _as_dict(content_block)
                if block.get("type") == "text":
                    text_parts.append(_as_text(block.get("text")))
                elif block.get("type") == "thinking":
                    reasoning_parts.append(_as_text(block.get("thinking")))
            return "".join(text_parts), "".join(reasoning_parts)

    return "", ""


@dataclass
class _ToolCall:
    id: str = ""
    name: str = ""
    arguments: Any = None

    def append_arguments(self, value: Any) -> None:
        if isinstance(value, dict):
            self.arguments = value
        elif isinstance(value, str) and value:
            self.arguments = _as_text(self.arguments) + value


def _chat_tool_calls(chunks: list[dict[str, Any]]) -> Iterable[_ToolCall]:
    calls: dict[int, _ToolCall] = {}
    for chunk in chunks:
        choices = _as_list(chunk.get("choices"))
        if not choices:
            continue
        choice = _as_dict(choices[0])
        delta = _as_dict(choice.get("delta"))
        node = delta or _as_dict(choice.get("message"))
        for position, raw_call in enumerate(_as_list(node.get("tool_calls"))):
            item = _as_dict(raw_call)
            index = _nonneg_int(item.get("index"))
            index = position if index is None else index
            function = _as_dict(item.get("function"))
            if delta:
                call = calls.setdefault(index, _ToolCall())
                call.id += _as_text(item.get("id"))
                call.name += _as_text(function.get("name"))
                call.append_arguments(function.get("arguments"))
            else:
                calls[index] = _ToolCall(
                    _as_text(item.get("id")), _as_text(function.get("name")), function.get("arguments")
                )
    return (calls[index] for index in sorted(calls))


def _responses_tool_calls(chunks: list[dict[str, Any]]) -> list[_ToolCall]:
    calls: list[_ToolCall] = []
    by_index: dict[int, _ToolCall] = {}
    by_item_id: dict[str, _ToolCall] = {}

    def call_for(index: int | None, item_id: str) -> _ToolCall:
        call = by_item_id.get(item_id)
        if call is None and index is not None:
            call = by_index.get(index)
        if call is None:
            call = _ToolCall(id=item_id)
            calls.append(call)
        if item_id:
            by_item_id[item_id] = call
        if index is not None:
            by_index[index] = call
        return call

    def collect_item(raw_item: Any, index: int | None) -> None:
        item = _as_dict(raw_item)
        if item.get("type") != "function_call":
            return
        item_id = _as_text(item.get("id"))
        call_id = _as_text(item.get("call_id"))
        call = call_for(index, item_id or call_id)
        call.id = call_id or call.id or item_id
        call.name = _as_text(item.get("name")) or call.name
        arguments = item.get("arguments")
        if isinstance(arguments, (str, dict)) and arguments:
            call.arguments = arguments

    for chunk in chunks:
        kind = chunk.get("type")
        index = _nonneg_int(chunk.get("output_index"))
        if kind in ("response.output_item.added", "response.output_item.done"):
            collect_item(chunk.get("item"), index)
        elif kind in ("response.function_call_arguments.delta", "response.function_call_arguments.done"):
            item_id = _as_text(chunk.get("item_id")) or _as_text(chunk.get("call_id"))
            if index is None and not item_id:
                continue
            call = call_for(index, item_id)
            call.id = _as_text(chunk.get("call_id")) or call.id
            call.name = _as_text(chunk.get("name")) or call.name
            if kind == "response.function_call_arguments.delta":
                call.append_arguments(chunk.get("delta"))
            elif isinstance(chunk.get("arguments"), (str, dict)):
                call.arguments = chunk["arguments"]
        else:
            response = _as_dict(chunk.get("response")) or chunk
            for position, item in enumerate(_as_list(response.get("output"))):
                collect_item(item, position)
    return calls


def _claude_tool_calls(chunks: list[dict[str, Any]]) -> Iterable[_ToolCall]:
    calls: dict[int, _ToolCall] = {}
    for chunk in chunks:
        kind = chunk.get("type")
        index = _nonneg_int(chunk.get("index"))
        index = 0 if index is None else index
        if kind == "content_block_delta":
            delta = _as_dict(chunk.get("delta"))
            if delta.get("type") == "input_json_delta" and index in calls:
                calls[index].append_arguments(delta.get("partial_json"))
            continue

        if kind == "content_block_start":
            blocks = [(index, chunk.get("content_block"))]
        else:
            blocks = enumerate(_as_list(chunk.get("content")))
        for position, raw_block in blocks:
            block = _as_dict(raw_block)
            if block.get("type") == "tool_use":
                calls[position] = _ToolCall(
                    _as_text(block.get("id")), _as_text(block.get("name")), block.get("input")
                )
    return (calls[index] for index in sorted(calls))


def _gemini_tool_calls(chunks: list[dict[str, Any]]) -> Iterable[_ToolCall]:
    for chunk in chunks:
        candidates = _as_list(chunk.get("candidates"))
        if not candidates:
            continue
        content = _as_dict(_as_dict(candidates[0]).get("content"))
        for part in _as_list(content.get("parts")):
            call = _as_dict(_as_dict(part).get("functionCall"))
            if call:
                yield _ToolCall(_as_text(call.get("id")), _as_text(call.get("name")), call.get("args"))


def _extract_tool_calls(request_format: str, chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if request_format in _CHAT_FORMATS:
        calls = _chat_tool_calls(chunks)
    elif request_format == "codex_responses":
        calls = _responses_tool_calls(chunks)
    elif request_format == "claude":
        calls = _claude_tool_calls(chunks)
    else:
        calls = _gemini_tool_calls(chunks)

    return [
        {
            "id": call.id or f"call_{index}",
            "name": call.name,
            "arguments": _tool_arguments(call.arguments, preserve_raw=True),
        }
        for index, call in enumerate(calls)
        if call.name.strip()
    ]


class ModelRuntime:
    def __init__(self) -> None:
        self._local = threading.local()

    @property
    def last_finish_reason(self) -> str:
        return getattr(self._local, "last_finish_reason", "")

    @property
    def last_usage(self) -> dict[str, int]:
        return getattr(self._local, "last_usage", {}).copy()

    @property
    def last_reasoning(self) -> str:
        return getattr(self._local, "last_reasoning", "")

    @property
    def last_tool_calls(self) -> list[dict[str, Any]]:
        return [call.copy() for call in getattr(self._local, "last_tool_calls", [])]

    @property
    def last_diagnostics(self) -> dict[str, Any]:
        return getattr(self._local, "last_diagnostics", {}).copy()

    def complete(
        self,
        profile: dict[str, Any],
        messages: list[dict[str, Any]],
        params: dict[str, Any] | None = None,
        event: Callable[[dict[str, Any]], None] | None = None,
    ) -> str:
        self._local.last_tool_calls = []
        request_format = profile.get("request_format")
        if not isinstance(request_format, str) or request_format not in _ALLOWED_FORMATS:
            raise ValueError("Unsupported request_format")
        base_url = profile.get("base_url")
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("base_url is required")
        model = profile.get("model")
        if not isinstance(model, str) or not model.strip():
            raise ValueError("model is required")
        model = model.strip()

        params = params or {}
        stream = bool(params.get("stream", False))
        cancel_event = params.get("cancel_event")

        def check_cancelled() -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("任务已取消")

        check_cancelled()
        url = _completion_url(request_format, base_url, model, stream)
        api_key = profile.get("api_key")
        headers = _headers_for(request_format, api_key if isinstance(api_key, str) else "")
        headers.update({
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if stream else "application/json",
        })
        payload = _build_payload(request_format, model, messages, profile, params, stream)
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        timeout = params.get("request_timeout_seconds") or profile.get("timeout") or 600

        chunks: list[dict[str, Any]] = []
        text_parts: list[str] = []
        reasoning_parts: list[str] = []

        def collect_chunk(chunk: Any, *, is_sse: bool) -> None:
            if not isinstance(chunk, dict):
                return
            chunks.append(chunk)
            use_completed_response = (
                request_format == "codex_responses"
                and is_sse
                and not text_parts
                and chunk.get("type") in ("response.completed", "response.done")
            )
            text_piece, reasoning_piece = _extract_chunk_deltas(request_format, chunk, is_sse and not use_completed_response)
            if text_piece:
                text_parts.append(text_piece)
                if callable(event):
                    event({"type": "text_delta", "text": text_piece})
            if reasoning_piece and not (use_completed_response and reasoning_parts):
                reasoning_parts.append(reasoning_piece)
                if callable(event):
                    event({"type": "reasoning_delta", "text": reasoning_piece})

        def collect_sse(lines: Iterable[bytes]) -> None:
            for line in lines:
                check_cancelled()
                line = line.strip()
                if line.startswith(b"data:"):
                    data = line[len(b"data:"):].strip()
                    if data and data != b"[DONE]":
                        collect_chunk(json.loads(data), is_sse=True)

        try:
            with network.scoped_open()(req, timeout=timeout) as resp:
                content_type = resp.headers.get("Content-Type", "")
                if "text/event-stream" in content_type.lower():
                    collect_sse(resp)
                else:
                    raw = resp.read()
                    check_cancelled()
                    if raw.lstrip().startswith(b"data:"):
                        collect_sse(raw.splitlines())
                    else:
                        result = json.loads(raw)
                        for chunk in result if isinstance(result, list) else [result]:
                            check_cancelled()
                            collect_chunk(chunk, is_sse=False)
        except urllib.error.HTTPError as exc:
            raise ValueError(f"HTTP {exc.code}: {_extract_http_error(exc)}") from None

        check_cancelled()
        final_text = "".join(text_parts)
        final_reasoning = "".join(reasoning_parts)
        final_tool_calls = _extract_tool_calls(request_format, chunks)
        finish_reason = self._online_finish_reason(request_format, chunks)
        usage = self._online_usage(request_format, chunks)
        self._local.last_finish_reason = finish_reason
        self._local.last_usage = usage
        self._local.last_reasoning = final_reasoning
        self._local.last_tool_calls = final_tool_calls
        self._local.last_diagnostics = {
            "request_format": request_format,
            "model": model,
            "endpoint": url,
            "stream": stream,
            "finish_reason": finish_reason,
            "usage": dict(usage),
            "reasoning_chars": len(final_reasoning),
        }
        if not final_text.strip() and not final_tool_calls:
            raise ValueError("供应商未返回有效内容")
        return final_text

    @staticmethod
    def _online_finish_reason(request_format: str, result: Any) -> str:
        chunks = result if isinstance(result, list) else [result]
        latest = ""
        for chunk in chunks:
            if not isinstance(chunk, dict):
                continue

            reason = ""
            if request_format in _CHAT_FORMATS:
                choices = chunk.get("choices")
                if isinstance(choices, list) and choices:
                    reason = _normalized_reason(_as_dict(choices[0]).get("finish_reason"))
            elif request_format == "codex_responses":
                response = chunk.get("response")
                if not isinstance(response, dict):
                    response = chunk
                details = _as_dict(response.get("incomplete_details"))
                reason = _normalized_reason(details.get("reason"))
                if reason == "max_output_tokens":
                    reason = "length"
                elif not reason:
                    reason = _normalized_reason(response.get("status"))
                    if reason == "completed":
                        reason = "stop"
            elif request_format == "gemini":
                candidates = chunk.get("candidates")
                if isinstance(candidates, list) and candidates:
                    reason = _normalized_reason(_as_dict(candidates[0]).get("finishReason"))
                if reason == "max_tokens":
                    reason = "length"
                elif reason in {"safety", "recitation", "prohibited_content", "blocklist", "spii", "image_safety"}:
                    reason = "content_filter"
            elif request_format == "claude":
                reason = (
                    _normalized_reason(_as_dict(chunk.get("delta")).get("stop_reason"))
                    or _normalized_reason(chunk.get("stop_reason"))
                    or _normalized_reason(_as_dict(chunk.get("message")).get("stop_reason"))
                )
                if reason == "max_tokens":
                    reason = "length"
                elif reason in {"end_turn", "stop_sequence"}:
                    reason = "stop"

            if reason:
                latest = reason
        return latest

    @staticmethod
    def _online_usage(
        request_format: str, result: Any, *, preserve_missing: bool = False
    ) -> dict[str, int]:
        chunks = result if isinstance(result, list) else [result]
        usage_out: dict[str, int] = {}
        fields: tuple[tuple[str, ...], ...]

        for chunk in chunks:
            if not isinstance(chunk, dict):
                continue

            if request_format in _CHAT_FORMATS:
                sources = [chunk.get("usage")]
                fields = (
                    ("input_tokens", "prompt_tokens"),
                    ("output_tokens", "completion_tokens"),
                    ("total_tokens", "total_tokens"),
                )
            elif request_format == "codex_responses":
                response = chunk.get("response")
                if not isinstance(response, dict):
                    response = chunk
                sources = [response.get("usage")]
                fields = (
                    ("input_tokens", "input_tokens", "prompt_tokens"),
                    ("output_tokens", "output_tokens", "completion_tokens"),
                    ("total_tokens", "total_tokens"),
                )
            elif request_format == "gemini":
                sources = [chunk.get("usageMetadata")]
                fields = (
                    ("input_tokens", "promptTokenCount"),
                    ("output_tokens", "candidatesTokenCount"),
                    ("total_tokens", "totalTokenCount"),
                )
            elif request_format == "claude":
                sources = [_as_dict(chunk.get("message")).get("usage"), chunk.get("usage")]
                fields = (
                    ("input_tokens", "input_tokens"),
                    ("output_tokens", "output_tokens"),
                    ("total_tokens", "total_tokens"),
                )
            else:
                continue

            for usage in sources:
                if not isinstance(usage, dict):
                    continue
                for target, *keys in fields:
                    for key in keys:
                        value = _nonneg_int(usage.get(key))
                        if value is not None:
                            usage_out[target] = value
                            break

        if usage_out and not preserve_missing:
            usage_out.setdefault("input_tokens", 0)
            usage_out.setdefault("output_tokens", 0)
        if "input_tokens" in usage_out and "output_tokens" in usage_out:
            if request_format == "claude" or not preserve_missing:
                usage_out.setdefault("total_tokens", usage_out["input_tokens"] + usage_out["output_tokens"])
        return usage_out

    @staticmethod
    def list_online_models(profile: dict[str, Any]) -> list[dict[str, Any]]:
        request_format = profile.get("request_format")
        if not isinstance(request_format, str) or request_format not in _ALLOWED_FORMATS:
            raise ValueError("Unsupported request_format")
        base_url = profile.get("base_url")
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("base_url is required")
        api_key = profile.get("api_key")
        headers = _headers_for(request_format, api_key if isinstance(api_key, str) else "")

        def load_payload(url: str) -> dict[str, Any]:
            req = urllib.request.Request(url, headers=headers, method="GET")
            try:
                with network.scoped_open()(req, timeout=30) as resp:
                    raw = resp.read()
            except urllib.error.HTTPError as exc:
                raise ValueError(f"HTTP {exc.code}: {_extract_http_error(exc)}") from None
            return _as_dict(json.loads(raw))

        try:
            payload = load_payload(_models_url(request_format, base_url))
        except (urllib.error.URLError, ValueError):
            if request_format != "ollama":
                raise
            payload = {}

        rows = _as_list(payload.get("data") or payload.get("models"))
        models = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw_id = row.get("id") or row.get("name") or ""
            if not isinstance(raw_id, str):
                continue
            model_id = raw_id.strip().removeprefix("models/")
            if not model_id:
                continue
            name = row.get("displayName") or row.get("name") or model_id
            if name == f"models/{model_id}":
                name = model_id
            entry: dict[str, Any] = {"id": model_id, "name": str(name)}

            context_window = _nonneg_int(
                row.get("context_window") or row.get("context_length") or row.get("inputTokenLimit")
            )
            if context_window:
                entry["context_window"] = context_window
            max_output_tokens = _nonneg_int(row.get("max_output_tokens") or row.get("outputTokenLimit"))
            if max_output_tokens:
                entry["max_output_tokens"] = max_output_tokens
            supports_images = row.get("supports_images")
            if isinstance(supports_images, bool):
                entry["supports_images"] = supports_images
            models.append(entry)

        if request_format == "ollama" and not models:
            root, _ = _split_root_base(base_url)
            for row in _as_list(load_payload(f"{root}/api/tags").get("models")):
                tag = _as_dict(row)
                model_id = _as_text(tag.get("name")).strip() or _as_text(tag.get("model")).strip()
                if model_id:
                    models.append({"id": model_id, "name": model_id})
        return models
