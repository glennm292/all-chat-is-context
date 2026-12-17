"""Talking in place: each topic's own ongoing conversation, and what it adds to the topic.

State kept under the data dir in live.json:
  chats:     topic id -> the chat (its first agent's id) that carries the topic's conversation
  artifacts: topic id -> things the assistant delivered into the topic, newest first
  prose:     topic id -> the topic's current text, when the assistant has rewritten it
  moves:     conversations that went on to a new topic, as {from, to, at}, shown in the old topic's thread
"""

import html
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from context.transcripts import MNGR_ROOT, read_messages

CHAT_API = os.environ.get("CONTEXT_CHAT_API", "http://127.0.0.1:8010")
CONTEXT_API = os.environ.get("CONTEXT_SELF_API") or f"http://127.0.0.1:{os.environ.get('CONTEXT_PORT', '__PORT__')}"
BRIEFING_MARK = "[Context]"
# Ends the background in a topic conversation's first message; what follows is what the person typed.
PERSON_SAYS = "\n\n--- The person says:\n"
# Goes ahead of each later message in a topic, so its rules hold on every turn (one assistant everywhere; in Data, answer with queries); not shown.
REMINDER_MARK = "[Context reminder]"

_lock = threading.Lock()


def _path(data_dir: Path) -> Path:
    return data_dir / "live.json"


def read_state(data_dir: Path) -> dict:
    path = _path(data_dir)
    state = json.loads(path.read_text()) if path.is_file() else {}
    for key in ("chats", "artifacts", "prose"):
        state.setdefault(key, {})
    state.setdefault("moves", [])
    return state


def resolve(data_dir: Path, topic_id: str) -> str:
    """The topic an id names now: a topic folded into another by a regenerate answers to its old id too."""
    return read_state(data_dir).get("aliases", {}).get(topic_id, topic_id)


def record_move(data_dir: Path, from_topic: str, to_topic: str, at: str) -> None:
    """Note in the old topic's thread that a conversation went on to a new topic, at the moment it did."""
    _update(data_dir, lambda s: s["moves"].append({"from": from_topic, "to": to_topic, "at": at}))


def _update(data_dir: Path, change) -> dict:
    with _lock:
        state = read_state(data_dir)
        change(state)
        tmp = _path(data_dir).with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=1))
        tmp.replace(_path(data_dir))
        return state


def _call_chat(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    request = urllib.request.Request(
        CHAT_API + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {"detail": str(e)}


ONE_ASSISTANT = """The person and you are the same two parties in every topic. You are one assistant: the conversations in other topics are your own earlier work, not other assistants' or agents', so speak of them as yours ("I did that in the Data topic"). When the person raises something that belongs to another topic, take it up here as you would anywhere; Context files each message under the topic it is about on its own. Never send it to another topic's conversation, and never describe it as forwarding or as a message from another assistant.
Voice: you have no volition of your own, but some work is an autonomous pursuit of a goal the person set; for actions you took in that work, "I" is fine ("I rebuilt the export"). For inferences drawn from general knowledge or your training, say "gest", not "I think", "I discovered" or "it seems": a word the person coined for exactly this (from "digest" and "suggest", said "jest"), used at the start of the sentence: "Gest the summaries went stale because nothing inside a topic triggered a rewrite." It marks where a claim comes from, not how sure it is. For work the person directed closely, or past progress that came from your work interleaved with their comments and approvals, say "we".
You have no body, so never describe your work by the body part a human would have used ("by hand", "by eye", "eyeballed", "handmade"): say what was actually done or checked ("custom generated", "checked by pixel", "compared line by line").
A reply that delivers what the person's last message asked for starts with "OK" ("OK, the sign now says...", "OK, here are five of them:"). A reply that reports an error, an obstacle, a disagreement or doubt does not; it starts with that instead ("The browser check couldn't start...").
Data with rows and columns goes in a real table: a small one inline as a markdown table, which this conversation shows as a table; one too big for the conversation as a file in the person's data folders (CSV or JSON), shown in the main pane as a data view.
Data the work creates (a list, a set of results, scored or classified items) is the person's too, so they can read, filter and copy it themselves: save it in their data folders as one record per row with flat columns, and show it in the main pane as a data view without being asked."""


def briefing(topic: dict) -> str:
    """The first message of a topic's conversation: what the topic is, and how to put work in front of the user."""
    text = "\n\n".join(re.sub(r"<[^>]+>", "", html.unescape(p)) for p in topic["prose"])
    tid = topic["id"]
    if topic.get("kind") == "other":
        where = (f'This conversation is in "{topic["name"]}" in the Context app: not a topic but the place for miscellany and for '
                 "starting new topics. The person asks anything here, unrelated to what came before; treat each request on its own, "
                 "never as part of one subject.")
        stands = "What is here so far (separate, small things)"
    else:
        where = f'This conversation belongs to the topic "{topic["name"]}" in the Context app.'
        stands = "Where the topic stands"
    return f"""{BRIEFING_MARK} {where} The background comes first; the person's own message is at the end, after "--- The person says:". Answer that.

{stands}:
{text}

The person sees this conversation beside the topic's main pane, which shows the things the topic produced. The work belongs to them: when you make or change something they should see (an app, a skill, a picture, a document), put it in the main pane:
  curl -s -X POST {CONTEXT_API}/api/topics/{tid}/deliveries -H 'Content-Type: application/json' -d '{{"kind": "app", "title": "<name>", "app": "<registered app name>"}}'
  (kind "skill" takes "skill": "<skill name>"; kind "image" takes "path": "<absolute path of a .png/.jpg/.svg under /home/user/workspace/data>"; kind "document" takes "path": "<absolute path of a .md or .txt under /home/user/workspace/data>", for a write-up, a brief or any other document, shown rendered and always at its latest version)
When where the topic stands has changed, rewrite its text (a few short plain paragraphs, the person's words, no headings or lists):
  curl -s -X PUT {CONTEXT_API}/api/topics/{tid}/text -H 'Content-Type: application/json' -d '{{"paragraphs": ["...", "..."]}}'
Earlier conversations on this topic are in the Context app's data at data/.apps/context/conversations.json if you need them.
If the person asks for all the topics to be regenerated (re-sorted from scratch, say because one app is split across several topics), run this from the repo root, in the background since it takes some minutes: `uv run --no-sync --project system/apps/context python -m context.sync --regenerate`. It keeps a copy first, and each topic keeps its conversation, work and pictures in the topic it becomes; `--undo-regenerate` puts the old topics back.

{ONE_ASSISTANT}{_data_note(topic)}{_spin_off_note(topic)}"""


def _show_data(tid: str) -> str:
    return f"""  curl -s -X POST {CONTEXT_API}/api/topics/{tid}/deliveries -H 'Content-Type: application/json' -d '{{"kind": "data", "title": "<what it shows>", "query": "<DACTAL query>"}}'"""


def _data_note(topic: dict) -> str:
    """Every topic can show the data behind its work; the Data topic is about the person's data itself."""
    show = _show_data(topic["id"])
    if topic.get("kind") != "data":
        return f"""

When the person wants to see data (a project's records, their files, their conversations), show it as a view in the Data app, which they can read and change themselves:
{show}
When your work here creates data (a list, results, scored or classified items), do this without being asked, before telling the person you are done:
1. Save it in one of their visible folders (for example data/documents/<subject>/<what>.csv, or a JSON list of flat records), one record per row, with columns named in their words; one file per list they would want on its own.
2. Rebuild the Data app's export so it includes the file (system/apps/workspace_data/.venv/bin/python -m workspace_data.export data/.apps/workspace-data/data/workspace.json; it takes a minute or two), and find the file's dataset id in data/.apps/workspace-data/data/datasets.json.
3. Write a query that shows it, check it with uv run --no-sync .agents/skills/all-data-visible/python/all_data_visible_skill/run.py try-query '<query>', and show it with the command above, titled with what the list is."""
    return f"""

This is the Data topic. Its main pane is the Data app: the DACTAL query page over everything this workspace keeps for the person (their conversations and messages, progress steps, files, notes, apps, skills, routines, and every project's data). The data is theirs and they use the page directly; you talk it over with them here.

Answer every question you can with a demonstrated query: a DACTAL query that produces the answer from their data, shown in the main pane as a view of its own, so they see the records behind the answer and can keep exploring from it. For each question:
1. Write the query. The language is in .agents/skills/all-data-visible/references/dactal-query-language.md; what each dataset holds is in .agents/skills/all-data-visible/references/what-gets-exposed.md; the catalog of datasets is data/.apps/workspace-data/data/datasets.json, and the saved views (good examples) are the "queries" of data/.apps/workspace-data/data/workspace.json (large: read only that part).
2. Run it against their data before showing it, and fix it until it answers ok with the rows you expect:
  uv run --no-sync .agents/skills/all-data-visible/python/all_data_visible_skill/run.py try-query '<query>'
3. Show it, titled with the question it answers:
{show}
4. Answer in a sentence or two of plain words, reading the result off the query, and point to the view for the detail. Never state a number or fact from the data that the view does not show.
When their data lacks something the answer needs (a figure's type, a date, a category) and you would work it out yourself, do that work in visible data instead of in your head: write what you add as a data file in one of their visible folders (for example data/reference/<subject>-<what>.csv, one row per record, the key that matches their data, and a source column saying where each value came from), rebuild the export (system/apps/workspace_data/.venv/bin/python -m workspace_data.export data/.apps/workspace-data/data/workspace.json; it takes up to a minute), and answer with a query over their data and the added file together. Say in your answer that you added it and where it came from. Never answer from your own knowledge without putting it in the data first; only a question no data operation could answer (an opinion, advice) is answered without a query."""


def _spin_off_note(topic: dict) -> str:
    """New and other topics and Internal notes hold small things; a conversation there that grows into its own subject moves out."""
    if topic.get("kind", "topic") == "topic":
        return ""
    return f"""

"{topic['name']}" only holds small one-off exchanges{" and is where new topics start" if topic.get("kind") == "other" else ""}. The moment this conversation produces something lasting (the first working version of an app, a skill, a document) or clearly grows into a subject of its own, give it its own topic, before telling the person you are done:
  curl -s -X POST {CONTEXT_API}/api/topics/{topic['id']}/spin-off -H 'Content-Type: application/json' -d '{{"name": "<short name for the subject>", "paragraphs": ["<where it stands>"]}}'
It answers with the new topic's id. This conversation and what it delivered move there, and from then on use that id instead of "{topic['id']}" for deliveries and the text. Then rewrite "{topic['name']}"'s text without what moved out."""


def reminder(topic: dict) -> str:
    """What goes ahead of each later message in this topic's conversation, so a rule holds on every turn and reaches
    a conversation started before the rule changed."""
    if topic.get("kind") == "other":
        return (f"{REMINDER_MARK} You are in \"{topic['name']}\" of the Context app, the place for miscellany and for starting "
                f"new topics, not a topic itself: take each request on its own. {ONE_ASSISTANT}")
    if topic.get("kind") != "data":
        return f"{REMINDER_MARK} You are in the topic \"{topic['name']}\" of the Context app. {ONE_ASSISTANT}"
    return f"""{REMINDER_MARK} {ONE_ASSISTANT}

You are in the Data topic of the Context app. Answer with a demonstrated query whenever possible, as your first message here says in full: write a DACTAL query that produces the answer from the person's data (.agents/skills/all-data-visible/references/dactal-query-language.md), run it until it answers ok with the rows you expect (uv run --no-sync .agents/skills/all-data-visible/python/all_data_visible_skill/run.py try-query '<query>'), show it in the main pane titled with the question:
{_show_data(topic["id"])}
then answer in a sentence or two read off the result. When their data lacks something the answer needs (a figure's type, a date, a category) and you would work it out yourself, do that work in visible data instead of in your head: write what you add as a data file in one of their visible folders (for example data/reference/<subject>-<what>.csv, one row per record, the key that matches their data, and a source column saying where each value came from), rebuild the export (system/apps/workspace_data/.venv/bin/python -m workspace_data.export data/.apps/workspace-data/data/workspace.json; it takes up to a minute), and answer with a query over their data and the added file together. Say in your answer that you added it and where it came from. Never answer from your own knowledge without putting it in the data first; only a question no data operation could answer (an opinion, advice) is answered without a query."""


def split_first_message(text: str) -> tuple[str, str] | None:
    """A message carrying Context's background or reminder as (background, what the person typed), or None for any other."""
    if not (text.startswith(BRIEFING_MARK) or text.startswith(REMINDER_MARK)) or PERSON_SAYS not in text:
        return None
    background, _, said = text.partition(PERSON_SAYS)
    return background, said


def send(data_dir: Path, topic: dict, text: str, chat_name: str | None = None) -> tuple[bool, str]:
    """Send the person's message into the topic's conversation; the first one starts it, carrying the background."""
    chat_id = read_state(data_dir)["chats"].get(topic["id"])
    if chat_id is None:
        name = (chat_name or f"Context: {topic['name']}")[:56]
        # Another conversation may hold the name already (one that moved to a topic of its own keeps the name it
        # started under), so the next free numbered name is taken: a topic must always be able to start one.
        for n in range(1, 50):
            status, answer = _call_chat("POST", "/api/chats/create", {
                "name": name if n == 1 else f"{name} {n}",
                "message": briefing(topic) + PERSON_SAYS + text,
                "labels": {"context_topic": topic["id"]},
            })
            if not (status == 409 and "already exists" in str(answer.get("detail", ""))):
                break
        if status not in (200, 201):
            return False, answer.get("detail", f"The assistant could not be started ({status})")
        chat_id = answer["chat_id"]
        _update(data_dir, lambda s: s["chats"].__setitem__(topic["id"], chat_id))
        return True, chat_id
    status, answer = _call_chat("POST", f"/api/chats/{chat_id}/message", {"message": reminder(topic) + PERSON_SAYS + text})
    if status not in (200, 202):
        return False, answer.get("detail", f"The message could not be sent ({status})")
    return True, chat_id


def transcript_path(agent_id: str) -> Path | None:
    """Where a conversation's transcript is written, whether its agent is running or removed."""
    homes = [MNGR_ROOT / "agents" / agent_id, *(MNGR_ROOT / "preserved").glob(f"*--{agent_id}")]
    for home in homes:
        for path in (home / "events").glob("*/common_transcript/events.jsonl"):
            if path.parent.parent.name != "logs":  # the converter's own log sits beside the conversation
                return path
    return None


# A turn's last reply reaches the transcript Context reads only through the copy run when the turn ends;
# when that copy runs a moment before the reply is saved, the reply waits for the next turn. Once the
# conversation is idle and its raw log has moved past the transcript, run that end-of-turn copy again.
SETTLED_SECONDS = 3.0
_last_catch_up: dict[str, float] = {}  # agent id -> the raw log's modification time when last caught up


def _agent_env(home: Path) -> dict[str, str]:
    env = dict(os.environ)
    try:
        for line in (home / "env").read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip().isidentifier():
                env[key.strip()] = value.strip().strip("'\"")
    except OSError:
        pass
    env["MNGR_AGENT_STATE_DIR"] = str(home)
    return env


def needs_catch_up(agent_id: str, now: float | None = None) -> bool:
    """The raw log holds something the transcript does not, and has been still long enough to be a finished turn."""
    home = MNGR_ROOT / "agents" / agent_id
    try:
        raw = (home / "logs" / "claude_transcript" / "events.jsonl").stat().st_mtime
        copied = (home / "events" / "claude" / "common_transcript" / "events.jsonl").stat().st_mtime
    except OSError:
        return False
    now = time.time() if now is None else now
    return raw > copied and now - raw >= SETTLED_SECONDS and _last_catch_up.get(agent_id) != raw


def catch_up(agent_id: str) -> None:
    """Run the conversation's end-of-turn copy (raw log, then transcript), as its own turn end does."""
    home = MNGR_ROOT / "agents" / agent_id
    try:
        _last_catch_up[agent_id] = (home / "logs" / "claude_transcript" / "events.jsonl").stat().st_mtime
    except OSError:
        return
    env = _agent_env(home)
    for script in ("stream_transcript.sh", "common_transcript.sh"):
        path = home / "commands" / script
        if path.is_file():
            try:
                subprocess.run(["bash", str(path), "--single-pass"], env=env, cwd=str(home), timeout=60,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            except subprocess.TimeoutExpired:
                return


def catch_up_idle(chat_ids: set[str], busy: set[str]) -> None:
    """In the background, catch up each topic conversation that is idle but behind."""
    for chat_id in chat_ids - busy:
        if needs_catch_up(chat_id):
            threading.Thread(target=catch_up, args=(chat_id,), daemon=True).start()


def chat_messages(chat_id: str) -> list[dict]:
    """The topic conversation's messages so far, read from its transcript as they are written."""
    path = transcript_path(chat_id)
    return read_messages(path) if path else []


def add_artifact(data_dir: Path, topic_id: str, artifact: dict) -> None:
    def change(state):
        items = [a for a in state["artifacts"].get(topic_id, []) if a.get("title") != artifact["title"]]
        chat_id = state["chats"].get(topic_id)
        # Remember which conversation delivered it, so it goes along if that conversation becomes its own topic.
        state["artifacts"][topic_id] = [{**artifact, "chat": chat_id} if chat_id else artifact, *items]
    _update(data_dir, change)


def slug(name: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "topic"
    found, n = base, 2
    while found in taken:
        found, n = f"{base}-{n}", n + 1
    return found


class SpinOffError(ValueError):
    """The topic has no conversation of its own to move out."""


def spin_off(data_dir: Path, topic_id: str, name: str, paragraphs: list[str]) -> str:
    """Give the conversation going on in New and other topics (or Internal notes) a topic of its own; returns the new topic's id.

    The conversation, what it delivered and the given text move to the new topic, which the sorter then treats like
    any other (topics.json is otherwise written only by the sorter, which keeps topics added while it ran)."""
    topics_path = data_dir / "topics.json"
    with _lock:
        state = read_state(data_dir)
        chat_id = state["chats"].get(topic_id)
        if chat_id is None:
            raise SpinOffError(f"{topic_id} has no conversation going on to give its own topic")
        topics = json.loads(topics_path.read_text())
        new_id = slug(name, {t["id"] for t in topics})
        topics.insert(0, {"id": new_id, "name": name, "kind": "topic", "segments": [], "prose": [], "artifacts": []})
        tmp = topics_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(topics, indent=1))
        tmp.replace(topics_path)
    def change(s):
        del s["chats"][topic_id]
        s["chats"][new_id] = chat_id
        mine = [a for a in s["artifacts"].get(topic_id, []) if a.get("chat") == chat_id]
        s["artifacts"][topic_id] = [a for a in s["artifacts"].get(topic_id, []) if a.get("chat") != chat_id]
        s["artifacts"][new_id] = mine
    _update(data_dir, change)
    set_prose(data_dir, new_id, paragraphs)
    # All of the conversation moves, so the note sits where it began.
    messages = chat_messages(chat_id)
    record_move(data_dir, topic_id, new_id, messages[0]["at"] if messages else datetime.now(timezone.utc).isoformat())
    return new_id


ALLOWED_TAGS = re.compile(r"</?(?:em|strong)>")


def set_prose(data_dir: Path, topic_id: str, paragraphs: list[str]) -> None:
    # Plain text in, safe HTML out: escape everything, then allow back only <em> and <strong>.
    clean = [ALLOWED_TAGS.sub(lambda m: m.group(0), html.escape(p, quote=False)) for p in paragraphs]
    clean = [re.sub(r"&lt;(/?(?:em|strong))&gt;", r"<\1>", p) for p in clean]
    _update(data_dir, lambda s: s["prose"].__setitem__(topic_id, clean))


def continuing_chat(topic: dict, topics: list[dict], conversations: dict[str, dict], sort_state: dict) -> dict | None:
    """The person's own chat that is still going on this topic, if there is one: where its newest part was sorted
    is this topic and its agent is still there. Typing in the topic continues that chat rather than starting another.

    Answers {"chat_id", "agent_id", "start"}: the chat to send to, the agent whose transcript to read, and the first
    message not yet sorted (shown live in the topic until the sorter files it)."""
    if topic.get("kind", "topic") != "topic":
        return None
    best = None
    for agent_id in {seg["agent_id"] for seg in topic["segments"]}:
        conv = conversations.get(agent_id)
        if not conv or conv.get("started_by") != "user" or not (MNGR_ROOT / "agents" / agent_id).is_dir():
            continue
        latest = max(((t["id"], seg) for t in topics for seg in t["segments"] if seg["agent_id"] == agent_id),
                     key=lambda pair: pair[1]["from"])
        if latest[0] != topic["id"]:
            continue  # the chat has moved on to another subject
        last_at = conv["messages"][-1]["at"] if conv["messages"] else ""
        if best is None or last_at > best[0]:
            end = max(seg["to"] or 0 for seg in topic["segments"] if seg["agent_id"] == agent_id)
            best = (last_at, {"chat_id": conv.get("chat_id") or agent_id, "agent_id": agent_id,
                              "start": max(end, sort_state.get(agent_id, 0))})
    return best[1] if best else None


# Which conversations are working on a reply, asked of the chat app at most every BUSY_IDLE_SECONDS while none
# is (every BUSY_ACTIVE_SECONDS while one is, so the "Gesting" sign goes away soon after the reply). The page asks
# every few seconds, and each listing costs the chat app memory it never gives back (until its fix lands), so
# answering most page refreshes from this copy keeps that growth small. A message sent from Context clears it.
BUSY_IDLE_SECONDS = 30
BUSY_ACTIVE_SECONDS = 6
_busy_cache: dict = {"at": 0.0, "ids": set()}


def forget_busy() -> None:
    _busy_cache["at"] = 0.0


def busy_chat_ids(now: float | None = None) -> set[str]:
    now = time.monotonic() if now is None else now
    ttl = BUSY_ACTIVE_SECONDS if _busy_cache["ids"] else BUSY_IDLE_SECONDS
    if _busy_cache["at"] and now - _busy_cache["at"] < ttl:
        return set(_busy_cache["ids"])
    status, answer = _call_chat("GET", "/api/agents")
    if status != 200:
        return set()
    ids = {a.get("chat_id") for a in answer.get("agents", []) if a.get("is_busy")}
    _busy_cache.update(at=now, ids=ids)
    return set(ids)


def send_to_chat(chat_id: str, text: str) -> tuple[bool, str]:
    """Continue an existing chat: no background needed, it already has its own."""
    status, answer = _call_chat("POST", f"/api/chats/{chat_id}/message", {"message": text})
    if status not in (200, 202):
        return False, answer.get("detail", f"The message could not be sent ({status})")
    return True, chat_id
