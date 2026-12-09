"""Online provider protocol runtime, with this product's credentials and policy."""
import threading
import re
import time

from . import network
from ..playground.connections import ConnectionStore, TEXT_PROTOCOLS
from .llm_client import ModelRuntime
from .redaction import redact_text
from ...network_policy import mode_note


class TextProviderError(ValueError):
    """A request reached the selected text supplier and failed."""


def profile(connection):
    if connection.get('kind') not in ('online', 'local') or not ConnectionStore.available(connection):
        raise ValueError('文本模型仅支持在线或本机文本 API，请重新选择文本供应商')
    result = {**connection, "request_format": connection.get("request_format") or connection["protocol"]}
    if result["request_format"] not in TEXT_PROTOCOLS:
        raise ValueError("请选择文本 API 请求格式")
    result["supports_images_explicit"] = connection.get("supports_images")
    return result


def response_info(request_format, result):
    """Only keep counts and a finish reason; never keep response or thinking text."""
    info = {"finish_reason": ModelRuntime._online_finish_reason(request_format, result)}
    info.update(ModelRuntime._online_usage(request_format, result, preserve_missing=True))
    chunks = result if isinstance(result, list) else [result]
    separate_counts = None
    for chunk in chunks:
        if not isinstance(chunk, dict):
            continue
        holder = chunk.get('response') if isinstance(chunk.get('response'), dict) else chunk
        usage = holder.get('usage') or holder.get('usageMetadata') or {}
        if not isinstance(usage, dict):
            continue
        details = usage.get('completion_tokens_details') or usage.get('output_tokens_details') or {}
        billing = usage.get('billing_usage') or {}
        gemini = billing.get('gemini_usage_metadata') if isinstance(billing, dict) else None
        if usage:
            # Gemini candidatesTokenCount excludes thoughts. Some compatible
            # gateways put only candidates into completion_tokens. Standard
            # OpenAI completion_tokens already includes reasoning: never add
            # reasoning blindly, or infer semantics from a model name.
            native = holder.get('usageMetadata') or gemini
            separate_counts = None
            if isinstance(native, dict):
                candidates, thoughts = native.get('candidatesTokenCount'), native.get('thoughtsTokenCount')
                if type(candidates) is int and type(thoughts) is int and candidates >= 0 and thoughts >= 0:
                    separate_counts = (candidates, thoughts)
        for name, candidates in (
            ('reasoning_tokens', [details.get('reasoning_tokens') if isinstance(details, dict) else None, usage.get('reasoning_tokens'), usage.get('thoughtsTokenCount'), gemini.get('thoughtsTokenCount') if isinstance(gemini, dict) else None]),
            ('text_tokens', [details.get('text_tokens') if isinstance(details, dict) else None]),
        ):
            value = next((v for v in candidates if type(v) is int and v >= 0), None)
            if value is not None:
                info[name] = value
    if separate_counts is not None:
        candidates, thoughts = separate_counts
        info.update(output_tokens=candidates + thoughts, text_tokens=candidates,
                    reasoning_tokens=thoughts, output_token_basis='separate_gemini_counts')
        if type(info.get('input_tokens')) is int:
            info['total_tokens'] = info['input_tokens'] + candidates + thoughts
    return info


def error_message(exc, connection, response=None, request_limits=None, elapsed=None):
    text = str(exc)
    response = response or {}
    if 'Remote end closed connection without response' in text or 'RemoteDisconnected' in text:
        network = mode_note()
        duration = f'本次等待约{elapsed:.1f}秒；' if elapsed is not None else ''
        budget = request_limits.get('max_output_tokens') if request_limits else None
        cap = f'请求传入的输出上限为{budget} token；' if budget else ''
        return (
            f'对端在返回HTTP响应前关闭连接（RemoteDisconnected）。{duration}当前使用{network}；{cap}'
            '未取得HTTP状态码、模型正文或计费用量，无法确认请求是否已被服务商接受。'
            '这不是输入字数或分镜JSON校验错误；请核对该供应商的直连/代理线路及中转状态。'
            '没有自动重发、切换线路或模型，避免重复消耗。'
        )
    empty_reply = any(phrase in text for phrase in ('没有文本内容', '没有可用文本', '返回空响应', '未返回有效内容', '空流', '空正文'))
    if empty_reply:
        if response.get('finish_reason') == 'length':
            counts = []
            if 'output_tokens' in response:
                label = '输出合计' if response.get('output_token_basis') == 'separate_gemini_counts' else '输出字段报告'
                counts.append(f"{label} {response['output_tokens']} token")
            if 'text_tokens' in response:
                counts.append(f"其中正文 {response['text_tokens']} token")
            if 'reasoning_tokens' in response:
                counts.append(f"推理消耗 {response['reasoning_tokens']} token")
            budget = connection.get('max_output_tokens')
            if request_limits is not None:
                budget = request_limits.get('max_output_tokens')
                cap = f"（请求中传入 {request_limits['output_limit_parameter']}={budget}）" if budget else '（请求未单独指定输出额度）'
            else:
                cap = f"（后台配置上限 {budget} token，未取得发送字段）" if budget else ''
            detail = '；'.join(counts)
            output = response.get('output_tokens')
            reasoning = response.get('reasoning_tokens')
            if type(output) is int and type(reasoning) is int and reasoning > output:
                guidance = ('供应商的正文与推理计数口径不一致，不能据正文数认定未达到所传输出上限；'
                            '推理可能与正文共用额度，请先核对中转计数口径及思维强度，不要盲目提高额度。')
            elif budget and type(output) is int and output < budget:
                guidance = '供应商在达到所传上限之前报告了length，不能认定已用完该上限；请核对中转接口是否采纳此输出字段及其服务端限制，不要仅凭返回消耗量继续提高额度。'
            else:
                guidance = '请在“设置 → API供应商 → 对应供应商 → 最大输出 Tokens”中调整输出预算；项目文本请求直接跟随此设置，无需在项目中另设上限。'
            return (
                f"供应商报告输出被截断（length）{cap}，未返回可用正文。"
                + (detail + '。' if detail else '')
                + guidance
                + '这不表示剧本字数超过输入限制。若接口支持，可将思维强度改为“低”。“关闭”可能仅省略参数，模型仍会思考。'
                '未自动重试或增加额度；本次已报告 token 消耗。'
            )
        return '供应商未返回可用正文；请核对模型及思维强度、输出上限。供应商未明确报告输出预算耗尽，未自动重试。'
    if connection.get("api_key"):
        text = text.replace(connection["api_key"], "[密钥已遮罩]")
    return redact_text(text)[:1000]


class ProviderModel:
    def __init__(self, connection, cancel=None):
        self.connection, self.cancel = connection, cancel or threading.Event()
        self.runtime = ModelRuntime()

    def __getattr__(self, name):
        return getattr(self.runtime, name)

    def complete(self, _, messages, options, event):
        started = time.monotonic()
        reply_info = {}
        wire_limits = None
        def observe(result):
            info = response_info(self.connection.get('request_format') or self.connection['protocol'], result)
            # SSE finish and usage can arrive in different chunks. An absent
            # field must not erase a finish reason or count already observed.
            reply_info.update({key: value for key, value in info.items() if value is not None and (key != 'finish_reason' or value)})

        def observe_request(limits):
            nonlocal wire_limits
            wire_limits = dict(limits)

        is_test = bool(options.get('connection_test'))
        params = {**options, "cancel_event": self.cancel, "stream": bool(options.get('stream')) and self.connection.get('text_stream', True) and not is_test, "reasoning_enabled": self.connection.get("reasoning_effort", "auto") != "off", "comparison_single_request": True, "request_attempts": 1}
        if not is_test:
            params['request_timeout_seconds'] = self.connection.get('timeout', 900)
            params['stream_total_timeout_seconds'] = self.connection.get('timeout', 900)
        # Blank optional fields stay blank on the wire; provider-specific values win.
        if self.connection.get("max_output_tokens") and not params.get("connection_test"):
            params["max_tokens"] = self.connection["max_output_tokens"]
        elif not params.get("connection_test"):
            params.pop("max_tokens", None)
        if self.connection.get("temperature") is not None and not params.get("connection_test"):
            params["temperature"] = self.connection["temperature"]
        target_profile = profile(self.connection)
        try:
            with network.using(self.connection, response_observer=observe, request_observer=observe_request, cancel_event=self.cancel):
                return self.runtime.complete(target_profile, messages, params, event)
        except Exception as exc:
            if self.cancel.is_set():
                raise RuntimeError("任务已取消") from None
            message=error_message(exc, self.connection, reply_info, wire_limits, time.monotonic() - started)
            if re.search(r'(?i)(?:HTTP(?:\s+Error)?\s*|status[^\d]*)404\b',message):
                message += '；这是文本供应商返回的404，请核对该供应商的接口根地址、请求格式和模型名称。'
            raise TextProviderError(f"文本接口 {self.connection.get('name','')} · {self.connection.get('model','')} 调用失败：{message}") from None
