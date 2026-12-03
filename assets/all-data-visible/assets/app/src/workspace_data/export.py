"""Assemble the workspace's one DACTAL export: ``{export, data, queries}``.

The export is the single source of truth the query page reads. It is rebuilt from the
workspace's own records (``collect``) and written only when its content changed, so its
content hash is a faithful data version: the query page re-imports its private browser copy
only when that hash moves (see ``runner``).

Every saved query below is a view the user can open from the query page's saved-query menu.
The ``analyses`` ones form the narrated tour, chained in ``order``.
"""

import hashlib
import json
import os
import sys
from pathlib import Path

from workspace_data import collect, machine_files

DBNAME = "workspace"
FIRST_TOUR_QUERY = "everything in this workspace"
FIRST_TOUR_NOTE = (
    "Everything this workspace keeps that is yours, one dataset per row. Click 'open »' "
    "to see a dataset. Every view after this one is a different question of this same data, "
    "and the query box above always shows exactly what produced the table."
)
# Written beside the export: the hash of the whole export and one per dataset. A page that is
# already open reads this to tell what moved without pulling the export itself down again.
VERSIONS_NAME = f"{DBNAME}.versions.json"

CONNECTORS = [
    {
        "connector": "dactal_chart.js",
        "description": "Line/bar/area/scatter chart renderer.",
    },
]

# Raw-anchor links and machine fields stay in the data (they are what joins and links run on)
# but are hidden from the tables that would otherwise be cluttered by them.
HIDE_TS = ["ts", "started_ts", "last_ts"]

DATASET_ABOUT = {
    "chats": "Your conversations with your mind, including background work it ran for you.",
    "messages": "Every message in those conversations -- your words and your mind's replies (not its tool output).",
    "steps": "The progress timeline of each conversation: what your mind set out to do and what it did.",
    "tasks": "Shared work items your mind tracked across conversations.",
    "file system": "Every file and folder on this machine, as one folder tree: each folder lists "
    "its contents under 'of', and each subfolder is also a property "
    "(file system.home.user.workspace.of).",
    "files": "Every file in your own folders (documents, uploads, projects, memories).",
    "memories": "What your mind has noted to remember about you and your work.",
    "apps": "The apps you can open in this workspace.",
    "skills": "The routines your mind knows how to run, built in or made for you.",
    "scheduled_jobs": "Jobs set to run on a schedule.",
}


# What clicking a dataset in the catalog runs after its name: its canonical sort.
BROWSE_SORT = {
    "chats": "#-last_ts",
    "messages": "#-ts",
    "steps": "#-ts",
    "tasks": "#-ts",
    "file system": ".of",
    "files": "#-ts",
    "memories": "#-ts",
    "apps": "#launcher_order",
    "skills": "#made_by,id",
    "scheduled_jobs": "#-ts",
}
ALL_ROWS = ":@<=5000"
# The machine's folder tree, cached between rebuilds (walking it takes seconds).
MACHINE_FILES_CACHE = (
    Path(os.environ.get("WORKSPACE_DATA_DATA_DIR", "data/.apps/workspace-data"))
    / "machine_files.json"
)
# The views people save on the query page, kept by the workspace so every browser, tab and person
# using it sees the same ones (the page's own storage is private to one browser).
SAVED_VIEWS_PATH = (
    Path(os.environ.get("WORKSPACE_DATA_DATA_DIR", "data/.apps/workspace-data"))
    / "saved_views.json"
)
# What a saved view is; anything else the page keeps on one (its cached results, its run time)
# stays in that browser.
SAVED_VIEW_FIELDS = ("name", "tag", "order", "query", "hide", "relative")
# Dataset names the export uses itself; a project dataset with one of them is renamed.
RESERVED_NAMES = frozenset(
    {"datasets", "connectors", "queries", "adapters", "annotators"}
)


def note(text: str) -> str:
    return f"\n???note=[ {text} ]"


def _messages_qlink(id_field: str) -> str:
    return f"|messages=(...qlink=(...id=(.{id_field}),query=[|chat.messages#-ts|text;|role;|when;],text=~[messages »]))"


def build_queries(dataset_names: list[str], extra_queries: list[dict]) -> list[dict]:
    queries: list[dict] = [
        # ---- the narrated tour ----
        {
            "name": FIRST_TOUR_QUERY,
            "tag": "analyses",
            "order": 1,
            "hide": ["browse", "source"],
            "query": "datasets#-group,-rows |open=(...qlink=(...id=(.id),query=(.browse),text=~[open »]))"
            + note(FIRST_TOUR_NOTE),
        },
        {
            "name": "data from your projects",
            "tag": "analyses",
            "order": 2,
            "hide": ["browse", "source"],
            "query": "datasets:group-=workspace#group,-rows |open=(...qlink=(...id=(.id),query=(.browse),text=~[open »]))"
            + note(
                "The data of the projects you have built: what each app hands over (like a game's "
                "roster), the records each app and skill keeps, and the data files in your folders. "
                "A new project's data appears here on its own."
            ),
        },
        {
            "name": "your conversations",
            "tag": "analyses",
            "order": 3,
            "hide": HIDE_TS + ["id", "launched_by"],
            "query": "chats#-last_ts"
            + _messages_qlink("id")
            + " |title;"
            + note(
                "Each conversation, most recently active first. 'messages »' opens just that "
                "conversation's messages; 'open chat »' takes you to it."
            ),
        },
        {
            "name": "messages per day",
            "tag": "analyses",
            "order": 4,
            "query": "messages/day#name... |chart=(.of...x=~name,y=~count,type=bar,height=320,width=760)"
            + note("How much was said each day, across every conversation."),
        },
        {
            "name": "what you asked for",
            "tag": "analyses",
            "order": 5,
            "hide": HIDE_TS + ["id", "chat", "role", "source", "day"],
            "query": "messages:role=you#-ts|text;|when;"
            + note("Only your own words, newest first."),
        },
        {
            "name": "who does the talking",
            "tag": "analyses",
            "order": 6,
            "query": "messages/chat_title,role |count |characters=~(.of..length....total)#-count"
            + note(
                "Messages and characters written per conversation, by you and by your mind."
            ),
        },
        {
            "name": "recent progress",
            "tag": "analyses",
            "order": 7,
            "hide": ["ts", "id", "status"],
            "query": "steps:status=closed#-ts|summary;|title;|finished;"
            + note(
                "What your mind did, step by step, most recent first, with the conversation each step "
                "belongs to."
            ),
        },
        {
            "name": "your files by folder",
            "tag": "analyses",
            "order": 8,
            "query": "files/folder |count |total_kb=~(.of..size_kb....total)#-count"
            + note(
                "How many files each of your folders holds, and how much space they take."
            ),
        },
        # ---- one browse view per dataset ----
        {
            "name": "all chats",
            "tag": "browse",
            "hide": HIDE_TS,
            "query": "chats#-last_ts" + _messages_qlink("id"),
        },
        {
            "name": "all messages",
            "tag": "browse",
            "hide": HIDE_TS + ["day"],
            "query": "messages#-ts|text;|role;|chat_title;|when;",
        },
        {"name": "all steps", "tag": "browse", "hide": ["ts"], "query": "steps#-ts"},
        {"name": "all tasks", "tag": "browse", "hide": ["ts"], "query": "tasks#-ts"},
        {"name": "all files", "tag": "browse", "hide": ["ts"], "query": "files#-ts"},
        {
            "name": "this machine, from the top",
            "tag": "browse",
            "hide": ["id"],
            "query": "file system.of#kind,name"
            + note(
                "Everything at the top of this machine's folder tree. Every folder lists its "
                "contents under 'of' and has each subfolder as a property, so "
                "file system.home.user.workspace.of lists the workspace folder."
            ),
        },
        {
            "name": "all memories",
            "tag": "browse",
            "hide": ["ts"],
            "query": "memories#-ts",
        },
        {"name": "all apps", "tag": "browse", "query": "apps#launcher_order"},
        {
            "name": "all skills",
            "tag": "browse",
            "hide": ["ts"],
            "query": "skills#made_by,id",
        },
        {
            "name": "all scheduled jobs",
            "tag": "browse",
            "hide": ["ts"],
            "query": "scheduled_jobs#-ts",
        },
        # ---- diagnostics: each should return nothing ----
        {
            "name": "messages with no conversation",
            "tag": "diagnostic",
            "query": "messages:-(.chat.chats)",
        },
        {
            "name": "steps with an unknown conversation",
            "tag": "diagnostic",
            "query": "steps:chat+:-(.chat.chats)",
        },
    ]
    queries.extend(extra_queries)
    present = set(dataset_names)
    queries = [q for q in queries if _uses_present(q["query"], present)]
    # Views people saved replace a built-in view of the same name and follow the rest.
    saved = load_saved_views()
    saved_names = {view["name"] for view in saved}
    queries = [q for q in queries if q["name"] not in saved_names] + saved
    # The stock front-end reads every saved query's ``hide`` and ``order`` and breaks on a query
    # that lacks them, so each one carries both, empty when unused.
    return [{"hide": [], "order": None, **q} for q in queries]


def saved_view(raw: object) -> dict | None:
    """A view as the page saved it, cut to what a view is; None when it is not one."""
    if not isinstance(raw, dict):
        return None
    name, query = raw.get("name"), raw.get("query")
    if not isinstance(name, str) or not name.strip() or not isinstance(query, str) or not query.strip():
        return None
    view = {key: raw[key] for key in SAVED_VIEW_FIELDS if raw.get(key) is not None}
    view["hide"] = [str(h) for h in view.get("hide", []) if isinstance(h, str)]
    return view


def load_saved_views() -> list[dict]:
    """The views people saved, in the order they were first saved."""
    try:
        raw = json.loads(SAVED_VIEWS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    views = [saved_view(v) for v in (raw if isinstance(raw, list) else [])]
    return [v for v in views if v is not None]


def change_saved_views(upsert: list[object], delete: list[object]) -> list[dict]:
    """Add or replace the views in ``upsert`` (by name), drop those named in ``delete``; returns all."""
    views = {v["name"]: v for v in load_saved_views()}
    for name in delete:
        if isinstance(name, str):
            views.pop(name, None)
    for raw in upsert:
        view = saved_view(raw)
        if view is not None:
            views[view["name"]] = view
    result = list(views.values())
    SAVED_VIEWS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SAVED_VIEWS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(SAVED_VIEWS_PATH)
    return result


def _uses_present(query: str, present: set[str]) -> bool:
    """Drop a browse view whose dataset is empty here (DACTAL would show its name as a literal)."""
    head = query.split("#")[0].split(":")[0].split("/")[0].split("|")[0].strip()
    return head in present or head not in DATASET_ABOUT


FIRST_PROPERTIES = ("id", "name")


def logical(value: object) -> object:
    """Every object with ``id`` then ``name`` first and its other properties in the order they were made.

    The query page shows properties in the order they are stored. Every collector and project builds
    its rows in a deliberate order (what a thing is, then what describes it, then links), so that
    order is kept rather than alphabetized; only ``id`` and ``name`` are pulled to the front, all the
    way down. The export's bytes stay stable because the collectors build their rows the same way
    every time.
    """
    if isinstance(value, dict):
        return {
            **{k: logical(value[k]) for k in FIRST_PROPERTIES if k in value},
            **{k: logical(v) for k, v in value.items() if k not in FIRST_PROPERTIES},
        }
    if isinstance(value, list):
        return [logical(v) for v in value]
    return value


def ordered(data: dict[str, list], packaged: set[str]) -> dict[str, list | dict]:
    """The datasets in name order, each in ``logical`` property order; a packaged dataset as its one object.

    A group of related datasets is one object whose properties are its members, not a list holding
    that object: the query page loads an object-valued dataset as itself, so ``pokemon.figures``
    reads the same either way, but the export then says what the group is.
    """
    out: dict[str, list | dict] = {}
    for dataset in sorted(data):
        rows = [logical(row) for row in data[dataset]]
        if dataset in packaged and len(rows) == 1 and isinstance(rows[0], dict):
            out[dataset] = rows[0]
        else:
            out[dataset] = rows
    return out


def build_export(machine_max_age: float = machine_files.MAX_AGE_SECONDS) -> dict:
    chats, messages = collect.collect_chats_and_messages()
    agent_to_chat = collect.agent_chat_map()
    known_chats = {c["id"] for c in chats}
    tasks, steps = collect.collect_tasks_and_steps(agent_to_chat)
    for step in steps:
        if step["chat"] not in known_chats:
            step["chat"] = ""
    curated = {
        "chats": chats,
        "messages": messages,
        "steps": steps,
        "tasks": tasks,
        "file system": [machine_files.cached_tree(MACHINE_FILES_CACHE, machine_max_age)],
        "files": collect.collect_files(),
        "memories": collect.collect_memories(),
        "apps": collect.collect_apps(),
        "skills": collect.collect_skills(),
        "scheduled_jobs": collect.collect_scheduled_jobs(),
    }
    data: dict[str, list] = {name: rows for name, rows in curated.items() if rows}
    catalog = [
        {
            "id": name,
            "group": "workspace",
            "rows": len(rows),
            "about": DATASET_ABOUT[name],
            "browse": BROWSE_SORT.get(name, ALL_ROWS),
        }
        for name, rows in curated.items()
        if rows
    ]
    extra_queries: list[dict] = []
    project_sources, claimed_apps = collect.collect_project_datasets()
    sources = (
        project_sources
        + collect.collect_folder_tables()
        + collect.collect_app_records(claimed_apps)
        + collect.collect_skill_records()
    )
    packaged: set[str] = set()
    for source in sources:
        name = source["name"]
        if name in data or name in RESERVED_NAMES:
            name = collect.dataset_name(source["group"].split(": ", 1)[-1], name)
        if source["rows"]:
            data[name] = source["rows"]
            if source.get("packaged"):
                packaged.add(name)
            extra_queries.append(
                {
                    "name": f"all {name.replace('_', ' ')}",
                    "tag": source["group"],
                    "query": name,
                }
            )
        extra_queries.extend(source["queries"])
        catalog.append(
            {
                "id": name,
                "group": source["group"],
                "rows": len(source["rows"]),
                "about": source["about"],
                "browse": ALL_ROWS,
                "source": source["source"],
            }
        )
    data["datasets"] = catalog
    data["connectors"] = CONNECTORS
    return {
        "data": ordered(data, packaged),
        "export": DBNAME,
        "queries": logical(build_queries(list(data), extra_queries)),
    }


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def dataset_versions(data: dict) -> dict[str, str]:
    """A content hash per dataset, so a page already open can fetch back only what moved.

    Without it the only version there is covers the whole export, and one changed record means
    re-importing every dataset -- tens of megabytes, while the person is reading a result.
    """
    return {
        name: _hash(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
        for name, value in data.items()
    }


def shape_version(built: dict) -> str:
    """A hash of everything in the export but its datasets: the saved views and the export's settings.

    A page keeps its own stored copy and catches up on changed datasets one by one, so only a
    change to this needs it to import the whole export again.
    """
    rest = {key: value for key, value in built.items() if key != "data"}
    return _hash(json.dumps(rest, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def write_versions(path: Path, body: str, built: dict) -> None:
    """Write the export's version sidecar: the whole export's hash, its shape's, and one per dataset."""
    payload = {
        "version": _hash(body),
        "shape": shape_version(built),
        "datasets": dataset_versions(built["data"]),
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


# The catalog alone (one row per dataset, with its group), written beside the export so another app
# can tell which datasets belong to which app or skill without reading the whole export.
CATALOG_FILE = "datasets.json"


def write_catalog(path: Path, rows: list[dict]) -> None:
    body = json.dumps([{k: r.get(k) for k in ("id", "group", "rows", "about")} for r in rows], ensure_ascii=False, indent=1)
    try:
        if path.read_text(encoding="utf-8") == body:
            return
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(body, encoding="utf-8")
    tmp.replace(path)


def write_export(path: Path, machine_max_age: float = machine_files.MAX_AGE_SECONDS) -> bool:
    """Rebuild the export and write it to ``path`` only when its content changed. Returns whether it did.

    The machine's folder tree is re-walked when its cache is older than ``machine_max_age``.
    """
    built = build_export(machine_max_age)
    write_catalog(path.with_name(CATALOG_FILE), built["data"].get("datasets", []))
    # Not sort_keys: ``build_export`` already puts every object's properties in their logical order
    # (``logical``), and sorting here would alphabetize them.
    body = json.dumps(built, ensure_ascii=False, separators=(",", ":"))
    versions_path = path.with_name(VERSIONS_NAME)
    try:
        unchanged = path.read_text(encoding="utf-8") == body
    except OSError:
        unchanged = False
    if unchanged and versions_path.is_file():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    if not unchanged:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(body, encoding="utf-8")
        tmp.replace(path)
    write_versions(versions_path, body, built)
    return not unchanged


def content_version(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    except OSError:
        return "none"


def rebuild_in_own_process(path: Path, machine_max_age: float) -> None:
    """One rebuild, as the body of the short-lived process the runner starts for it.

    The runner rebuilds in a separate, short-lived process because a rebuild briefly holds the
    whole export (and the machine's folder tree) in memory, and a long-running Python process
    keeps memory it once used. That process volunteers to be the first one stopped when the
    machine runs short of memory: the next rebuild simply tries again.
    """
    try:
        Path("/proc/self/oom_score_adj").write_text("1000")
    except OSError:
        pass
    # Nobody is waiting on this: it runs so an open page can catch up with a change that has
    # already happened. Whatever the person is actually doing goes first.
    try:
        os.nice(10)
    except OSError:
        pass
    write_export(path, machine_max_age)


def main() -> None:
    """``python -m workspace_data.export <path> [<machine max age>]``: one rebuild by hand, then exit."""
    max_age = float(sys.argv[2]) if len(sys.argv) > 2 else machine_files.MAX_AGE_SECONDS
    rebuild_in_own_process(Path(sys.argv[1]), max_age)


if __name__ == "__main__":
    main()
