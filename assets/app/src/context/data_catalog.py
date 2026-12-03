"""Which datasets in the Data app hold the data behind an app or a skill.

The Data app (installed with Context, from the all-data-visible skill) writes a small catalog beside its export: one
row per dataset, with the group it belongs to ("app: <app>", "project: <app>", "skill: <skill>", ...). A topic's
app or skill whose group is there has underlying data, and the middle pane offers it next to the work.
"""

import json
import os
from pathlib import Path
from urllib.parse import quote

DATA_APP = "workspace-data"
DBNAME = "workspace"
CATALOG_PATH = Path(os.environ.get("CONTEXT_DATA_CATALOG", "data/.apps/workspace-data/data/datasets.json"))

_cache: tuple[tuple[int, int], list[dict]] | None = None


def catalog() -> list[dict]:
    """The Data app's datasets, re-read only when its catalog file changes; empty before it has written one."""
    global _cache
    try:
        stat = CATALOG_PATH.stat()
    except OSError:
        return []
    key = (stat.st_mtime_ns, stat.st_size)
    if _cache is None or _cache[0] != key:
        try:
            rows = json.loads(CATALOG_PATH.read_text())
        except (OSError, ValueError):
            return _cache[1] if _cache else []
        _cache = (key, [r for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str)])
    return _cache[1]


def datasets_for(artifact: dict, rows: list[dict]) -> list[str]:
    """The ids of the datasets holding an app's or a skill's data."""
    if artifact.get("app"):
        groups = {f"app: {artifact['app']}", f"project: {artifact['app']}"}
    elif artifact.get("skill"):
        groups = {f"skill: {artifact['skill']}"}
    else:
        return []
    return [r["id"] for r in rows if r.get("group") in groups]


def page_path(query: str | None) -> str:
    """Where in the Data app a query opens: its own start page when there is none."""
    return f"dactal.html?dbname={DBNAME}&query={quote(query)}" if query else ""
