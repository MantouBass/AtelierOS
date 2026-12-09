import json
import time
from io import BytesIO
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from src.apps.providers import text_operations
from src.apps.studio_plugins import api, registry, runner


@pytest.fixture
def mount_studio_plugin(tmp_path, monkeypatch):
    plugin_registry = registry.PluginRegistry(tmp_path / "registry", connections=SimpleNamespace())
    monkeypatch.setattr(registry, "get_data_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(api, "registry", plugin_registry)

    def mount(stage_ids=()):
        plugin_dir = tmp_path / "plugin"
        plugin_dir.mkdir()
        (plugin_dir / "adapter.py").write_text("# Stub adapter\n", encoding="utf-8")
        manifest = {
            "contract_version": "1.0.0",
            "id": "demo",
            "name": "Demo",
            "version": "1.0",
            "layout_mode": "pipeline" if stage_ids else "workbench",
            "adapter": {"type": "python_cli", "script": "adapter.py"},
            "surfaces": ["parameter_form"],
            "stages": [
                {
                    "id": stage_id,
                    "order": order,
                    "title": stage_id.title(),
                    "stage_group": "creative",
                    "surfaces": ["parameter_form"],
                }
                for order, stage_id in enumerate(stage_ids, start=1)
            ],
        }
        (plugin_dir / "studio.plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
        return plugin_registry.mount_local_plugin(str(plugin_dir)).manifest.id

    return mount


def test_manifest_refresh_invalidates_only_target_project_and_stage(monkeypatch, mount_studio_plugin):
    plugin_id = mount_studio_plugin(("draft", "edit"))
    monkeypatch.setattr(api, "cached_manifest", api._ManifestCache())
    load_manifest = Mock(side_effect=[{"revision": revision} for revision in range(1, 5)])
    monkeypatch.setattr(api, "with_media", load_manifest)

    draft_a = api.manifest(plugin_id, "proj_a", "draft")
    edit_a = api.manifest(plugin_id, "proj_a", "edit")
    draft_b = api.manifest(plugin_id, "proj_b", "draft")
    assert load_manifest.call_count == 3

    refreshed = api.manifest(plugin_id, "proj_a", "draft", refresh=True)
    assert refreshed != draft_a
    assert api.manifest(plugin_id, "proj_a", "draft") == refreshed
    assert api.manifest(plugin_id, "proj_a", "edit") == edit_a
    assert api.manifest(plugin_id, "proj_b", "draft") == draft_b
    assert load_manifest.call_count == 4


def test_start_run_rejects_oversized_and_deeply_nested_params_before_resolving_references(
    monkeypatch, mount_studio_plugin,
):
    plugin_id = mount_studio_plugin()
    runs = SimpleNamespace(
        active=Mock(return_value=False),
        start=Mock(side_effect=AssertionError("should not start")),
    )
    monkeypatch.setattr(api, "runs", runs)
    monkeypatch.setattr(api, "capabilities_data", Mock(return_value={"actions": [{"id": "generate"}]}))
    monkeypatch.setattr(api, "preflight_data", Mock(return_value={}))
    resolve = Mock(side_effect=AssertionError("should not resolve"))
    monkeypatch.setattr(api, "resolve_references", resolve)

    with pytest.raises(ValueError, match="超过适配器允许大小"):
        api.start_run(plugin_id, api.RunRequest(action="generate", params={"blob": "x" * 20000}))
    resolve.assert_not_called()

    nested = {"a": 1}
    for _ in range(40):
        nested = {"n": nested}

    with pytest.raises(ValueError, match="嵌套"):
        api.start_run(plugin_id, api.RunRequest(action="generate", params=nested))
    resolve.assert_not_called()
    runs.start.assert_not_called()


def test_runner_replay_byte_budget_evicts_old_events_and_preserves_terminal_result(monkeypatch):
    budget = 1024
    monkeypatch.setattr(runner, "REPLAY_BYTE_LIMIT", budget)
    run = runner.AdapterRun("demo")
    logs = [{"event": "log", "text": f"{index}: " + "测" * 130} for index in range(5)]
    result = {"event": "result", "ok": True, "summary": "done"}

    with run.condition:
        for event in logs:
            run._append(event)
        run._append(result)

    retained_bytes = sum(len(json.dumps(event, ensure_ascii=False).encode("utf-8")) for _, event in run.events)
    assert retained_bytes <= budget
    assert list(run.events) == [(4, logs[3]), (5, logs[4]), (6, result)]


def test_runner_invokes_on_complete_without_holding_condition_lock(monkeypatch):
    process = SimpleNamespace(
        stdout=BytesIO(b'{"event": "result", "ok": true}\n'),
        wait=Mock(return_value=0),
    )
    tree = SimpleNamespace(process=process, cleanup=Mock())
    monkeypatch.setattr(runner, "_ProcessTree", Mock(return_value=tree))

    def check_condition(_plugin_id):
        acquired = []

        def probe():
            got_lock = run.condition.acquire(blocking=False)
            if got_lock:
                run.condition.release()
            acquired.append(got_lock)

        thread = Thread(target=probe, daemon=True)
        thread.start()
        thread.join(timeout=5)
        assert acquired == [True]

    on_complete = Mock(side_effect=check_condition)
    run = runner.AdapterRun("demo", on_complete=on_complete)
    run.execute(["adapter"], {}, lambda event: event, b"{}", use_params_file=False)

    on_complete.assert_called_once_with("demo")
    assert run.done is True
    assert run.events[-1][1]["ok"] is True


def test_text_operations_peek_prunes_expired_entries_and_frees_capacity(monkeypatch):
    monkeypatch.setattr(text_operations, "_operations", {})
    uid = str(uuid4())
    operation = text_operations.reserve("owner", uid)
    assert text_operations.peek("owner", uid) is operation
    operation.status = "completed"
    operation.updated = time.monotonic() - 4000

    assert text_operations.peek("owner", uid) is None
    assert len(text_operations._operations) == 0
