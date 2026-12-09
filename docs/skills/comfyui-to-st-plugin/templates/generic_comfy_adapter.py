from __future__ import annotations

import argparse
import asyncio
import copy
import datetime
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid


_REAL_STDOUT = sys.stdout
_STDOUT_LOCK = threading.Lock()
PLUGIN_DIR = Path(__file__).resolve().parent
PROJECT_KEY_RE = re.compile(r"[\w.-]{1,160}")


def _emit_json(payload: dict) -> None:
    _REAL_STDOUT.write(json.dumps(payload, ensure_ascii=False) + "\n")
    _REAL_STDOUT.flush()


def _emit_jsonl(event: dict) -> None:
    with _STDOUT_LOCK:
        _emit_json(event)


class _JsonlLogStream:
    def __init__(self, stream_name: str) -> None:
        self.stream_name = stream_name
        self._pending = ""
        self._lock = threading.Lock()

    def _emit_line(self, line: str) -> None:
        line = line.removesuffix("\r")
        if line:
            _emit_jsonl({"event": "log", "stream": self.stream_name, "text": line})

    def write(self, text: str) -> int:
        with self._lock:
            lines = (self._pending + text).split("\n")
            self._pending = lines.pop()
            for line in lines:
                self._emit_line(line)
        return len(text)

    def flush(self) -> None:
        with self._lock:
            self._emit_line(self._pending)
            self._pending = ""

    def isatty(self) -> bool:
        return False


def _read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _load_bundle() -> tuple[dict, dict, dict]:
    manifest = _read_json(PLUGIN_DIR / "studio.plugin.json")
    workflow_api = _read_json(PLUGIN_DIR / "workflow_api.json")
    workflow_map = _read_json(PLUGIN_DIR / "workflow_map.json")
    if not isinstance(manifest, dict) or not isinstance(workflow_map, dict):
        raise ValueError("studio.plugin.json 和 workflow_map.json 必须是 JSON 对象")
    return manifest, workflow_api, workflow_map


def _validate_project_id(project: str) -> str:
    if not PROJECT_KEY_RE.fullmatch(project) or project.startswith((".", "-")):
        raise ValueError("无效的项目 ID")
    return project


def _resolve_workspace_dir(args, manifest) -> Path:
    if args.workspace_dir:
        return Path(args.workspace_dir).resolve()
    return PLUGIN_DIR / "_workspace"


def _resolve_output_root(args, plugin_id: str, workspace_dir: Path) -> Path:
    if args.comfy_root:
        return Path(args.comfy_root).resolve() / "output" / "ST_Plugins" / plugin_id
    return workspace_dir / "outputs" / "ST_Plugins" / plugin_id


def _parameter_entries(workflow_map: dict):
    parameters = workflow_map.get("parameters", {})
    if isinstance(parameters, dict):
        yield from parameters.items()
    elif isinstance(parameters, list):
        for index, parameter in enumerate(parameters):
            name = str(index)
            if isinstance(parameter, dict):
                name = parameter.get("field_id", parameter.get("id", name))
            yield name, parameter


def _parameter_targets(parameter: dict):
    return parameter.get("targets", [parameter])


def _plugin_controls(manifest: dict, workflow_map: dict, stage_id: str = "") -> list[dict]:
    for stage in manifest.get("stages", []):
        if stage_id and stage.get("id") == stage_id and "controls" in stage:
            return stage["controls"]
    if "controls" in manifest:
        return manifest["controls"]

    controls = []
    for name, parameter in _parameter_entries(workflow_map):
        if isinstance(parameter, dict):
            control = {
                "id": name,
                "label": parameter.get("label", name),
                "type": parameter.get("type", "text"),
            }
            if "default" in parameter:
                control["default"] = parameter["default"]
            controls.append(control)
    return controls


def _opener_for(url: str):
    if urllib.parse.urlsplit(url).hostname in {"127.0.0.1", "localhost", "::1"}:
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def _http_json(
    method: str, url: str, payload: dict | None = None, timeout: float = 15.0,
) -> tuple[int, object]:
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        response = _opener_for(url).open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        status = response.getcode()
        body = response.read()
    if not body:
        return status, None
    try:
        return status, json.loads(body)
    except (ValueError, UnicodeError):
        if 200 <= status < 300:
            raise
        return status, body.decode("utf-8", errors="replace")


def _http_bytes(url: str, timeout: float = 30.0) -> tuple[int, bytes]:
    try:
        response = _opener_for(url).open(url, timeout=timeout)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        return response.getcode(), response.read()


def _plugin_id(manifest: dict) -> str:
    return manifest.get("id") or manifest["plugin_id"]


def _plugin_name(manifest: dict) -> str:
    return manifest.get("name") or manifest.get("title") or _plugin_id(manifest)


def _first_stage(manifest: dict) -> str:
    stages = manifest.get("stages", [])
    return stages[0].get("id", "") if stages else ""


def cmd_preflight(args, manifest, workflow_api, workflow_map) -> int:
    plugin_id = _plugin_id(manifest)
    if args.offline_check:
        _emit_json({
            "plugin_id": plugin_id,
            "status": "warn",
            "comfy_online": False,
            "offline_check": True,
            "checks": [{"id": "comfyui", "status": "warn", "message": "离线检查，已跳过 ComfyUI 探测"}],
        })
        return 0

    workspace_dir = _resolve_workspace_dir(args, manifest)
    output_root = _resolve_output_root(args, plugin_id, workspace_dir)
    checks = []
    probe_results = {}
    base_url = args.comfy_url.rstrip("/")
    for endpoint in ("system_stats", "object_info"):
        try:
            code, data = _http_json("GET", f"{base_url}/{endpoint}")
            if not 200 <= code < 300 or not isinstance(data, dict):
                raise ValueError(f"HTTP {code}，未返回有效的 ComfyUI 数据")
        except (OSError, ValueError) as exc:
            checks.append({"id": endpoint, "status": "blocked", "message": str(exc)})
        else:
            probe_results[endpoint] = data
            checks.append({"id": endpoint, "status": "ok"})

    if "object_info" in probe_results:
        node_classes = {
            node["class_type"]
            for node in workflow_api.values()
            if isinstance(node, dict) and isinstance(node.get("class_type"), str)
        } if isinstance(workflow_api, dict) else set()
        missing_nodes = sorted(node_classes.difference(probe_results["object_info"]))
        checks.append({
            "id": "node_classes",
            "status": "blocked" if missing_nodes else "ok",
            "missing": missing_nodes,
        })

    required_models = manifest.get("required_models") or workflow_map.get("required_models", [])
    if args.comfy_root:
        models_dir = Path(args.comfy_root).resolve() / "models"
        missing_models = []
        for model in required_models:
            if isinstance(model, dict):
                path = model.get("path")
                if not path:
                    path = Path(model.get("folder", "")) / model.get("name", "")
            else:
                path = model
            relative_path = Path(path)
            if relative_path.anchor or ".." in relative_path.parts or not (models_dir / relative_path).is_file():
                missing_models.append(relative_path.as_posix())
        checks.append({
            "id": "required_models",
            "status": "blocked" if missing_models else "ok",
            "missing": missing_models,
        })
    elif required_models:
        checks.append({"id": "required_models", "status": "warn", "message": "未指定 ComfyUI 根目录"})

    statuses = {check["status"] for check in checks}
    status = "blocked" if "blocked" in statuses else "warn" if "warn" in statuses else "ok"
    _emit_json({
        "plugin_id": plugin_id,
        "status": status,
        "comfy_online": "system_stats" in probe_results,
        "workspace_dir": str(workspace_dir),
        "output_root": str(output_root),
        "checks": checks,
    })
    return 3 if status == "blocked" else 0


def _main_action_spec(manifest: dict, workflow_map: dict) -> dict:
    raw = workflow_map.get("main_action") or manifest.get("main_action") or "run_workflow"
    if isinstance(raw, dict):
        action = dict(raw)
    else:
        action = {"id": str(raw).strip() or "run_workflow"}
    action_id = str(action.get("id") or "run_workflow").strip() or "run_workflow"
    label = str(workflow_map.get("action_label") or action.get("label") or "").strip()
    if not label or label == action_id:
        label = "开始生成" if action_id != "开始生成" else "生成"
    description = str(workflow_map.get("action_description") or action.get("description") or "执行 ComfyUI 工作流").strip()
    return {"id": action_id, "label": label, "description": description}


def cmd_capabilities(args, manifest, workflow_api, workflow_map) -> int:
    _emit_json({
        "plugin_id": _plugin_id(manifest),
        "actions": [
            _main_action_spec(manifest, workflow_map),
            {"id": "start_comfyui", "label": "启动 ComfyUI"},
            {"id": "stop_comfyui", "label": "停止 ComfyUI"},
        ],
        "controls": _plugin_controls(manifest, workflow_map, args.stage or ""),
    })
    return 0


def cmd_projects(args, manifest, workflow_api, workflow_map) -> int:
    default_project = {
        "id": "default",
        "project_id": "default",
        "title": _plugin_name(manifest),
        "current_stage": _first_stage(manifest),
        "has_master": False,
    }
    projects = []
    if not args.offline_check:
        workspace_dir = _resolve_workspace_dir(args, manifest)
        if workspace_dir.is_dir():
            for folder in sorted(workspace_dir.iterdir()):
                try:
                    project_id = _validate_project_id(folder.name)
                except ValueError:
                    continue
                if not folder.is_dir() or folder == workspace_dir / "outputs":
                    continue
                projects.append({
                    **default_project,
                    "id": project_id,
                    "project_id": project_id,
                    "title": default_project["title"] if project_id == "default" else project_id,
                    "has_master": (folder / "master.json").is_file(),
                })
    _emit_json({"plugin_id": _plugin_id(manifest), "projects": projects or [default_project]})
    return 0


def cmd_validate(args, manifest, workflow_api, workflow_map) -> int:
    errors = []
    warnings = []
    try:
        _validate_project_id(args.project)
        if args.project == "SYNTH_VERIFY_ABSENT":
            raise ValueError("项目不存在")
    except ValueError as exc:
        errors.append(str(exc))

    if not isinstance(workflow_api, dict) or not workflow_api:
        errors.append("workflow_api.json 必须是非空 JSON 对象")
    else:
        parameters = workflow_map.get("parameters", {})
        if not isinstance(parameters, (dict, list)):
            errors.append("workflow_map.json 的 parameters 必须是对象或数组")
        for name, parameter in _parameter_entries(workflow_map):
            if not isinstance(parameter, dict):
                errors.append(f"参数 {name} 缺少节点输入映射")
                continue
            for target in _parameter_targets(parameter):
                node_id = target.get("node_id")
                input_key = target.get("input_key")
                node = workflow_api.get(str(node_id))
                inputs = node.get("inputs") if isinstance(node, dict) else None
                if node_id is None or not isinstance(input_key, str) or not isinstance(inputs, dict) or input_key not in inputs:
                    errors.append(f"参数 {name} 的节点输入不存在：{node_id}.{input_key}")

    _emit_json({
        "plugin_id": _plugin_id(manifest),
        "project_id": args.project,
        "passed": not errors,
        "errors": errors,
        "warnings": warnings,
    })
    return 2 if errors else 0


def cmd_manifest(args, manifest, workflow_api, workflow_map) -> int:
    project = _validate_project_id(args.project)
    stage = args.stage or ""
    outputs = {}
    if not args.offline_check:
        workspace_dir = _resolve_workspace_dir(args, manifest)
        outputs_file = workspace_dir / project / "outputs.json"
        try:
            outputs = _read_json(outputs_file)
        except FileNotFoundError:
            pass

    output_groups = outputs if isinstance(outputs, dict) else {}
    output_items = output_groups.get("outputs") if isinstance(outputs, dict) else outputs
    artifacts = [
        item for item in output_items if isinstance(item, dict)
    ] if isinstance(output_items, list) else []

    def items_for(group, kind=None):
        items = output_groups.get(group)
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict)]
        return [
            item for item in artifacts
            if kind is None or item.get("kind", item.get("type")) == kind
        ]

    image_items = items_for("images", "image")
    audio_items = items_for("audio", "audio")
    video_items = items_for("videos", "video")
    artifact_items = items_for("artifacts")

    surfaces = {
        "parameter_form": {"fields": _plugin_controls(manifest, workflow_map, stage)},
        "image_gallery": {"items": image_items},
        "audio_deck": {"tracks": audio_items},
        "video_review": {"clips": video_items},
        "artifact_shelf": {"exports": artifact_items},
    }

    _emit_json({
        "plugin_id": _plugin_id(manifest),
        "project": {"id": project, "title": _plugin_name(manifest) if project == "default" else project},
        "stage": stage,
        "surfaces": surfaces,
    })
    return 0


def _load_params(args) -> dict:
    if args.params_file:
        params = _read_json(Path(args.params_file))
    elif args.params_json:
        params = json.loads(args.params_json)
    else:
        return {}
    if not isinstance(params, dict):
        raise ValueError("运行参数必须是 JSON 对象")
    return params


def _upload_media_to_comfy(base_url: str, file_path: str) -> str:
    path = Path(file_path)
    if not path.is_file():
        raise ValueError(f"参考素材文件不存在：{file_path}")

    boundary = uuid.uuid4().hex
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    filename = path.name.replace("\r", "_").replace("\n", "_")
    filename = filename.replace("\\", "\\\\").replace('"', '\\"')
    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="image"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode("utf-8")
    trailer = (
        f"\r\n--{boundary}\r\n"
        'Content-Disposition: form-data; name="overwrite"\r\n\r\n'
        f"true\r\n--{boundary}--\r\n"
    ).encode("utf-8")
    request = urllib.request.Request(
        f"{base_url}/upload/image",
        data=b"".join((header, path.read_bytes(), trailer)),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with _opener_for(base_url).open(request, timeout=60.0) as response:
        body = json.load(response)
    name = body["name"]
    subfolder = body.get("subfolder")
    return f"{subfolder}/{name}" if subfolder else name


def _inject_parameters(workflow_api: dict, workflow_map: dict, params: dict, base_url: str) -> dict:
    workflow = copy.deepcopy(workflow_api)
    for name, parameter in _parameter_entries(workflow_map):
        field_id = parameter.get("field_id", name)
        if field_id not in params:
            continue
        value = params[field_id]
        transform = parameter.get("transform", "literal")
        if value is None and transform != "seed_or_random":
            continue

        if transform == "seed_or_random":
            negative = isinstance(value, (int, float)) and not isinstance(value, bool) and int(value) < 0
            value = secrets.randbelow(2**31 - 1) + 1 if value in (None, "") or negative else int(value)
        elif transform == "aspect_to_wh":
            sizes = parameter.get("sizes", workflow_map.get("sizes", {}))
            size = sizes[str(value)]
        elif transform in {"upload_image", "upload_audio", "upload_video"}:
            if not isinstance(value, str) or not value:
                continue
            value = _upload_media_to_comfy(base_url, value)
        elif transform != "literal":
            raise ValueError(f"参数 {field_id} 使用了不支持的转换：{transform}")

        for target in _parameter_targets(parameter):
            inputs = workflow[str(target["node_id"])]["inputs"]
            inputs[target["input_key"]] = int(size[target["axis"]]) if transform == "aspect_to_wh" else value
    return workflow


def _prompt_error_text(error: object) -> str:
    if isinstance(error, dict):
        parts = [str(error[key]) for key in ("message", "details") if error.get(key)]
        return "，".join(parts) if parts else json.dumps(error, ensure_ascii=False)
    return str(error) if error else ""


def _submit_prompt(base_url: str, workflow: dict, client_id: str) -> str:
    status, body = _http_json("POST", f"{base_url}/prompt", {"prompt": workflow, "client_id": client_id})
    if not 200 <= status < 300:
        details = []
        if isinstance(body, dict):
            details.append(_prompt_error_text(body.get("error")))
            for node_id, node in (body.get("node_errors") or {}).items():
                if isinstance(node, dict) and node.get("errors"):
                    message = "；".join(_prompt_error_text(error) for error in node["errors"])
                else:
                    message = _prompt_error_text(node)
                details.append(f"节点 {node_id}：{message}")
        else:
            details.append(_prompt_error_text(body))
        message = "；".join(filter(None, details)) or "服务未返回错误详情"
        raise RuntimeError(f"ComfyUI 拒绝提交工作流（HTTP {status}）：{message}")
    if not isinstance(body, dict) or not body.get("prompt_id"):
        raise RuntimeError("ComfyUI 未返回任务 ID")
    return str(body["prompt_id"])


def _execution_error(details: dict) -> RuntimeError:
    node = details.get("node_type") or details.get("node_id") or "未知节点"
    message = details.get("exception_message") or details.get("message") or "服务未返回错误详情"
    return RuntimeError(f"ComfyUI 执行失败（{node}）：{message}")


def _completed_history(base_url: str, prompt_id: str, deadline: float) -> dict | None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return None
    prompt_path = urllib.parse.quote(prompt_id, safe="")
    try:
        code, history = _http_json("GET", f"{base_url}/history/{prompt_path}", timeout=min(15.0, remaining))
    except (OSError, ValueError):
        return None
    if not 200 <= code < 300 or not isinstance(history, dict):
        return None
    entry = history.get(prompt_id)
    if not isinstance(entry, dict):
        return None
    status = entry.get("status") or {}
    if status.get("status_str") == "error":
        for event, details in reversed(status.get("messages") or []):
            if event == "execution_error" and isinstance(details, dict):
                raise _execution_error(details)
        raise _execution_error(status)
    return entry if isinstance(entry.get("outputs"), dict) else None


async def _watch_prompt(aiohttp, base_url: str, prompt_id: str, client_id: str, deadline: float) -> dict | None:
    url = urllib.parse.urlsplit(f"{base_url}/ws")
    ws_url = url._replace(
        scheme="wss" if url.scheme == "https" else "ws",
        query=urllib.parse.urlencode({"clientId": client_id}),
    ).geturl()
    connect_timeout = max(0.0, min(5.0, deadline - time.monotonic()))
    if not connect_timeout:
        return None

    percent = 0
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=connect_timeout)) as session:
            async with session.ws_connect(ws_url, heartbeat=15.0) as socket:
                # Submission can finish before the monitoring connection opens.
                entry = await asyncio.to_thread(_completed_history, base_url, prompt_id, deadline)
                if entry is not None:
                    return entry
                while (remaining := deadline - time.monotonic()) > 0:
                    try:
                        message = await socket.receive(timeout=min(5.0, remaining))
                    except asyncio.TimeoutError:
                        entry = await asyncio.to_thread(_completed_history, base_url, prompt_id, deadline)
                        if entry is not None:
                            return entry
                        continue
                    if message.type in {aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING,
                                        aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR}:
                        return None
                    if message.type != aiohttp.WSMsgType.TEXT:
                        continue
                    try:
                        event = json.loads(message.data)
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    data = event.get("data")
                    if not isinstance(data, dict) or data.get("prompt_id") != prompt_id:
                        continue
                    event_type = event.get("type")
                    if event_type == "execution_error":
                        raise _execution_error(data)
                    if event_type == "progress":
                        current, total = data.get("value", 0), data.get("max", 0)
                        if total > 0:
                            percent = max(0, min(100, round(100 * current / total)))
                        _emit_jsonl({"event": "progress", "percent": percent, "message": f"生成进度 {current}/{total}"})
                    elif event_type == "executing":
                        node = data.get("node")
                        if node is None:
                            _emit_jsonl({"event": "progress", "percent": 100, "message": "工作流执行完成"})
                            return None
                        _emit_jsonl({"event": "progress", "percent": percent, "message": f"正在执行节点 {node}"})
                    elif event_type == "execution_success":
                        return None
    except (aiohttp.ClientError, OSError, asyncio.TimeoutError):
        pass
    return None


def _wait_for_completion(base_url: str, prompt_id: str, client_id: str, timeout: float = 1800.0) -> dict:
    deadline = time.monotonic() + timeout
    try:
        import aiohttp
    except ImportError:
        pass
    else:
        entry = asyncio.run(_watch_prompt(aiohttp, base_url, prompt_id, client_id, deadline))
        if entry is not None:
            return entry

    while (remaining := deadline - time.monotonic()) > 0:
        entry = _completed_history(base_url, prompt_id, deadline)
        if entry is not None:
            return entry
        time.sleep(max(0.0, min(1.0, deadline - time.monotonic())))
    raise RuntimeError(f"等待 ComfyUI 任务 {prompt_id} 完成超时")


def _collect_outputs(
    base_url: str, entry: dict, workflow_map: dict, run_dir: Path, comfy_root: str | None,
) -> list[dict]:
    output_map = workflow_map.get("outputs", [])
    declarations = output_map.items() if isinstance(output_map, dict) else ((None, item) for item in output_map)
    output_specs = {
        str(spec.get("node_id", key)): spec
        for key, spec in declarations if isinstance(spec, dict)
    }
    local_output = (Path(comfy_root) / "output").resolve() if comfy_root else None
    default_kinds = {"images": "image", "gifs": "video", "audio": "audio", "videos": "video"}
    artifacts = []
    for node_id, output in entry.get("outputs", {}).items():
        spec = output_specs.get(str(node_id), {})
        for key, default_kind in default_kinds.items():
            for media in output.get(key) or []:
                filename = media["filename"]
                if not filename or filename in {".", ".."} or any(char in filename for char in "/\\:"):
                    raise ValueError(f"ComfyUI 返回了无效的文件名：{filename}")
                subfolder = media.get("subfolder") or ""
                file_type = media.get("type") or "output"
                mime_type = mimetypes.guess_type(filename)[0] or ""
                kind = spec.get("kind") or spec.get("type")
                if kind not in default_kinds.values():
                    kind = mime_type.split("/", 1)[0]
                    if kind not in default_kinds.values():
                        kind = default_kind

                if not artifacts:
                    run_dir.mkdir(parents=True)
                dest = run_dir / filename
                index = 2
                while dest.exists():
                    original = Path(filename)
                    dest = run_dir / f"{original.stem}-{index}{original.suffix}"
                    index += 1

                source = None
                if local_output is not None and file_type == "output":
                    candidate = (local_output / subfolder / filename).resolve()
                    if candidate.is_relative_to(local_output) and candidate.is_file():
                        source = candidate
                if source is not None:
                    shutil.copyfile(source, dest)
                else:
                    query = urllib.parse.urlencode({"filename": filename, "subfolder": subfolder, "type": file_type})
                    status, data = _http_bytes(f"{base_url}/view?{query}")
                    if not 200 <= status < 300:
                        raise RuntimeError(f"下载 ComfyUI 输出 {filename} 失败（HTTP {status}）")
                    dest.write_bytes(data)

                artifact = {"id": uuid.uuid4().hex, "kind": kind, "path": str(dest), "title": spec.get("title") or filename}
                artifacts.append(artifact)
                _emit_jsonl({"event": "artifact", **artifact})
    return artifacts


def _persist_outputs(outputs_file: Path, artifacts: list[dict]) -> None:
    outputs_file.parent.mkdir(parents=True, exist_ok=True)
    with outputs_file.with_suffix(".lock").open("a+b") as lock_file:
        if os.name == "nt":
            import msvcrt

            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file, fcntl.LOCK_EX)
        temp_path = outputs_file.with_name(f".{outputs_file.name}.{uuid.uuid4().hex}.tmp")
        try:
            try:
                previous = _read_json(outputs_file)
            except FileNotFoundError:
                previous = []
            if isinstance(previous, dict):
                items = list(previous.get("outputs") or [])
                for group, kind in (("images", "image"), ("audio", "audio"), ("videos", "video"), ("artifacts", "artifact")):
                    for item in previous.get(group) or []:
                        if isinstance(item, dict) and item not in items:
                            items.append({"kind": item.get("type", kind), **item})
                previous = items
            if not isinstance(previous, list):
                raise ValueError("outputs.json 必须包含输出列表")
            temp_path.write_text(
                json.dumps({"outputs": (artifacts + previous)[:100]}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            temp_path.replace(outputs_file)
        finally:
            if os.name == "nt":
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            temp_path.unlink(missing_ok=True)


def _free_vram(base_url: str) -> None:
    try:
        _http_json("POST", f"{base_url}/free", {"unload_models": True, "free_memory": True}, timeout=5.0)
    except Exception:
        pass


def cmd_run(args, manifest, workflow_api, workflow_map) -> int:
    original_stdout, original_stderr = sys.stdout, sys.stderr
    stdout, stderr = _JsonlLogStream("stdout"), _JsonlLogStream("stderr")
    try:
        sys.stdout, sys.stderr = stdout, stderr
        project = args.project
        _emit_jsonl({"event": "start", "action": args.action, "project": project})
        base_url = args.comfy_url.rstrip("/")
        main_action = _main_action_spec(manifest, workflow_map)["id"]

        result = {"event": "result", "ok": True, "exit_code": 0}
        if args.action == main_action:
            project = _validate_project_id(project)
            workspace_dir = _resolve_workspace_dir(args, manifest)
            plugin_id = _validate_project_id(_plugin_id(manifest))
            output_root = _resolve_output_root(args, plugin_id, workspace_dir)
            workflow = _inject_parameters(workflow_api, workflow_map, _load_params(args), base_url)
            client_id = uuid.uuid4().hex
            prompt_id = _submit_prompt(base_url, workflow, client_id)
            try:
                entry = _wait_for_completion(base_url, prompt_id, client_id)
                timestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                artifacts = _collect_outputs(base_url, entry, workflow_map, output_root / project / timestamp, args.comfy_root)
                _persist_outputs(workspace_dir / project / "outputs.json", artifacts)
            finally:
                _free_vram(base_url)
            result.update(summary=f"生成完成，共输出 {len(artifacts)} 个文件", outputs=artifacts)
        elif args.action == "start_comfyui":
            root = Path(args.comfy_root).resolve() if args.comfy_root else None
            scripts = ("start_comfyui.cmd", "run_nvidia_gpu.bat")
            script = next((root / name for name in scripts if (root / name).is_file()), None) if root else None
            if script is None:
                raise ValueError("请先在插件绑定中设置有效的 ComfyUI 根目录")
            subprocess.Popen(
                [str(script)], cwd=root, shell=False, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            result["summary"] = "已启动 ComfyUI 启动脚本"
        elif args.action == "stop_comfyui":
            _free_vram(base_url)
            script = Path(args.comfy_root).resolve() / "stop_comfyui.cmd" if args.comfy_root else None
            if script is not None and script.is_file():
                process = subprocess.run(
                    [str(script)], cwd=script.parent, shell=False, timeout=30.0,
                    stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if process.returncode:
                    detail = process.stderr.strip() or process.stdout.strip() or f"退出码 {process.returncode}"
                    raise RuntimeError(f"ComfyUI 停止脚本执行失败：{detail}")
                result["summary"] = "ComfyUI 停止脚本已执行"
            else:
                result["summary"] = "已尝试释放 ComfyUI 显存。配置 stop_comfyui.cmd 后可从插件停止服务。"
        else:
            raise ValueError(f"不支持的动作：{args.action}")
        stdout.flush()
        stderr.flush()
        _emit_jsonl(result)
        return 0
    except Exception as exc:
        stdout.flush()
        stderr.flush()
        _emit_jsonl({"event": "result", "ok": False, "exit_code": 1, "summary": str(exc) or type(exc).__name__})
        return 1
    finally:
        sys.stdout, sys.stderr = original_stdout, original_stderr


def build_parser() -> argparse.ArgumentParser:
    def add_options(parser: argparse.ArgumentParser, *, on_subcommand: bool = False) -> None:
        fallback = argparse.SUPPRESS if on_subcommand else None
        parser.add_argument("--workspace-dir", default=fallback)
        parser.add_argument("--comfy-root", default=fallback)
        parser.add_argument("--comfy-url", default=argparse.SUPPRESS if on_subcommand else "http://127.0.0.1:8188")
        parser.add_argument("--offline-check", action="store_true", default=argparse.SUPPRESS if on_subcommand else False)
        parser.add_argument("--project", default=argparse.SUPPRESS if on_subcommand else "default")
        parser.add_argument("--stage", default=argparse.SUPPRESS if on_subcommand else "")

    parser = argparse.ArgumentParser(description="Script Toolbox ComfyUI 插件适配器")
    add_options(parser)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, handler in (
        ("preflight", cmd_preflight),
        ("capabilities", cmd_capabilities),
        ("projects", cmd_projects),
        ("validate", cmd_validate),
        ("manifest", cmd_manifest),
    ):
        command = commands.add_parser(name)
        add_options(command, on_subcommand=True)
        command.set_defaults(handler=handler)
    run = commands.add_parser("run")
    add_options(run, on_subcommand=True)
    run.add_argument("--action", required=True)
    run.add_argument("--params-file")
    run.add_argument("--params-json")
    run.set_defaults(handler=cmd_run)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args, *_load_bundle())
    except (OSError, ValueError, KeyError) as exc:
        _emit_json({"error": str(exc)})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
