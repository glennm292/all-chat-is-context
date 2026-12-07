import json
from pathlib import Path

from context import transcripts


def _conv(agent_id: str, name: str, started_by: str, lead: str | None = None) -> dict:
    return {"agent_id": agent_id, "name": name, "started_by": started_by, "lead_agent": lead,
            "messages": [{"who": "you", "text": "do the task"}, {"who": "ai", "text": "done"}]}


def test_messages_in_a_background_task_are_sent_never_typed_by_the_person() -> None:
    chat = _conv("lead", "Fix the dock", "user")
    worker = _conv("w1", "update-dock", "agent", lead="lead")
    dispatched = _conv("w2", "update-self", "agent", lead="gone")
    transcripts.mark_sent([chat, worker, dispatched])
    assert [m["who"] for m in chat["messages"]] == ["you", "ai"]
    assert [m["who"] for m in worker["messages"]] == ["sent", "ai"]
    assert worker["sent_by"] == 'the assistant, from the conversation "Fix the dock"'
    assert dispatched["sent_by"] == "Imbue Studio"


def test_a_deleted_agents_labels_come_from_its_manifest(tmp_path: Path) -> None:
    agent_dir = tmp_path / "name--agent-1"
    transcript = agent_dir / "events" / "claude" / "common_transcript" / "events.jsonl"
    transcript.parent.mkdir(parents=True)
    (agent_dir / "manifest.json").write_text(json.dumps({"identity": {"labels": {"user_created": "true"}}}))
    assert transcripts.preserved_labels(transcript) == {"user_created": "true"}
    assert transcripts.preserved_labels(tmp_path / "x" / "a" / "b" / "c" / "events.jsonl") == {}
