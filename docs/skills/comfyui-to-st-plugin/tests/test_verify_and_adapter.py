import json
import os
import shutil
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

import pytest


SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SKILL_DIR / "scripts"
PLUGIN_ID = "synth-comfy-lab"
MODEL_NAME = "synth_model.safetensors"
PROMPT_TEXT = "星空城堡"
PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a"
    "0000000d4948445200000001000000010802000000907753de"
    "0000000c49444154789c63606060000000040001f6173855"
    "0000000049454e44ae426082"
)


def _write_json(path, value, *, encoding="utf-8"):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding=encoding)


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def build_synthetic_plugin(tmp_path) -> Path:
    plugin_dir = tmp_path / PLUGIN_ID
    plugin_dir.mkdir()
    shutil.copyfile(
        SKILL_DIR / "templates" / "generic_comfy_adapter.py",
        plugin_dir / "adapter.py",
    )
    workflow = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": MODEL_NAME},
        },
        "2": {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["1", 1], "text": "默认提示词"},
        },
        "3": {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["1", 1], "text": ""},
        },
        "4": {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": 768, "height": 768, "batch_size": 1},
        },
        "5": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["1", 0],
                "positive": ["2", 0],
                "negative": ["3", 0],
                "latent_image": ["4", 0],
                "seed": 0,
                "steps": 20,
                "cfg": 7.0,
                "sampler_name": "euler",
                "scheduler": "normal",
                "denoise": 1.0,
            },
        },
        "6": {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["5", 0], "vae": ["1", 2]},
        },
        "7": {
            "class_type": "SaveImage",
            "inputs": {"images": ["6", 0], "filename_prefix": "synth"},
        },
    }
    workflow_map = {
        "schema_version": "1.0.0",
        "main_action": "generate_image",
        "action_label": "开始生图",
        "parameters": [
            {
                "field_id": "prompt",
                "label": "提示词",
                "type": "textarea",
                "default": "默认提示词",
                "transform": "literal",
                "targets": [{"node_id": "2", "input_key": "text"}],
            },
            {
                "field_id": "seed",
                "label": "种子",
                "type": "number",
                "default": -1,
                "transform": "seed_or_random",
                "targets": [{"node_id": "5", "input_key": "seed"}],
            },
            {
                "field_id": "aspect",
                "label": "画幅比例",
                "type": "select",
                "default": "1:1",
                "options": [
                    {"value": "16:9", "label": "16:9"},
                    {"value": "1:1", "label": "1:1"},
                ],
                "transform": "aspect_to_wh",
                "targets": [
                    {"node_id": "4", "input_key": "width", "axis": "width"},
                    {"node_id": "4", "input_key": "height", "axis": "height"},
                ],
                "sizes": {
                    "16:9": {"width": 1024, "height": 576},
                    "1:1": {"width": 768, "height": 768},
                },
            },
        ],
        "outputs": [{"node_id": "7", "kind": "image", "title": "生成结果"}],
        "required_models": [MODEL_NAME],
    }
    manifest = {
        "contract_version": "1.0.0",
        "id": PLUGIN_ID,
        "name": "合成出图工坊",
        "version": "1.0.0",
        "layout_mode": "workbench",
        "adapter": {
            "type": "python_cli",
            "script": "adapter.py",
            "skill_doc": "SKILL.md",
            "guide_doc": "GUIDE.md",
        },
        "surfaces": [
            "parameter_form",
            "image_gallery",
            "live_progress",
            "preflight_panel",
        ],
        "primary_actions": ["generate_image"],
        "guide_steps": [
            "确认 ComfyUI 服务已启动并加载模型",
            "输入中文或英文提示词并选择画幅比例",
            "点击开始生图并等待右侧画廊展示结果",
        ],
        "verification": {"offline_query": "st-json-v1"},
    }
    _write_json(plugin_dir / "workflow_api.json", workflow)
    _write_json(plugin_dir / "workflow_map.json", workflow_map)
    _write_json(plugin_dir / "studio.plugin.json", manifest)
    (plugin_dir / "VERSION").write_text("1.0.0\n", encoding="utf-8")
    (plugin_dir / "SKILL.md").write_text(
        "---\n"
        f"name: {PLUGIN_ID}\n"
        "description: 使用本地 ComfyUI 工作流将文字提示生成图片。\n"
        "---\n\n"
        "# 合成出图工坊\n\n"
        "填写提示词、种子与画幅，然后执行开始生图。\n",
        encoding="utf-8",
    )
    (plugin_dir / "GUIDE.md").write_text(
        "# 用途与简介\n\n"
        "本工坊将一段文字描述提交给本地图片工作流，适合探索角色造型、环境光线和构图。"
        "任务完成后可在右侧画廊查看图片，也可从产物面板找到已经保存的文件并按需回看。\n\n"
        "## 参数说明\n\n"
        "提示词支持中文或英文，可以依次描述主体、环境、构图和光线。"
        "种子设为负一时会为当前任务生成随机值，输入固定种子便于反复比较画面。"
        "宽屏比例适合横向场景，方形比例适合头像或正方形版面。\n\n"
        "## 模型与节点依赖\n\n"
        f"将检查点模型 {MODEL_NAME} 放入本地服务的检查点目录。"
        "工作流依次使用检查点加载、文本编码、空潜空间、采样、变分解码和图片保存节点。"
        "提交任务前在预检面板确认服务能访问对应的模型，修改模型后先刷新服务的模型列表。\n\n"
        "## 常见报错与排错指南\n\n"
        "连接失败时先确认本地服务已经启动，并核对插件填写的服务地址和端口。"
        "如果提示缺少模型，检查文件名称是否完整、模型是否放在检查点目录。"
        "如果进度停止或画廊没有图片，查看任务历史确认任务状态，再检查输出目录是否可写。"
        "遇到显存不足时可以先释放其他任务占用的显存，再重新提交请求。\n",
        encoding="utf-8",
    )
    return plugin_dir


def _run_python(script, *args, cwd):
    return subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(script), *(str(arg) for arg in args)],
        cwd=cwd,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"},
        capture_output=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )


def _verify(plugin_dir, *, exit_code):
    process = _run_python(
        SCRIPTS_DIR / "verify_st_plugin.py",
        plugin_dir,
        "--skip-live-comfy",
        "--json",
        cwd=plugin_dir.parent,
    )
    assert process.returncode == exit_code, (process.stdout, process.stderr)
    report = json.loads(process.stdout)
    return report, {check["id"]: check for check in report["checks"]}


def test_valid_synthetic_plugin_passes_inspector_and_verifier_offline(tmp_path):
    plugin_dir = build_synthetic_plugin(tmp_path)
    process = _run_python(
        SCRIPTS_DIR / "inspect_comfy_workflow.py",
        plugin_dir / "workflow_api.json",
        cwd=tmp_path,
    )
    assert process.returncode == 0, (process.stdout, process.stderr)
    inspection = json.loads(process.stdout)
    assert inspection["format"] == "api_workflow"
    assert inspection["can_generate_plugin"] is True

    report, checks = _verify(plugin_dir, exit_code=0)
    assert report["passed"] is True
    assert report["errors"] == 0
    assert set(checks) == {f"C{number:02d}" for number in range(1, 9)}
    for check_id in ("C01", "C02", "C03", "C04", "C05", "C07"):
        assert checks[check_id]["status"] == "PASS", checks[check_id]
    assert (SCRIPTS_DIR / "__pycache__").exists() is False


def _manifest_surfaces(value, surface):
    if isinstance(value, dict):
        if surface in value:
            yield value[surface]
        if any(value.get(key) == surface for key in ("id", "type", "kind", "component", "surface")):
            yield value
        for child in value.values():
            yield from _manifest_surfaces(child, surface)
    elif isinstance(value, list):
        for child in value:
            yield from _manifest_surfaces(child, surface)


def test_generic_adapter_run_executes_against_mock_comfyui_and_frees_vram(tmp_path):
    plugin_dir = build_synthetic_plugin(tmp_path)
    fake_comfy_root = tmp_path / "comfy"
    checkpoints_dir = fake_comfy_root / "models" / "checkpoints"
    checkpoints_dir.mkdir(parents=True)
    (checkpoints_dir / MODEL_NAME).touch()
    (fake_comfy_root / "output").mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    params_file = tmp_path / "params_with_bom.json"
    _write_json(
        params_file,
        {"prompt": PROMPT_TEXT, "seed": -1, "aspect": "16:9"},
        encoding="utf-8-sig",
    )
    submitted_workflows = []
    free_requests = []
    prompt_id = "synth-pid-1"

    class Handler(BaseHTTPRequestHandler):
        def _send(self, body, content_type):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, value):
            self._send(json.dumps(value).encode("utf-8"), "application/json")

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/prompt":
                submitted_workflows.append(body["prompt"])
                self._send_json({"prompt_id": prompt_id})
            elif self.path == "/free":
                free_requests.append(body)
                self._send_json({"ok": True})
            else:
                self.send_error(404)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == f"/history/{prompt_id}":
                self._send_json({
                    prompt_id: {
                        "status": {"status_str": "success", "completed": True},
                        "outputs": {
                            "7": {
                                "images": [
                                    {"filename": "out.png", "subfolder": "", "type": "output"},
                                ],
                            },
                        },
                    },
                })
            elif path == "/view":
                self._send(PNG_BYTES, "image/png")
            else:
                self.send_error(404)

        def log_message(self, format, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        adapter_args = (
            "--comfy-url", f"http://127.0.0.1:{server.server_port}",
            "--comfy-root", fake_comfy_root,
            "--workspace-dir", workspace,
        )
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            process = _run_python(
                plugin_dir / "adapter.py",
                *adapter_args,
                "run", "--project", "default", "--action", "generate_image",
                "--params-file", params_file,
                cwd=tmp_path,
            )
            assert process.returncode == 0, (process.stdout, process.stderr)
            events = [json.loads(line) for line in process.stdout.splitlines()]
            event_types = [event.get("event", event.get("type")) for event in events]
            assert "start" in event_types, events
            assert "artifact" in event_types, events
            assert event_types[-1] == "result", events
            assert events[-1]["ok"] is True
            assert events[-1]["exit_code"] == 0

            assert len(submitted_workflows) == 1
            submitted = submitted_workflows[0]
            assert submitted["2"]["inputs"]["text"] == PROMPT_TEXT
            seed = submitted["5"]["inputs"]["seed"]
            assert type(seed) is int and seed > 0
            assert submitted["4"]["inputs"]["width"] == 1024
            assert submitted["4"]["inputs"]["height"] == 576
            assert any(body.get("unload_models") is True for body in free_requests)

            output_dir = fake_comfy_root / "output" / "ST_Plugins" / PLUGIN_ID
            saved_images = list(output_dir.rglob("*.png"))
            assert len(saved_images) == 1, saved_images
            saved_image = saved_images[0]
            assert saved_image.is_file()
            assert saved_image.read_bytes() == PNG_BYTES

            process = _run_python(
                plugin_dir / "adapter.py",
                *adapter_args,
                "manifest", "--project", "default",
                cwd=tmp_path,
            )
            assert process.returncode == 0, (process.stdout, process.stderr)
            manifest = json.loads(process.stdout)
            for surface in ("image_gallery", "artifact_shelf"):
                assert any(
                    saved_image.name in json.dumps(component, ensure_ascii=False)
                    for component in _manifest_surfaces(manifest, surface)
                ), (surface, manifest)
        finally:
            server.shutdown()
            worker.join()


def test_verifier_rejects_ghost_button(tmp_path):
    plugin_dir = build_synthetic_plugin(tmp_path)
    manifest_path = plugin_dir / "studio.plugin.json"
    manifest = _read_json(manifest_path)
    manifest["primary_actions"].append("ghost_action")
    _write_json(manifest_path, manifest)

    _, checks = _verify(plugin_dir, exit_code=1)
    assert checks["C02"]["status"] == "ERROR", checks["C02"]
    assert any(finding["code"] == "E_GHOST_BUTTON" for finding in checks["C02"]["findings"])


def test_verifier_rejects_missing_guide_md(tmp_path):
    plugin_dir = build_synthetic_plugin(tmp_path)
    (plugin_dir / "GUIDE.md").unlink()

    _, checks = _verify(plugin_dir, exit_code=1)
    assert any(checks[check_id]["status"] == "ERROR" for check_id in ("C03", "C04"))


@pytest.mark.parametrize(
    ("node_id", "input_key", "error_code"),
    [
        ("999", "text", "E_WORKFLOW_TARGET"),
        ("5", "model", "E_LINK_OVERWRITE"),
    ],
    ids=["missing-node", "connected-input"],
)
def test_verifier_rejects_invalid_workflow_map_node_and_link_overwrite(
    tmp_path, node_id, input_key, error_code
):
    plugin_dir = build_synthetic_plugin(tmp_path)
    map_path = plugin_dir / "workflow_map.json"
    workflow_map = _read_json(map_path)
    workflow_map["parameters"][0]["targets"] = [
        {"node_id": node_id, "input_key": input_key},
    ]
    _write_json(map_path, workflow_map)

    _, checks = _verify(plugin_dir, exit_code=1)
    assert checks["C07"]["status"] == "ERROR", checks["C07"]
    assert any(finding["code"] == error_code for finding in checks["C07"]["findings"])


def test_verifier_rejects_path_traversal_and_skips_subprocess(tmp_path):
    plugin_dir = build_synthetic_plugin(tmp_path)
    marker_path = tmp_path / "escape-executed"
    (tmp_path / "escape.py").write_text(
        "from pathlib import Path\n"
        "Path(__file__).with_name('escape-executed').touch()\n",
        encoding="utf-8",
    )
    manifest_path = plugin_dir / "studio.plugin.json"
    manifest = _read_json(manifest_path)
    manifest["adapter"]["script"] = "../escape.py"
    _write_json(manifest_path, manifest)

    _, checks = _verify(plugin_dir, exit_code=1)
    assert checks["C04"]["status"] == "ERROR", checks["C04"]
    assert checks["C05"]["status"] == "NOT_RUN", checks["C05"]
    assert not marker_path.exists()


def test_verifier_warns_on_todo_placeholder_in_guide(tmp_path):
    plugin_dir = build_synthetic_plugin(tmp_path)
    with (plugin_dir / "GUIDE.md").open("a", encoding="utf-8") as guide:
        guide.write("\n待补充：更多参数示例 TODO\n")

    report, checks = _verify(plugin_dir, exit_code=0)
    assert report["errors"] == 0
    assert checks["C06"]["status"] == "WARN", checks["C06"]

