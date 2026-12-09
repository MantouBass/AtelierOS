"""Branding and factory-source regressions use synthetic files only."""
import hashlib
import json
from pathlib import Path

import pytest

from scripts.build_test_release import seed_workflows, validate_factory_value, windows_version


@pytest.mark.parametrize('version,expected', [
    ('0.4.8ly', (0, 4, 8, 0)),
    ('0.4.8.1ly', (0, 4, 8, 1)),
    ('65535.65535.65535.65535ly', (65535, 65535, 65535, 65535)),
])
def test_ly_keeps_numeric_pe_components(version, expected):
    assert windows_version(version) == expected


@pytest.mark.parametrize('version', [
    '0.4.8LY', '0.4.8-ly', '0.4.8abc', 'v0.4.8ly', '0.4ly',
    '0.4.8.1.2ly', '0.4.-8ly', '0.4.65536ly', '0.4.8ly\n',
])
def test_unknown_or_invalid_versions_still_fail(version):
    with pytest.raises(ValueError):
        windows_version(version)


def factory(tmp_path, body=None):
    source = tmp_path / 'factory'
    source.mkdir()
    files = {'_catalog.json': {'retired_builtins': []},
             'wf_sample.json': body if body is not None else {
                 'id': 'wf_sample', 'graph': {'1': {'class_type': 'LoadImage', 'inputs': {'image': ''}}},
                 'bindings': {'images': [{'node': '1', 'input': 'image'}]}}}
    hashes = {}
    for name, value in files.items():
        data = json.dumps(value).encode()
        (source / name).write_bytes(data)
        hashes[name] = hashlib.sha256(data).hexdigest()
    (source / '_manifest.json').write_text(json.dumps({'files': hashes}), encoding='utf-8')
    return source


def test_seed_uses_pinned_factory_and_preserves_source(tmp_path):
    source = factory(tmp_path, {'graph': {}, 'api_key': 'test-only-synthetic-key'})
    before = {p.name: p.read_bytes() for p in source.iterdir()}
    target = tmp_path / 'seed'
    assert seed_workflows(source, target) == 1
    assert {p.name: p.read_bytes() for p in source.iterdir()} == before
    assert json.loads((target / 'wf_sample.json').read_text())['api_key'] == ''
    assert sorted(p.name for p in target.iterdir()) == ['_catalog.json', 'wf_sample.json']


@pytest.mark.parametrize('problem', ['missing', 'empty', 'hash', 'unexpected', 'json'])
def test_untrusted_or_missing_source_never_falls_back(tmp_path, problem):
    source = factory(tmp_path)
    if problem == 'missing':
        (source / '_manifest.json').unlink()
    elif problem == 'empty':
        (source / '_manifest.json').write_text('{"files":{"_catalog.json":"unused"}}')
    elif problem == 'hash':
        (source / 'wf_sample.json').write_text('{}')
    elif problem == 'unexpected':
        (source / 'private.json').write_text('{"user":"synthetic"}')
    else:
        (source / '_manifest.json').write_text('{bad json')
    target = tmp_path / 'seed'
    with pytest.raises((ValueError, FileNotFoundError)):
        seed_workflows(source, target)
    assert not target.exists()


@pytest.mark.parametrize('body', [
    {'address': 'http://192.168.1.9:8188'},
    {'file': r'C:\private\synthetic.png'},
    {'file': 'file:///home/synthetic/input.wav'},
    {'image': 'synthetic-private.png'},
    {'graph': {'1': {'class_type': 'CLIPTextEncode', 'inputs': {'text': 'synthetic personal prompt'}}}},
])
def test_factory_rejects_private_references_even_with_matching_hash(tmp_path, body):
    source = factory(tmp_path, body)
    with pytest.raises(ValueError):
        seed_workflows(source, tmp_path / 'seed')
    assert not (tmp_path / 'seed').exists()


@pytest.mark.parametrize('name', ['factory', '_manifest.json', 'wf_sample.json'])
def test_factory_rejects_link_boundary_before_copy(tmp_path, monkeypatch, name):
    source = factory(tmp_path)
    linked = source if name == 'factory' else source / name
    real = Path.is_symlink
    monkeypatch.setattr(Path, 'is_symlink', lambda path: path == linked or real(path))
    with pytest.raises(ValueError, match='link'):
        seed_workflows(source, tmp_path / 'seed')
    assert not (tmp_path / 'seed').exists()


def test_factory_validation_keeps_graph_links_models_and_expressions():
    validate_factory_value({'graph': {'1': {'class_type': 'ComfyMathExpression',
        'inputs': {'expression': 'max(5, round(a * 24))', 'model': ['2', 0],
                   'model_name': 'models/public-model.safetensors'}}}})