from __future__ import annotations

import gc
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from agent_sql_holmes.puzzles.generator import build_puzzle
from agent_sql_holmes.storage import RuntimePaths

CONFIRMATION_PHRASE = "CLEAR ALL HISTORY"
_PRESERVED_STATE_FILES = frozenset({"openrouter.key", "settings.json"})
_REMOVE_ATTEMPTS = 8
_REMOVE_RETRY_SECONDS = 0.075


class HistoryResetError(Exception):
    """The local history reset could not be safely completed."""


@dataclass(frozen=True)
class HistoryResetResult:
    game_id: int
    database_checksum: str


def _assert_runtime_child(path: Path, runtime_root: Path) -> None:
    resolved_path = path.resolve()
    resolved_root = runtime_root.resolve()
    if resolved_path.parent != resolved_root:
        raise HistoryResetError(f"Refusing to clear unexpected path: {resolved_path}")


def _prepare_preserved_settings(
    current_paths: RuntimePaths,
    staging_paths: RuntimePaths,
) -> None:
    for filename in _PRESERVED_STATE_FILES:
        source = current_paths.state / filename
        if source.is_file():
            shutil.copy2(source, staging_paths.state / filename)


def _remove_path(path: Path) -> None:
    for attempt in range(_REMOVE_ATTEMPTS):
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
            return
        except PermissionError:
            if attempt == _REMOVE_ATTEMPTS - 1:
                raise
            gc.collect()
            time.sleep(_REMOVE_RETRY_SECONDS)


def _clear_directory(directory: Path, runtime_root: Path) -> None:
    _assert_runtime_child(directory, runtime_root)
    for child in directory.iterdir():
        _remove_path(child)


def _copy_directory(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for child in source.iterdir():
        target = destination / child.name
        if child.is_dir():
            shutil.copytree(child, target)
        else:
            shutil.copy2(child, target)


def _clear_history_artifacts(runtime_paths: RuntimePaths) -> None:
    _clear_directory(runtime_paths.puzzles, runtime_paths.root)
    _clear_directory(runtime_paths.results, runtime_paths.root)
    _assert_runtime_child(runtime_paths.state, runtime_paths.root)
    for child in runtime_paths.state.iterdir():
        if child.name in _PRESERVED_STATE_FILES:
            continue
        _remove_path(child)


def _backup_history(
    current_paths: RuntimePaths,
    backup_root: Path,
) -> None:
    _copy_directory(current_paths.puzzles, backup_root / "puzzles")
    _copy_directory(current_paths.results, backup_root / "results")
    state_backup = backup_root / "state"
    state_backup.mkdir()
    for child in current_paths.state.iterdir():
        if child.name in _PRESERVED_STATE_FILES:
            continue
        target = state_backup / child.name
        if child.is_dir():
            shutil.copytree(child, target)
        else:
            shutil.copy2(child, target)


def _install_staged_history(
    current_paths: RuntimePaths,
    staging_paths: RuntimePaths,
) -> None:
    _clear_history_artifacts(current_paths)
    _copy_directory(staging_paths.puzzles, current_paths.puzzles)
    _copy_directory(staging_paths.results, current_paths.results)
    for child in staging_paths.state.iterdir():
        if child.name in _PRESERVED_STATE_FILES:
            continue
        target = current_paths.state / child.name
        if child.is_dir():
            shutil.copytree(child, target)
        else:
            shutil.copy2(child, target)


def _restore_history(current_paths: RuntimePaths, backup_root: Path) -> None:
    _clear_history_artifacts(current_paths)
    _copy_directory(backup_root / "puzzles", current_paths.puzzles)
    _copy_directory(backup_root / "results", current_paths.results)
    _copy_directory(backup_root / "state", current_paths.state)


def _remove_stale_backups(runtime_root: Path) -> None:
    for backup in runtime_root.glob(".history_backup_*"):
        _assert_runtime_child(backup, runtime_root)
        _remove_path(backup)


def recover_interrupted_history_reset(runtime_paths: RuntimePaths) -> bool:
    """Restore the newest preserved rollback before opening runtime databases."""
    backups = sorted(
        runtime_paths.root.glob(".history_backup_*"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    if not backups:
        return False
    newest = backups[0]
    _assert_runtime_child(newest, runtime_paths.root)
    required = tuple(newest / name for name in ("puzzles", "results", "state"))
    if not all(path.is_dir() for path in required):
        raise HistoryResetError("The interrupted history-reset backup is incomplete")
    try:
        _restore_history(runtime_paths, newest)
        _remove_stale_backups(runtime_paths.root)
    except OSError as exc:
        raise HistoryResetError(
            f"The interrupted history reset could not be rolled back: {exc}"
        ) from exc
    return True


def clear_all_history(
    runtime_paths: RuntimePaths,
    *,
    confirmation: str,
    active_run: bool,
) -> HistoryResetResult:
    """Clear evaluation artifacts and activate a newly validated game zero."""
    if confirmation != CONFIRMATION_PHRASE:
        raise HistoryResetError("The confirmation phrase did not match")
    if active_run:
        raise HistoryResetError("History cannot be cleared while a run is active")

    runtime_paths.ensure_directories()
    with tempfile.TemporaryDirectory(
        prefix=".history_reset_",
        dir=runtime_paths.root,
    ) as staging_root_text:
        staging_paths = RuntimePaths.from_root(Path(staging_root_text))
        manifest, report = build_puzzle(0, staging_paths)
        _prepare_preserved_settings(runtime_paths, staging_paths)

        backup_root = Path(
            tempfile.mkdtemp(
                prefix=".history_backup_",
                dir=runtime_paths.root,
            )
        )
        try:
            _backup_history(runtime_paths, backup_root)
            try:
                _install_staged_history(runtime_paths, staging_paths)
            except BaseException:
                _restore_history(runtime_paths, backup_root)
                raise
        except BaseException as exc:
            raise HistoryResetError(
                "History reset could not be committed safely; "
                f"its local backup was preserved ({type(exc).__name__}: {exc})"
            ) from exc
        else:
            _remove_path(backup_root)
            _remove_stale_backups(runtime_paths.root)

    return HistoryResetResult(
        game_id=manifest.game_id,
        database_checksum=report.database_checksum,
    )
