import json
from pathlib import Path

import pytest

from context import data_catalog, live
from context import topics as topics_module
from context.topics import load_topics, with_fixed_topics

DATA_LINK = "http://workspace-data.localhost/"


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(live, "MNGR_ROOT", tmp_path / "mngr")
    catalog = tmp_path / "datasets.json"
    catalog.write_text(json.dumps([
        {"id": "pokemon", "group": "project: pokemon-duel", "rows": 1},
        {"id": "voice_chat", "group": "app: voice-chat", "rows": 1},
        {"id": "skill_notes", "group": "skill: notes", "rows": 3},
        {"id": "chats", "group": "workspace", "rows": 9},
    ]))
    monkeypatch.setattr(data_catalog, "CATALOG_PATH", catalog)
    monkeypatch.setattr(data_catalog, "_cache", None)
    (tmp_path / "conversations.json").write_text("[]")
    (tmp_path / "topics.json").write_text(json.dumps([
        # A sorted topic about data must not take the Data entry's place.
        {"id": "data", "name": "Making data visible", "kind": "topic", "prose": [], "segments": [],
         "artifacts": [{"kind": "skill", "title": "notes", "skill": "notes"}]},
        {"id": "game", "name": "The game", "kind": "topic", "prose": [], "segments": [],
         "artifacts": [{"kind": "app", "title": "Pokemon Duel", "app": "pokemon-duel"},
                       {"kind": "app", "title": "Sudoku", "app": "sudoku"}]},
        {"id": "other", "name": "New and other topics", "kind": "other", "prose": [], "artifacts": [], "segments": []},
        {"id": "internal", "name": "Internal notes", "kind": "internal", "prose": [], "artifacts": [], "segments": []},
    ]))
    return tmp_path


def _views(topic) -> list[tuple[str, str, str | None]]:
    return [(a.kind, a.title, a.path) for a in topic.artifacts]


def test_the_data_entry_comes_last_and_opens_the_data_app(workspace: Path) -> None:
    topics = load_topics(workspace, {"workspace-data": DATA_LINK}).topics
    assert [t.name for t in topics][-3:] == ["New and other topics", "Internal notes", "Data"]
    data = topics[-1]
    assert (data.kind, _views(data)) == ("data", [("data", "All your data", "")])
    assert data.artifacts[0].link == DATA_LINK


def test_work_with_data_behind_it_is_followed_by_a_view_of_that_data(workspace: Path) -> None:
    topics = {t.id: t for t in load_topics(workspace, {"workspace-data": DATA_LINK}).topics}
    assert _views(topics["game"]) == [
        ("app", "Pokemon Duel", None),
        ("data", "Pokemon Duel data", "dactal.html?dbname=workspace&query=pokemon"),
        ("app", "Sudoku", None),  # keeps no data, so no view
    ]
    assert _views(topics["data"])[1] == ("data", "notes data", "dactal.html?dbname=workspace&query=skill_notes")


def test_without_the_data_app_s_catalog_there_are_no_data_views_but_the_entry_stays(workspace: Path) -> None:
    (workspace / "datasets.json").unlink()
    topics = {t.id: t for t in load_topics(workspace, {}).topics}
    assert [a.kind for a in topics["game"].artifacts] == ["app", "app"]
    assert topics["_data"].artifacts[0].link is None


def test_a_data_view_the_assistant_delivered_opens_on_its_query(workspace: Path) -> None:
    live.add_artifact(workspace, "_data", {"kind": "data", "title": "Busiest days", "query": "messages/day"})
    data = {t.id: t for t in load_topics(workspace, {"workspace-data": DATA_LINK}).topics}["_data"]
    assert _views(data)[0] == ("data", "Busiest days", "dactal.html?dbname=workspace&query=messages/day")


def test_the_sorted_topics_are_kept_as_they_are() -> None:
    sorted_topics = [{"id": "x", "kind": "topic"}]
    assert with_fixed_topics(sorted_topics)[:1] == sorted_topics
    assert with_fixed_topics([{"id": "d", "kind": "data"}]) == [{"id": "d", "kind": "data"}]


def test_the_data_conversation_is_told_to_answer_with_queries_it_ran_and_showed() -> None:
    data_brief = live.briefing({**with_fixed_topics([])[0], "prose": ["All of it."]})
    assert "demonstrated query" in data_brief
    assert "run.py try-query" in data_brief
    assert '"kind": "data"' in data_brief and "/api/topics/_data/deliveries" in data_brief
    other_brief = live.briefing({"id": "game", "name": "The game", "kind": "topic", "prose": []})
    assert "demonstrated query" not in other_brief and '"kind": "data"' in other_brief


def test_each_later_question_in_data_carries_the_rule_and_the_thread_shows_only_the_question(
        workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sent = []
    monkeypatch.setattr(live, "_call_chat", lambda method, path, body=None: (sent.append(body) or 202, {}))
    live._update(workspace, lambda s: s["chats"].update({"_data": "chat-d", "game": "chat-g"}))
    data = with_fixed_topics([])[0]
    assert live.send(workspace, data, "which type has most figures?") == (True, "chat-d")
    assert sent[-1]["message"].startswith(live.REMINDER_MARK)
    assert "try-query" in sent[-1]["message"] and sent[-1]["message"].endswith(live.PERSON_SAYS + "which type has most figures?")
    live.send(workspace, {"id": "game", "name": "The game", "kind": "topic", "prose": []}, "hi")
    assert sent[-1]["message"].startswith(live.REMINDER_MARK)  # every topic: one assistant, not several
    assert "You are one assistant" in sent[-1]["message"] and "try-query" not in sent[-1]["message"]
    assert sent[-1]["message"].endswith(live.PERSON_SAYS + "hi")

    monkeypatch.setattr(topics_module, "chat_messages", lambda agent_id: [
        {"who": "you", "text": sent[0]["message"], "at": "2020-01-01T10:00:00Z", "event_id": "1"},
        {"who": "ai", "text": "Water, see the view.", "at": "2020-01-01T10:01:00Z", "event_id": "2"}])
    thread = {t.id: t for t in load_topics(workspace, {}).topics}["_data"].thread
    assert [(i.kind, i.text) for i in thread if i.kind != "divider"] == [
        ("message", "which type has most figures?"), ("message", "Water, see the view.")]


def test_a_topic_starts_its_conversation_even_when_its_name_is_taken(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tried = []

    def chat(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        name = (body or {})["name"]
        tried.append(name)
        if len(tried) < 3:
            return 409, {"detail": f"A chat named '{name}' already exists; pick another name"}
        return 201, {"chat_id": "chat-o"}

    monkeypatch.setattr(live, "_call_chat", chat)
    assert live.send(workspace, {"id": "other", "name": "New and other topics", "kind": "other", "prose": []}, "hi") == (True, "chat-o")
    assert tried == ["Context: New and other topics", "Context: New and other topics 2", "Context: New and other topics 3"]
    assert live.read_state(workspace)["chats"]["other"] == "chat-o"


def test_new_and_other_topics_is_told_it_is_miscellany_not_a_topic() -> None:
    other = {"id": "other", "name": "New and other topics", "kind": "other", "prose": ["A table of skills."]}
    brief, reminder = live.briefing(other), live.reminder(other)
    assert "not a topic but the place for miscellany and for starting new topics" in brief
    assert "Where the topic stands" not in brief and "belongs to the topic" not in brief
    assert "miscellany and for starting new topics, not a topic itself" in reminder
    assert "is where new topics start" in brief
    game = {"id": "game", "name": "Game", "kind": "topic", "prose": []}
    assert "belongs to the topic \"Game\"" in live.briefing(game) and "miscellany" not in live.reminder(game)


def test_the_assistant_is_told_to_word_its_work_by_what_was_done_not_by_body_parts() -> None:
    reminder = live.reminder({"id": "game", "name": "Game", "kind": "topic", "prose": []})
    assert '"by hand", "by eye"' in reminder and '"checked by pixel"' in reminder


def test_every_topic_is_told_to_put_data_it_creates_in_the_data_view() -> None:
    game = {"id": "game", "name": "Game", "kind": "topic", "prose": []}
    assert "show it in the main pane as a data view without being asked" in live.reminder(game)
    brief = live.briefing(game)
    assert "When your work here creates data" in brief and "workspace_data.export" in brief and "try-query" in brief


def test_the_busy_list_is_asked_of_the_chat_app_only_now_and_then(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = []
    answers = [{"agents": [{"chat_id": "c1", "is_busy": True}]}, {"agents": []}, {"agents": []}, {"agents": []}]

    def chat(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        asked.append(path)
        return 200, answers[len(asked) - 1]

    monkeypatch.setattr(live, "_call_chat", chat)
    live.forget_busy()
    assert live.busy_chat_ids(now=1000) == {"c1"}
    assert live.busy_chat_ids(now=1003) == {"c1"} and len(asked) == 1  # a reply under way: kept a few seconds
    assert live.busy_chat_ids(now=1007) == set() and len(asked) == 2
    assert live.busy_chat_ids(now=1030) == set() and len(asked) == 2  # nothing under way: kept half a minute
    live.forget_busy()  # a message was sent
    live.busy_chat_ids(now=1031)
    assert len(asked) == 3
    live.forget_busy()
