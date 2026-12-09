import json

import pytest

from src.apps.playground.connections import ConnectionStore
from src.apps.studio_plugins import api as studio_api
from src.apps.studio_plugins.registry import PluginRegistry


def _mount_plugin(tmp_path, plugin_id):
    plugin_dir = tmp_path / plugin_id
    plugin_dir.mkdir()
    (plugin_dir / "adapter.py").touch()
    (plugin_dir / "SKILL.md").write_text("# Test plugin\n", encoding="utf-8")
    manifest = {
        "contract_version": "1.0.0",
        "id": plugin_id,
        "name": plugin_id,
        "version": "1.0.0",
        "layout_mode": "workbench",
        "surfaces": ["artifact_shelf"],
        "adapter": {"type": "python_cli", "script": "adapter.py"},
    }
    (plugin_dir / "studio.plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    registry = PluginRegistry(tmp_path / "reg", ConnectionStore(tmp_path / "connections.json"))
    return registry, registry.mount_local_plugin(str(plugin_dir))


def test_registry_list_skips_malformed_entry_and_unmount_removes_malformed_entry_by_id(tmp_path):
    registry, _ = _mount_plugin(tmp_path, "valid_tool")
    valid_entries = json.loads(registry.path.read_text(encoding="utf-8"))
    broken = {
        "manifest": {"id": "broken_plugin", "contract_version": "9.9.9"},
        "plugin_dir": "not-valid",
    }
    registry.path.write_text(json.dumps([*valid_entries, broken]), encoding="utf-8")

    assert [p.manifest.id for p in registry.list_plugins()] == ["valid_tool"]

    registry.unmount_plugin("broken_plugin")
    assert json.loads(registry.path.read_text(encoding="utf-8")) == valid_entries
    assert [p.manifest.id for p in registry.list_plugins()] == ["valid_tool"]

    with pytest.raises(KeyError):
        registry.unmount_plugin("nonexistent")


def test_collect_shelf_exports_preserves_order_and_marks_partial_failure_incomplete(tmp_path, monkeypatch):
    _, plugin = _mount_plugin(tmp_path, "shelf_tool")
    unified = tmp_path / "out"
    unified.mkdir()
    artifacts = {"p1": unified / "a.png", "p3": unified / "c.png"}
    for path in artifacts.values():
        path.touch()

    def query(_plugin, name, args=(), *, url=None):
        if name == "projects":
            return {"projects": [{"id": "p1"}, {"id": "p2"}, {"id": "p3"}]}
        assert name == "manifest"
        flag, project_id = args
        assert flag == "--project"
        if project_id == "p2":
            raise ValueError("boom")
        path = artifacts[project_id]
        export = {"id": path.stem, "kind": "image", "path": str(path)}
        return {"surfaces": {"artifact_shelf": {"exports": [export]}}}

    monkeypatch.setattr(studio_api, "compute_url", lambda _plugin: None)
    monkeypatch.setattr(studio_api, "preflight_data", lambda _plugin, *, url: {})
    monkeypatch.setattr(studio_api, "media_roots", lambda _plugin, _preflight: (plugin.plugin_dir, unified.resolve()))
    monkeypatch.setattr(studio_api, "query", query)

    rows, complete = studio_api.collect_shelf_exports(plugin)

    assert complete is False
    assert [row["project_id"] for row in rows] == ["p1", "p3"]
