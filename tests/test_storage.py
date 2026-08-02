from pathlib import Path

import pytest

from agent_sql_holmes.storage import RuntimePaths


def test_runtime_layout_and_database_names(tmp_path: Path) -> None:
    paths = RuntimePaths.from_root(tmp_path / "runtime")

    assert paths.puzzle_database(0) == paths.puzzles / "puzzle_0.db"
    assert paths.puzzle_database(27) == paths.puzzles / "puzzle_27.db"
    assert paths.results_database == paths.results / "results.db"
    assert paths.state_database == paths.state / "app.db"
    assert paths.game_manifest(0) == paths.state / "manifest_0.json"
    assert paths.validation_report(27) == paths.state / "validation_27.json"
    assert paths.settings_file == paths.state / "settings.json"
    assert paths.openrouter_key_file == paths.state / "openrouter.key"


def test_runtime_directories_are_created(tmp_path: Path) -> None:
    paths = RuntimePaths.from_root(tmp_path / "runtime")

    paths.ensure_directories()

    assert paths.puzzles.is_dir()
    assert paths.results.is_dir()
    assert paths.state.is_dir()


def test_negative_game_id_is_rejected(tmp_path: Path) -> None:
    paths = RuntimePaths.from_root(tmp_path / "runtime")

    with pytest.raises(ValueError, match="non-negative"):
        paths.puzzle_database(-1)
