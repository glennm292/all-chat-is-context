"""Regenerate every topic from the whole history, keeping what the person already has.

Run as `uv run --no-sync --project system/apps/context python -m context.sync --regenerate` from the repo root;
`--undo-regenerate` puts back the copy the last regenerate kept.

A regenerate re-sorts every conversation from scratch with the current sorting rules (so topics that split one app
in two come out as one), then carries the old topics over onto the new ones. Each old topic is matched to the new
topic holding most of its messages. The new topic takes the id and name of the old topic it holds most of, so
links, the topic's own conversation and anything that names the topic keep working; the work, pictures and
conversation of any other old topic matched to it join it too, and its old id becomes an alias of the new one.
An old topic that matches nothing (a topic just made, with nothing sorted into it yet) stays as it was.
"""

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from context import live

SAVED = ("topics.json", "sort_state.json", "live.json")
FIXED = ("other", "internal")


def backup(data_dir: Path) -> Path:
    """Copy the files a regenerate replaces into backups/<time>/ and return that folder."""
    folder = data_dir / "backups" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    folder.mkdir(parents=True, exist_ok=True)
    for name in SAVED:
        if (data_dir / name).is_file():
            shutil.copy2(data_dir / name, folder / name)
    return folder


def undo(data_dir: Path) -> Path | None:
    """Put back the copy the latest regenerate kept; returns its folder, or None when there is none."""
    folders = sorted(p for p in (data_dir / "backups").glob("*") if p.is_dir()) if (data_dir / "backups").is_dir() else []
    if not folders:
        return None
    for name in SAVED:
        if (folders[-1] / name).is_file():
            shutil.copy2(folders[-1] / name, data_dir / name)
    return folders[-1]


def _messages(topic: dict, lengths: dict[str, int]) -> set[tuple[str, int]]:
    held = set()
    for seg in topic["segments"]:
        end = seg["to"] if seg.get("to") is not None else lengths.get(seg["agent_id"], seg["from"])
        held.update((seg["agent_id"], i) for i in range(seg["from"], end))
    return held


def match(old_topics: list[dict], new_topics: list[dict], lengths: dict[str, int]) -> dict[str, tuple[str, int]]:
    """Old topic id -> (new topic id holding most of its messages, how many), for old topics that share any."""
    new_held = {t["id"]: _messages(t, lengths) for t in new_topics if t.get("kind", "topic") == "topic"}
    found = {}
    for old in old_topics:
        if old.get("kind", "topic") != "topic":
            continue
        mine = _messages(old, lengths)
        counts = {nid: len(mine & held) for nid, held in new_held.items()}
        best = max(counts, key=lambda nid: counts[nid], default=None)
        if best is not None and counts[best]:
            found[old["id"]] = (best, counts[best])
    return found


def carry_over(old_topics: list[dict], new_topics: list[dict], lengths: dict[str, int], state: dict) -> list[dict]:
    """The regenerated topics with the old ones carried over (see the module text); changes ``state`` in place
    (live.json's chats, artifacts, prose, moves and aliases) to match. Returns the topics to save."""
    matched = match(old_topics, new_topics, lengths)
    old_by_id = {t["id"]: t for t in old_topics}
    # Each new topic takes the id of the old topic it holds the most of.
    heir: dict[str, str] = {}   # new id -> old id it takes over
    for old_id, (new_id, count) in sorted(matched.items(), key=lambda kv: -kv[1][1]):
        if new_id not in heir:
            heir[new_id] = old_id
    final_of_new: dict[str, str] = {}
    taken = set(old_by_id)  # every old id stays with its own topic or becomes an alias, never a stranger's
    for t in new_topics:
        if t["id"] in heir:
            final_of_new[t["id"]] = heir[t["id"]]
        elif t["id"] in FIXED:
            final_of_new[t["id"]] = t["id"]
        else:
            final_of_new[t["id"]] = live.slug(t["name"], taken) if t["id"] in taken else t["id"]
            taken.add(final_of_new[t["id"]])
    aliases = {old_id: final_of_new[new_id] for old_id, (new_id, _) in matched.items() if final_of_new[new_id] != old_id}

    result = []
    for t in new_topics:
        fid = final_of_new[t["id"]]
        topic = {**t, "id": fid}
        if fid in old_by_id:
            old = old_by_id[fid]
            topic["name"] = old["name"]  # the name the person knows; the rewrite renames it if the subject moved
            topic["prose"] = old.get("prose", [])
        joined = [old_by_id[o] for o, (n, _) in matched.items() if final_of_new[n] == fid]
        topic["artifacts"] = _union([a for o in joined for a in o.get("artifacts", [])] + t.get("artifacts", []))
        if t["id"] in FIXED and t["id"] in old_by_id:
            topic["prose"] = old_by_id[t["id"]].get("prose", [])
        result.append(topic)
    for old in old_topics:  # matched nothing: keep it as it was
        if old["id"] not in matched and old["id"] not in FIXED and old.get("kind", "topic") == "topic":
            result.insert(0, old)

    _move_state(state, aliases)
    return result


def _union(items: list[dict]) -> list[dict]:
    seen, kept = set(), []
    for a in items:
        key = json.dumps({k: v for k, v in a.items() if k != "chat"}, sort_keys=True)
        if key not in seen:
            seen.add(key)
            kept.append(a)
    return kept


def _move_state(state: dict, aliases: dict[str, str]) -> None:
    """Fold each aliased topic's live state into the topic it became."""
    for old_id, new_id in aliases.items():
        if old_id in state["chats"]:
            chat = state["chats"].pop(old_id)
            state["chats"].setdefault(new_id, chat)  # a topic keeps one conversation; the other's id stays an alias
        if old_id in state["artifacts"]:
            state["artifacts"][new_id] = _union(state["artifacts"].get(new_id, []) + state["artifacts"].pop(old_id))
        if old_id in state["prose"]:
            prose = state["prose"].pop(old_id)
            state["prose"].setdefault(new_id, prose)
    for move in state["moves"]:
        move["from"], move["to"] = aliases.get(move["from"], move["from"]), aliases.get(move["to"], move["to"])
    state["moves"] = [m for m in state["moves"] if m["from"] != m["to"]]
    known = state.setdefault("aliases", {})
    known.update(aliases)
    for old_id, target in list(known.items()):  # an alias of an alias points at the end of the chain
        seen = {old_id}
        while target in known and target not in seen:
            seen.add(target)
            target = known[target]
        known[old_id] = target
