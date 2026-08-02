from __future__ import annotations

import json
import secrets
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from agent_sql_holmes.puzzles.controller_validator import validate_controller_playthroughs
from agent_sql_holmes.puzzles.models import GeneratedCase, PuzzleManifest
from agent_sql_holmes.puzzles.plans.varied_cases import FAMILY_IDS, generate_case
from agent_sql_holmes.puzzles.schema import GAMEPLAY_TABLES, SCHEMA_VERSION, create_schema
from agent_sql_holmes.puzzles.validator import (
    PuzzleValidationError,
    ValidationReport,
    database_checksum,
    validate_puzzle,
)
from agent_sql_holmes.storage import RuntimePaths

_INSERTION_ORDER = (
    "drivers_license",
    "person",
    "crime_scene_report",
    "interview",
    "membership",
    "membership_checkin",
    "event_checkin",
    "income",
    "employment",
    "relationship",
)


def _insert_rows(
    connection: sqlite3.Connection,
    table: str,
    rows: list[dict[str, str | int]],
) -> None:
    expected_columns = GAMEPLAY_TABLES[table]
    if not rows:
        return
    for row in rows:
        if tuple(row) != expected_columns:
            raise ValueError(f"Generated columns for {table} differ from the schema: {tuple(row)}")
    column_sql = ", ".join(f'"{column}"' for column in expected_columns)
    placeholder_sql = ", ".join("?" for _ in expected_columns)
    connection.executemany(
        f'INSERT INTO "{table}" ({column_sql}) VALUES ({placeholder_sql})',
        (tuple(row[column] for column in expected_columns) for row in rows),
    )


def create_puzzle_database(database_path: Path, generated: GeneratedCase) -> None:
    """Materialize a generated case without putting generator metadata in the database."""
    if database_path.exists():
        raise FileExistsError(f"Refusing to overwrite puzzle database: {database_path}")
    database_path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(database_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = DELETE")
        create_schema(connection)
        for table in _INSERTION_ORDER:
            _insert_rows(connection, table, generated.rows[table])
        failures = connection.execute("PRAGMA foreign_key_check").fetchall()
        if failures:
            raise ValueError("Generated rows violate foreign-key constraints")
        connection.commit()
    except BaseException:
        connection.close()
        database_path.unlink(missing_ok=True)
        raise
    else:
        connection.close()


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(value, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _activate_game(runtime_paths: RuntimePaths, game_id: int) -> None:
    temporary_path = runtime_paths.active_game_file.with_suffix(".json.tmp")
    _write_json(temporary_path, {"game_id": game_id})
    temporary_path.replace(runtime_paths.active_game_file)


def _previous_plan_fingerprint(runtime_paths: RuntimePaths, game_id: int) -> str | None:
    if game_id == 0:
        return None
    try:
        previous = json.loads(
            runtime_paths.game_manifest(game_id - 1).read_text(encoding="utf-8")
        )
        return str(previous["plan"]["fingerprint"])
    except (FileNotFoundError, KeyError, TypeError, json.JSONDecodeError):
        return None


def build_puzzle(
    game_id: int,
    runtime_paths: RuntimePaths,
    *,
    seed: str | None = None,
    max_attempts: int = 8,
) -> tuple[PuzzleManifest, ValidationReport]:
    """Generate, independently validate, and activate one immutable puzzle."""
    if game_id < 0:
        raise ValueError("game_id must be non-negative")
    if seed == "":
        raise ValueError("seed cannot be empty")
    if max_attempts < 1:
        raise ValueError("max_attempts must be positive")

    runtime_paths.ensure_directories()
    final_database = runtime_paths.puzzle_database(game_id)
    final_manifest = runtime_paths.game_manifest(game_id)
    final_validation = runtime_paths.validation_report(game_id)
    existing = tuple(
        path for path in (final_database, final_manifest, final_validation) if path.exists()
    )
    if existing:
        names = ", ".join(path.name for path in existing)
        raise FileExistsError(f"Refusing to overwrite existing game files: {names}")

    # Cycling by immutable game ID guarantees adjacent reshuffles exercise different
    # structural plans while every individual plan remains deterministic from its seed.
    family = FAMILY_IDS[game_id % len(FAMILY_IDS)]
    attempt_limit = 1 if seed is not None else max_attempts
    last_validation_error: PuzzleValidationError | None = None

    for _attempt in range(attempt_limit):
        generation_seed = seed if seed is not None else secrets.token_hex(32)
        generated = generate_case(generation_seed, family)
        with tempfile.TemporaryDirectory(
            prefix=f".candidate_{game_id}_",
            dir=runtime_paths.puzzles,
        ) as candidate_directory:
            candidate_database = Path(candidate_directory) / final_database.name
            create_puzzle_database(candidate_database, generated)
            manifest = PuzzleManifest(
                game_id=game_id,
                seed=generation_seed,
                schema_version=SCHEMA_VERSION,
                database_checksum=database_checksum(candidate_database),
                stage_1_answer=generated.stage_1_answer,
                stage_2_answer=generated.stage_2_answer,
                plan=generated.plan,
            )
            try:
                validation = validate_puzzle(candidate_database, manifest)
                previous_fingerprint = _previous_plan_fingerprint(runtime_paths, game_id)
                if previous_fingerprint == manifest.plan.fingerprint:
                    raise PuzzleValidationError(
                        "The candidate repeats the previous game's structural fingerprint"
                    )
                validate_controller_playthroughs(candidate_database, manifest)
            except PuzzleValidationError as exc:
                last_validation_error = exc
                continue

            candidate_manifest = Path(candidate_directory) / final_manifest.name
            candidate_validation = Path(candidate_directory) / final_validation.name
            _write_json(candidate_manifest, manifest.to_dict())
            _write_json(candidate_validation, validation.to_dict())

            installed: list[Path] = []
            try:
                for candidate, final in (
                    (candidate_database, final_database),
                    (candidate_manifest, final_manifest),
                    (candidate_validation, final_validation),
                ):
                    candidate.replace(final)
                    installed.append(final)
                # The pointer is the commit record. Readers cannot observe the new
                # revision until all three immutable artifacts are installed.
                _activate_game(runtime_paths, game_id)
            except BaseException:
                for installed_path in reversed(installed):
                    installed_path.unlink(missing_ok=True)
                raise
            return manifest, validation

    raise PuzzleValidationError(
        f"Puzzle validation rejected {attempt_limit} candidate(s): {last_validation_error}"
    )
