"""Supplier usage diagnostics; synthetic metadata only, no model requests."""
import pytest

from src.apps.providers.runtime import response_info, error_message


LIMIT = {'output_limit_parameter': 'max_tokens', 'max_output_tokens': 16384}
CONNECTION = {'max_output_tokens': 16384}


@pytest.mark.parametrize('protocol,response', [
    ('gemini', {'candidates': [{'finishReason': 'MAX_TOKENS'}],
                'usageMetadata': {'promptTokenCount': 20, 'candidatesTokenCount': 3, 'thoughtsTokenCount': 16381}}),
    ('openai_chat', {'choices': [{'finish_reason': 'length'}], 'usage': {
        'prompt_tokens': 20, 'completion_tokens': 3, 'billing_usage': {'gemini_usage_metadata': {
            'candidatesTokenCount': 3, 'thoughtsTokenCount': 16381}}}}),
])
def test_gemini_text_and_thought_counts_are_combined_only_when_separate_native_counts_exist(protocol, response):
    info = response_info(protocol, response)
    assert info['output_tokens'] == 16384
    assert info['total_tokens'] == 16404
    assert info['text_tokens'] == 3 and info['reasoning_tokens'] == 16381
    message = error_message(ValueError('没有文本内容'), CONNECTION, info, LIMIT)
    assert '16384' in message and '正文' in message
    assert '之前报告' not in message


def test_standard_openai_completion_total_is_not_added_to_reasoning_again():
    info = response_info('openai_chat', {'choices': [{'finish_reason': 'length'}], 'usage': {
        'completion_tokens': 16384, 'completion_tokens_details': {'reasoning_tokens': 16381}}})
    assert info['output_tokens'] == 16384 and info['reasoning_tokens'] == 16381
    assert '32765' not in error_message(ValueError('没有文本内容'), CONNECTION, info, LIMIT)


def test_ambiguous_gateway_counts_do_not_prove_early_server_cutoff():
    info = response_info('openai_chat', {'choices': [{'finish_reason': 'length'}], 'usage': {
        'completion_tokens': 3, 'completion_tokens_details': {'reasoning_tokens': 16381}}})
    message = error_message(ValueError('没有文本内容'), CONNECTION, info, LIMIT)
    assert '之前报告' not in message
    assert '计数口径' in message
    assert '未自动重试' in message


def test_genuinely_lower_coherent_output_still_reports_gateway_limit_possibility():
    info = response_info('openai_chat', {'choices': [{'finish_reason': 'length'}], 'usage': {
        'completion_tokens': 100, 'completion_tokens_details': {'reasoning_tokens': 50}}})
    message = error_message(ValueError('没有文本内容'), CONNECTION, info, LIMIT)
    assert '之前报告' in message


@pytest.mark.parametrize('native', [
    {'candidatesTokenCount': 3},
    {'candidatesTokenCount': True, 'thoughtsTokenCount': 10},
    {'candidatesTokenCount': 3, 'thoughtsTokenCount': -1},
])
def test_incomplete_or_invalid_native_counts_are_not_added(native):
    info = response_info('openai_chat', {'usage': {'completion_tokens': 3,
        'billing_usage': {'gemini_usage_metadata': native}}})
    assert info['output_tokens'] == 3


def test_a_later_usage_record_wins_over_earlier_native_counts():
    info = response_info('openai_chat', [
        {'usage': {'billing_usage': {'gemini_usage_metadata': {
            'candidatesTokenCount': 1, 'thoughtsTokenCount': 10}}}},
        {'usage': {'completion_tokens': 100, 'completion_tokens_details': {'reasoning_tokens': 50}}},
    ])
    assert info['output_tokens'] == 100 and info['reasoning_tokens'] == 50


def test_finish_only_chunk_keeps_native_usage():
    info = response_info('openai_chat', [
        {'usage': {'completion_tokens': 3, 'billing_usage': {'gemini_usage_metadata': {
            'candidatesTokenCount': 3, 'thoughtsTokenCount': 16381}}}},
        {'choices': [{'finish_reason': 'length'}]},
    ])
    assert info['finish_reason'] == 'length' and info['output_tokens'] == 16384


def test_explicit_low_effort_reaches_compatible_api_without_altering_limit(tmp_path, monkeypatch):
    import json
    import requests
    from io import BytesIO
    from src.apps.providers.runtime import ProviderModel
    calls = []
    class Raw(BytesIO):
        def read(self, size=-1, decode_content=False):
            return super().read(-1 if size is None else size)
    def mock_request(session, method, url, **kwargs):
        calls.append(json.loads(kwargs['data']))
        result = requests.Response()
        result.status_code = 200; result.url = url
        result.headers['Content-Type'] = 'application/json'
        result.raw = Raw(json.dumps({'choices': [{'message': {'content': 'OK'}, 'finish_reason': 'stop'}]}).encode())
        return result
    monkeypatch.setattr(requests.Session, 'request', mock_request)
    connection = {'id': 'fake', 'name': 'synthetic', 'kind': 'online', 'protocol': 'openai_chat',
                  'request_format': 'openai_chat', 'base_url': 'https://example.test',
                  'model': 'gemini-4-argon', 'api_key': 'synthetic-only', 'enabled': True,
                  'reasoning_effort': 'low', 'max_output_tokens': 16384}
    assert ProviderModel(connection).complete({}, [{'role': 'user', 'content': 'synthetic'}], {}, lambda _: None) == 'OK'
    assert len(calls) == 1 and calls[0]['reasoning_effort'] == 'low' and calls[0]['max_tokens'] == 16384
