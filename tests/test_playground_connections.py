"""Playground connection isolation, secret handling and ComfyUI preflight."""
import json
import os

import pytest

from src.apps.playground.connections import ConnectionInput, ConnectionStore
from src.apps.playground.comfy import inspect_graph


def connection(**overrides):
    return ConnectionInput(**{**dict(name="测试 API", kind="online", protocol="openai_images", base_url="https://example.invalid/v1", model="example-image"), **overrides})


@pytest.fixture
def store(tmp_path):
    return ConnectionStore(tmp_path / "connections.json")


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_secret_is_encrypted_and_blank_edit_preserves_it(store):
    fake = "test-only-never-a-real-secret"
    saved = store.save(connection(api_key=fake))
    assert saved["has_key"] and "api_key" not in saved
    assert fake not in store.path.read_text(encoding="utf-8")
    changed = store.save(connection(name="改名"), saved["id"])
    assert changed["revision"] != saved["revision"]
    assert store.get(saved["id"], secret=True)["api_key"] == fake
    assert fake not in json.dumps(store.list())
    with pytest.raises(ValueError, match="接口地址已改变"):
        store.save(connection(base_url="https://other.invalid/v1"), saved["id"])
    cleared = store.save(connection(clear_key=True), saved["id"])
    assert not cleared["has_key"]


def test_demo_cannot_use_real_hosts_keys_or_proxies(monkeypatch):
    monkeypatch.setenv("SCRIPT_TOOLBOX_DEMO", "1")
    with pytest.raises(ValueError, match="模拟服务地址"):
        connection(api_key="demo-not-a-key")
    with pytest.raises(ValueError, match="真实密钥"):
        connection(base_url="http://127.0.0.1:17659/v1", api_key="not-a-real-key-but-not-demo")
    with pytest.raises(ValueError, match="不允许代理"):
        connection(base_url="http://127.0.0.1:17659/v1", network="system")
    valid = connection(base_url="http://127.0.0.1:17659/v1", api_key="demo-not-a-key")
    assert valid.network == "direct"


def test_get_playground_connections_lists_saved_connections(store, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.apps.playground import api as playground_api

    monkeypatch.delenv("SCRIPT_TOOLBOX_DEMO", raising=False)
    monkeypatch.setattr(playground_api, "_connections", store)
    saved = store.save(connection())
    app = FastAPI()
    app.include_router(playground_api.router, prefix="/playground")

    with TestClient(app) as client:
        response = client.get("/playground/connections")

    assert response.status_code == 200
    assert response.json() == [saved]


def test_preflight_distinguishes_missing_nodes_models_and_options():
    graph = {"1": {"class_type": "Loader", "inputs": {"unet_name": "model.safetensors", "type": "krea2"}}, "2": {"class_type": "Missing", "inputs": {}}}
    info = {"Loader": {"input": {"required": {"unet_name": [["other.safetensors"]], "type": [["other"]], "required_value": ["STRING"]}}}}
    result = inspect_graph(graph, info)
    assert not result["ok"]
    assert result["missing_nodes"] == ["Missing"]
    assert result["missing_models"] == ["Loader.unet_name: model.safetensors"]
    assert result["unsupported_options"] == ["Loader.type: krea2"]
    assert result["missing_inputs"] == ["1.required_value"]


def test_preflight_normalizes_windows_model_names_and_dynamic_groups():
    graph = {"1": {"class_type": "Loader", "inputs": {"unet_name": "folder\\model.safetensors", "refs.image_0": ["2", 0]}}}
    info = {"Loader": {"input": {"required": {"unet_name": [["folder/model.safetensors"]], "refs": ["DYNAMIC"]}}}}
    assert inspect_graph(graph, info)["ok"]
    assert graph["1"]["inputs"]["unet_name"] == "folder/model.safetensors"


def test_qwen_empty_autogrow_image_group_is_valid_for_text_to_image():
    graph = {"875": {"class_type": "TextEncodeQwenImage21", "inputs": {"prompt": "台灯"}}}
    info = {"TextEncodeQwenImage21": {"input": {"required": {"prompt": ["STRING"], "images": ["COMFY_AUTOGROW_V3", {"template": {"min": 0}}]}}}}
    assert inspect_graph(graph, info)["ok"]


def test_preflight_rejects_seed_above_server_limit():
    info = {"Seed": {"input": {"required": {"seed": ["INT", {"min": 0, "max": 2**50}]}}}}
    result = inspect_graph({"1": {"class_type": "Seed", "inputs": {"seed": 2**50 + 1}}}, info)
    assert not result["ok"] and "seed" in result["unsupported_options"][0]
