import json
from pathlib import Path

import pytest
from datetime import datetime, timedelta, timezone

from context import sync


class FakeResult:
    def __init__(self, text: str) -> None:
        self.text, self.cost_usd = text, 0.0


def _conv(agent_id: str, *messages: tuple[str, str], minutes_ago: int = 60) -> dict:
    at = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")
    return {"agent_id": agent_id, "name": agent_id, "messages": [{"who": w, "text": t, "at": at} for w, t in messages]}


def _topics() -> list[dict]:
    return [
        {"id": "game", "name": "The game", "kind": "topic", "prose": [], "artifacts": [], "segments": []},
        *sync.starting_topics(),
    ]


def test_only_what_is_new_and_settled_is_offered_for_sorting() -> None:
    settled = _conv("a", ("you", "hi"), ("ai", "hello"), ("you", "more"))
    still_going = _conv("b", ("you", "hi"), minutes_ago=2)
    topic_chat = _conv("c", ("you", "hi"))
    data_chat = _conv("d", ("you", "which type has most?"))
    work = sync.pending_work([settled, still_going, topic_chat, data_chat], {"a": 2}, {"c": "game", "d": "_data"})
    assert [(w["conversation"]["agent_id"], w["from"], len(w["messages"]), w["home"]) for w in work] == [
        ("a", 2, 1, None), ("c", 0, 1, "game")]


def test_a_topics_own_conversation_belongs_to_the_topic_holding_it_else_where_it_started() -> None:
    held, started, plain = _conv("h"), _conv("s"), _conv("p")
    held["context_topic"], started["context_topic"] = "other", "voice"
    assert sync.chat_homes([held, started, plain], {"sudoku": "h"}) == {"h": "sudoku", "s": "voice"}


def test_the_sorter_keeps_a_topics_own_conversation_home_unless_a_piece_is_about_something_else(
        monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []
    monkeypatch.setattr(sync, "claude_p_completion", lambda prompt, **kw: (sent.append(prompt), FakeResult('{"pieces": []}'))[1])
    monkeypatch.setattr(sync, "live_prose", lambda topic: [])
    conv = _conv("c", ("you", "the summary blurbs should evolve"))
    sync.sort_batch([{"conversation": conv, "from": 0, "messages": conv["messages"], "home": "game"}], _topics())
    assert 'this is the topic "game"\'s own conversation: put every piece in "game", unless a piece is clearly about a different subject' in sent[0]


def test_a_topics_own_conversation_is_never_filed_as_internal_notes() -> None:
    conv = _conv("c", ("ai", "Working on it"), ("ai", "Done"))
    assert sync.internal_only({"conversation": conv, "from": 0, "messages": conv["messages"]})
    assert not sync.internal_only({"conversation": conv, "from": 0, "messages": conv["messages"], "home": "game"})


def test_summaries_say_what_is_true_now_without_process_detail() -> None:
    assert "a feature taken out must not still be described" in sync.WRITE_SYSTEM
    assert "commit ids" in sync.WRITE_SYSTEM


def test_a_conversation_is_internal_only_when_the_person_never_spoke_in_it() -> None:
    conv = _conv("a", ("you", "build it"), ("ai", "on it"), ("ai", "done"))
    newest_stretch = {"conversation": conv, "from": 1, "messages": conv["messages"][1:]}
    assert not sync.internal_only(newest_stretch)
    update = _conv("u", ("you", "--- worker_agent_id: x"), ("ai", "Login expired"))
    assert sync.internal_only({"conversation": update, "from": 0, "messages": update["messages"]})


def test_sorted_pieces_join_their_topics_and_a_new_subject_becomes_a_topic() -> None:
    topics, state = _topics(), {}
    conv = _conv("a", ("you", "add Mewtwo"), ("ai", "added"), ("you", "banana bread?"), ("ai", "recipe"),
                 ("you", "plan Japan"), ("ai", "plan"))
    work = [{"conversation": conv, "from": 10, "messages": conv["messages"]}]
    answer = {"pieces": [
        {"stretch": 1, "from": 0, "to": 1, "topic": "game", "about": "Adding Mewtwo"},
        {"stretch": 1, "from": 2, "to": 3, "topic": "other", "about": "Banana bread"},
        {"stretch": 1, "from": 4, "to": 5, "topic": "new", "new_name": "Japan trip", "about": "Itinerary"},
    ]}
    changed = sync.apply_sorting(work, answer, topics, state)
    by_id = {t["id"]: t for t in topics}
    assert by_id["game"]["segments"] == [{"agent_id": "a", "from": 10, "to": 12, "about": "Adding Mewtwo"}]
    assert by_id["other"]["segments"][0]["from"] == 12
    assert by_id["japan-trip"]["segments"] == [{"agent_id": "a", "from": 14, "to": 16, "about": "Itinerary"}]
    assert changed == {"game", "other", "japan-trip"}
    assert state == {"a": 16}


def test_a_subject_that_comes_back_moves_out_of_other_topics() -> None:
    topics = _topics()
    other = next(t for t in topics if t["id"] == "other")
    other["segments"].append({"agent_id": "old", "from": 0, "to": 2, "about": "Phone access"})
    conv = _conv("b", ("you", "phone link broke"), ("ai", "fixed"))
    answer = {"pieces": [{"stretch": 1, "from": 0, "to": 1, "topic": "new", "new_name": "Phone access", "about": "Broken link"}],
              "promote": [{"from_other": "Phone access", "to_topic": "Phone access"}]}
    sync.apply_sorting([{"conversation": conv, "from": 0, "messages": conv["messages"]}], answer, topics, {})
    phone = next(t for t in topics if t["name"] == "Phone access")
    assert other["segments"] == []
    assert [s["agent_id"] for s in phone["segments"]] == ["b", "old"]


def test_a_topic_the_sorter_names_but_does_not_exist_falls_back_to_other_topics() -> None:
    topics = _topics()
    conv = _conv("a", ("you", "x"), ("ai", "y"))
    sync.apply_sorting([{"conversation": conv, "from": 0, "messages": conv["messages"]}],
                       {"pieces": [{"stretch": 1, "from": 0, "to": 1, "topic": "nonexistent", "about": "x"}]}, topics, {})
    assert next(t for t in topics if t["id"] == "other")["segments"][0]["agent_id"] == "a"


def test_a_topic_added_while_sorting_ran_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sync, "DATA", tmp_path)
    (tmp_path / "topics.json").write_text(json.dumps([{"id": "sudoku", "name": "Sudoku", "kind": "topic", "segments": []}]))
    topics = sync.starting_topics()
    sync._save_topics(topics)
    assert [t["id"] for t in json.loads((tmp_path / "topics.json").read_text())] == ["sudoku", "other", "internal"]
    assert topics[0]["id"] == "sudoku"


def test_a_conversation_that_goes_on_to_a_new_topic_is_noted_where_it_was() -> None:
    topics = _topics()
    topics[0]["segments"].append({"agent_id": "a", "from": 0, "to": 2, "about": "Game"})
    conv = _conv("a", ("you", "game"), ("ai", "ok"), ("you", "plan Japan"), ("ai", "plan"))
    moves: list[dict] = []
    answer = {"pieces": [{"stretch": 1, "from": 0, "to": 1, "topic": "new", "new_name": "Japan trip", "about": "Itinerary"}]}
    sync.apply_sorting([{"conversation": conv, "from": 2, "messages": conv["messages"][2:]}], answer, topics, {}, moves)
    assert moves == [{"from": "game", "to": "japan-trip", "at": conv["messages"][2]["at"]}]


def test_a_brand_new_conversation_that_starts_a_topic_has_nowhere_to_be_noted() -> None:
    moves: list[dict] = []
    conv = _conv("n", ("you", "plan Japan"), ("ai", "plan"))
    answer = {"pieces": [{"stretch": 1, "from": 0, "to": 1, "topic": "new", "new_name": "Japan trip", "about": "Itinerary"}]}
    sync.apply_sorting([{"conversation": conv, "from": 0, "messages": conv["messages"]}], answer, _topics(), {}, moves)
    assert moves == []


def test_new_and_other_topics_drops_what_moved_to_its_own_topic(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []
    monkeypatch.setattr(sync, "claude_p_completion", lambda prompt, **kw: (sent.append(prompt), FakeResult('{"paragraphs": ["x"]}'))[1])
    monkeypatch.setattr(sync, "live_prose", lambda topic: ["A Sudoku game paragraph."])
    other = next(t for t in _topics() if t["id"] == "other")
    other["segments"] = [{"agent_id": "a", "from": 0, "to": 1, "about": "an inventory"}]
    sync.rewrite(other, {"a": _conv("a", ("you", "list my skills"))}, _topics())
    assert "Drop any paragraph about something not in it" in sent[0]


def test_a_topics_own_conversation_leaves_it_only_for_another_subject() -> None:
    topics, state = _topics(), {}
    conv = _conv("c", ("you", "add a timer"), ("ai", "added"), ("you", "context summaries go stale"), ("ai", "noted"))
    work = [{"conversation": conv, "from": 0, "messages": conv["messages"], "home": "game"}]
    answer = {"pieces": [{"stretch": 1, "from": 0, "to": 0, "topic": "internal", "about": "briefing"},
                         {"stretch": 1, "from": 1, "to": 1, "topic": "other", "about": "timer"},
                         {"stretch": 1, "from": 2, "to": 3, "topic": "new", "new_name": "Context", "about": "summaries"}]}
    sync.apply_sorting(work, answer, topics, state)
    by_id = {t["id"]: t for t in topics}
    assert [(s["from"], s["to"]) for s in by_id["game"]["segments"]] == [(0, 1), (1, 2)]
    assert by_id["internal"]["segments"] == [] and by_id["other"]["segments"] == []
    assert [(s["from"], s["to"]) for s in by_id["context"]["segments"]] == [(2, 4)]


def test_the_sorter_sees_the_apps_and_what_each_topic_already_holds(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []
    monkeypatch.setattr(sync, "claude_p_completion", lambda prompt, **kw: (sent.append(prompt), FakeResult('{"pieces": []}'))[1])
    monkeypatch.setattr(sync, "live_prose", lambda topic: [])
    monkeypatch.setattr(sync, "workspace_works", lambda: ({"recipes": "Recipe Box"}, []))
    topics = _topics()
    topics[0]["segments"] = [{"agent_id": "a", "from": 0, "to": 3, "about": "building the game board"}]
    conv = _conv("c", ("you", "make the board bigger"))
    sync.sort_batch([{"conversation": conv, "from": 0, "messages": conv["messages"]}], topics)
    assert "THE WORKSPACE'S APPS: Recipe Box (recipes)" in sent[0]
    assert '- id "game": The game.  Holds: building the game board' in sent[0]
    assert "Each app, skill or project the person builds is ONE topic" in sync.SORT_SYSTEM


def test_a_new_topic_named_like_an_existing_one_joins_it() -> None:
    topics = _topics()
    conv = _conv("c", ("you", "fix the game"))
    work = [{"conversation": conv, "from": 0, "messages": conv["messages"]}]
    answer = {"pieces": [{"stretch": 1, "from": 0, "to": 0, "topic": "new", "new_name": "the game", "about": "fixes"}]}
    assert sync.apply_sorting(work, answer, topics, {}) == {"game"}
    assert [t["id"] for t in topics] == ["game", "other", "internal"]


def test_new_topics_about_the_same_app_are_folded_together(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sync, "live_prose", lambda topic: [])
    monkeypatch.setattr(sync, "workspace_works", lambda: ({}, []))
    monkeypatch.setattr(sync, "claude_p_completion", lambda prompt, **kw: FakeResult(
        '{"merge": [{"from": "planner-fixes", "into": "meal-planner"}, {"from": "game", "into": "meal-planner"},'
        ' {"from": "publishing", "into": "planner-fixes"}]}'))
    topics = [
        {"id": "planner-fixes", "name": "Planner fixes", "kind": "topic", "segments": [{"agent_id": "b", "from": 0, "to": 2}]},
        {"id": "publishing", "name": "Publishing", "kind": "topic", "segments": [{"agent_id": "c", "from": 0, "to": 1}]},
        {"id": "meal-planner", "name": "Meal planner", "kind": "topic", "segments": [{"agent_id": "a", "from": 0, "to": 5}]},
        *_topics(),
    ]
    moves = [{"from": "meal-planner", "to": "planner-fixes", "at": "t1"}, {"from": "game", "to": "publishing", "at": "t2"}]
    changed = sync.merge_duplicates(topics, {"planner-fixes", "publishing", "meal-planner"}, moves)
    assert changed == {"meal-planner"}
    assert [t["id"] for t in topics] == ["meal-planner", "game", "other", "internal"]  # "game" existed before: never folded away
    assert [s["agent_id"] for s in topics[0]["segments"]] == ["a", "b", "c"]
    assert moves == [{"from": "game", "to": "meal-planner", "at": "t2"}]


def test_no_new_topics_means_no_duplicate_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sync, "claude_p_completion", lambda *a, **kw: pytest.fail("no check needed"))
    assert sync.merge_duplicates(_topics(), set(), []) == set()


def test_saving_keeps_topics_made_meanwhile_but_not_ones_a_regenerate_folded_away(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sync, "DATA", tmp_path)
    (tmp_path / "topics.json").write_text(json.dumps([{"id": "spun-off"}, {"id": "folded"}, {"id": "game"}]))
    topics = [{"id": "game"}]
    sync._save_topics(topics, frozenset({"folded"}))
    assert [t["id"] for t in json.loads((tmp_path / "topics.json").read_text())] == ["spun-off", "game"]
