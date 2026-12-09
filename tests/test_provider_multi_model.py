import json

from src.apps.playground.connections import ConnectionStore
from src.apps.providers.service import ProviderForm, ProviderService


def test_connection_store_and_provider_service_persist_selected_models_and_merge_catalog(tmp_path):
    path = tmp_path / "connections.json"
    store = ConnectionStore(path)
    svc = ProviderService(store)

    saved = svc.save(
        ProviderForm(
            name="Multi API",
            kind="online",
            request_format="openai_chat",
            base_url="https://api.example.com/v1",
            api_key="sk-test-key",
            model="gpt-5",
            selected_models=["  claude-4  ", "gpt-5-mini", "claude-4", ""],
            model_catalog=[{"id": "gpt-5", "name": "GPT-5"}],
        )
    )

    expected_models = ["gpt-5", "claude-4", "gpt-5-mini"]
    assert saved["selected_models"] == expected_models
    assert set(expected_models) <= {model["id"] for model in saved["model_catalog"]}

    [persisted] = ConnectionStore(path).list()
    assert persisted["id"] == saved["id"]
    assert persisted["selected_models"] == expected_models
    assert set(expected_models) <= {model["id"] for model in persisted["model_catalog"]}

    def remove_selected_models(record):
        if record.get("id") == saved["id"]:
            assert record.pop("selected_models") == expected_models
        return record

    legacy_data = json.loads(path.read_text(encoding="utf-8"), object_hook=remove_selected_models)
    path.write_text(json.dumps(legacy_data), encoding="utf-8")

    [legacy] = ConnectionStore(path).list()
    assert legacy["id"] == saved["id"]
    assert legacy["selected_models"] == []
