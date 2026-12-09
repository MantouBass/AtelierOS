from __future__ import annotations

import json
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ...runtime import get_data_dir

_MAX_FILE_CHARS = 24000
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv"}

AGENT_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "list_directory",
        "description": "列出本地目录中的直接子项。",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "max_entries": {"type": "integer", "default": 100},
            },
            "required": ["path"],
        },
    },
    {
        "name": "read_local_file",
        "description": "读取本地文本、Office 文档或 PDF。文本行号从 1 开始。",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "start_line": {"type": "integer", "default": 1},
                "max_lines": {"type": "integer", "default": 200},
            },
            "required": ["path"],
        },
    },
    {
        "name": "search_local_files",
        "description": "递归搜索本地文件。查询为空时仅按 glob 匹配文件名。",
        "parameters": {
            "type": "object",
            "properties": {
                "directory": {"type": "string"},
                "query": {"type": "string", "default": ""},
                "glob": {"type": "string", "default": "*"},
                "max_results": {"type": "integer", "default": 40},
            },
            "required": ["directory"],
        },
    },
    {
        "name": "inspect_file_info",
        "description": "查看本地文件或目录的元数据。",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "list_project_files",
        "description": "列出当前项目中的文件。",
        "parameters": {
            "type": "object",
            "properties": {"subdir": {"type": "string", "default": ""}},
            "required": [],
        },
    },
    {
        "name": "read_project_document",
        "description": "按项目相对路径读取文档。",
        "parameters": {
            "type": "object",
            "properties": {"document_id": {"type": "string"}},
            "required": ["document_id"],
        },
    },
    {
        "name": "write_project_document",
        "description": "按项目相对路径写入文档。",
        "parameters": {
            "type": "object",
            "properties": {
                "document_id": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["document_id", "content"],
        },
    },
]


def _is_protected_credential_path(target: Path) -> bool:
    paths = [target.absolute()]
    try:
        paths.append(target.resolve())
    except (OSError, RuntimeError):
        pass

    for path in paths:
        name = path.name.casefold()
        if (
            name.startswith(("connections.json", ".env."))
            or name == ".env"
            or name.endswith(".key")
            or ".secret" in name
        ):
            return True
        if name.startswith("studio_plugins.json") or name == "config.env":
            if path.is_relative_to(get_data_dir().resolve()):
                return True
    return False


def _guard_path(raw_path: str, project_dir: Path | None) -> Path:
    target = Path(raw_path).expanduser()
    if project_dir is not None and not target.is_absolute():
        target = project_dir / target
    if _is_protected_credential_path(target):
        raise ValueError("安全策略阻止读取凭据或密钥文件")
    return target.resolve()


def _tool_list_directory(
    path: str, max_entries: int = 100, *, project_dir: Path | None = None
) -> dict[str, Any]:
    target = _guard_path(path, project_dir)
    entries = []
    for entry in target.iterdir():
        if _is_protected_credential_path(entry):
            continue
        try:
            info = entry.stat()
        except OSError:
            continue
        entries.append({
            "name": entry.name,
            "type": "dir" if stat.S_ISDIR(info.st_mode) else "file",
            "size_bytes": info.st_size,
        })
    entries.sort(key=lambda entry: (entry["type"] != "dir", entry["name"].casefold()))
    return {"path": str(target), "entries": entries[:max(0, max_entries)]}


def _tool_read_local_file(
    path: str, start_line: int = 1, max_lines: int = 200, *, project_dir: Path | None = None
) -> dict[str, Any]:
    target = _guard_path(path, project_dir)
    info = target.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("路径不是普通文件")

    extension = target.suffix.lower()
    result = {"path": str(target), "size_bytes": info.st_size, "extension": extension}
    if extension in {".docx", ".xlsx", ".pptx"}:
        from .attachments import parse_attachment

        parsed = parse_attachment(target.read_bytes(), target.name, max_chars=_MAX_FILE_CHARS)
        return {
            **result,
            "content": parsed.get("content", ""),
            "truncated": bool(parsed.get("truncated", False)),
            "char_count": parsed.get("char_count", 0),
        }
    if extension == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError:
            try:
                import fitz
            except ImportError:
                return {**result, "error": "读取 PDF 需要安装 pypdf 或 PyMuPDF"}
            with fitz.open(str(target)) as document:
                text = "\n".join(page.get_text() for page in document)
        else:
            with target.open("rb") as source:
                text = "\n".join(page.extract_text() or "" for page in PdfReader(source).pages)
    else:
        data = target.read_bytes()
        if b"\0" in data:
            return {**result, "error": "无法读取含 NUL 字节的二进制文件"}
        text = data.decode("utf-8-sig", errors="replace")

    lines = text.splitlines()
    start_line = max(1, start_line)
    max_lines = min(400, max(1, max_lines))
    offset = start_line - 1
    page = "\n".join(lines[offset:offset + max_lines])
    return {
        **result,
        "content": page[:_MAX_FILE_CHARS],
        "start_line": start_line,
        "total_lines": len(lines),
        "returned_lines": len(lines[offset:offset + max_lines]),
        "truncated": offset + max_lines < len(lines) or len(page) > _MAX_FILE_CHARS,
    }


def _tool_search_local_files(
    directory: str,
    query: str = "",
    glob: str = "*",
    max_results: int = 40,
    *,
    project_dir: Path | None = None,
) -> dict[str, Any]:
    root = _guard_path(directory, project_dir)
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    results: list[dict[str, Any]] = []
    result = {"directory": str(root), "results": results}
    if max_results <= 0 or root.name.casefold() in _SKIP_DIRS:
        return result

    needle = query.casefold()
    for current, directories, filenames in os.walk(root):
        current_path = Path(current)
        directories[:] = sorted(
            (
                name for name in directories
                if name.casefold() not in _SKIP_DIRS
                and not _is_protected_credential_path(current_path / name)
            ),
            key=str.casefold,
        )
        for name in sorted(filenames, key=str.casefold):
            candidate = current_path / name
            if not candidate.relative_to(root).match(glob) or _is_protected_credential_path(candidate):
                continue
            if not candidate.is_file():
                continue
            if not needle:
                results.append({"path": str(candidate)})
                if len(results) >= max_results:
                    return result
                continue
            try:
                with candidate.open(encoding="utf-8-sig", errors="replace") as source:
                    for line_number, line in enumerate(source, 1):
                        if "\0" in line:
                            break
                        if needle in line.casefold():
                            results.append({
                                "path": str(candidate),
                                "line": line_number,
                                "text": line.rstrip("\r\n")[:_MAX_FILE_CHARS],
                            })
                            if len(results) >= max_results:
                                return result
            except OSError:
                continue
    return result


def _tool_inspect_file_info(path: str, *, project_dir: Path | None = None) -> dict[str, Any]:
    target = _guard_path(path, project_dir)
    info = target.stat()
    is_directory = stat.S_ISDIR(info.st_mode)
    result = {
        "path": str(target),
        "name": target.name,
        "type": "dir" if is_directory else "file",
        "size_bytes": info.st_size,
        "modified_at": datetime.fromtimestamp(info.st_mtime).astimezone().isoformat(),
        "extension": target.suffix.lower(),
    }
    if is_directory:
        result["item_count"] = sum(1 for entry in target.iterdir() if not _is_protected_credential_path(entry))
    elif stat.S_ISREG(info.st_mode):
        try:
            from PIL import Image

            with Image.open(target) as image:
                result["width"], result["height"] = image.size
        except (ImportError, OSError):
            pass
    return result


def _resolve_project_subpath(project_dir: Path | None, rel_path: str) -> Path:
    if project_dir is None:
        raise ValueError("当前未选择插件项目")
    relative = Path(rel_path)
    if not rel_path or relative.anchor or ".." in relative.parts:
        raise ValueError("路径超出当前项目目录范围")

    root = project_dir.resolve()
    target = root / relative
    resolved = target.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError("路径超出当前项目目录范围")
    for path in {target, resolved}:
        for ancestor in (path, *path.parents):
            if _is_protected_credential_path(ancestor):
                raise ValueError("安全策略阻止读取凭据或密钥文件")
            if ancestor == root:
                break
    return resolved


def _tool_list_project_files(subdir: str = "", *, project_dir: Path | None = None) -> dict[str, Any]:
    root = _resolve_project_subpath(project_dir, ".")
    target = _resolve_project_subpath(root, subdir) if subdir else root
    files: list[dict[str, Any]] = []
    if any(part.casefold() in _SKIP_DIRS for part in (*Path(subdir).parts, *target.relative_to(root).parts)):
        return {"project_dir": str(root), "files": files}
    if not target.is_dir():
        raise NotADirectoryError(str(target))

    for current, directories, filenames in os.walk(target):
        current_path = Path(current)
        allowed_directories = []
        for name in directories + filenames:
            candidate = current_path / name
            relative = candidate.relative_to(root).as_posix()
            try:
                resolved = _resolve_project_subpath(root, relative)
                info = resolved.stat()
            except (OSError, RuntimeError, ValueError):
                continue
            if stat.S_ISDIR(info.st_mode):
                if name.casefold() not in _SKIP_DIRS and resolved == candidate:
                    allowed_directories.append(name)
            elif stat.S_ISREG(info.st_mode) and not any(
                part.casefold() in _SKIP_DIRS for part in resolved.parent.relative_to(root).parts
            ):
                files.append({"path": relative, "size_bytes": info.st_size})
        directories[:] = allowed_directories

    files.sort(key=lambda entry: entry["path"])
    return {"project_dir": str(root), "files": files[:200]}


def _tool_read_project_document(document_id: str, *, project_dir: Path | None = None) -> dict[str, Any]:
    target = _resolve_project_subpath(project_dir, document_id)
    if not stat.S_ISREG(target.stat().st_mode):
        raise ValueError("路径不是普通文件")
    with target.open(encoding="utf-8-sig", errors="replace") as source:
        text = source.read(_MAX_FILE_CHARS + 1)
    return {
        "document_id": document_id,
        "content": text[:_MAX_FILE_CHARS],
        "truncated": len(text) > _MAX_FILE_CHARS,
    }


def _tool_write_project_document(
    document_id: str,
    content: str,
    *,
    editable_doc_ids: set[str],
    save_doc_fn: Callable[[str, str], Any] | None,
    written_documents: list[str],
) -> dict[str, Any]:
    if document_id not in editable_doc_ids:
        raise ValueError("文档不在允许编辑的范围内")
    if save_doc_fn is None:
        raise ValueError("当前未配置项目文档保存功能")
    save_doc_fn(document_id, content)
    if document_id not in written_documents:
        written_documents.append(document_id)
    return {"ok": True, "document_id": document_id, "chars": len(content)}


@dataclass(frozen=True)
class AgentRunResult:
    text: str
    finish_reason: str
    max_output_tokens: int | None
    source: dict[str, Any]
    usage: dict[str, Any]
    tool_events: list[dict[str, Any]]
    written_documents: list[str]


def _execute_tool(
    name: str,
    arguments: dict[str, Any],
    *,
    project_dir: Path | None,
    editable_doc_ids: set[str],
    save_doc_fn: Callable[[str, str], Any] | None,
    written_documents: list[str],
) -> dict[str, Any]:
    if name == "write_project_document":
        return _tool_write_project_document(
            **arguments,
            editable_doc_ids=editable_doc_ids,
            save_doc_fn=save_doc_fn,
            written_documents=written_documents,
        )

    tool = {
        "list_directory": _tool_list_directory,
        "read_local_file": _tool_read_local_file,
        "search_local_files": _tool_search_local_files,
        "inspect_file_info": _tool_inspect_file_info,
        "list_project_files": _tool_list_project_files,
        "read_project_document": _tool_read_project_document,
    }.get(name)
    if tool is None:
        raise ValueError(f"未知工具：{name}")
    return tool(**arguments, project_dir=project_dir)


def run_director_agent(
    messages,
    selection,
    *,
    chat_turn_fn,
    project_dir=None,
    editable_doc_ids=(),
    save_doc_fn=None,
    max_rounds=8,
) -> AgentRunResult:
    project_root = Path(project_dir).resolve() if project_dir else None
    conversation = list(messages)
    editable_ids = set(editable_doc_ids)
    tool_events: list[dict[str, Any]] = []
    written_documents: list[str] = []

    def field(value: Any, name: str, default: Any = None) -> Any:
        if isinstance(value, dict):
            return value.get(name, default)
        return getattr(value, name, default)

    def finish(turn: Any) -> AgentRunResult:
        return AgentRunResult(
            text=field(turn, "text") or "",
            finish_reason=field(turn, "finish_reason") or "",
            max_output_tokens=field(turn, "max_output_tokens"),
            source=field(turn, "source") or {},
            usage=field(turn, "usage") or {},
            tool_events=tool_events,
            written_documents=written_documents,
        )

    for round_index in range(max_rounds):
        try:
            turn = chat_turn_fn(conversation, selection, tools=AGENT_TOOL_SPECS)
        except Exception as exc:
            error = str(exc).lower()
            if round_index != 0 or not any(
                term in error for term in ("400", "tools", "tool", "function", "unsupported", "unrecognized")
            ):
                raise
            turn = chat_turn_fn(conversation, selection, tools=None)
            return finish(turn)

        tool_calls = field(turn, "tool_calls")
        if not tool_calls:
            return finish(turn)

        assistant_message = {"role": "assistant", "content": field(turn, "text") or "", "tool_calls": tool_calls}
        reasoning_content = field(turn, "reasoning_content") or field(turn, "reasoning")
        if reasoning_content:
            assistant_message["reasoning_content"] = reasoning_content
        conversation.append(assistant_message)

        for call in tool_calls:
            function = field(call, "function") or call
            name = field(function, "name", "")
            call_id = field(call, "id", field(call, "tool_call_id", ""))
            args_summary = "{}"
            try:
                arguments = field(function, "arguments", field(function, "args", {}))
                if isinstance(arguments, str):
                    arguments = json.loads(arguments or "{}")
                if not isinstance(arguments, dict):
                    raise ValueError("工具参数必须是 JSON 对象")
                args_summary = json.dumps(
                    {key: value for key, value in arguments.items() if key != "content"},
                    ensure_ascii=False,
                    default=str,
                )[:200]
                result = _execute_tool(
                    name,
                    arguments,
                    project_dir=project_root,
                    editable_doc_ids=editable_ids,
                    save_doc_fn=save_doc_fn,
                    written_documents=written_documents,
                )
            except Exception as exc:
                result = {"ok": False, "error": str(exc)}

            conversation.append({
                "role": "tool",
                "tool_call_id": call_id,
                "name": name,
                "content": json.dumps(result, ensure_ascii=False),
            })
            counts = {key: len(result[key]) for key in ("files", "entries", "results") if key in result}
            counts.update({key: result[key] for key in ("chars", "char_count", "returned_lines", "size_bytes") if key in result})
            tool_events.append({
                "tool": name,
                "args_summary": args_summary,
                "ok": bool(result.get("ok", "error" not in result)),
                "summary": str(result["error"])[:200] if "error" in result else (
                    json.dumps(counts, ensure_ascii=False) if counts else "完成"
                ),
            })

    return finish(chat_turn_fn(conversation, selection, tools=None))
