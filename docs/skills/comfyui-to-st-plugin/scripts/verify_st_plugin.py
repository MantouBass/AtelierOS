import argparse
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys


KEY_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}$")
PROJECT_KEY_RE = re.compile(r"^(?![.-])[\w.-]{1,160}$")
VALID_SURFACES = frozenset({
    "document_workbench",
    "parameter_form",
    "image_gallery",
    "audio_deck",
    "video_review",
    "live_progress",
    "preflight_panel",
    "artifact_shelf",
})
VALID_ROLES = frozenset({"director", "executor"})
VALID_STAGE_GROUPS = frozenset({"creative", "execution"})
VALID_CONNECTION_KINDS = frozenset({"comfyui", "online"})
VALID_PYTHON_DISCOVERY = frozenset({
    "env:STUDIO_PYTHON", "comfy_portable", "system_python",
})
BUILTIN_EXEMPT_ACTIONS = frozenset({"approve_gate", "start_comfyui", "stop_comfyui"})
VALID_TRANSFORMS = frozenset({
    "literal", "seed_or_random", "aspect_to_wh", "upload_image", "upload_audio", "upload_video",
})
MANIFEST_MAX_BYTES = 512 * 1024
GUIDE_MAX_BYTES = 1024 * 1024
WORKFLOW_MAX_BYTES = 16 * 1024 * 1024
SUBPROCESS_MAX_BYTES = 8 * 1024 * 1024


def _finding(severity: str, code: str, location: str, message: str) -> dict:
    return {"severity": severity, "code": code, "location": location, "message": message}


def _make_check(cid: str, name: str, findings: list[dict], *, status: str | None = None) -> dict:
    if status is None:
        severities = {finding["severity"] for finding in findings}
        if "ERROR" in severities:
            status = "ERROR"
        elif "WARN" in severities:
            status = "WARN"
        else:
            status = "PASS"
    return {"id": cid, "name": name, "status": status, "findings": findings}


def _is_strict_int(value: object) -> bool:
    return type(value) is int


def safe_plugin_file(root: Path, rel_path: str, suffix: str) -> Path:
    if not isinstance(rel_path, str) or not rel_path.strip() or "\x00" in rel_path:
        raise ValueError("Expected a non-empty relative file path without NUL characters.")

    windows_path = PureWindowsPath(rel_path)
    if rel_path.startswith("/") or windows_path.drive or windows_path.root:
        raise ValueError("Expected a path relative to the plugin root.")
    parts = windows_path.parts
    if any(part == ".." or ":" in part for part in parts):
        raise ValueError("Parent traversal and colons are forbidden in plugin paths.")

    root_resolved = root.resolve()
    candidate = root_resolved.joinpath(*parts).resolve()
    if not candidate.is_relative_to(root_resolved):
        raise ValueError("Path resolves outside the plugin root.")
    if not candidate.is_file():
        raise ValueError("Path does not resolve to a file.")
    if candidate.suffix.lower() != suffix.lower():
        raise ValueError(f"Expected a file with the {suffix} suffix.")
    return candidate


def load_json_bounded(path: Path, max_bytes: int, *, allow_bom: bool = False) -> object:
    if max_bytes < 0:
        raise ValueError("JSON size limit must be non-negative.")
    with path.open("rb") as stream:
        data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"JSON exceeds the {max_bytes}-byte size limit.")
    return _decode_json(data, allow_bom=allow_bom)


def _decode_json(data: bytes, *, allow_bom: bool) -> object:
    def unique_object(pairs: list[tuple[str, object]]) -> dict:
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key {key!r}.")
            result[key] = value
        return result

    def reject_constant(value: str) -> None:
        raise ValueError(f"Invalid JSON numeric constant {value}.")

    def finite_float(value: str) -> float:
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"Non-finite JSON number {value}.")
        return number

    return json.loads(
        data.decode("utf-8-sig" if allow_bom else "utf-8"),
        object_pairs_hook=unique_object,
        parse_constant=reject_constant,
        parse_float=finite_float,
    )


def check_c01_manifest(root: Path) -> tuple[dict, dict | None]:
    findings = []
    manifest_name = "studio.plugin.json"

    def error(code: str, location: str, message: str) -> None:
        findings.append(_finding("ERROR", code, location, message))

    def nonempty_string(value: object) -> bool:
        return isinstance(value, str) and bool(value.strip())

    def check_guide_steps(steps: object, location: str) -> None:
        if not isinstance(steps, list) or len(steps) > 8 or not all(map(nonempty_string, steps)):
            error("invalid_guide_steps", location, "Expected up to eight non-empty strings.")

    def check_primary_actions(value: object, location: str) -> None:
        if not isinstance(value, list):
            return
        seen = set()
        for index, action in enumerate(value):
            if not isinstance(action, str):
                continue
            if action in seen:
                findings.append(_finding("WARN", "duplicate_primary_action", f"{location}[{index}]",
                                         f"主操作 ID {action!r} 重复，请去重并将本阶段核心操作放在首位。"))
            seen.add(action)
            if action in {"select_take", "select_voice_take", "repair_image_zit"}:
                findings.append(_finding("WARN", "item_only_primary_action", f"{location}[{index}]",
                                         f"{action!r} 是卡片专属动作，不应放在阶段底部 primary_actions。"))

    try:
        manifest = load_json_bounded(root / manifest_name, MANIFEST_MAX_BYTES)
    except (OSError, ValueError, RecursionError) as exc:
        error("manifest_load_failed", manifest_name, str(exc))
        return _make_check("C01", "Manifest", findings), None
    if not isinstance(manifest, dict):
        error("invalid_manifest", manifest_name, "Expected a JSON object.")
        return _make_check("C01", "Manifest", findings), None

    if manifest.get("contract_version") != "1.0.0":
        error("invalid_contract_version", "contract_version", "Expected contract version 1.0.0.")
    plugin_id = manifest.get("id")
    if not isinstance(plugin_id, str) or KEY_RE.fullmatch(plugin_id) is None:
        error("invalid_id", "id", "Expected a valid plugin ID.")
    for field in ("name", "version"):
        if not nonempty_string(manifest.get(field)):
            error("invalid_string", field, "Expected a non-empty string.")

    layout_mode = manifest.get("layout_mode")
    if layout_mode not in ("pipeline", "workbench"):
        error("invalid_layout_mode", "layout_mode", "Expected pipeline or workbench.")

    adapter = manifest.get("adapter")
    if not isinstance(adapter, dict):
        error("invalid_adapter", "adapter", "Expected an object.")
    else:
        if adapter.get("type") != "python_cli":
            error("invalid_adapter_type", "adapter.type", "Expected python_cli.")
        if not nonempty_string(adapter.get("script")):
            error("invalid_script", "adapter.script", "Expected a non-empty string.")
        if "python_discovery" in adapter:
            discovery = adapter["python_discovery"]
            if (
                not isinstance(discovery, list)
                or not 1 <= len(discovery) <= 3
                or any(not isinstance(item, str) or item not in VALID_PYTHON_DISCOVERY for item in discovery)
            ):
                error("invalid_python_discovery", "adapter.python_discovery", "Expected one to three supported discovery methods.")

    surfaces = manifest.get("surfaces", [])
    if not isinstance(surfaces, list):
        error("invalid_surfaces", "surfaces", "Expected a list of surfaces.")
    else:
        if layout_mode == "workbench" and not surfaces:
            error("missing_surfaces", "surfaces", "Workbench layout requires at least one surface.")
        for index, surface in enumerate(surfaces):
            if not isinstance(surface, str) or surface not in VALID_SURFACES:
                error("invalid_surface", f"surfaces[{index}]", "Expected a supported surface.")

    check_guide_steps(manifest.get("guide_steps", []), "guide_steps")
    check_primary_actions(manifest.get("primary_actions", []), "primary_actions")
    seen_orders = set()
    for field in ("stages", "compute_profiles", "model_roles"):
        entries = manifest.get(field, [])
        if not isinstance(entries, list):
            error("invalid_entries", field, "Expected a list of objects.")
            continue
        if field == "stages":
            if layout_mode == "pipeline" and not entries:
                error("missing_stages", field, "Pipeline layout requires at least one stage.")
            if layout_mode == "workbench" and entries:
                error("unexpected_stages", field, "Workbench layout requires an empty stage list.")

        seen_ids = set()
        for index, entry in enumerate(entries):
            location = f"{field}[{index}]"
            if not isinstance(entry, dict):
                error("invalid_entry", location, "Expected an object.")
                continue
            entry_id = entry.get("id")
            if not isinstance(entry_id, str) or not entry_id.strip():
                error("invalid_id", f"{location}.id", "Expected a non-empty ID string.")
            elif entry_id in seen_ids:
                error("duplicate_id", f"{location}.id", f"Duplicate ID {entry_id!r}.")
            else:
                seen_ids.add(entry_id)

            if field != "stages":
                continue
            order = entry.get("order")
            if not _is_strict_int(order):
                error("invalid_order", f"{location}.order", "Expected an integer stage order.")
            elif order in seen_orders:
                error("duplicate_order", f"{location}.order", f"Duplicate stage order {order}.")
            else:
                seen_orders.add(order)
            group = entry.get("stage_group")
            if not isinstance(group, str) or group not in VALID_STAGE_GROUPS:
                error("invalid_stage_group", f"{location}.stage_group", "Expected creative or execution.")
            role = entry.get("model_role")
            if role is not None and (not isinstance(role, str) or role not in VALID_ROLES):
                error("invalid_model_role", f"{location}.model_role", "Expected director, executor, or null.")
            check_guide_steps(entry.get("guide_steps", []), f"{location}.guide_steps")
            check_primary_actions(entry.get("primary_actions", []), f"{location}.primary_actions")

    return _make_check("C01", "Manifest", findings), manifest


def check_c04_entry_paths(root: Path, manifest: dict | None) -> tuple[dict, dict[str, Path]]:
    findings = []
    resolved_paths = {}
    if manifest is None:
        return _make_check("C04", "Entry paths", findings, status="NOT_RUN"), resolved_paths

    def resolve_entry(key: str, location: str, value: str, suffix: str) -> None:
        try:
            resolved_paths[key] = safe_plugin_file(root, value, suffix)
        except (OSError, RuntimeError, ValueError) as exc:
            findings.append(_finding("ERROR", "invalid_entry_path", location, str(exc)))

    def resolve_optional(key: str, filename: str, suffix: str) -> None:
        path = root / filename
        try:
            present = path.is_symlink() or path.exists()
        except OSError as exc:
            findings.append(_finding("ERROR", "invalid_entry_path", filename, str(exc)))
            return
        if present:
            resolve_entry(key, filename, filename, suffix)

    adapter = manifest.get("adapter")
    script = adapter.get("script") if isinstance(adapter, dict) else None
    resolve_entry("adapter_script", "adapter.script", script, ".py")
    resolve_entry("guide_doc", "guide_doc", manifest.get("guide_doc", "GUIDE.md"), ".md")
    if "skill_doc" in manifest:
        resolve_entry("skill_doc", "skill_doc", manifest["skill_doc"], ".md")
    else:
        resolve_optional("skill_doc", "SKILL.md", ".md")
    resolve_optional("workflow_api", "workflow_api.json", ".json")
    resolve_optional("workflow_map", "workflow_map.json", ".json")
    return _make_check("C04", "Entry paths", findings), resolved_paths


def check_c03_guide(root: Path, manifest: dict | None, resolved: dict[str, Path]) -> tuple[dict, str]:
    findings = []

    def check_steps(steps: object, location: str) -> None:
        if (
            not isinstance(steps, list)
            or not 1 <= len(steps) <= 8
            or any(not isinstance(step, str) or not step.strip() for step in steps)
        ):
            findings.append(_finding("ERROR", "E_GUIDE_STEPS", location, "Expected one to eight non-blank strings."))

    manifest = manifest if manifest is not None else {}
    layout_mode = manifest.get("layout_mode")
    if layout_mode == "workbench":
        check_steps(manifest.get("guide_steps"), "guide_steps")
    elif layout_mode == "pipeline":
        stages = manifest.get("stages")
        if isinstance(stages, list):
            for index, stage in enumerate(stages):
                steps = stage.get("guide_steps") if isinstance(stage, dict) else None
                check_steps(steps, f"stages[{index}].guide_steps")

    guide_doc_rel = manifest.get("guide_doc", "GUIDE.md")
    guide_location = guide_doc_rel if isinstance(guide_doc_rel, str) else "guide_doc"
    try:
        path = resolved.get("guide_doc") or safe_plugin_file(root, guide_doc_rel, ".md")
        with path.open("rb") as stream:
            data = stream.read(GUIDE_MAX_BYTES + 1)
        if len(data) > GUIDE_MAX_BYTES:
            raise ValueError(f"Guide exceeds the {GUIDE_MAX_BYTES}-byte size limit.")
        guide_text = data.decode("utf-8-sig")
    except (OSError, RuntimeError, ValueError) as exc:
        findings.append(_finding("ERROR", "E_GUIDE_LOAD", guide_location, str(exc)))
        return _make_check("C03", "使用指南", findings), ""

    prose = guide_text.replace("\r\n", "\n").replace("\r", "\n")
    prose = re.sub(r"\A---[ \t]*\n(?:.*?\n)?---[ \t]*(?:\n|\Z)", "", prose, flags=re.DOTALL)
    prose = re.sub(
        r"<!--.*?-->|^[ \t]*(?P<fence>`{3,})[^\n]*\n.*?(?:^[ \t]*(?P=fence)`*[ \t]*(?=\n|\Z)|\Z)",
        "",
        prose,
        flags=re.DOTALL | re.MULTILINE,
    )
    char_count = sum(1 for ch in prose if not ch.isspace())
    if char_count < 200:
        findings.append(_finding("ERROR", "E_GUIDE_LENGTH", guide_location, f"Expected at least 200 prose characters, found {char_count}."))

    labels = set()
    plain_lines = set()
    headings = re.findall(
        r"^[ \t]{0,3}#{1,6}[ \t]+([^\n]+)$|^([^\n]+)\n[ \t]{0,3}(?:=+|-+)[ \t]*$",
        prose,
        flags=re.MULTILINE,
    )
    labels.update(atx or setext for atx, setext in headings)
    for line in prose.splitlines():
        line = re.sub(r"^(?:[-+*][ \t]+|\d+[.)、][ \t]*)", "", line.strip())
        label = re.match(r"([^:：。！？!?\n]+)[:：]|(?:\*\*|__)(.+?)(?:\*\*|__)$", line)
        if label:
            labels.add(label[1] or label[2])
        else:
            plain_lines.add(line)

    for section, keywords in (
        ("用途/简介", ("用途", "简介", "功能", "概述", "介绍")),
        ("参数说明", ("参数", "控件", "配置", "选项")),
        ("模型/节点依赖", ("模型", "节点", "依赖", "环境", "前置")),
        ("排错/常见问题", ("排错", "常见", "报错", "故障", "问题", "注意")),
    ):
        if plain_lines.isdisjoint((*section.split("/"), *keywords)) and not any(
            keyword in label for label in labels for keyword in keywords
        ):
            findings.append(_finding("ERROR", "E_GUIDE_SECTION", guide_location, f"缺少「{section}」章节。"))
    return _make_check("C03", "使用指南", findings), guide_text


def check_c06_copy_quality(manifest: dict | None, guide_text: str) -> dict:
    findings = []
    placeholders = re.compile(r"(?ai:\b(?:TODO|TBD|FIXME|XXX)\b)|待补充|占位符")

    def scan(text: str, location: str) -> None:
        for match in placeholders.finditer(text):
            findings.append(_finding("WARN", "W_PLACEHOLDER", location, f"Placeholder {match.group()!r}."))

    def scan_steps(steps: object, location: str) -> None:
        if isinstance(steps, list):
            for index, step in enumerate(steps):
                if isinstance(step, str):
                    scan(step, f"{location}[{index}]")

    manifest = manifest if manifest is not None else {}
    guide_doc_rel = manifest.get("guide_doc", "GUIDE.md")
    guide_location = guide_doc_rel if isinstance(guide_doc_rel, str) else "guide_doc"
    for line_number, line in enumerate(guide_text.splitlines(), start=1):
        scan(line, f"{guide_location}:{line_number}")

    scan_steps(manifest.get("guide_steps"), "guide_steps")
    stages = manifest.get("stages")
    if isinstance(stages, list):
        for index, stage in enumerate(stages):
            if isinstance(stage, dict):
                scan_steps(stage.get("guide_steps"), f"stages[{index}].guide_steps")
    return _make_check("C06", "文案质量", findings)


def check_c07_workflow_map(root: Path, resolved: dict[str, Path]) -> tuple[dict, dict | None]:
    findings = []
    name = "工作流映射校验"
    files = {
        "workflow_api": root / "workflow_api.json",
        "workflow_map": root / "workflow_map.json",
    }

    def error(code: str, location: str, message: str) -> None:
        findings.append(_finding("ERROR", code, location, message))

    try:
        present = {key for key, path in files.items() if path.is_symlink() or path.exists()}
    except OSError as exc:
        error("E_WORKFLOW_LOAD", "workflow_api.json / workflow_map.json", str(exc))
        return _make_check("C07", name, findings), None
    if not present:
        return _make_check("C07", name, [], status="N/A"), None
    if len(present) != len(files):
        missing = next(path.name for key, path in files.items() if key not in present)
        error("E_WORKFLOW_PAIR_MISSING", missing, "Both workflow_api.json and workflow_map.json are required.")
        return _make_check("C07", name, findings), None

    documents = {}
    for key, path in files.items():
        try:
            source = resolved.get(key) or safe_plugin_file(root, path.name, ".json")
            documents[key] = load_json_bounded(source, WORKFLOW_MAX_BYTES, allow_bom=True)
        except (OSError, RuntimeError, ValueError) as exc:
            error("E_WORKFLOW_LOAD", path.name, str(exc))
    workflow_api = documents.get("workflow_api")
    workflow_map = documents.get("workflow_map")
    if findings:
        return _make_check("C07", name, findings), workflow_map if isinstance(workflow_map, dict) else None

    api_location = files["workflow_api"].name
    map_location = files["workflow_map"].name
    if not isinstance(workflow_api, dict) or not workflow_api or isinstance(workflow_api.get("nodes"), list):
        error("E_WORKFLOW_API", api_location, "Expected a non-empty ComfyUI API workflow object.")
    if not isinstance(workflow_map, dict):
        error("E_WORKFLOW_MAP", map_location, "Expected a workflow map object.")
    if findings:
        return _make_check("C07", name, findings), workflow_map if isinstance(workflow_map, dict) else None

    node_ids = set(workflow_api)
    node_inputs = {}
    node_links = set()
    for node_id, node in workflow_api.items():
        node_location = f"{api_location}[{node_id!r}]"
        class_type = node.get("class_type") if isinstance(node, dict) else None
        inputs = node.get("inputs") if isinstance(node, dict) else None
        if not isinstance(class_type, str) or not class_type.strip() or not isinstance(inputs, dict):
            error("E_WORKFLOW_NODE", node_location, "Expected a non-blank class_type and an inputs object.")
            continue
        node_inputs[node_id] = inputs
        for input_key, value in inputs.items():
            if not isinstance(value, list) or len(value) != 2:
                continue
            head, slot = value
            if (
                not isinstance(head, bool)
                and isinstance(head, (str, int))
                and str(head) in node_ids
                and _is_strict_int(slot)
                and slot >= 0
            ):
                node_links.add((node_id, input_key))
            elif isinstance(head, str) and _is_strict_int(slot):
                location = f"{node_location}.inputs[{input_key!r}]"
                findings.append(_finding("WARN", "W_SUSPICIOUS_LINK", location, "Link-like input has an unknown node ID or a negative slot."))

    if workflow_map.get("schema_version") != "1.0.0":
        error("E_WORKFLOW_MAP_VERSION", f"{map_location}.schema_version", "Expected schema version 1.0.0.")
    main_action = workflow_map.get("main_action")
    if not isinstance(main_action, str) or KEY_RE.fullmatch(main_action) is None:
        error("E_WORKFLOW_MAIN_ACTION", f"{map_location}.main_action", "Expected a valid action key.")

    parameters = workflow_map.get("parameters")
    if not isinstance(parameters, list):
        error("E_WORKFLOW_PARAMETERS", f"{map_location}.parameters", "Expected a list of parameters.")
        parameters = []
    seen_fields = set()
    target_owners = {}
    for index, parameter in enumerate(parameters):
        location = f"{map_location}.parameters[{index}]"
        if not isinstance(parameter, dict):
            error("E_WORKFLOW_PARAMETER", location, "Expected a parameter object.")
            continue
        field_id = parameter.get("field_id")
        if not isinstance(field_id, str) or not field_id.strip():
            error("E_WORKFLOW_FIELD_ID", f"{location}.field_id", "Expected a non-blank field ID.")
        elif field_id in seen_fields:
            error("E_WORKFLOW_FIELD_ID", f"{location}.field_id", f"Duplicate field ID {field_id!r}.")
        else:
            seen_fields.add(field_id)

        transform = parameter.get("transform")
        if not isinstance(transform, str) or transform not in VALID_TRANSFORMS:
            error("E_WORKFLOW_TRANSFORM", f"{location}.transform", "Expected a supported transform.")
        targets = parameter.get("targets")
        if not isinstance(targets, list) or not targets:
            error("E_WORKFLOW_TARGETS", f"{location}.targets", "Expected at least one target.")
            targets = []

        for target_index, target in enumerate(targets):
            target_location = f"{location}.targets[{target_index}]"
            node_id = target.get("node_id") if isinstance(target, dict) else None
            input_key = target.get("input_key") if isinstance(target, dict) else None
            if (
                not isinstance(node_id, str)
                or not isinstance(input_key, str)
                or input_key not in node_inputs.get(node_id, {})
            ):
                error("E_WORKFLOW_TARGET", target_location, "Expected an existing workflow node input.")
                continue
            pair = (node_id, input_key)
            owner = target_owners.setdefault(pair, index)
            if owner != index:
                error("E_WORKFLOW_TARGET_DUPLICATE", target_location, f"Input is already targeted by parameters[{owner}].")
            if pair in node_links:
                error("E_LINK_OVERWRITE", target_location, "Parameter target would overwrite a ComfyUI node link.")

        if transform == "aspect_to_wh":
            axes = [target.get("axis") if isinstance(target, dict) else None for target in targets]
            if len(axes) != 2 or axes.count("width") != 1 or axes.count("height") != 1:
                error("E_WORKFLOW_ASPECT_AXES", f"{location}.targets", "Expected one width target and one height target.")

            sizes = parameter.get("sizes")
            if not isinstance(sizes, dict) or not sizes:
                error("E_WORKFLOW_ASPECT_SIZE", f"{location}.sizes", "Expected a non-empty sizes object.")
            else:
                for size_key, size in sizes.items():
                    if not isinstance(size, dict) or any(
                        not _is_strict_int(size.get(axis)) or size[axis] <= 0 for axis in ("width", "height")
                    ):
                        size_location = f"{location}.sizes[{size_key!r}]"
                        error("E_WORKFLOW_ASPECT_SIZE", size_location, "Expected positive integer width and height.")

    outputs = workflow_map.get("outputs")
    if not isinstance(outputs, list):
        error("E_WORKFLOW_OUTPUTS", f"{map_location}.outputs", "Expected a list of outputs.")
    else:
        for index, output in enumerate(outputs):
            node_id = output.get("node_id") if isinstance(output, dict) else None
            if not isinstance(node_id, str) or node_id not in node_ids:
                error("E_WORKFLOW_OUTPUT", f"{map_location}.outputs[{index}]", "Expected an existing workflow node ID.")

    return _make_check("C07", name, findings), workflow_map


def _run_adapter_query(
    python_exe: str,
    adapter_script: Path,
    plugin_dir: Path,
    global_args: list[str],
    sub_args: list[str],
    timeout: float = 30.0,
) -> tuple[int, dict | None, str, str]:
    system_keys = {
        "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
        "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
        "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "LANG", "LC_ALL",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in system_keys}
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")

    try:
        result = subprocess.run(
            [python_exe, "-B", "-X", "utf8", str(adapter_script), *global_args, *sub_args],
            cwd=plugin_dir,
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=env,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        stderr_text = (exc.stderr or b"").decode("utf-8", errors="replace")
        return -1, None, f"Adapter query timed out after {timeout:g} seconds.", stderr_text
    except (OSError, ValueError) as exc:
        return -1, None, f"Could not run adapter query: {exc}", ""

    stderr_text = result.stderr.decode("utf-8", errors="replace")
    if len(result.stdout) > SUBPROCESS_MAX_BYTES:
        return result.returncode, None, f"stdout exceeds the {SUBPROCESS_MAX_BYTES}-byte limit.", stderr_text

    try:
        payload = _decode_json(result.stdout, allow_bom=True)
    except (ValueError, RecursionError) as exc:
        return result.returncode, None, f"Invalid JSON on stdout: {exc}", stderr_text
    if not isinstance(payload, dict):
        return result.returncode, None, "Expected a single JSON object on stdout.", stderr_text
    return result.returncode, payload, "", stderr_text


def check_c05_subprocess(
    root: Path,
    manifest: dict | None,
    resolved: dict[str, Path],
    *,
    python_exe: str,
    skip_live_comfy: bool,
    static_only: bool,
    timeout: float = 30.0,
) -> tuple[dict, dict | None]:
    name = "子进程纯 JSON 协议校验"
    if static_only or manifest is None or "adapter_script" not in resolved:
        return _make_check("C05", name, [], status="NOT_RUN"), None

    verification = manifest.get("verification")
    offline_query = isinstance(verification, dict) and verification.get("offline_query") == "st-json-v1"
    global_args = ["--offline-check"] if skip_live_comfy and offline_query else []
    skip_preflight = skip_live_comfy and not offline_query
    findings = []

    def query(
        args: list[str],
        allowed_exit_codes: tuple[int, ...],
        field: str,
        field_type: type,
    ) -> dict | None:
        command = args[0]
        returncode, payload, error, stderr = _run_adapter_query(
            python_exe, resolved["adapter_script"], root, global_args, args, timeout=timeout,
        )
        if returncode not in allowed_exit_codes or payload is None:
            message = error or f"Unexpected exit code {returncode}. Expected one of {allowed_exit_codes}."
            if stderr.strip():
                message += f" stderr: {stderr.strip()[:500]}"
            findings.append(_finding("ERROR", "E_ADAPTER_QUERY", command, message))
            return None
        if payload.get("plugin_id") != manifest["id"]:
            findings.append(_finding("ERROR", "E_QUERY_PLUGIN_ID", f"{command}.plugin_id", "Expected the manifest plugin ID."))
            return None
        if not isinstance(payload.get(field), field_type):
            findings.append(_finding("ERROR", "E_QUERY_FIELD", f"{command}.{field}", f"Expected JSON field of type {field_type.__name__}."))
            return None
        return payload

    if skip_preflight:
        findings.append(_finding(
            "INFO", "I_PREFLIGHT_SKIPPED", "preflight",
            "跳过实时 ComfyUI 预检，插件未声明 verification.offline_query 为 st-json-v1。",
        ))
    else:
        preflight = query(["preflight"], (0, 3), "checks", list)
        if preflight is not None and preflight.get("status") not in ("ok", "warn", "blocked"):
            findings.append(_finding("ERROR", "E_QUERY_FIELD", "preflight.status", "Expected ok, warn, or blocked."))

    capabilities = query(["capabilities"], (0,), "actions", list)
    projects = query(["projects"], (0,), "projects", list)
    project_id = None
    if projects is not None:
        for item in projects["projects"]:
            if not isinstance(item, dict):
                continue
            candidate = item.get("id") or item.get("project_id")
            if isinstance(candidate, str) and PROJECT_KEY_RE.fullmatch(candidate):
                project_id = candidate
                break

    if project_id is not None:
        args = ["manifest", "--project", project_id]
        if manifest.get("layout_mode") == "pipeline":
            args.extend(["--stage", manifest["stages"][0]["id"]])
        query(args, (0,), "surfaces", dict)

    query(["validate", "--project", project_id or "SYNTH_VERIFY_ABSENT"], (0, 2), "passed", bool)
    return _make_check("C05", name, findings), capabilities


def check_c02_actions(
    manifest: dict | None,
    capabilities: dict | None,
    workflow_map: dict | None,
    *,
    static_only: bool,
) -> dict:
    name = "幽灵按钮与动作核对"
    if capabilities is None:
        if static_only:
            return _make_check("C02", name, [], status="NOT_RUN")
        return _make_check("C02", name, [_finding(
            "ERROR", "E_NO_CAPABILITIES", "capabilities",
            "未能获取 capabilities.actions，无法核对按钮动作",
        )])

    findings = []
    real_action_ids = set()
    actions = capabilities.get("actions", [])
    if not isinstance(actions, list):
        findings.append(_finding("ERROR", "E_INVALID_ACTIONS", "capabilities.actions", "Expected a list of action objects."))
        actions = []

    for index, action in enumerate(actions):
        location = f"capabilities.actions[{index}]"
        if not isinstance(action, dict):
            findings.append(_finding("ERROR", "E_INVALID_ACTION", location, "Expected an action object."))
            continue

        action_id = action.get("id")
        valid_id = isinstance(action_id, str) and KEY_RE.fullmatch(action_id) is not None
        if not valid_id:
            findings.append(_finding("ERROR", "E_INVALID_ACTION_ID", f"{location}.id", "Expected a valid action ID."))
        elif action_id in real_action_ids:
            findings.append(_finding("ERROR", "E_DUPLICATE_ACTION_ID", f"{location}.id", f"Duplicate action ID {action_id!r}."))
        else:
            real_action_ids.add(action_id)

        label = action.get("label")
        if not isinstance(label, str) or not label.strip():
            findings.append(_finding("ERROR", "E_INVALID_ACTION_LABEL", f"{location}.label", "Expected a non-blank action label."))
        elif valid_id and action_id not in BUILTIN_EXEMPT_ACTIONS and label.strip() == action_id:
            findings.append(_finding("ERROR", "E_BARE_ACTION_LABEL", f"{location}.label", f"Action label repeats the ID {action_id!r}."))

    def check_primary_actions(owner: dict, location: str) -> None:
        declared = owner.get("primary_actions", [])
        if not isinstance(declared, list):
            findings.append(_finding("ERROR", "E_INVALID_PRIMARY_ACTIONS", location, "Expected a list of action IDs."))
            return
        for index, action_id in enumerate(declared):
            item_location = f"{location}[{index}]"
            if not isinstance(action_id, str):
                findings.append(_finding("ERROR", "E_INVALID_PRIMARY_ACTION", item_location, "Expected an action ID string."))
            elif action_id in BUILTIN_EXEMPT_ACTIONS:
                findings.append(_finding("INFO", "I_BUILTIN_ACTION", item_location, f"动作 '{action_id}' 使用内置实现，免于核对。"))
            elif action_id not in real_action_ids:
                findings.append(_finding(
                    "ERROR", "E_GHOST_BUTTON", item_location,
                    f"primary_actions 中声明的动作 '{action_id}' 未在 capabilities.actions 中实现",
                ))

    if manifest is not None:
        check_primary_actions(manifest, "primary_actions")
        stages = manifest.get("stages", [])
        if isinstance(stages, list):
            for index, stage in enumerate(stages):
                if isinstance(stage, dict):
                    check_primary_actions(stage, f"stages[{index}].primary_actions")

    if workflow_map is not None:
        main_action = workflow_map.get("main_action")
        if not isinstance(main_action, str) or main_action not in real_action_ids:
            findings.append(_finding(
                "ERROR", "E_MAIN_ACTION_MISSING", "workflow_map.json.main_action",
                f"main_action {main_action!r} 未在 capabilities.actions 中实现",
            ))

    return _make_check("C02", name, findings)


def verify_plugin(
    plugin_dir: Path,
    *,
    python_exe: str | None = None,
    skip_live_comfy: bool = False,
    static_only: bool = False,
) -> dict:
    root = plugin_dir.resolve()
    c01, manifest = check_c01_manifest(root)
    c04, resolved = check_c04_entry_paths(root, manifest)
    c03, guide_text = check_c03_guide(root, manifest, resolved)
    c06 = check_c06_copy_quality(manifest, guide_text)
    c07, workflow_map = check_c07_workflow_map(root, resolved)

    if static_only or any(
        finding["severity"] == "ERROR" for check in (c01, c04) for finding in check["findings"]
    ):
        c05 = _make_check("C05", "子进程纯 JSON 协议校验", [], status="NOT_RUN")
        capabilities = None
    else:
        executable = python_exe or sys.executable
        if os.path.dirname(executable):
            executable = os.path.abspath(executable)
        c05, capabilities = check_c05_subprocess(
            root, manifest, resolved, python_exe=executable,
            skip_live_comfy=skip_live_comfy, static_only=static_only,
        )

    c02 = check_c02_actions(manifest, capabilities, workflow_map, static_only=static_only)
    checks = [c01, c02, c03, c04, c05, c06, c07]
    errors = sum(finding["severity"] == "ERROR" for check in checks for finding in check["findings"])
    warnings = sum(finding["severity"] == "WARN" for check in checks for finding in check["findings"])
    not_run = sum(check["status"] == "NOT_RUN" for check in checks)
    passed = errors == 0 and (static_only or not_run == 0)
    summary = {"passed": passed, "errors": errors, "warnings": warnings, "not_run": not_run}
    c08 = _make_check("C08", "汇总", [], status="PASS" if passed else "ERROR")
    c08.update(summary)
    checks.append(c08)
    return {
        "plugin_dir": str(root),
        "plugin_id": manifest.get("id") if manifest is not None else None,
        **summary,
        "checks": checks,
    }


def _format_report(report: dict) -> str:
    lines = [report["plugin_dir"], "", f"{'ID':<4}  {'Status':<7}  Check"]
    for check in report["checks"]:
        lines.append(f"{check['id']:<4}  {check['status']:<7}  {check['name']}")

    for check in report["checks"]:
        for finding in check["findings"]:
            lines.append(
                f"  {check['id']} [{finding['severity']}] {finding['code']} "
                f"({finding['location']}) {finding['message']}"
            )

    outcome = "PASS" if report["passed"] else "FAIL"
    lines.extend([
        "",
        f"{outcome}  errors={report['errors']}  warnings={report['warnings']}  not_run={report['not_run']}",
    ])
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Verify a Script Toolbox plugin.")
    parser.add_argument("plugin_dir", type=Path, help="Plugin directory.")
    parser.add_argument("--python", dest="python_exe", metavar="EXE", help="Python executable for adapter queries.")
    parser.add_argument("--skip-live-comfy", action="store_true", help="Skip live ComfyUI preflight.")
    parser.add_argument("--static-only", action="store_true", help="Run checks without executing the adapter.")
    parser.add_argument("--json", action="store_true", help="Print the report as JSON.")
    args = parser.parse_args(argv)

    try:
        directory_exists = args.plugin_dir.is_dir()
    except OSError as exc:
        parser.error(str(exc))
    if not directory_exists:
        parser.error(f"Plugin directory does not exist or is not a directory: {args.plugin_dir}")

    report = verify_plugin(
        args.plugin_dir, python_exe=args.python_exe,
        skip_live_comfy=args.skip_live_comfy, static_only=args.static_only,
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(_format_report(report))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
