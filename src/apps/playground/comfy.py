"""Check ComfyUI workflow compatibility against the server's node definitions."""

import math
import re

from .transport import Transport

_OUTPUT_CLASSES = {
    "SaveImage", "PreviewImage", "Image Comparer (rgthree)", "VHS_VideoCombine",
    "SaveAnimatedWEBP", "SaveAnimatedPNG", "SaveVideo", "SaveAudio",
    "PreviewAudio", "SaveAudioMP3", "SaveAudioOpus", "SaveAudioFlac",
}
_MODEL_INPUTS = {
    "ckpt_name", "unet_name", "diffusion_model_name", "lora_name", "clip_name",
    "clip_name1", "clip_name2", "vae_name", "upscale_model", "upscaler_model",
    "model_name",
}


def _finite_number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _valid_literal(value, kind, limits, *, model):
    value_type = type(value)
    if kind == "INT" and value_type is not int:
        return False
    if kind == "FLOAT" and value_type not in (int, float):
        return False
    if kind in ("BOOL", "BOOLEAN") and value_type is not bool:
        return False
    if kind == "STRING" and value_type is not str:
        return False

    if value_type in (int, float):
        # Keep integer seeds exact while honoring the server's bounds.
        if value_type is float and (not math.isfinite(value) or abs(value) > 2**53 - 1):
            return False
        minimum, maximum = limits.get("min"), limits.get("max")
        if _finite_number(minimum) and value < minimum:
            return False
        if _finite_number(maximum) and value > maximum:
            return False
    if value_type is str:
        if len(value) > 100_000 or "\0" in value:
            return False
        if model and (re.match(r"^(?:[A-Za-z]:|[/\\]|[a-z]+://)", value)
                      or ".." in value.replace("\\", "/").split("/")):
            return False
    return True


def _is_media_input(class_type, key):
    if key in ("image", "video", "audio", "audio_file", "video_file"):
        return True
    class_name = re.sub(r"[^a-z]", "", class_type.lower())
    field = key.lower()
    return "load" in class_name and any(
        media in class_name and field in (media, f"{media}_file", f"{media}_path", "file", "path")
        for media in ("video", "audio", "image")
    )


def inspect_graph(graph: dict, object_info: dict, outputs=None) -> dict:
    missing_nodes, missing_inputs, missing_models, unsupported_options = [], [], [], []
    for output in outputs or []:
        node = graph.get(output)
        if not node:
            continue
        class_type = node["class_type"]
        declared_output = object_info.get(class_type, {}).get("output_node")
        if declared_output is False or (declared_output is not True and class_type not in _OUTPUT_CLASSES):
            unsupported_options.append(f"{output}: 所选节点不是服务声明的输出节点，请调整输出分组")

    for node_id, node in graph.items():
        class_type = node["class_type"]
        if class_type not in object_info:
            missing_nodes.append(class_type)
            continue
        schema = object_info[class_type].get("input", {})
        required = schema.get("required", {})
        inputs = node["inputs"]
        for key, shape in {**required, **schema.get("optional", {})}.items():
            kind = shape[0] if shape else None
            limits = shape[1] if shape and len(shape) > 1 and isinstance(shape[1], dict) else {}
            if key not in inputs:
                if key not in required:
                    continue
                if any(name.startswith(key + ".") for name in inputs):
                    continue  # ComfyUI v3 groups use dotted API input names.
                if kind == "COMFY_AUTOGROW_V3" and limits.get("template", {}).get("min", 1) == 0:
                    continue  # Qwen text-to-image allows an empty image group.
                missing_inputs.append(f"{node_id}.{key}")
                continue

            value = inputs[key]
            if isinstance(value, list) and len(value) == 2 and isinstance(value[1], int):
                continue
            if type(value) not in (str, int, float, bool):
                continue
            choices = kind if isinstance(kind, list) else limits.get("options", [])
            if choices and isinstance(choices[0], dict):
                choices = [option["key"] for option in choices if "key" in option]
            is_model = key in _MODEL_INPUTS or (
                bool(choices) and "lora" in (key + class_type).lower()
            )
            if not _valid_literal(value, kind, limits, model=is_model):
                unsupported_options.append(f"{node_id}.{key}: 参数类型、范围或选项不符合节点定义")
            if not choices or _is_media_input(class_type, key):
                continue  # Media filenames are replaced by managed uploads.
            normalized = str(value).replace("\\", "/")
            canonical = next(
                (choice for choice in choices if choice == value or str(choice).replace("\\", "/") == normalized),
                None,
            )
            if canonical is not None:
                inputs[key] = canonical
            elif key.endswith("_name") or key in ("tiny_vae", "upscaler_model"):
                missing_models.append(f"{class_type}.{key}: {value}")
            else:
                unsupported_options.append(f"{class_type}.{key}: {value}")

    return {
        "ok": not (missing_nodes or missing_inputs or missing_models or unsupported_options),
        "missing_nodes": sorted(set(missing_nodes)),
        "missing_inputs": missing_inputs,
        "missing_models": missing_models,
        "unsupported_options": unsupported_options,
    }


def check_workflow(connection: dict, workflow_id: str, graph: dict | None = None, outputs=None, *, transport=None) -> dict:
    if graph is None:
        raise ValueError("workflow_id requires explicit graph")
    http = transport if transport is not None else Transport(connection)
    try:
        info = http.json("GET", "/object_info", timeout=(5, 30))
        result = inspect_graph(graph, info, outputs)
        return {**result, "message": "节点、模型及选项预检通过；不代表 GPU 推理已实测" if result["ok"] else "工作流缺少节点、模型或兼容选项，请先在 ComfyUI 修复"}
    finally:
        if transport is None:
            http.close()
