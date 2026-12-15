import json
import os
from pathlib import Path

import pytest

from context import live, runner, topics


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A workspace root (the app runs from it) with one topic and a write-up in the person's folders."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(live, "MNGR_ROOT", tmp_path / "mngr")
    monkeypatch.setattr(topics, "_versions", {})
    data_dir = tmp_path / "data" / ".apps" / "context"
    data_dir.mkdir(parents=True)
    monkeypatch.setattr(runner, "DATA_DIR", data_dir)
    (data_dir / "topics.json").write_text(json.dumps([
        {"id": "ideas", "name": "Ideas", "kind": "topic", "prose": [], "segments": [], "artifacts": []},
    ]))
    docs = tmp_path / "data" / "documents"
    docs.mkdir(parents=True)
    (docs / "health.md").write_text("# Health\n\nFour examples.\n")
    (docs / "secret.md").write_text("# Not delivered\n")
    (docs / "notes.csv").write_text("a,b\n")
    return tmp_path


def _deliver(path: Path | str):
    return runner.app.test_client().post(
        "/api/topics/ideas/deliveries", json={"kind": "document", "title": "Health write-up", "path": str(path)})


def test_a_delivered_document_is_read_fresh_from_its_file(workspace: Path) -> None:
    assert _deliver(workspace / "data" / "documents" / "health.md").status_code == 201
    client = runner.app.test_client()
    shown = client.get("/api/documents/documents/health.md")
    assert shown.status_code == 200 and shown.get_json()["markdown"] == "# Health\n\nFour examples.\n"
    (workspace / "data" / "documents" / "health.md").write_text("# Health\n\nNow reordered.\n")
    assert "Now reordered." in client.get("/api/documents/documents/health.md").get_json()["markdown"]
    artifact = live.read_state(Path(runner.DATA_DIR))["artifacts"]["ideas"][0]
    assert artifact["kind"] == "document" and artifact["doc"] == "documents/health.md"


def test_only_a_text_document_under_the_data_folder_can_be_delivered(workspace: Path) -> None:
    assert _deliver(workspace / "data" / "documents" / "notes.csv").status_code == 400
    outside = workspace / "elsewhere.md"
    outside.write_text("x")
    assert _deliver(outside).status_code == 400
    assert _deliver(workspace / "data" / "documents" / "missing.md").status_code == 400


def test_a_document_no_topic_was_given_is_not_served(workspace: Path) -> None:
    _deliver(workspace / "data" / "documents" / "health.md")
    client = runner.app.test_client()
    assert client.get("/api/documents/documents/secret.md").status_code == 404
    assert client.get("/api/documents/documents/../documents/secret.md").status_code == 404


def test_a_documents_stamp_moves_when_its_file_changes(workspace: Path) -> None:
    artifact = {"kind": "document", "title": "Health write-up", "doc": "documents/health.md"}
    before = topics.artifact_version(artifact, Path(runner.DATA_DIR))
    assert before is not None
    topics._versions.clear()
    target = workspace / "data" / "documents" / "health.md"
    target.write_text("# Health\n\nChanged.\n")
    os.utime(target, (target.stat().st_mtime + 5, target.stat().st_mtime + 5))
    assert topics.artifact_version(artifact, Path(runner.DATA_DIR)) != before
