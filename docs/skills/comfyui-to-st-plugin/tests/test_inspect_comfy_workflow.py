"""R01 synthetic-only coverage. Run with the isolated pytest.ini and --noconftest."""
import builtins
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import types
import urllib.request
from datetime import datetime, timezone

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "inspect_comfy_workflow.py"
REQUIRED = {"format", "input_candidates", "output_nodes", "required_models", "custom_node_classes", "warnings"}


def load_inspector():
    spec = importlib.util.spec_from_file_location("synth_workflow_inspector", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def inspector():
    return load_inspector()


def minimal_api():
    return {
        "SYNTH_1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "fixture/SYNTH_model.safetensors"}},
        "SYNTH_2": {"class_type": "CLIPTextEncode", "inputs": {"text": "合成正向提示词", "clip": ["SYNTH_1", 1]}},
        "SYNTH_3": {"class_type": "CLIPTextEncode", "inputs": {"text": "合成负向提示词", "clip": ["SYNTH_1", 1]}},
        "SYNTH_4": {"class_type": "EmptyLatentImage", "inputs": {"width": 512, "height": 768, "batch_size": 1}},
        "SYNTH_5": {"class_type": "KSampler", "inputs": {
            "model": ["SYNTH_1", 0], "positive": ["SYNTH_2", 0], "negative": ["SYNTH_3", 0],
            "latent_image": ["SYNTH_4", 0], "seed": 0, "steps": 20, "cfg": 7.0,
            "sampler_name": "fixture_sampler", "scheduler": "fixture_scheduler", "denoise": 1.0,
        }},
        "SYNTH_6": {"class_type": "VAEDecode", "inputs": {"samples": ["SYNTH_5", 0], "vae": ["SYNTH_1", 2]}},
        "SYNTH_7": {"class_type": "SaveImage", "inputs": {"images": ["SYNTH_6", 0], "filename_prefix": "SYNTH/output"}},
    }


def cli(tmp_path, arguments, label="query", cwd=None):
    workdir = cwd or tmp_path
    env_keys = {"systemroot", "windir", "path", "pathext", "temp", "tmp", "tmpdir", "home", "userprofile", "systemdrive"}
    env = {key: value for key, value in os.environ.items() if key.lower() in env_keys}
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    argv = [sys.executable, "-B", "-X", "utf8", str(SCRIPT), *map(str, arguments)]
    started = datetime.now(timezone.utc).isoformat()
    proc = subprocess.run(argv, cwd=workdir, env=env, shell=False, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, encoding="utf-8", timeout=5, check=False)
    logdir = tmp_path / ("cli-logs-" + label)
    logdir.mkdir()
    (logdir / "stdout.json").write_text(proc.stdout, encoding="utf-8")
    (logdir / "stderr.log").write_text(proc.stderr, encoding="utf-8")
    (logdir / "exit.json").write_text(json.dumps({
        "argv": argv, "cwd": str(workdir), "shell": False, "stdin": "DEVNULL", "timeout_seconds": 5,
        "started": started, "ended": datetime.now(timezone.utc).isoformat(), "returncode": proc.returncode,
        "stdout_path": str(logdir / "stdout.json"), "stderr_path": str(logdir / "stderr.log"),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    assert proc.stderr == ""
    data = json.loads(proc.stdout)  # Reject noise or multiple concatenated objects, not just a selected line.
    assert isinstance(data, dict) and REQUIRED <= data.keys()
    return proc, data


@pytest.mark.parametrize("latent_class", ["EmptyLatentImage", "EmptySD3LatentImage"])
def test_a01_minimal_api_all_candidates_have_real_targets(inspector, latent_class):
    workflow = minimal_api()
    workflow["SYNTH_4"]["class_type"] = latent_class
    before = copy.deepcopy(workflow)
    report = inspector.inspect_workflow(workflow)
    assert report["format"] == "api_workflow" and report["can_generate_plugin"] is True
    assert REQUIRED <= report.keys()
    assert workflow == before
    candidates = {(c["node_id"], c["input_key"]): c for c in report["input_candidates"]}
    assert candidates["SYNTH_2", "text"]["type"] == "textarea"
    assert candidates["SYNTH_3", "text"]["default"] == "合成负向提示词"
    assert candidates["SYNTH_5", "seed"]["default"] == 0
    assert candidates["SYNTH_5", "seed"]["transform"] == "seed_or_random"
    for key, expected in (("steps", 20), ("cfg", 7.0), ("denoise", 1.0)):
        assert candidates["SYNTH_5", key]["default"] == expected
        assert candidates["SYNTH_5", key]["type"] == "number"
    for key in ("width", "height", "batch_size"):
        assert candidates["SYNTH_4", key]["type"] == "number"
    model = candidates["SYNTH_1", "ckpt_name"]
    assert model["type"] == "select" and model["needs_confirmation"] is True
    assert model["options"] == [{"value": "fixture/SYNTH_model.safetensors", "label": "fixture/SYNTH_model.safetensors"}]
    for c in candidates.values():
        assert c["default"] == workflow[c["node_id"]]["inputs"][c["input_key"]]
        assert c["class_type"] == workflow[c["node_id"]]["class_type"] and c["reason"]
        assert re.fullmatch(r"[a-zA-Z][\w-]*", c["field_id"])
        assert not {"min", "max"} & c.keys()
    assert ("SYNTH_5", "positive") not in candidates
    assert report["required_models"] == ["fixture/SYNTH_model.safetensors"]
    assert report["model_sources"][0]["input_key"] == "ckpt_name"
    assert report["output_nodes"] == [{"node_id": "SYNTH_7", "class_type": "SaveImage", "kind": "image", "recommended_surface": "image_gallery"}]
    assert report["custom_node_classes"] == sorted({n["class_type"] for n in workflow.values()})
    assert any("全部节点类" in note for note in report["notes"])


def test_a02_ui_priority_preserves_widget_values_and_requires_api_export(inspector, tmp_path):
    workflow = {"nodes": [
        {"id": "SYNTH_UI_1", "type": "KSampler", "widgets_values": [0, False, "合成中文", [1, 2]]},
        {"id": "SYNTH_UI_2", "type": "SYNTH_Unknown", "widgets_values": {"fixture": "SYNTH_ui.ckpt"}},
    ], "links": [], "SYNTH_extra": {"class_type": "SaveImage", "inputs": {}}}
    report = inspector.inspect_workflow(workflow)
    assert report["format"] == "ui_workflow" and report["can_generate_plugin"] is False
    assert report["nodes"] == workflow["nodes"]
    assert report["input_candidates"] == report["output_nodes"] == report["required_models"] == []
    assert report["custom_node_classes"] == ["KSampler", "SYNTH_Unknown"]
    steps = report["export_instructions"]
    assert len(steps) == 3 and "设置" in steps[0] and "Dev Mode" in steps[1] and "API Format" in steps[2]
    path = tmp_path / "SYNTH_ui.json"
    path.write_text(json.dumps(workflow, ensure_ascii=False), encoding="utf-8")
    proc, cli_report = cli(tmp_path, [path])
    assert proc.returncode == 0 and cli_report == report


def test_a03_media_inputs_and_multi_outputs_do_not_guess_unknown_nodes(inspector):
    workflow = {
        "SYNTH_img": {"class_type": "LoadImage", "inputs": {"image": "fixture_input.png"}},
        "SYNTH_aud": {"class_type": "LoadAudio", "inputs": {"audio": "fixture_input.wav"}},
        "SYNTH_vid": {"class_type": "LoadVideo", "inputs": {"file": "fixture_input.mp4"}},
        "SYNTH_vhs": {"class_type": "VHS_LoadVideo", "inputs": {"video": "fixture_other.webm"}},
        "SYNTH_out1": {"class_type": "SaveImage", "inputs": {"images": ["SYNTH_img", 0]}},
        "SYNTH_out2": {"class_type": "PreviewImage", "inputs": {"images": ["SYNTH_img", 0]}},
        "SYNTH_out3": {"class_type": "SaveAudio", "inputs": {"audio": ["SYNTH_aud", 0]}},
        "SYNTH_out4": {"class_type": "VHS_VideoCombine", "inputs": {"images": ["SYNTH_vid", 0]}},
        "SYNTH_out5": {"class_type": "SaveAnimatedWEBP", "inputs": {"images": ["SYNTH_img", 0]}},
        "SYNTH_unknown": {"class_type": "SYNTH_SaveVideoMagic", "inputs": {"input_file": "fixture_unknown.bin"}},
    }
    report = inspector.inspect_workflow(workflow)
    candidates = {c["node_id"]: c for c in report["input_candidates"]}
    for node, kind in (("SYNTH_img", "image"), ("SYNTH_aud", "audio"), ("SYNTH_vid", "video"), ("SYNTH_vhs", "video")):
        assert candidates[node]["type"] == "artifact_picker"
        assert candidates[node]["kind"] == kind and candidates[node]["transform"] == "upload_" + kind
    outputs = {o["node_id"]: (o["kind"], o["recommended_surface"]) for o in report["output_nodes"]}
    assert outputs == {
        "SYNTH_out1": ("image", "image_gallery"), "SYNTH_out2": ("image", "image_gallery"),
        "SYNTH_out3": ("audio", "audio_deck"), "SYNTH_out4": ("video", "video_review"),
        "SYNTH_out5": ("image", "image_gallery"),
    }
    assert any("SYNTH_SaveVideoMagic" in warning and "确认" in warning for warning in report["warnings"])


@pytest.mark.parametrize("class_type", ["UNETLoader", "CheckpointLoaderSimple", "LoraLoader", "LoraLoaderModelOnly", "LoraLoaderSYNTH"])
def test_a04_loader_only_offers_observed_model_value(inspector, class_type):
    report = inspector.inspect_workflow({"SYNTH_loader": {"class_type": class_type, "inputs": {"model_name": "fixture/SYNTH.gguf"}}})
    candidate = report["input_candidates"][0]
    assert candidate["type"] == "select" and candidate["options"] == [{"value": "fixture/SYNTH.gguf", "label": "fixture/SYNTH.gguf"}]
    assert candidate["needs_confirmation"] is True


def test_a04_model_extensions_nested_paths_dedup_and_prompt_exclusion(inspector):
    filenames = ["fixture/SYNTH_a.SAFETENSORS", "fixture/sub/SYNTH_b.ckpt", "fixture\\SYNTH_c.PT", "SYNTH_d.pth", "SYNTH_e.onnx", "SYNTH_f.GGUF"]
    workflow = {"SYNTH_loader": {"class_type": "SYNTH_ModelLoader", "inputs": {
        "models": filenames, "model_again": filenames[0], "nested": {"weight": filenames[1]},
        "text": "仅在提示词提到 SYNTH_not_dependency.ckpt", "prompt": "SYNTH_prompt_only.safetensors",
        "description": "SYNTH_no.ckpt 只是合成文字而非文件值。",
        "download": "https://fixture.invalid/SYNTH_remote.onnx",
    }}}
    report = inspector.inspect_workflow(workflow)
    assert set(report["required_models"]) == set(filenames) and len(report["required_models"]) == 6
    assert len(report["model_sources"]) == 8
    assert all(s["node_id"] == "SYNTH_loader" and s["value"] in filenames for s in report["model_sources"])
    nested = next(s for s in report["model_sources"] if s["input_key"] == "nested")
    assert nested["value_path"] == ["weight"] and nested["value"] == filenames[1]
    assert not any(s["input_key"] in {"text", "prompt", "download", "description"} for s in report["model_sources"])


def test_a05_connections_lists_zero_false_and_field_id_collisions(inspector):
    workflow = {
        "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "SYNTH_first"}},
        "SYNTH-a": {"class_type": "SYNTH_Custom", "inputs": {"prompt": "SYNTH_second", "a-b": 0, "a_b": False}},
        "SYNTH_a": {"class_type": "SYNTH_Custom", "inputs": {
            "prompt": "SYNTH_third", "connected": ["1", 0], "numeric_connected": [1, 0],
            "missing": ["SYNTH_missing", 0], "bad_slot": ["1", -1], "literal": [256, 512],
            "ordinary": [False, "fixture"], "zero": 0, "off": False,
        }},
    }
    before = copy.deepcopy(workflow)
    report = inspector.inspect_workflow(workflow)
    candidates = {(c["node_id"], c["input_key"]): c for c in report["input_candidates"]}
    assert len([c for c in candidates.values() if c["input_key"] in {"text", "prompt"}]) == 3
    assert len({c["field_id"] for c in candidates.values()}) == len(candidates)
    assert candidates["SYNTH_a", "zero"]["default"] == 0
    assert candidates["SYNTH_a", "off"]["default"] is False
    assert candidates["SYNTH-a", "a_b"]["type"] == "toggle"
    assert {c["input_key"] for c in report["connections"] if c["status"] == "connection"} == {"connected", "numeric_connected"}
    assert {c["input_key"] for c in report["connections"] if c["status"] == "suspicious"} == {"missing", "bad_slot"}
    assert {c["input_key"] for c in report["literal_arrays"]} == {"literal", "ordinary"}
    assert not any(("SYNTH_a", key) in candidates for key in ("connected", "missing", "bad_slot", "literal"))
    assert workflow == before and any("疑似" in warning for warning in report["warnings"])


def test_a06_bom_chinese_path_cli_single_json_and_deterministic_order(tmp_path, inspector):
    workflow = minimal_api()
    workflow["SYNTH_unknown"] = {"class_type": "SYNTH_自定义加载节点", "inputs": {"中文参数": 0}}
    path = tmp_path / "合成 工作流.json"
    path.write_text(json.dumps(workflow, ensure_ascii=False), encoding="utf-8-sig")
    before = path.read_bytes()
    proc, report = cli(tmp_path, [path])
    assert proc.returncode == 0 and "合成正向提示词" in proc.stdout
    assert "Traceback" not in proc.stdout and any("自定义加载节点" in w for w in report["warnings"])
    reversed_nodes = {key: {**node, "inputs": dict(reversed(list(node["inputs"].items())))} for key, node in reversed(list(workflow.items()))}
    assert report == inspector.inspect_workflow(reversed_nodes)
    assert path.read_bytes() == before
    assert all(re.fullmatch(r"[a-zA-Z][\w-]*", c["field_id"]) for c in report["input_candidates"])


INVALID_JSON = [
    b"", b"{", b"[]", b"null", b"7", b"{}", b"{\"nodes\":[],\"links\":{}}",
    b'{"SYNTH":{"class_type":"KSampler","inputs":{},"inputs":{}}}',
    b'{"SYNTH":{"class_type":"KSampler","inputs":{}},"SYNTH":{"class_type":"SaveImage","inputs":{}}}',
    b'{"SYNTH":{"class_type":"KSampler","inputs":{"seed":NaN}}}',
    b'{"SYNTH":{"class_type":"KSampler","inputs":{"seed":Infinity}}}',
    b'{"SYNTH":{"class_type":"KSampler","inputs":{"seed":-Infinity}}}',
    b'{"SYNTH":{"class_type":"KSampler","inputs":{"seed":1e400}}}',
    b'{"SYNTH":{"class_type":"KSampler","inputs":[]}}',
    b'{"SYNTH":{"class_type":" ","inputs":{}}}', b'{"SYNTH":{"inputs":{}}}',
    b'{"SYNTH":{"class_type":false,"inputs":{}}}', b'{"SYNTH":[]}',
    b'{"SYNTH":{"class_type":"CLIPTextEncode","inputs":{"text":"\\ud800"}}}', b"\xff\xfe",
]


@pytest.mark.parametrize("raw", INVALID_JSON, ids=["empty", "broken", "list", "null", "scalar", "empty_object", "bad_ui", "duplicate_input", "duplicate_node", "nan", "infinity", "negative_infinity", "overflow_float", "list_inputs", "blank_class", "missing_class", "bool_class", "list_node", "surrogate", "invalid_utf8"])
def test_a07_invalid_input_is_structured_exit2_without_touching_input(tmp_path, raw):
    path = tmp_path / "SYNTH_invalid.json"
    path.write_bytes(raw)
    proc, report = cli(tmp_path, [path])
    assert proc.returncode == 2 and report["format"] == "unknown"
    assert report["can_generate_plugin"] is False
    assert report["error"]["code"].startswith("E_") and re.search(r"[\u4e00-\u9fff]", report["error"]["message"])
    assert "Traceback" not in proc.stdout and path.read_bytes() == raw


@pytest.mark.parametrize("case", ["no_argument", "extra_argument", "missing_file", "directory"])
def test_a07_usage_and_file_errors_are_single_json(tmp_path, case):
    args = {"no_argument": [], "extra_argument": ["SYNTH_a", "SYNTH_b"],
            "missing_file": [tmp_path / "SYNTH_missing.json"], "directory": [tmp_path]}[case]
    proc, report = cli(tmp_path, args)
    assert proc.returncode == 2 and report["format"] == "unknown"
    assert report["error"]["code"] == ("E_USAGE" if case.endswith("argument") else "E_FILE")
    assert str(tmp_path) not in report["error"]["message"]


def test_a08_other_cwd_has_no_workflow_or_cache_writes(tmp_path):
    path = tmp_path / "SYNTH_api.json"
    path.write_text(json.dumps(minimal_api()), encoding="utf-8")
    before = path.read_bytes()
    cwd = tmp_path / "SYNTH_unrelated_cwd"
    cwd.mkdir()
    proc, _ = cli(tmp_path, [path], cwd=cwd)
    assert proc.returncode == 0 and list(cwd.iterdir()) == [] and path.read_bytes() == before
    assert not (SCRIPT.parent / "__pycache__").exists()


def test_a08_import_and_cli_only_read_explicit_file_no_network_process_scan_or_write(tmp_path, monkeypatch, capsys):
    path = tmp_path / "SYNTH_guarded.json"
    path.write_text(json.dumps(minimal_api()), encoding="utf-8")
    # Load the standard BOM codec before the import guard, including when this test is selected alone.
    "".encode("utf-8-sig")
    code = compile(SCRIPT.read_text(encoding="utf-8-sig"), str(SCRIPT), "exec")
    module = types.ModuleType("synth_guarded_import")
    module.__file__ = str(SCRIPT)
    attempts, reads = [], []
    real_import, real_io_open = builtins.__import__, io.open

    def denied(name):
        def fail(*_args, **_kwargs):
            attempts.append(name)
            raise AssertionError("Unexpected side effect: " + name)
        return fail

    def guarded_import(name, *args, **kwargs):
        if name.split(".")[0] not in {"__future__", "json", "math", "pathlib", "re", "sys"}:
            return denied("import:" + name)()
        return real_import(name, *args, **kwargs)

    def guarded_open(file, mode="r", *args, **kwargs):
        if Path(file) != path or mode not in {"r", "rt"}:
            return denied("file_access")()
        reads.append(str(file))
        return real_io_open(file, mode, *args, **kwargs)

    with monkeypatch.context() as guard:
        guard.setattr(builtins, "open", guarded_open)
        guard.setattr(io, "open", guarded_open)
        for method in ("stat", "is_file", "is_dir", "glob", "rglob", "iterdir", "resolve", "write_text", "write_bytes", "mkdir", "unlink", "rename", "replace"):
            guard.setattr(Path, method, denied("Path." + method))
        for method in ("listdir", "scandir", "walk", "open", "system", "remove", "unlink", "mkdir", "makedirs", "rename", "replace", "kill"):
            guard.setattr(os, method, denied("os." + method))
        guard.setattr(subprocess, "Popen", denied("subprocess.Popen"))
        guard.setattr(subprocess, "run", denied("subprocess.run"))
        guard.setattr(socket, "socket", denied("socket.socket"))
        guard.setattr(socket, "create_connection", denied("socket.create_connection"))
        guard.setattr(urllib.request, "urlopen", denied("urlopen"))
        # Install last: pytest setattr imports inspect; undo restores this hook first.
        guard.setattr(builtins, "__import__", guarded_import)
        exec(code, module.__dict__)
        import_output = capsys.readouterr()
        import_reads = list(reads)
        result = module.main([str(path)])
        run_output = capsys.readouterr()
    assert result == 0 and import_reads == [] and import_output.out == import_output.err == ""
    assert reads == [str(path)] and attempts == []
    assert json.loads(run_output.out)["format"] == "api_workflow" and run_output.err == ""
    (tmp_path / "guard-trace.json").write_text(json.dumps({"import_reads": import_reads, "input_reads": reads, "forbidden_calls": attempts}, indent=2), encoding="utf-8")
