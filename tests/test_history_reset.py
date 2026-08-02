from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

import agent_sql_holmes.history_reset as history_reset_module
from agent_sql_holmes.history_reset import (
    CONFIRMATION_PHRASE,
    HistoryResetError,
    clear_all_history,
    recover_interrupted_history_reset,
)
from agent_sql_holmes.local_settings import LocalSettingsStore
from agent_sql_holmes.puzzles.generator import build_puzzle
from agent_sql_holmes.storage import RuntimePaths


def _runtime_with_history(tmp_path: Path) -> tuple[RuntimePaths, LocalSettingsStore]:
    paths = RuntimePaths.from_root(tmp_path / "runtime")
    paths.ensure_directories()
    build_puzzle(0, paths, seed="old-game-zero")
    build_puzzle(1, paths, seed="old-game-one")
    paths.results_database.write_text("old run history", encoding="utf-8")
    paths.state_database.write_text("old active state", encoding="utf-8")
    store = LocalSettingsStore(paths)
    store.store_openrouter_key("preserved-secret")
    store.save_preferences(
        default_agent_model="example/tool-model",
        default_validation_model="example/validator-model",
    )
    return paths, store


def test_history_reset_requires_confirmation_and_no_active_run(tmp_path: Path) -> None:
    paths, _ = _runtime_with_history(tmp_path)
    original_puzzle = paths.puzzle_database(0).read_bytes()

    with pytest.raises(HistoryResetError, match="confirmation"):
        clear_all_history(paths, confirmation="clear", active_run=False)
    with pytest.raises(HistoryResetError, match="active"):
        clear_all_history(
            paths,
            confirmation=CONFIRMATION_PHRASE,
            active_run=True,
        )

    assert paths.puzzle_database(0).read_bytes() == original_puzzle
    assert paths.puzzle_database(1).is_file()
    assert paths.results_database.is_file()


def test_history_reset_preserves_settings_and_creates_fresh_game_zero(
    tmp_path: Path,
) -> None:
    paths, store = _runtime_with_history(tmp_path)
    original_puzzle = paths.puzzle_database(0).read_bytes()
    stale_backup = paths.root / ".history_backup_interrupted"
    stale_backup.mkdir()
    (stale_backup / "old-results.db").write_text("preserved failure", encoding="utf-8")

    result = clear_all_history(
        paths,
        confirmation=CONFIRMATION_PHRASE,
        active_run=False,
    )

    assert result.game_id == 0
    assert paths.puzzle_database(0).is_file()
    assert paths.puzzle_database(0).read_bytes() != original_puzzle
    assert tuple(paths.puzzles.iterdir()) == (paths.puzzle_database(0),)
    assert tuple(paths.results.iterdir()) == ()
    assert not paths.state_database.exists()
    assert paths.game_manifest(0).is_file()
    assert paths.validation_report(0).is_file()
    assert not stale_backup.exists()
    assert store.resolve_openrouter_key() == "preserved-secret"
    assert store.load_preferences().default_agent_model == "example/tool-model"


def test_history_reset_does_not_rename_runtime_directories(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    paths, _ = _runtime_with_history(tmp_path)
    original_replace = Path.replace

    def reject_directory_replace(source: Path, target: Path) -> Path:
        if source.is_dir():
            raise PermissionError("Windows denied a live-directory rename")
        return original_replace(source, target)

    monkeypatch.setattr(Path, "replace", reject_directory_replace)

    result = clear_all_history(
        paths,
        confirmation=CONFIRMATION_PHRASE,
        active_run=False,
    )

    assert result.game_id == 0
    assert paths.puzzle_database(0).is_file()
    assert not paths.puzzle_database(1).exists()


def test_history_reset_retries_a_temporarily_locked_results_database(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    paths, _ = _runtime_with_history(tmp_path)
    original_unlink = Path.unlink
    failures = 0

    def briefly_locked(path: Path, *args: Any, **kwargs: Any) -> None:
        nonlocal failures
        if path == paths.results_database and failures == 0:
            failures += 1
            raise PermissionError(32, "file is being used by another process", str(path))
        original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", briefly_locked)

    result = clear_all_history(
        paths,
        confirmation=CONFIRMATION_PHRASE,
        active_run=False,
    )

    assert failures == 1
    assert result.game_id == 0
    assert tuple(paths.results.iterdir()) == ()


def test_startup_recovers_an_interrupted_history_reset(tmp_path: Path) -> None:
    paths, _ = _runtime_with_history(tmp_path)
    original_game_one = paths.puzzle_database(1).read_bytes()
    original_results = paths.results_database.read_bytes()
    backup = paths.root / ".history_backup_interrupted"
    backup.mkdir()
    history_reset_module._backup_history(paths, backup)

    shutil.rmtree(paths.puzzles)
    paths.puzzles.mkdir()
    paths.game_manifest(1).unlink()

    recovered = recover_interrupted_history_reset(paths)

    assert recovered is True
    assert paths.puzzle_database(1).read_bytes() == original_game_one
    assert paths.results_database.read_bytes() == original_results
    assert paths.game_manifest(1).is_file()
    assert not backup.exists()
