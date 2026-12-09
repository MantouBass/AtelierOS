"""Publish validated media references from adapter manifests."""
import copy
from dataclasses import dataclass
from itertools import count
from threading import Condition
from typing import Callable
from urllib.parse import parse_qs, urlsplit

from .media import media_url


@dataclass
class _Index:
    version: int
    rows: list[dict[str, str]] | None = None
    loading: bool = False


class ArtifactCache:
    """Keep one validated index and one in-flight load per plugin version."""

    def __init__(self):
        self._condition = Condition()
        self._versions = count(1)
        self._entries: dict[str, _Index] = {}

    def version(self, plugin_id: str) -> int:
        with self._condition:
            entry = self._entries.get(plugin_id)
            if entry is None:
                entry = _Index(next(self._versions))
                self._entries[plugin_id] = entry
            return entry.version

    def invalidate(self, plugin_id: str) -> None:
        with self._condition:
            self._entries.pop(plugin_id, None)
            self._condition.notify_all()

    def get_or_load(
        self, plugin_id: str, version: int, load: Callable[[], tuple[list[dict[str, str]], bool]],
        *, wait_timeout: float = 20.0,
    ) -> list[dict[str, str]] | None:
        with self._condition:
            entry = self._entries.get(plugin_id)
            if entry is None or entry.version != version:
                return None
            ready = self._condition.wait_for(
                lambda: not entry.loading or self._entries.get(plugin_id) is not entry,
                timeout=wait_timeout,
            )
            if not ready:
                return None
            if self._entries.get(plugin_id) is not entry:
                return None
            if entry.rows is not None:
                return copy.deepcopy(entry.rows)
            entry.loading = True

        rows = None
        cached_rows = None
        try:
            rows, complete = load()
            if complete:
                cached_rows = copy.deepcopy(rows)
        finally:
            with self._condition:
                if self._entries.get(plugin_id) is not entry:
                    rows = None
                elif cached_rows is not None:
                    entry.rows = cached_rows
                    rows = cached_rows
                entry.loading = False
                self._condition.notify_all()
        return copy.deepcopy(rows)


def exports(plugin, roots, project, manifest):
    surfaces = manifest.get("surfaces") if isinstance(manifest, dict) else None
    shelf = surfaces.get("artifact_shelf") if isinstance(surfaces, dict) else None
    entries = shelf.get("exports") if isinstance(shelf, dict) else None
    if not isinstance(entries, list):
        return []

    rows = []
    media_prefix = f"/studio-plugins/{plugin.manifest.id}/media?"
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        kind, item_id, path = entry.get("kind"), entry.get("id"), entry.get("path")
        if kind not in ("image", "audio", "video") or not isinstance(item_id, str) or not isinstance(path, str):
            continue
        if path.startswith(media_prefix):
            paths = parse_qs(urlsplit(path).query, keep_blank_values=True).get("path", [])
            if len(paths) != 1 or not paths[0]:
                continue
            path = paths[0]
        url = media_url(plugin, roots, path)
        if url:
            rows.append({
                "kind": kind, "id": item_id, "title": str(entry.get("title") or item_id),
                "plugin_id": plugin.manifest.id, "plugin_name": plugin.manifest.name, "project_id": project,
                "url": url,
            })
    return rows
