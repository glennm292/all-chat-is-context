"""Keep Context current: re-read every conversation, sort what is new into topics, rewrite the topics that changed.

Run as `uv run --no-sync --project system/apps/context python -m context.sync` from the repo root (the Context routine does this on a schedule).

  sort_state.json  agent id -> how many of its messages have been sorted
  topics.json      the topics and the stretches of conversation that make them up (this file is owned here)
  live.json        each topic's current text (written here and by the assistant in a topic)

A conversation nobody but the agent spoke in goes to Internal notes without asking Claude. Everything else is
sorted in rounds of one completion each; topics made in the run are then checked once for duplicates (the same app
under different names) and folded together; then each changed topic gets its text rewritten by one completion each.
"""

import argparse
import contextlib
import fcntl
import html
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from loguru import logger

from context import live, regenerate, transcripts, workspace_apps
from context.claude_p import claude_p_completion
from context.topics import DATA_TOPIC, NOTE_PATTERNS, OTHER_NAME, SKIPPED

DATA = transcripts.OUT.parent
SORT_MODEL = "claude-sonnet-5-5"
WRITE_MODEL = "claude-sonnet-5-5"
MESSAGE_CHARS = 700   # how much of each message the sorter reads
BATCH_MESSAGES = 160  # how many new messages one sorting call takes at most
QUIET_FOR = timedelta(minutes=10)  # a conversation is sorted once it has been quiet this long


def _read(name: str, default):
    path = DATA / name
    return json.loads(path.read_text()) if path.is_file() else default


def _save_topics(topics: list[dict], gone: frozenset[str] = frozenset()) -> None:
    """Write the topics, keeping any a topic's conversation gave itself while this run was sorting (live.spin_off),
    but not the ones in ``gone`` (topics a regenerate folded into others)."""
    known = {t["id"] for t in topics} | gone
    added = [t for t in _read("topics.json", []) if t["id"] not in known]
    _write("topics.json", added + topics)
    topics[:0] = added


def _write(name: str, value) -> None:
    tmp = (DATA / name).with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=1))
    tmp.replace(DATA / name)


class SortingAnswerError(ValueError):
    """Claude's answer to a sorting or writing request was not the JSON asked for."""


def log(*parts) -> None:
    logger.info(" ".join(str(p) for p in parts))


def starting_topics() -> list[dict]:
    """What a workspace starts with before anything is sorted: the two topics every workspace has."""
    return [
        {"id": "other", "kind": "other", "name": OTHER_NAME, "segments": [], "prose": [], "artifacts": []},
        {"id": "internal", "kind": "internal", "name": "Internal notes", "segments": [], "prose": [], "artifacts": []},
    ]


def _typed_by_person(message: dict) -> bool:
    return message["who"] == "you" and not NOTE_PATTERNS.match(message["text"]) and message["text"].strip() not in SKIPPED


def chat_homes(conversations: list[dict], topic_chats: dict[str, str]) -> dict[str, str]:
    """The topic each topic's own conversation belongs to (agent id -> topic id): the topic Context
    holds it for, else the topic it was started in."""
    homes = {conv["agent_id"]: conv["context_topic"] for conv in conversations if conv.get("context_topic")}
    homes.update({agent: topic for topic, agent in topic_chats.items()})
    return homes


def pending_work(conversations: list[dict], sort_state: dict, homes: dict[str, str]) -> list[dict]:
    """Each conversation's messages not yet sorted, as {conversation, from, messages, home}.

    A topic's own conversation is sorted too, with its topic as ``home``: what it says stays there
    unless a piece is clearly about another subject. The Data conversation is never sorted."""
    work = []
    for conv in conversations:
        home = homes.get(conv["agent_id"])
        if home == DATA_TOPIC["id"]:
            continue
        done = sort_state.get(conv["agent_id"], 0)
        last = datetime.fromisoformat(conv["messages"][-1]["at"].replace("Z", "+00:00")) if conv["messages"] else None
        if last and datetime.now(timezone.utc) - last < QUIET_FOR:
            continue  # still going: sort it once it has settled
        if len(conv["messages"]) > done:
            work.append({"conversation": conv, "from": done, "messages": conv["messages"][done:], "home": home})
    return work


def _last_topic_of(agent_id: str, topics: list[dict]) -> str | None:
    best = None
    for t in topics:
        for seg in t["segments"]:
            if seg["agent_id"] == agent_id and (best is None or seg["from"] >= best[1]):
                best = (t["id"], seg["from"])
    return best[0] if best else None


SORT_SYSTEM = """You sort a person's conversations with their AI assistant into topics: the subjects they keep coming back to.
You are given the existing topics and some new stretches of conversation. Split each stretch where its subject changes, and put each piece in the topic it belongs to.
- Prefer an existing topic when the piece is about the same subject, even loosely.
- Each app, skill or project the person builds is ONE topic: making it, fixing it, restyling it, adding to it, testing and publishing it all go there. A different wording for the same app ("the recipe app", "meal planner fixes", "publishing the planner") is the same topic. Use the workspace's app list to tell which app a piece is about.
- Before choosing "new", check every existing topic by its name and the pieces it already holds, including topics made earlier in this same sorting run. Within one answer, give every piece about the same new subject exactly the same new_name.
- Use "other" for a short one-off exchange that fits no topic.
- Use "internal" for messages where only the assistant or automated systems speak (background work, failed starts), and for workspace updates and other upkeep the assistant runs even when the person approved a step of it.
- Start a new topic only for a substantial subject not covered by any topic, or for a subject that has now come up again after sitting in "other".
- "about" is 2 to 6 plain words saying what that piece of conversation was about, in the person's terms.
Answer with JSON only, no prose: {"pieces": [{"stretch": <stretch number>, "from": <first message number>, "to": <last message number>, "topic": "<topic id>" | "new", "new_name": "<name, only for new>", "about": "<words>"}], "promote": [{"from_other": "<about text of the Other topics piece>", "to_topic": "<topic id or the new_name of a new topic>"}]}
Cover every message of every stretch exactly once, in order."""


TOPIC_ABOUTS = 8  # how many of a topic's latest pieces the sorter is shown, to tell what the topic covers


def _describe(topic: dict) -> str:
    """One line telling the sorter what a topic covers: its name, the start of its text, and what its latest
    pieces were about (a topic made earlier in the same run has no text yet, only those)."""
    lead = re.sub(r"<[^>]+>", "", html.unescape(live_prose(topic)[0])) if live_prose(topic) else ""
    line = f'- id "{topic["id"]}": {topic["name"]}. {lead[:300]}'
    if topic.get("kind", "topic") == "topic":
        abouts = list(dict.fromkeys(s.get("about", "") for s in reversed(topic["segments"]) if s.get("about")))
        if abouts:
            line += " Holds: " + "; ".join(abouts[:TOPIC_ABOUTS])
    return line


def sort_batch(work: list[dict], topics: list[dict]) -> dict:
    apps, _ = workspace_works()
    lines = []
    if apps:
        lines.append("THE WORKSPACE'S APPS: " + "; ".join(f"{d} ({n})" for n, d in apps.items() if n != "context"))
    lines.append("EXISTING TOPICS:")
    for t in topics:
        lines.append(_describe(t))
    other = next((t for t in topics if t["id"] == "other"), None)
    if other:
        lines.append("Pieces already in New and other topics: " + "; ".join(s.get("about", "") for s in other["segments"]))
    lines.append("\nNEW STRETCHES:")
    for n, item in enumerate(work, 1):
        conv = item["conversation"]
        previous = _last_topic_of(conv["agent_id"], topics)
        home = item.get("home")
        if home and home not in ("other", "internal"):
            note = (f' (this is the topic "{home}"\'s own conversation: put every piece in "{home}", unless a piece is'
                    f' clearly about a different subject, which goes to the topic it is about)')
        else:
            note = f' (earlier parts of this chat went to "{previous}")' if previous else ""
        lines.append(f'\n## Stretch {n}: from the chat "{conv["name"]}"' + note)
        for k, m in enumerate(item["messages"]):
            who = "PERSON" if _typed_by_person(m) else ("ASSISTANT" if m["who"] == "ai" else "SYSTEM")
            text = " ".join(m["text"].split())[:MESSAGE_CHARS]
            lines.append(f"[{k}] {m['at'][:16]} {who}: {text}")
    result = claude_p_completion("\n".join(lines), system=SORT_SYSTEM, model=SORT_MODEL)
    log(f"sorted {len(work)} stretch(es), ${result.cost_usd:.3f}")
    found = re.search(r"\{.*\}", result.text, re.S)
    if not found:
        raise SortingAnswerError(f"The sorter did not answer with JSON: {result.text[:300]}")
    return json.loads(found.group(0))


def live_prose(topic: dict) -> list[str]:
    return live.read_state(DATA)["prose"].get(topic["id"]) or topic.get("prose", [])


def apply_sorting(work: list[dict], answer: dict, topics: list[dict], sort_state: dict, moves: list[dict] | None = None) -> set[str]:
    """Add the sorted pieces to their topics; returns the ids of the topics that gained something.

    A conversation that went on from one topic to a newly made one is added to ``moves`` as {from, to, at}."""
    by_id = {t["id"]: t for t in topics}
    new_by_name: dict[str, str] = {}
    changed: set[str] = set()
    for piece in answer.get("pieces", []):
        item = work[int(piece["stretch"]) - 1]
        topic_id = piece["topic"]
        previous = _last_topic_of(item["conversation"]["agent_id"], topics) or item.get("home")
        if topic_id == "new":
            name = (piece.get("new_name") or piece.get("about") or "New topic").strip()
            topic_id = new_by_name.get(name.lower()) or next(
                (t["id"] for t in topics if t.get("kind", "topic") == "topic" and t["name"].lower() == name.lower()), None)
            if topic_id is None:
                topic_id = live.slug(name, set(by_id))
                by_id[topic_id] = {"id": topic_id, "name": name, "kind": "topic", "segments": [], "prose": [], "artifacts": []}
                topics.insert(0, by_id[topic_id])
                new_by_name[name.lower()] = topic_id
                log(f"new topic: {name}")
                if previous and previous != topic_id and moves is not None:  # it was going on elsewhere: say where it went
                    moves.append({"from": previous, "to": topic_id, "at": item["messages"][int(piece["from"])]["at"]})
        if topic_id not in by_id:
            topic_id = "other"
        home: str | None = item.get("home")
        if home is not None and home in by_id and home not in ("other", "internal") and topic_id in ("other", "internal"):
            topic_id = home  # a topic's own conversation leaves it only for another subject, never for upkeep or one-offs
        start = item["from"] + int(piece["from"])
        end = item["from"] + int(piece["to"]) + 1
        by_id[topic_id]["segments"].append({"agent_id": item["conversation"]["agent_id"], "from": start, "to": end,
                                             "about": piece.get("about", "")})
        changed.add(topic_id)
    for move in answer.get("promote", []):
        target = new_by_name.get(str(move.get("to_topic", "")).lower(), move.get("to_topic"))
        other = by_id.get("other")
        if not other or target not in by_id or target == "other":
            continue
        keep = [s for s in other["segments"] if s.get("about") != move.get("from_other")]
        moved = [s for s in other["segments"] if s.get("about") == move.get("from_other")]
        if moved:
            other["segments"] = keep
            by_id[target]["segments"].extend(moved)
            changed |= {"other", target}
            log(f"moved '{move.get('from_other')}' out of New and other topics into {target}")
    for item in work:
        sort_state[item["conversation"]["agent_id"]] = item["from"] + len(item["messages"])
    return changed


MERGE_SYSTEM = """You check a person's topics for duplicates. Each topic gathers conversations with their AI assistant about one subject.
Some topics were just made (marked NEW). Find each NEW topic that is really about the same subject as another topic: above all, the same app, skill or project under different wording (building it, fixing it, restyling it, publishing it are all the same subject).
Merge only true duplicates, judged by what their pieces are about, never by a shared word in the names: a skill that sets how the assistant writes (\"system-voice\") and an app for talking to the workspace aloud (\"voice control\") are different subjects. Two different apps stay apart even when they look alike. Merge a NEW topic into the older topic when there is one, else into the NEW topic holding the most.
Answer with JSON only: {"merge": [{"from": "<id of a NEW topic>", "into": "<topic id>"}]}"""


def merge_duplicates(topics: list[dict], created: set[str], moves: list[dict]) -> set[str]:
    """Fold topics made in this run into the topic they duplicate; returns the ids that gained pieces.

    Only a topic made in this run can be folded away: the person has never seen it, so nothing they know of
    disappears. Its pieces join the other topic, and any move that pointed at it points there instead."""
    candidates = [t for t in topics if t["id"] in created]
    if not candidates:
        return set()
    apps, _ = workspace_works()
    lines = []
    if apps:
        lines.append("THE WORKSPACE'S APPS: " + "; ".join(f"{d} ({n})" for n, d in apps.items() if n != "context"))
    lines.append("TOPICS:")
    for t in topics:
        if t.get("kind", "topic") == "topic":
            lines.append(_describe(t) + (" [NEW]" if t["id"] in created else ""))
    result = claude_p_completion("\n".join(lines), system=MERGE_SYSTEM, model=SORT_MODEL)
    log(f"checked {len(candidates)} new topic(s) for duplicates, ${result.cost_usd:.3f}")
    found = re.search(r"\{.*\}", result.text, re.S)
    if not found:
        return set()
    by_id = {t["id"]: t for t in topics}
    into: dict[str, str] = {}
    for pair in json.loads(found.group(0)).get("merge", []):
        source, target = pair.get("from"), pair.get("into")
        if source in created and target in by_id and target != source and by_id[target].get("kind", "topic") == "topic":
            into[source] = target
    def final(tid: str) -> str:
        seen = {tid}
        while tid in into and into[tid] not in seen:
            tid = into[tid]
            seen.add(tid)
        return tid
    changed: set[str] = set()
    for source in into:
        target = final(source)
        if target == source:
            continue
        by_id[target]["segments"].extend(by_id[source]["segments"])
        topics.remove(by_id[source])
        changed.add(target)
        log(f"merged {by_id[source]['name']!r} into {by_id[target]['name']!r}")
    gone = {source for source in into if final(source) != source}
    for move in moves:
        move["from"], move["to"] = final(move["from"]), final(move["to"])
    moves[:] = [m for m in moves if m["from"] != m["to"]]
    return changed - gone


def internal_only(item: dict) -> bool:
    """Nobody but the agent ever spoke in the whole conversation (not merely in its newest stretch).
    A topic's own conversation is never that: it stays with its topic."""
    if item.get("home") not in (None, "other", "internal"):
        return False
    return not any(_typed_by_person(m) for m in item["conversation"]["messages"])


WRITE_SYSTEM = """You write the living text of one topic in a person's workspace: a few short paragraphs saying where the subject stands now, for the person themselves.
Plain, concrete, in the person's own terms; no headings, lists, greetings or sign-offs; never mention "the topic" or "the text".
Say what is true now, from the person's side: what they have and how it works for them today. Keep what is still true from the current text, fold in what the conversation changed, and rewrite or drop anything it shows was removed, replaced or abandoned (a feature taken out must not still be described).
Voice: write "we" for progress that came from the person and the assistant together (their direction and approvals, its work), "it seems" for inferences, and name the assistant ("the assistant") only for something it did on its own toward a goal the person set.
The assistant has no body, so never describe its work by the body part a human would have used ("by hand", "by eye", "eyeballed", "handmade"): say what was actually done or checked ("custom generated", "checked by pixel", "compared line by line").
There is one person and one assistant across every topic: never describe another topic's conversation as another assistant or agent, or a message as forwarded between them.
Leave out process detail the person did not ask about: tests and checks and whether they passed, commit ids, branches, merges, workers, file paths, hardening passes.
You may link a phrase to the exact message it comes from with <a data-moment="REF">phrase</a>, using a REF given beside a message, and to another topic with <a data-topic="ID">phrase</a>. Use links sparingly, where they help the person find the moment. No other markup except <em>.
Also list which of the workspace's apps and skills (named in the prompt) this topic made or is about, if any; leave out ones merely mentioned in passing.
Answer with JSON only: {"paragraphs": ["...", "..."], "name": "<the topic's name, changed only if the subject has clearly shifted>", "works": [{"kind": "app" | "skill", "name": "<exact name from the list>"}]}"""


def rewrite(topic: dict, conversations: dict, topics: list[dict]) -> dict | None:
    recent = []
    for seg in topic["segments"][-12:]:
        conv = conversations.get(seg["agent_id"])
        if not conv:
            continue
        for i in range(seg["from"], seg["to"] if seg["to"] is not None else len(conv["messages"])):
            if i < len(conv["messages"]):
                m = conv["messages"][i]
                if m["text"].strip() in SKIPPED:
                    continue
                who = "PERSON" if _typed_by_person(m) else ("ASSISTANT" if m["who"] == "ai" else "SYSTEM")
                recent.append(f"(REF {seg['agent_id']}:{i}) {m['at'][:10]} {who}: {' '.join(m['text'].split())[:900]}")
    if not recent:
        return None
    others = ", ".join(f'{t["id"]} ({t["name"]})' for t in topics if t["id"] != topic["id"] and t.get("kind", "topic") == "topic")
    prompt = (f'Topic: {topic["name"]}\nCurrent text:\n' + "\n\n".join(live_prose(topic) or ["(none yet)"])
              + f"\n\nOther topics you may link to: {others}\n\nConversation in this topic, oldest first (most recent stretches):\n"
              + "\n".join(recent[-120:]))
    apps, skills = workspace_works()
    if topic.get("kind", "topic") == "topic":
        prompt += "\n\nThe workspace's apps (name: what users see): " + ", ".join(f"{n}: {d}" for n, d in apps.items())
        prompt += "\nThe workspace's skills: " + ", ".join(skills)
    if topic.get("kind") == "internal":
        prompt += "\n\nThis is the Internal notes topic: say briefly what the assistant did on its own and anything that needs the person's attention."
    if topic.get("kind") == "other":
        prompt += ("\n\nThis is New and other topics: one short paragraph per small, unrelated exchange in the conversation above."
                   " Drop any paragraph about something not in it: that subject has moved to a topic of its own.")
    result = claude_p_completion(prompt, system=WRITE_SYSTEM, model=WRITE_MODEL)
    log(f"rewrote {topic['id']}, ${result.cost_usd:.3f}")
    found = re.search(r"\{.*\}", result.text, re.S)
    return json.loads(found.group(0)) if found else None


_works_cache: tuple[dict[str, str], list[str]] | None = None


def workspace_works() -> tuple[dict[str, str], list[str]]:
    """The apps (registered name -> display name) and skills this workspace has, for naming what a topic produced."""
    global _works_cache
    if _works_cache is None:
        listed = workspace_apps.listed_apps()
        apps = {a["name"]: a["display_name"] for a in listed} if listed is not None else {}
        skills = sorted(p.parent.name for p in Path(".agents/skills").glob("*/SKILL.md"))
        _works_cache = (apps, skills)
    return _works_cache


def record_works(topic_id: str, works: list[dict]) -> None:
    """Add the apps and skills a topic produced to its main pane; never removes what is already there."""
    apps, skills = workspace_works()
    found = []
    for w in works or []:
        name = w.get("name", "")
        if w.get("kind") == "app" and name in apps and name != "context":
            found.append({"kind": "app", "title": apps[name], "app": name})
        elif w.get("kind") == "skill" and name in skills:
            found.append({"kind": "skill", "title": name, "skill": name})
    def change(state):
        have = state["artifacts"].setdefault(topic_id, [])
        for item in found:
            if not any(h.get("app") == item.get("app") and h.get("skill") == item.get("skill") for h in have):
                have.append(item)
    if found:
        live._update(DATA, change)


LINK = re.compile(r'&lt;a data-(moment|topic)=&quot;([A-Za-z0-9:_-]+)&quot;&gt;(.*?)&lt;/a&gt;')


def clean_paragraph(text: str) -> str:
    """Escape everything, then let back only the two kinds of link and <em>."""
    safe = html.escape(text)
    safe = LINK.sub(lambda m: f'<a data-{m.group(1)}="{m.group(2)}">{m.group(3)}</a>', safe)
    return re.sub(r"&lt;(/?em)&gt;", r"<\1>", safe)


@contextlib.contextmanager
def _sorting_lock(wait: bool):
    """One sorting run at a time: the scheduled run skips while another holds it; a regenerate waits for it."""
    DATA.mkdir(parents=True, exist_ok=True)
    with open(DATA / "sync.lock", "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        yield True


def run(skip_refresh: bool = False, dry_run: bool = False, regenerating: bool = False) -> None:
    with _sorting_lock(wait=regenerating) as got:
        if not got:
            _summary("Another sorting run is going; skipped.")
            return
        _run(skip_refresh, dry_run, regenerating)


def _run(skip_refresh: bool, dry_run: bool, regenerating: bool) -> None:
    if not skip_refresh:
        transcripts.main()
    conversations = _read("conversations.json", [])
    topics = _read("topics.json", None) or starting_topics()
    sort_state = _read("sort_state.json", {})
    state = live.read_state(DATA)
    homes = chat_homes(conversations, state["chats"])
    old_topics: list[dict] = []
    if regenerating:
        log(f"kept a copy in {regenerate.backup(DATA)}")
        old_topics, topics, sort_state = topics, starting_topics(), {}
        homes = {agent: tid for agent, tid in homes.items() if tid == DATA_TOPIC["id"]}  # old topic ids mean nothing yet
    work = pending_work(conversations, sort_state, homes)
    log(f"{sum(len(w['messages']) for w in work)} new message(s) in {len(work)} conversation(s)")
    if not work:
        _summary("Nothing new to sort.")
        return
    by_id = {t["id"]: t for t in topics}
    known = set(by_id)
    gone: frozenset[str] = frozenset()
    changed: set[str] = set()
    moves: list[dict] = []

    for item in [w for w in work if internal_only(w)]:
        agent = item["conversation"]["agent_id"]
        by_id["internal"]["segments"].append({"agent_id": agent, "from": item["from"], "to": item["from"] + len(item["messages"]),
                                              "about": item["conversation"]["name"]})
        sort_state[agent] = len(item["conversation"]["messages"])
        changed.add("internal")
    to_sort = [w for w in work if not internal_only(w)]
    while to_sort:
        batch, size = [], 0
        while to_sort and (not batch or size + len(to_sort[0]["messages"]) <= BATCH_MESSAGES):
            item = to_sort.pop(0)
            if len(item["messages"]) > BATCH_MESSAGES:  # a long backlog in one chat: sort it in slices
                rest = {**item, "from": item["from"] + BATCH_MESSAGES, "messages": item["messages"][BATCH_MESSAGES:]}
                item = {**item, "messages": item["messages"][:BATCH_MESSAGES]}
                to_sort.insert(0, rest)
            batch.append(item)
            size += len(item["messages"])
        answer = sort_batch(batch, topics)
        if dry_run:
            logger.info("Sorting answer (nothing changed):\n{}", json.dumps(answer, indent=1))
            return
        changed |= apply_sorting(batch, answer, topics, sort_state, moves)

    created = {t["id"] for t in topics} - known
    changed |= merge_duplicates(topics, created, moves)
    changed &= {t["id"] for t in topics}
    if regenerating:
        lengths = {c["agent_id"]: len(c["messages"]) for c in conversations}
        carried: list[dict] = []
        live._update(DATA, lambda s: carried.extend(regenerate.carry_over(old_topics, topics, lengths, s)))
        topics = carried
        gone = frozenset(t["id"] for t in old_topics) - {t["id"] for t in topics}
        changed = {t["id"] for t in topics if t["segments"]}
        moves = []  # the old topics' notes of where conversations went are kept, carried over above
    _save_topics(topics, gone)
    _write("sort_state.json", sort_state)
    for move in moves:
        live.record_move(DATA, move["from"], move["to"], move["at"])

    conv_by_id = {c["agent_id"]: c for c in conversations}
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = dict(zip(changed, pool.map(lambda tid: rewrite(next(t for t in topics if t["id"] == tid), conv_by_id, topics), changed)))
    for tid, answer in results.items():
        if not answer or not answer.get("paragraphs"):
            continue
        live._update(DATA, lambda s, tid=tid, answer=answer: s["prose"].__setitem__(tid, [clean_paragraph(p) for p in answer["paragraphs"]]))
        topic = next(t for t in topics if t["id"] == tid)
        if topic.get("kind", "topic") == "topic":
            record_works(tid, answer.get("works", []))
        if answer.get("name") and topic.get("kind", "topic") == "topic" and answer["name"].strip() != topic["name"]:
            log(f"renamed {topic['name']!r} -> {answer['name'].strip()!r}")
            topic["name"] = answer["name"].strip()
    _save_topics(topics, gone)
    log("done:", ", ".join(sorted(changed)))
    names = [next(t["name"] for t in topics if t["id"] == tid) for tid in sorted(changed)]
    _summary("Updated " + ", ".join(names) + ".")


def _summary(text: str) -> None:
    """The one line the Routines app shows for this run (and the log, for a run by hand)."""
    logger.info(text)
    run_dir = os.environ.get("ROUTINES_RUN_DIR")
    if run_dir:
        Path(run_dir, "result.json").write_text(json.dumps({"summary": text}))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skip-refresh", action="store_true", help="sort what conversations.json already holds")
    parser.add_argument("--dry-run", action="store_true", help="print the first sorting answer and change nothing")
    parser.add_argument("--init", action="store_true", help="mark everything in conversations.json as sorted already")
    parser.add_argument("--regenerate", action="store_true",
                        help="re-sort the whole history into fresh topics, carrying over what the old topics hold (keeps a copy first)")
    parser.add_argument("--undo-regenerate", action="store_true", help="put back the copy the last regenerate kept")
    args = parser.parse_args()
    if args.undo_regenerate:
        with _sorting_lock(wait=True):
            folder = regenerate.undo(DATA)
        _summary(f"Put back the topics as they were before {folder.name}." if folder else "No regenerate to undo.")
        return
    if args.init:
        if (DATA / "sort_state.json").exists():
            sys.exit("Already started; refusing to reset what has been sorted.")
        conversations = _read("conversations.json", [])
        lengths = {c["agent_id"]: len(c["messages"]) for c in conversations}
        topics = _read("topics.json", [])
        # A stretch that ran "to the end" ends where the conversation stands now; later messages get sorted.
        for t in topics:
            for seg in t["segments"]:
                if seg["to"] is None:
                    seg["to"] = lengths.get(seg["agent_id"], seg["from"])
        _write("topics.json", topics)
        _write("sort_state.json", lengths)
        return
    run(skip_refresh=args.skip_refresh, dry_run=args.dry_run, regenerating=args.regenerate)


if __name__ == "__main__":
    main()
