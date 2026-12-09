#!/usr/bin/env python3
"""Inspect one ComfyUI JSON file without executing nodes or accessing dependencies."""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import sys


MODEL_FILE = re.compile(r"[^\r\n<>|?*]+\.(?:safetensors|ckpt|pt|pth|onnx|gguf)", re.IGNORECASE)
MEDIA_INPUTS = {
    "LoadImage": ("image", {"image"}),
    "LoadAudio": ("audio", {"audio"}),
    "LoadVideo": ("video", {"video", "file"}),
    "VHS_LoadVideo": ("video", {"video"}),
}
OUTPUT_KINDS = {
    "SaveImage": "image", "PreviewImage": "image", "SaveAnimatedWEBP": "image",
    "SaveAudio": "audio", "SaveAudioMP3": "audio", "SaveAudioOpus": "audio",
    "VHS_VideoCombine": "video", "SaveVideo": "video",
}
SURFACES = {"image": "image_gallery", "audio": "audio_deck", "video": "video_review"}
KNOWN_CLASSES = {
    "CLIPTextEncode", "KSampler", "KSamplerAdvanced", "EmptyLatentImage",
    "EmptySD3LatentImage", "UNETLoader", "CheckpointLoaderSimple", "CheckpointLoader",
    "VAELoader", "CLIPLoader", "DualCLIPLoader", "TripleCLIPLoader", "VAEDecode", "VAEEncode",
} | set(MEDIA_INPUTS) | set(OUTPUT_KINDS)
EXPORT_INSTRUCTIONS = [
    "1. 在 ComfyUI 中打开设置（Settings）。",
    "2. 开启 Dev Mode / 开发模式。",
    "3. 使用 Export (API Format) / Save (API Format) 重新导出，再提交该 JSON。",
]


class WorkflowError(ValueError):
    """A safe, user-facing diagnostic; never includes file contents or environment."""


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise WorkflowError("JSON 包含重复键，请重新导出工作流。")
        result[key] = value
    return result


def _reject_constant(_value: str) -> None:
    raise WorkflowError("JSON 含 NaN 或 Infinity 等非有限数值。")


def _check_values(value: object) -> None:
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, float) and not math.isfinite(value):
        raise WorkflowError("JSON 含超出范围的非有限数值。")
    elif isinstance(value, dict):
        for key, child in value.items():
            key.encode("utf-8")
            _check_values(child)
    elif isinstance(value, list):
        for child in value:
            _check_values(child)


def read_workflow(path: Path) -> object:
    """Read exactly the supplied file, accepting Windows UTF-8 BOM."""
    raw = path.read_text(encoding="utf-8-sig")
    data = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    _check_values(data)
    return data


def _report(format_name: str) -> dict:
    return {
        "format": format_name, "can_generate_plugin": False,
        "input_candidates": [], "output_nodes": [], "required_models": [],
        "custom_node_classes": [], "warnings": [],
        "notes": [
            "静态候选必须经 Gate 1 确认；未执行任何节点，也未核实模型或服务是否存在。",
            "custom_node_classes 列出全部节点类，不表示均为第三方节点或已安装；不推断节点仓库。",
        ],
    }


def _warn(report: dict, message: str) -> None:
    if message not in report["warnings"]:
        report["warnings"].append(message)


def _text_key(key: str) -> bool:
    return "text" in key.lower() or "prompt" in key.lower()


def _model_file(value: object) -> bool:
    return (isinstance(value, str) and "://" not in value
            and MODEL_FILE.fullmatch(value.strip()) is not None)


def _model_values(value: object, trail: tuple = ()):
    """Preserve nested literal file evidence, excluding text/prompt fields."""
    if _model_file(value):
        yield value, list(trail)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _model_values(child, (*trail, index))
    elif isinstance(value, dict):
        for key in sorted(value):
            if not _text_key(key):
                yield from _model_values(value[key], (*trail, key))


def _connection_state(value: object, node_ids: set[str]) -> str:
    if not isinstance(value, list) or len(value) != 2:
        return "literal"
    head, slot = value
    if isinstance(head, bool) or not isinstance(head, (str, int)):
        return "literal"
    exists = str(head) in node_ids
    valid_slot = type(slot) is int and slot >= 0
    if exists and valid_slot:
        return "connection"
    # Missing string IDs or malformed references to existing nodes need human review.
    # An ordinary numeric pair with no matching node remains a literal array.
    if exists or (isinstance(head, str) and type(slot) is int):
        return "suspicious"
    return "literal"


def _candidate(node_id: str, key: str, class_type: str, value: object) -> dict | None:
    field_type, transform, reason = "", "literal", ""
    extra = {}
    media = MEDIA_INPUTS.get(class_type)
    if media and key in media[1]:
        if not isinstance(value, str):
            return None
        field_type, transform = "artifact_picker", "upload_" + media[0]
        reason = "已知媒体加载字段；建议由素材架选择，未读取此路径。"
        extra["kind"] = media[0]
    elif isinstance(value, bool):
        field_type, reason = "toggle", "布尔字面量；保留原值。"
    elif isinstance(value, (int, float)):
        field_type, reason = "number", "数值字面量；不猜测推荐范围。"
        if key.lower() in {"seed", "noise_seed"}:
            transform, reason = "seed_or_random", "种子字段；随机哨兵与范围需在 Gate 1 确认。"
    elif isinstance(value, str):
        if _text_key(key):
            field_type, reason = "textarea", "text/prompt 字符串字段；不据文字推断模型依赖。"
        elif (_model_file(value) or "Loader" in class_type
              or (class_type in {"KSampler", "KSamplerAdvanced"} and key in {"sampler_name", "scheduler"})):
            field_type, reason = "select", "模型/枚举候选；仅已观察到的当前值，其他选项需 Gate 1 核实。"
            extra.update(options=[{"value": value, "label": value}], needs_confirmation=True)
        else:
            field_type, reason = "text", "字符串字面量；具体用途需在 Gate 1 确认。"
    else:
        return None
    # Hex encoding of both components is stable, injective, and frontend-safe.
    field_id = "n" + node_id.encode("utf-8").hex() + "_" + key.encode("utf-8").hex()
    return {
        "node_id": node_id, "input_key": key, "class_type": class_type,
        "default": value, "field_id": field_id, "type": field_type,
        "transform": transform, "reason": reason, **extra,
    }


def _inspect_ui(data: dict) -> dict:
    report = _report("ui_workflow")
    report["export_instructions"] = list(EXPORT_INSTRUCTIONS)
    report["nodes"] = []
    classes = set()
    for node in data["nodes"]:
        if not isinstance(node, dict):
            report["nodes"].append({"raw": node})
            _warn(report, "UI 节点存在非对象项，已保留原值供人工核对。")
            continue
        report["nodes"].append({key: node.get(key) for key in ("id", "type", "widgets_values")})
        if isinstance(node.get("type"), str) and node["type"]:
            classes.add(node["type"])
    report["custom_node_classes"] = sorted(classes)
    _warn(report, "这是 ComfyUI UI 导出格式，不能直接生成 API 插件；请按三步指引重新导出。")
    return report


def inspect_workflow(data: object) -> dict:
    """Return deterministic evidence; never resolve paths or execute workflow content."""
    if isinstance(data, dict) and isinstance(data.get("nodes"), list) and isinstance(data.get("links"), list):
        return _inspect_ui(data)
    if not isinstance(data, dict) or not data:
        raise WorkflowError("工作流须为非空 API 节点对象，或带 nodes/links 列表的 UI 导出。")
    for node_id, node in data.items():
        if (not isinstance(node_id, str) or not node_id.strip() or not isinstance(node, dict)
                or not isinstance(node.get("class_type"), str) or not node["class_type"].strip()
                or not isinstance(node.get("inputs"), dict)):
            raise WorkflowError("无法识别格式：API 每个节点必须具有非空 class_type 和对象 inputs。")
    report = _report("api_workflow")
    report.update(can_generate_plugin=True, model_sources=[], connections=[], literal_arrays=[])
    report["custom_node_classes"] = sorted({node["class_type"] for node in data.values()})
    node_ids = set(data)
    for node_id in sorted(data):
        node = data[node_id]
        class_type = node["class_type"]
        if class_type not in KNOWN_CLASSES and not class_type.startswith("LoraLoader"):
            _warn(report, f"节点 {node_id}（{class_type}）未在静态规则中确认；输入/输出用途需 Gate 1 核实。")
        if class_type in OUTPUT_KINDS:
            kind = OUTPUT_KINDS[class_type]
            report["output_nodes"].append({
                "node_id": node_id, "class_type": class_type,
                "kind": kind, "recommended_surface": SURFACES[kind],
            })
        for key in sorted(node["inputs"]):
            value = node["inputs"][key]
            state = _connection_state(value, node_ids)
            if state != "literal":
                report["connections"].append({
                    "node_id": node_id, "input_key": key, "value": value, "status": state,
                })
                if state == "suspicious":
                    _warn(report, f"节点 {node_id} 输入 {key} 疑似无效连接；原值保留，不建议覆盖。")
                continue
            if not _text_key(key):
                for name, trail in _model_values(value):
                    if name not in report["required_models"]:
                        report["required_models"].append(name)
                    report["model_sources"].append({
                        "node_id": node_id, "input_key": key, "class_type": class_type,
                        "value_path": trail, "value": name,
                    })
            if isinstance(value, list):
                report["literal_arrays"].append({"node_id": node_id, "input_key": key, "default": value})
                _warn(report, f"节点 {node_id} 输入 {key} 为普通列表，保留字面量，编辑方式需 Gate 1 确认。")
            candidate = _candidate(node_id, key, class_type, value)
            if candidate:
                report["input_candidates"].append(candidate)
                if candidate.get("needs_confirmation"):
                    _warn(report, f"节点 {node_id} 输入 {key} 的完整枚举未知；仅列工作流当前值。")
    if not report["output_nodes"]:
        _warn(report, "未发现已确认的输出节点；不可据未知节点名称承诺输出展示。")
    return report


def _failure(message: str, code: str) -> dict:
    report = _report("unknown")
    report["error"] = {"code": code, "message": message}
    return report


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    exit_code = 2
    if len(args) != 1:
        report = _failure("用法：python inspect_comfy_workflow.py <workflow.json>（仅一个文件参数）。", "E_USAGE")
    else:
        try:
            report = inspect_workflow(read_workflow(Path(args[0])))
            exit_code = 0
        except WorkflowError as exc:
            report = _failure(str(exc), "E_WORKFLOW")
        except (json.JSONDecodeError, RecursionError, OverflowError):
            report = _failure("JSON 损坏或嵌套过深，请重新导出有效工作流。", "E_JSON")
        except UnicodeError:
            report = _failure("文件必须为有效 UTF-8（可带 BOM），且文字不可含无效 Unicode。", "E_ENCODING")
        except OSError:
            report = _failure("无法读取指定工作流文件，请核对文件路径及读取权限。", "E_FILE")
        except Exception:
            report = _failure("静态分析失败，请核对工作流格式；未执行任何节点。", "E_INSPECT")
    sys.stdout.write(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
    sys.stdout.flush()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
