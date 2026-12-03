"""The server rebuilds its data in a separate, short-lived process, and only while it is in use."""

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from workspace_data import export, runner


class _FakeProcess:
    """A spawned process that records what it would run and exits with ``exitcode``."""

    def __init__(
        self,
        started: list[Any],
        exit_with: int,
        target: Callable[..., object],
        args: tuple,
    ) -> None:
        self._started = started
        self._call = (target, args)
        self._exit_with = exit_with
        self.exitcode: int | None = None

    def start(self) -> None:
        self._started.append(self._call)

    def join(self) -> None:
        self.exitcode = self._exit_with


class _SpawnContext:
    def __init__(self, started: list[Any], exit_with: int) -> None:
        self._started = started
        self._exit_with = exit_with

    def Process(self, target: Callable[..., object], args: tuple) -> _FakeProcess:  # noqa: N802 -- multiprocessing's name
        return _FakeProcess(self._started, self._exit_with, target, args)


def _get_context(started: list[Any], exit_with: int) -> Callable[[str], _SpawnContext]:
    def get_context(method: str) -> _SpawnContext:
        assert method == "spawn", (
            "a fork would copy the server's threads' locks mid-use"
        )
        return _SpawnContext(started, exit_with)

    return get_context


@pytest.fixture
def rebuilds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    started: list[Any] = []
    monkeypatch.setattr(runner.multiprocessing, "get_context", _get_context(started, 0))
    monkeypatch.setattr(runner, "EXPORT_PATH", tmp_path / "workspace.json")
    monkeypatch.setattr(runner, "_last_refresh", {"at": 0.0})
    return started


def test_a_rebuild_runs_in_a_process_of_its_own(rebuilds: list[Any]) -> None:
    runner.refresh_export(machine_max_age=runner.ANY_AGE)
    assert rebuilds == [(export.write_export, (runner.EXPORT_PATH, runner.ANY_AGE))]


def test_a_failed_rebuild_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(runner, "EXPORT_PATH", tmp_path / "workspace.json")
    monkeypatch.setattr(runner, "_last_refresh", {"at": 0.0})
    monkeypatch.setattr(runner.multiprocessing, "get_context", _get_context([], -9))
    with pytest.raises(OSError, match="exit code -9"):
        runner.refresh_export()


def test_the_background_loop_rests_while_nobody_uses_the_page(
    rebuilds: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        runner, "_last_used", {"at": time.monotonic() - runner.IDLE_AFTER_SECONDS - 1}
    )
    assert runner._background_tick() is False
    assert rebuilds == []
    runner._page_used()
    assert runner._background_tick() is True
    assert len(rebuilds) == 1


def test_a_page_load_uses_the_cached_folder_tree(rebuilds: list[Any]) -> None:
    response = runner.app.test_client().get("/")
    assert response.status_code == 302
    assert rebuilds[0][1][-1] == runner.ANY_AGE
