import json
import os
from pathlib import Path

import pytest

from context import live, sync
from context.topics import load_topics


def _message(who: str, text: str, at: str) -> dict:
    return {"who": who, "text": text, "at": at, "event_id": f"e-{at}"}


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(live, "MNGR_ROOT", tmp_path / "mngr")
    conversations = [
        {"agent_id": "agent-a", "name": "Chat A", "started_by": "user", "chat_id": None, "messages": [
            _message("you", "make a duel game", "2026-11-01T10:00:00Z"),
            _message("ai", "Here it is.", "2026-11-01T10:01:00Z"),
            _message("you", "/compact", "2026-11-01T10:02:00Z"),
            _message("you", "Your permission request for GitHub was granted", "2026-11-01T10:03:00Z"),
            _message("you", "add more figures", "2026-11-03T09:00:00Z"),
            _message("ai", "Added 40.", "2026-11-03T09:05:00Z"),
        ]},
    ]
    topics = [
        {"id": "game", "name": "The game", "kind": "topic", "prose": ["A <em>game</em>."], "artifacts": [],
         "segments": [{"agent_id": "agent-a", "from": 0, "to": 6, "about": "Making the game"}]},
        {"id": "internal", "name": "Internal notes", "kind": "internal", "prose": [], "artifacts": [], "segments": []},
        {"id": "other", "name": "Other topics", "kind": "other", "prose": [], "artifacts": [], "segments": []},
    ]
    (tmp_path / "conversations.json").write_text(json.dumps(conversations))
    (tmp_path / "topics.json").write_text(json.dumps(topics))
    return tmp_path


def test_a_topic_shows_its_messages_exactly_as_exchanged(data_dir: Path) -> None:
    game = load_topics(data_dir, {}).topics[0]
    messages = [(i.who, i.text) for i in game.thread if i.kind == "message"]
    assert messages == [("you", "make a duel game"), ("ai", "Here it is."), ("ai", "Your permission request for GitHub was granted"),
                        ("you", "add more figures"), ("ai", "Added 40.")]


def test_a_permission_answer_shows_in_full_on_the_assistants_side_and_a_compact_is_left_out(data_dir: Path) -> None:
    game = load_topics(data_dir, {}).topics[0]
    answer = next(i for i in game.thread if i.text.startswith("Your permission request"))
    assert (answer.kind, answer.who) == ("message", "ai")
    assert all(i.text != "/compact" for i in game.thread)


def test_a_long_pause_starts_a_new_divider_and_the_first_carries_its_label(data_dir: Path) -> None:
    dividers = [i for i in load_topics(data_dir, {}).topics[0].thread if i.kind == "divider"]
    assert [(d.text, d.at) for d in dividers] == [("Making the game", "2026-11-01T10:00:00Z"), ("", "2026-11-03T09:00:00Z")]


def test_chats_go_in_order_of_their_most_recent_message(data_dir: Path) -> None:
    # A helper chat began after Chat A but went quiet first, so it sits above Chat A's latest messages.
    conversations = json.loads((data_dir / "conversations.json").read_text())
    conversations.append({"agent_id": "agent-w", "name": "Helper", "started_by": "agent", "chat_id": None, "messages": [
        _message("ai", "Freeing memory.", "2026-11-01T11:00:00Z"),
        _message("ai", "Memory freed.", "2026-11-02T08:00:00Z"),
    ]})
    (data_dir / "conversations.json").write_text(json.dumps(conversations))
    topics = json.loads((data_dir / "topics.json").read_text())
    topics[0]["segments"].append({"agent_id": "agent-w", "from": 0, "to": None, "about": "Helping"})
    (data_dir / "topics.json").write_text(json.dumps(topics))
    thread = load_topics(data_dir, {}).topics[0].thread
    assert [i.text for i in thread if i.kind == "message"] == [
        "Freeing memory.", "Memory freed.", "make a duel game", "Here it is.", "Your permission request for GitHub was granted",
        "add more figures", "Added 40."]
    # A new message in the helper chat moves the whole chat below.
    conversations[-1]["messages"].append(_message("ai", "Done.", "2026-11-04T08:00:00Z"))
    (data_dir / "conversations.json").write_text(json.dumps(conversations))
    thread = load_topics(data_dir, {}).topics[0].thread
    assert [i.text for i in thread if i.kind == "message"][-3:] == ["Freeing memory.", "Memory freed.", "Done."]


def test_other_topics_internal_notes_and_data_come_last_in_that_order(data_dir: Path) -> None:
    assert [t.id for t in load_topics(data_dir, {}).topics] == ["game", "other", "internal", "_data"]


def test_a_workspace_with_nothing_sorted_yet_has_no_topics(tmp_path: Path) -> None:
    assert load_topics(tmp_path, {}).topics == []


def test_the_assistants_rewrite_replaces_the_topic_text(data_dir: Path) -> None:
    live.set_prose(data_dir, "game", ["Now with <strong>80</strong> figures <script>x</script>"])
    assert load_topics(data_dir, {}).topics[0].prose == ["Now with <strong>80</strong> figures &lt;script&gt;x&lt;/script&gt;"]


def test_a_chat_still_on_the_topic_shows_its_unsorted_messages_live(data_dir: Path) -> None:
    transcript = data_dir / "mngr" / "agents" / "agent-a" / "events" / "claude" / "common_transcript"
    transcript.mkdir(parents=True)
    steps = [
        {"type": "step", "source": "user", "message": "make a duel game", "timestamp": "2026-11-01T10:00:00Z"},
        *[{"type": "step", "source": "agent", "message": f"reply {n}", "timestamp": "2026-11-01T10:01:00Z"} for n in range(5)],
        {"type": "step", "source": "user", "message": "one more thing", "timestamp": "2026-11-03T09:06:00Z"},
    ]
    (transcript / "events.jsonl").write_text("\n".join(json.dumps(s) for s in steps))
    game = load_topics(data_dir, {}).topics[0]
    assert game.thread[-1].text == "one more thing"
    assert game.thread[-1].ref == "agent-a:6"


def test_the_first_message_of_a_topic_conversation_splits_into_background_and_what_was_typed() -> None:
    first = live.BRIEFING_MARK + " background here" + live.PERSON_SAYS + "add Mewtwo"
    assert live.split_first_message(first) == (live.BRIEFING_MARK + " background here", "add Mewtwo")
    assert live.split_first_message("add Mewtwo") is None


def test_rewritten_text_keeps_only_message_and_topic_links_and_emphasis() -> None:
    cleaned = sync.clean_paragraph('See <a data-moment="agent-a:4">this</a>, <a href="https://x">that</a>, <em>now</em> <img src=x onerror=1>')
    assert cleaned == ('See <a data-moment="agent-a:4">this</a>, &lt;a href=&quot;https://x&quot;&gt;that&lt;/a&gt;, '
                       "<em>now</em> &lt;img src=x onerror=1&gt;")


def test_a_conversation_in_other_topics_moves_to_its_own_topic_with_what_it_delivered(data_dir: Path) -> None:
    live._update(data_dir, lambda s: s["chats"].__setitem__("other", "agent-s"))
    live.add_artifact(data_dir, "other", {"kind": "app", "title": "Sudoku", "app": "sudoku"})
    live._update(data_dir, lambda s: s["artifacts"]["other"].append({"kind": "app", "title": "Older", "app": "older"}))
    new_id = live.spin_off(data_dir, "other", "Sudoku game", ["An ad-free Sudoku."])
    assert new_id == "sudoku-game"
    topics = {t.id: t for t in load_topics(data_dir, {}).topics}
    assert topics["sudoku-game"].kind == "topic"
    assert topics["sudoku-game"].prose == ["An ad-free Sudoku."]
    assert [a.title for a in topics["sudoku-game"].artifacts] == ["Sudoku"]
    assert [a.title for a in topics["other"].artifacts] == ["Older"]
    assert live.read_state(data_dir)["chats"] == {"sudoku-game": "agent-s"}
    moved = [i for i in topics["other"].thread if i.kind == "moved"]
    assert [(i.text, i.topic) for i in moved] == [("Sudoku game moved to its own topic", "sudoku-game")]


def test_a_move_shows_in_the_old_thread_at_the_moment_it_happened(data_dir: Path) -> None:
    (data_dir / "topics.json").write_text(json.dumps([
        *json.loads((data_dir / "topics.json").read_text()),
        {"id": "japan", "name": "Japan trip", "kind": "topic", "prose": [], "artifacts": [], "segments": []},
    ]))
    live.record_move(data_dir, "game", "japan", "2026-11-02T12:00:00Z")
    live.record_move(data_dir, "game", "gone", "2026-11-02T12:00:00Z")  # a topic since removed shows nothing
    thread = next(t for t in load_topics(data_dir, {}).topics if t.id == "game").thread
    kinds = [(i.kind, i.text) for i in thread if i.kind in ("message", "moved")]
    assert kinds[1] == ("message", "Here it is.")
    assert kinds[2] == ("message", "Your permission request for GitHub was granted")
    assert kinds[3] == ("moved", "Japan trip moved to its own topic")
    assert kinds[4] == ("message", "add more figures")
    assert sum(1 for i in thread if i.kind == "moved") == 1


def test_only_a_topic_with_its_own_conversation_can_move_one_out(data_dir: Path) -> None:
    with pytest.raises(live.SpinOffError):
        live.spin_off(data_dir, "other", "Nothing", ["x"])


def test_the_background_of_other_topics_says_how_to_move_out_and_a_real_topic_does_not() -> None:
    other = {"id": "other", "name": "Other topics", "kind": "other", "prose": []}
    assert "/api/topics/other/spin-off" in live.briefing(other)
    assert "spin-off" not in live.briefing({**other, "id": "game", "kind": "topic"})


def test_the_catch_all_topic_stored_under_its_old_name_shows_its_new_one(tmp_path: Path) -> None:
    (tmp_path / "conversations.json").write_text("[]")
    (tmp_path / "topics.json").write_text(json.dumps([
        {"id": "other", "name": "Other topics", "kind": "other", "prose": [], "artifacts": [], "segments": []},
        {"id": "internal", "name": "Internal notes", "kind": "internal", "prose": [], "artifacts": [], "segments": []}]))
    assert [t.name for t in load_topics(tmp_path, {}).topics] == ["New and other topics", "Internal notes", "Data"]


def test_a_piece_of_a_topics_own_conversation_filed_elsewhere_shows_only_there(data_dir: Path) -> None:
    transcript = data_dir / "mngr" / "agents" / "agent-s" / "events" / "claude" / "common_transcript"
    transcript.mkdir(parents=True)
    said = [("user", "make the board bigger"), ("agent", "Bigger now."), ("user", "summaries in Context go stale"),
            ("agent", "Noted for Context."), ("user", "and the timer?"), ("agent", "Timer added.")]
    steps = [{"type": "step", "source": who, "message": text, "timestamp": f"2026-11-05T10:0{n}:00Z"} for n, (who, text) in enumerate(said)]
    (transcript / "events.jsonl").write_text("\n".join(json.dumps(s) for s in steps))
    conversations = json.loads((data_dir / "conversations.json").read_text())
    conversations.append({"agent_id": "agent-s", "name": "Sudoku", "started_by": "user", "chat_id": None,
                          "messages": [_message("you" if who == "user" else "ai", text, f"2026-11-05T10:0{n}:00Z")
                                       for n, (who, text) in enumerate(said)]})
    (data_dir / "conversations.json").write_text(json.dumps(conversations))
    topics = json.loads((data_dir / "topics.json").read_text())
    topics.insert(0, {"id": "sudoku", "name": "Sudoku", "kind": "topic", "prose": [], "artifacts": [], "segments": [
        {"agent_id": "agent-s", "from": 0, "to": 2, "about": "Board"}, {"agent_id": "agent-s", "from": 4, "to": 6, "about": "Timer"}]})
    topics[1]["segments"].append({"agent_id": "agent-s", "from": 2, "to": 4, "about": "Stale summaries"})
    (data_dir / "topics.json").write_text(json.dumps(topics))
    live._update(data_dir, lambda s: s["chats"].__setitem__("sudoku", "agent-s"))
    by_id = {t.id: t for t in load_topics(data_dir, {}).topics}
    assert [i.text for i in by_id["sudoku"].thread if i.kind == "message"] == [
        "make the board bigger", "Bigger now.", "and the timer?", "Timer added."]
    assert [i.text for i in by_id["game"].thread if i.kind == "message"][-2:] == [
        "summaries in Context go stale", "Noted for Context."]


def test_every_topic_s_conversation_is_told_it_is_the_one_assistant() -> None:
    topic = {"id": "game", "name": "The game", "kind": "topic", "prose": ["A game."]}
    for text in (live.briefing(topic), live.reminder(topic)):
        assert "You are one assistant" in text and "Never send it to another topic's conversation" in text
    assert "never describe another topic's conversation as another assistant" in sync.WRITE_SYSTEM


def test_every_topic_and_the_summaries_are_told_when_to_say_i_we_and_it_seems() -> None:
    topic = {"id": "game", "name": "The game", "kind": "topic", "prose": ["A game."]}
    for text in (live.briefing(topic), live.reminder(topic)):
        assert 'say "gest", not "I think"' in text and 'say "we"' in text
        assert 'starts with "OK"' in text and "does not; it starts with that instead" in text
        assert "a small one inline as a markdown table" in text and "shown in the main pane as a data view" in text
    assert 'write "we" for progress that came from the person and the assistant together' in sync.WRITE_SYSTEM


def test_an_idle_conversation_whose_last_reply_was_not_copied_is_caught_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The end-of-turn copy can run a moment before the reply is saved; the reply must not wait for the next turn."""
    monkeypatch.setattr(live, "MNGR_ROOT", tmp_path)
    monkeypatch.setattr(live, "_last_catch_up", {})
    home = tmp_path / "agents" / "agent-a"
    raw = home / "logs" / "claude_transcript" / "events.jsonl"
    copied = home / "events" / "claude" / "common_transcript" / "events.jsonl"
    for path in (raw, copied):
        path.parent.mkdir(parents=True)
        path.write_text("{}\n")
    os.utime(copied, (100.0, 100.0))
    os.utime(raw, (110.0, 110.0))
    assert live.needs_catch_up("agent-a", now=111.0) is False  # still being written
    assert live.needs_catch_up("agent-a", now=120.0) is True
    os.utime(copied, (115.0, 115.0))
    assert live.needs_catch_up("agent-a", now=120.0) is False  # the copy is current

    (home / "env").write_text("MNGR_HOST_DIR=/hosts/x\nCLAUDE_CONFIG_DIR='/claude'\n")
    (home / "commands").mkdir()
    for script in ("stream_transcript.sh", "common_transcript.sh"):
        (home / "commands" / script).write_text(
            f'echo "{script} $1 $MNGR_AGENT_STATE_DIR $MNGR_HOST_DIR $CLAUDE_CONFIG_DIR" >> "{tmp_path}/ran"\n')
    live.catch_up("agent-a")
    assert (tmp_path / "ran").read_text().splitlines() == [
        f"stream_transcript.sh --single-pass {home} /hosts/x /claude",
        f"common_transcript.sh --single-pass {home} /hosts/x /claude"]
    os.utime(copied, (100.0, 100.0))
    assert live.needs_catch_up("agent-a", now=120.0) is False  # nothing new since the last try: not again
    os.utime(raw, (118.0, 118.0))
    assert live.needs_catch_up("agent-a", now=125.0) is True
