import json
from pathlib import Path

from context import live, regenerate


def _topic(tid: str, name: str, *segments: tuple[str, int, int], **extra) -> dict:
    return {"id": tid, "name": name, "kind": extra.pop("kind", "topic"), "prose": [], "artifacts": [],
            "segments": [{"agent_id": a, "from": f, "to": t} for a, f, t in segments], **extra}


def _state(**parts) -> dict:
    return {"chats": {}, "artifacts": {}, "prose": {}, "moves": [], **parts}


def test_split_app_topics_become_one_that_keeps_the_bigger_ones_id_name_work_and_conversation() -> None:
    old = [
        _topic("meal-planner", "Meal planner", ("a", 0, 30), artifacts=[{"kind": "image", "title": "First look", "src": "p.png"}]),
        _topic("planner-fixes", "Planner fixes", ("b", 0, 10)),
        _topic("sudoku", "Sudoku", ("c", 0, 20)),
        _topic("other", "New and other topics", ("d", 0, 2), kind="other", prose=["one-offs"]),
    ]
    new = [
        _topic("recipe-app", "Recipe app", ("a", 0, 30), ("b", 0, 10)),
        _topic("sudoku", "Sudoku game", ("c", 0, 20)),
        _topic("other", "New and other topics", ("d", 0, 2), kind="other"),
    ]
    state = _state(chats={"planner-fixes": "chat-b", "sudoku": "chat-c"},
                   artifacts={"planner-fixes": [{"kind": "app", "title": "Planner", "app": "planner"}]},
                   prose={"meal-planner": ["Where the planner stands."], "planner-fixes": ["Fixes."]},
                   moves=[{"from": "meal-planner", "to": "planner-fixes", "at": "t"}, {"from": "sudoku", "to": "planner-fixes", "at": "u"}])
    topics = regenerate.carry_over(old, new, {}, state)
    assert [(t["id"], t["name"]) for t in topics] == [("meal-planner", "Meal planner"), ("sudoku", "Sudoku"), ("other", "New and other topics")]
    assert topics[0]["artifacts"] == [{"kind": "image", "title": "First look", "src": "p.png"}]
    assert topics[2]["prose"] == ["one-offs"]
    assert state["chats"] == {"meal-planner": "chat-b", "sudoku": "chat-c"}
    assert state["artifacts"] == {"meal-planner": [{"kind": "app", "title": "Planner", "app": "planner"}]}
    assert state["prose"] == {"meal-planner": ["Where the planner stands."]}
    assert state["moves"] == [{"from": "sudoku", "to": "meal-planner", "at": "u"}]
    assert state["aliases"] == {"planner-fixes": "meal-planner"}


def test_a_new_topic_never_takes_an_old_topics_id_and_an_unmatched_old_topic_stays() -> None:
    old = [_topic("planner", "Planner", ("a", 0, 5)), _topic("fixes", "Fixes", ("b", 0, 2)), _topic("just-made", "Just made")]
    new = [_topic("planner", "Planner", ("a", 0, 5), ("b", 0, 2)), _topic("fixes", "Fixes", ("c", 0, 3))]
    topics = regenerate.carry_over(old, new, {}, _state())
    assert [t["id"] for t in topics] == ["just-made", "planner", "fixes-2"]


def test_an_open_ended_stretch_counts_to_the_end_of_its_conversation() -> None:
    old = [_topic("game", "Game", ("a", 0, 0))]
    old[0]["segments"][0]["to"] = None
    assert regenerate.match(old, [_topic("x", "X", ("a", 2, 4))], {"a": 4}) == {"game": ("x", 2)}


def test_undo_puts_back_the_copy_the_regenerate_kept(tmp_path: Path) -> None:
    (tmp_path / "topics.json").write_text('["before"]')
    regenerate.backup(tmp_path)
    (tmp_path / "topics.json").write_text('["after"]')
    assert regenerate.undo(tmp_path) is not None
    assert json.loads((tmp_path / "topics.json").read_text()) == ["before"]
    assert regenerate.undo(tmp_path / "nothing") is None


def test_an_old_topic_id_reaches_the_topic_it_became(tmp_path: Path) -> None:
    (tmp_path / "live.json").write_text(json.dumps(_state(aliases={"fixes": "planner"})))
    assert live.resolve(tmp_path, "fixes") == "planner"
    assert live.resolve(tmp_path, "sudoku") == "sudoku"


def test_the_topic_conversation_knows_how_to_regenerate() -> None:
    text = live.briefing({"id": "game", "name": "Game", "prose": []})
    assert "python -m context.sync --regenerate" in text and "--undo-regenerate" in text
