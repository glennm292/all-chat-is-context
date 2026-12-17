"""Assemble each topic's thread from the stored conversations, messages exactly as exchanged."""

import json
import os
import re
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field

from context import data_catalog, live, permissions
from context.live import (
    REMINDER_MARK,
    chat_messages,
    continuing_chat,
    read_state,
    split_first_message,
)

# A pause this long inside one stretch of conversation starts a new divider.
CONVERSATION_GAP = timedelta(hours=6)

# Messages that arrive in the user's turn but that the user did not type.
NOTE_PATTERNS = re.compile(
    r"^(\[Context\] |Your permission request|Secret stored:|--- worker_agent_id|.*</background-task-report>\s*$)", re.S
)
SKIPPED = {"/compact"}
# Imbue Studio's answer to a permission request: shown in full, like a message from the assistant's side.
PERMISSION_ANSWER = re.compile(r"^Your permission request")


class PermissionRequest(FrozenModel):
    """A permission the assistant asked the person for, answered in Imbue Studio's review dialog."""

    request_id: str = Field(description="The request's id, which opens its review dialog")
    title: str = Field(description="What is being asked for, in plain words")
    what: str = Field(description="The specific access, or the folder for a file-sharing request")
    rationale: str = Field(description="The assistant's reason for asking")
    resolution: str | None = Field(default=None, description="'granted', 'denied' or 'error' once answered, 'expired' if never answered; empty while waiting")


class ThreadItem(FrozenModel):
    """One line of a topic's conversation: a message, a note, or the divider before a conversation."""

    kind: str = Field(description="'message', 'note', 'divider', 'moved' where the conversation went on to a new topic, or 'permission' for a permission request")
    who: str | None = Field(default=None, description="'you' or 'ai' for a message, or 'sent' for one the person did not type: sent into a background task by the assistant or by Imbue Studio")
    sender: str | None = Field(default=None, description="For 'sent': who sent it, in plain words")
    text: str = Field(default="", description="The message exactly as exchanged, or a divider's label")
    at: str | None = Field(default=None, description="When it was sent (ISO 8601)")
    ref: str | None = Field(default=None, description="'<agent id>:<message index>', the message's place in its source")
    conversation: str | None = Field(default=None, description="The name of the chat it came from")
    topic: str | None = Field(default=None, description="For 'moved': the id of the topic the conversation went on to")
    permission: PermissionRequest | None = Field(default=None, description="For 'permission': the request and its answer")


class Artifact(FrozenModel):
    """Something the topic produced, shown in the topic's middle pane."""

    kind: str = Field(description="'app', 'skill', 'image', 'document' or 'data' (a view in the Data app)")
    title: str = Field(description="What it is called")
    app: str | None = Field(default=None, description="For an app: its registered name")
    link: str | None = Field(default=None, description="For an app: the address it opens at")
    skill: str | None = Field(default=None, description="For a skill: its name")
    github: str | None = Field(default=None, description="Where it is published, when it is")
    src: str | None = Field(default=None, description="For an image: its path under /media/")
    doc: str | None = Field(default=None, description="For a document: its path under the workspace's data folder, read at /api/documents/")
    query: str | None = Field(default=None, description="For data: the Data app query it opens on (none: the Data app's start)")
    path: str | None = Field(default=None, description="For data: where in the Data app it opens, after its address")
    version: str | None = Field(default=None, description="Changes whenever the thing itself is modified, so a view of it can reload")


class Topic(FrozenModel):
    """A subject we keep coming back to: its living text and every message that touched it."""

    id: str = Field(description="Stable id of the topic")
    name: str = Field(description="What the topic is called")
    kind: str = Field(description="'topic', 'other' or 'internal'")
    prose: list[str] = Field(description="The topic's current text, one HTML paragraph each")
    last_at: str | None = Field(description="When the topic was last touched (ISO 8601)")
    first_at: str | None = Field(description="When the topic began (ISO 8601)")
    thread: list[ThreadItem] = Field(description="Every message that touched the topic, oldest first")
    artifacts: list[Artifact] = Field(description="The apps, skills, pictures and documents the topic produced, newest first")
    talking: bool = Field(default=False, description="Whether the assistant is working on a reply in this topic now")


class TopicsResponse(FrozenModel):
    """Every topic, most recently touched first, with New and other topics and Internal notes last."""

    topics: list[Topic] = Field(description="The topics")


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


OTHER_NAME = "New and other topics"
_OLD_OTHER_NAME = "Other topics"  # what workspaces sorted before the rename stored


def topic_name(raw: dict) -> str:
    """A topic's name as shown; the catch-all topic stored under its old name reads as its new one."""
    return OTHER_NAME if raw.get("kind") == "other" and raw["name"] == _OLD_OTHER_NAME else raw["name"]


# Its id has an underscore, which no sorted topic's id (a slug of its name) can have.
DATA_TOPIC = {
    "id": "_data", "kind": "data", "name": "Data", "segments": [], "artifacts": [{"kind": "data", "title": "All your data"}],
    "prose": ["Everything this workspace keeps for you, in one place you can read and query yourself, with or without "
              "the assistant: your conversations, files, notes, apps and skills, and the data of every project. "
              "Ask about it here, and the assistant can put what it finds in front of you."],
}


def with_fixed_topics(raw_topics: list[dict]) -> list[dict]:
    """The sorted topics plus the ones every workspace has that the sorter never files into (Data)."""
    return raw_topics if any(t.get("kind") == "data" for t in raw_topics) else [*raw_topics, DATA_TOPIC]


def _artifacts(listed: list[dict], app_links: dict[str, str], data_dir: Path) -> list[Artifact]:
    """What the topic produced, each followed by a view of the data behind it when the Data app holds some."""
    data_link = app_links.get(data_catalog.DATA_APP)
    rows = data_catalog.catalog()
    found: list[Artifact] = []
    for a in listed:
        if a["kind"] == "data":
            found.append(Artifact(kind="data", title=a["title"], query=a.get("query"), link=data_link,
                                  path=data_catalog.page_path(a.get("query"))))
            continue
        found.append(Artifact(**{k: v for k, v in a.items() if k not in ("zip", "chat", "version")},
                              link=app_links.get(a["app"]) if a.get("app") else None,
                              version=artifact_version(a, data_dir)))
        ids = data_catalog.datasets_for(a, rows)
        for dataset in ids:
            title = f"{a['title']} data" if len(ids) == 1 else f"{a['title']} data: {dataset}"
            found.append(Artifact(kind="data", title=title, query=dataset, link=data_link, path=data_catalog.page_path(dataset)))
    return found


def load_topics(data_dir: Path, app_links: dict[str, str], busy_chats: set[str] | None = None) -> TopicsResponse:
    state = read_state(data_dir)
    sort_state_file = data_dir / "sort_state.json"
    sort_state = json.loads(sort_state_file.read_text()) if sort_state_file.is_file() else {}
    if not (data_dir / "topics.json").is_file() or not (data_dir / "conversations.json").is_file():
        return TopicsResponse(topics=[])
    raw_topics = with_fixed_topics(json.loads((data_dir / "topics.json").read_text()))
    conversations = {c["agent_id"]: c for c in json.loads((data_dir / "conversations.json").read_text())}
    topics = []
    for raw in raw_topics:
        stretches = []
        chat_id = state["chats"].get(raw["id"])
        for seg in raw["segments"]:
            conv = conversations.get(seg["agent_id"])
            if conv is None or seg["agent_id"] == chat_id:
                continue  # the topic's own conversation is shown whole, live, below
            msgs = [
                (i, m) for i, m in enumerate(conv["messages"])
                if seg["from"] <= i and (seg["to"] is None or i < seg["to"]) and m["text"].strip() not in SKIPPED
            ]
            if msgs:
                stretches.append((seg, conv, msgs))
        going = None if chat_id else continuing_chat(raw, raw_topics, conversations, sort_state)
        if going:
            # The newest part of a chat still on this topic, live, before the sorter has filed it.
            tail = [(i, m) for i, m in enumerate(chat_messages(going["agent_id"]))
                    if i >= going["start"] and m["text"].strip() not in SKIPPED]
            if tail:
                stretches.append(({"about": ""}, conversations[going["agent_id"]], tail))
        if chat_id:
            # Pieces the sorter filed under another subject show there instead.
            elsewhere = {i for other in raw_topics if other["id"] != raw["id"] for seg in other["segments"]
                         if seg["agent_id"] == chat_id for i in range(seg["from"], seg["to"] if seg["to"] is not None else 10**9)}
            live = [(i, m) for i, m in enumerate(chat_messages(chat_id))
                    if m["text"].strip() not in SKIPPED and i not in elsewhere]
            if live:
                stretches.append(({"about": "In Context"}, {"agent_id": chat_id, "name": f"Context: {raw['name']}"}, live))
        # Each chat stays together, oldest message first within it; the chats themselves go in
        # order of their most recent message, so the one that spoke last is at the bottom.
        stretches.sort(key=lambda s: s[2][0][1]["at"])
        by_chat: dict[str, list] = {}
        for stretch in stretches:
            by_chat.setdefault(stretch[1]["agent_id"], []).append(stretch)
        groups: list[tuple[datetime, list[ThreadItem]]] = []
        for chat_stretches in by_chat.values():
            items: list[ThreadItem] = []
            previous = None  # a different chat always starts with its own divider
            for seg, conv, msgs in chat_stretches:
                for i, m in msgs:
                    at = _parse(m["at"])
                    if previous is None or at - previous > CONVERSATION_GAP:
                        items.append(ThreadItem(kind="divider", text=seg["about"] if previous is None else "", at=m["at"],
                                                conversation=conv["name"]))
                    previous = at
                    ref = f"{conv['agent_id']}:{i}"
                    first = split_first_message(m["text"]) if m["who"] == "you" else None
                    if first:
                        if not first[0].startswith(REMINDER_MARK):  # a reminder is the same rule each time; not shown
                            items.append(ThreadItem(kind="note", who="you", text="This topic's background went to the assistant with your message.\n\n" + first[0],
                                                    at=m["at"], ref=None, conversation=conv["name"]))
                        items.append(ThreadItem(kind="message", who="you", text=first[1], at=m["at"], ref=ref,
                                                conversation=conv["name"]))
                        continue
                    if m["who"] in ("you", "sent") and PERMISSION_ANSWER.match(m["text"]):
                        items.append(ThreadItem(kind="message", who="ai", text=m["text"], at=m["at"], ref=ref,
                                                conversation=conv["name"]))
                        continue
                    is_note = m["who"] in ("you", "sent") and NOTE_PATTERNS.match(m["text"])
                    items.append(ThreadItem(kind="note" if is_note else "message", who=m["who"], text=m["text"],
                                            at=m["at"], ref=ref, conversation=conv["name"],
                                            sender=conv.get("sent_by") if m["who"] == "sent" else None))
            spans = [(_parse(msgs[0][1]["at"]), _parse(msgs[-1][1]["at"])) for _, _, msgs in chat_stretches]
            _add_permission_requests(items, chat_stretches[0][1], spans)
            groups.append((max(last for _, last in spans), items))
        names = {t["id"]: topic_name(t) for t in raw_topics}
        for move in state["moves"]:
            if move["from"] == raw["id"] and move["to"] in names:
                note = ThreadItem(kind="moved", text="New topic", at=move["at"], topic=move["to"])
                when = _parse(move["at"])
                # Inside the chat it interrupted, at its moment; between chats, a line of its own.
                inside = next((items for last, items in groups
                               if any(i.at and _parse(i.at) <= when for i in items) and last > when), None)
                if inside is None:
                    groups.append((when, [note]))
                else:
                    where = next((n for n, item in enumerate(inside) if item.at and _parse(item.at) > when), len(inside))
                    inside.insert(where, note)
        groups.sort(key=lambda g: g[0])
        thread = [item for _, items in groups for item in items]
        stamps = [t.at for t in thread if t.at]
        delivered = state["artifacts"].get(raw["id"], [])
        topics.append(Topic(id=raw["id"], name=topic_name(raw), kind=raw["kind"], prose=state["prose"].get(raw["id"], raw["prose"]),
                            talking=bool(busy_chats and ((chat_id and chat_id in busy_chats) or (going and going["chat_id"] in busy_chats))),
                            first_at=min(stamps) if stamps else None, last_at=max(stamps) if stamps else None,
                            thread=thread,
                            artifacts=_artifacts([*delivered, *raw.get("artifacts", [])], app_links, data_dir)))
    ordinary = sorted((t for t in topics if t.kind == "topic"), key=lambda t: t.last_at or "", reverse=True)
    pinned = [t for kind in ("other", "internal", "data") for t in topics if t.kind == kind]
    return TopicsResponse(topics=ordinary + pinned)


# A request never answered, filed this soon after a chat's last message in a topic, belongs to that stretch.
PERMISSION_TAIL = timedelta(minutes=30)
# A request nobody answered stops showing after this long.
PERMISSION_STALE = timedelta(days=1)


def _add_permission_requests(items: list[ThreadItem], conv: dict, spans: list[tuple[datetime, datetime]]) -> None:
    """Put the permission requests this chat filed while it was in this topic (its spans here) among its messages."""
    path = live.transcript_path(conv["agent_id"])
    if path is None or not spans:
        return
    newest = datetime.now(spans[0][0].tzinfo)
    for request in permissions.read_requests(path):
        at = _parse(request["at"])
        resolution = request["resolution"]
        if resolution is None and newest - at >= PERMISSION_STALE:
            resolution = "expired"  # never answered, and no longer worth answering
        # Inside this stretch of the chat; a request still waiting also shows just after it.
        tail = PERMISSION_TAIL if request["resolution"] is None else timedelta(0)
        if not any(first <= at <= last + tail for first, last in spans):
            continue
        item = ThreadItem(kind="permission", who="ai", text=request["rationale"], at=request["at"], conversation=conv["name"],
                          permission=PermissionRequest(**{**{k: request[k] for k in ("request_id", "title", "what", "rationale")},
                                                          "resolution": resolution}))
        where = next((n for n, i in enumerate(items) if i.at and _parse(i.at) > at), len(items))
        items.insert(where, item)


# Files whose changes do not change what the user sees: hidden files and folders (.venv, caches,
# a test run's .coverage), installed packages, compiled Python, and tests.
_IGNORED_DIRS = {"node_modules", "__pycache__", "tests"}
_VERSION_TTL = 3.0
_versions: dict[str, tuple[float, str | None]] = {}


def _newest_change(root: Path) -> str | None:
    """The latest modification time of anything under root that makes up the thing itself."""
    if root.is_file():
        return str(root.stat().st_mtime_ns)
    if not root.is_dir():
        return None
    newest = 0
    for here, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in _IGNORED_DIRS and not d.startswith(".")]
        for f in files:
            if f.startswith((".", "test_")) or f.endswith(("_test.py", ".pyc")) or f == "conftest.py":
                continue
            try:
                newest = max(newest, os.stat(os.path.join(here, f)).st_mtime_ns)
            except OSError:
                continue
    return str(newest) if newest else None


def _app_dir(name: str) -> Path | None:
    """The folder of the app registered under this name."""
    for manifest in Path("system/apps").glob("*/app.toml"):
        if re.search(rf'^name\s*=\s*"{re.escape(name)}"\s*$', manifest.read_text(), re.M):
            return manifest.parent
    return None


def artifact_version(artifact: dict, data_dir: Path) -> str | None:
    """A stamp that moves when the app's code, the skill's files, the picture or the document change; re-read every few seconds."""
    if artifact.get("app"):
        key = "app:" + artifact["app"]
    elif artifact.get("skill"):
        key = "skill:" + artifact["skill"]
    elif artifact.get("src"):
        key = "src:" + artifact["src"]
    elif artifact.get("doc"):
        key = "doc:" + artifact["doc"]
    else:
        return None
    cached = _versions.get(key)
    if cached and time.monotonic() - cached[0] < _VERSION_TTL:
        return cached[1]
    root: Path | None = None
    if artifact.get("app"):
        root = _app_dir(artifact["app"])
    elif artifact.get("skill"):
        if re.fullmatch(r"[a-z0-9-]+", artifact["skill"]):
            root = Path(".agents/skills") / artifact["skill"]
    elif artifact.get("doc"):
        root = Path("data") / artifact["doc"]
    else:
        base, _, rest = artifact["src"].partition("/")
        root = {"pictures": data_dir / "pictures", "uploads": Path("data/uploads")}.get(base)
        root = root / rest if root else None
    version = _newest_change(root) if root else None
    _versions[key] = (time.monotonic(), version)
    return version


class DocumentDoc(FrozenModel):
    """A document a topic produced, for reading in the middle pane."""

    path: str = Field(description="Its path under the workspace's data folder")
    markdown: str = Field(description="Its text, as markdown")


class SkillDoc(FrozenModel):
    """A skill's own instructions, for reading in the middle pane."""

    name: str = Field(description="The skill's name")
    description: str = Field(description="The one-line description from its header")
    markdown: str = Field(description="The body of its SKILL.md")


def read_skill(name: str, zip_path: str | None) -> SkillDoc | None:
    """The skill installed in this workspace, or failing that the one inside an uploaded .skill file."""
    text = None
    local = Path(".agents/skills") / name / "SKILL.md"
    if re.fullmatch(r"[a-z0-9-]+", name) and local.is_file():
        text = local.read_text()
    elif zip_path and zip_path.startswith("data/uploads/") and zip_path.endswith(".skill") and Path(zip_path).is_file():
        with zipfile.ZipFile(zip_path) as z:
            member = next((n for n in z.namelist() if n.endswith("/SKILL.md") or n == "SKILL.md"), None)
            text = z.read(member).decode() if member else None
    if text is None:
        return None
    description = ""
    front = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if front:
        found = re.search(r"^description:\s*(.*)$", front.group(1), re.M)
        description = found.group(1).strip().strip('"') if found else ""
        text = text[front.end():]
    return SkillDoc(name=name, description=description, markdown=text)
