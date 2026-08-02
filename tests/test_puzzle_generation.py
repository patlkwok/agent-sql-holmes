from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

import agent_sql_holmes.puzzles.generator as generator_module
from agent_sql_holmes.game_repository import GameRepository
from agent_sql_holmes.puzzles.generator import build_puzzle, create_puzzle_database
from agent_sql_holmes.puzzles.models import PuzzleManifest
from agent_sql_holmes.puzzles.plans.witness_membership import generate_case
from agent_sql_holmes.puzzles.schema import SCHEMA_VERSION
from agent_sql_holmes.puzzles.validator import (
    PuzzleValidationError,
    database_checksum,
    validate_puzzle,
)
from agent_sql_holmes.storage import RuntimePaths


def _materialize_case(
    parent: Path,
    *,
    game_id: int = 0,
    seed: str = "test-puzzle-seed",
) -> tuple[Path, PuzzleManifest]:
    generated = generate_case(seed)
    database_path = parent / f"puzzle_{game_id}.db"
    create_puzzle_database(database_path, generated)
    manifest = PuzzleManifest(
        game_id=game_id,
        seed=seed,
        schema_version=SCHEMA_VERSION,
        database_checksum=database_checksum(database_path),
        stage_1_answer=generated.stage_1_answer,
        stage_2_answer=generated.stage_2_answer,
        plan=generated.plan,
    )
    return database_path, manifest


def test_same_seed_produces_identical_database_and_plan(tmp_path: Path) -> None:
    first_directory = tmp_path / "first"
    second_directory = tmp_path / "second"
    first_directory.mkdir()
    second_directory.mkdir()

    first_path, first_manifest = _materialize_case(first_directory)
    second_path, second_manifest = _materialize_case(second_directory)

    assert first_path.read_bytes() == second_path.read_bytes()
    assert first_manifest.plan == second_manifest.plan
    assert first_manifest.stage_1_answer == second_manifest.stage_1_answer
    assert first_manifest.stage_2_answer == second_manifest.stage_2_answer


@pytest.mark.parametrize("seed_number", range(50))
def test_generated_seeds_pass_independent_validation(
    tmp_path: Path,
    seed_number: int,
) -> None:
    database_path, manifest = _materialize_case(
        tmp_path,
        game_id=seed_number,
        seed=f"validation-seed-{seed_number}",
    )

    report = validate_puzzle(database_path, manifest)

    assert report.stage_1_candidates == (manifest.stage_1_answer,)
    assert report.stage_2_candidates == (manifest.stage_2_answer,)
    assert min(report.stage_1_without_clue_counts.values()) > 1
    assert min(report.stage_2_without_clue_counts.values()) > 1


def test_validation_rejects_a_second_stage_1_solution(tmp_path: Path) -> None:
    database_path, manifest = _materialize_case(tmp_path)
    membership = manifest.plan.clue("membership_profile").values
    checkin = manifest.plan.clue("membership_checkin").values
    plate = manifest.plan.clue("plate_fragment").values

    with sqlite3.connect(database_path) as connection:
        decoy = connection.execute(
            """
            SELECT p.license_id
            FROM person AS p
            JOIN membership AS m ON m.person_id = p.id
            JOIN membership_checkin AS c ON c.membership_id = m.id
            WHERE m.organization_name = ?
              AND m.status = ?
              AND m.id LIKE ?
              AND c.checkin_date = ?
              AND p.id != ?
            LIMIT 1
            """,
            (
                membership["organization"],
                membership["status"],
                f"{membership['prefix']}%",
                checkin["checkin_date"],
                manifest.stage_1_answer,
            ),
        ).fetchone()
        assert decoy is not None
        connection.execute(
            "UPDATE drivers_license SET plate_number = ? WHERE id = ?",
            (f"ZZ{plate['plate_fragment']}ZZ", decoy[0]),
        )

    corrupted_manifest = replace(
        manifest,
        database_checksum=database_checksum(database_path),
    )
    with pytest.raises(PuzzleValidationError, match="Stage 1 expected one candidate"):
        validate_puzzle(database_path, corrupted_manifest)


def test_validation_rejects_a_missing_stage_1_solution(tmp_path: Path) -> None:
    database_path, manifest = _materialize_case(tmp_path)
    plate = manifest.plan.clue("plate_fragment").values

    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            UPDATE drivers_license
            SET plate_number = REPLACE(plate_number, ?, 'NOPE')
            WHERE id = (
                SELECT license_id
                FROM person
                WHERE id = ?
            )
            """,
            (plate["plate_fragment"], manifest.stage_1_answer),
        )

    corrupted_manifest = replace(
        manifest,
        database_checksum=database_checksum(database_path),
    )
    with pytest.raises(PuzzleValidationError, match="Stage 1 expected one candidate, found 0"):
        validate_puzzle(database_path, corrupted_manifest)


def test_build_puzzle_uses_private_underscore_named_files(tmp_path: Path) -> None:
    runtime_paths = RuntimePaths.from_root(tmp_path / "runtime")

    manifest, report = build_puzzle(0, runtime_paths, seed="activation-seed")

    assert runtime_paths.puzzle_database(0).is_file()
    assert runtime_paths.game_manifest(0).is_file()
    assert runtime_paths.validation_report(0).is_file()
    assert json.loads(runtime_paths.active_game_file.read_text(encoding="utf-8")) == {
        "game_id": 0
    }
    assert report.database_checksum == manifest.database_checksum

    private_manifest = json.loads(runtime_paths.game_manifest(0).read_text(encoding="utf-8"))
    assert private_manifest["seed"] == "activation-seed"
    assert private_manifest["stage_1_answer"] == manifest.stage_1_answer
    assert private_manifest["stage_2_answer"] == manifest.stage_2_answer

    with pytest.raises(FileExistsError):
        build_puzzle(0, runtime_paths, seed="replacement-seed")


def test_random_generation_retries_a_rejected_candidate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_paths = RuntimePaths.from_root(tmp_path / "runtime")
    original_validate = generator_module.validate_puzzle
    attempts = 0

    def reject_first_candidate(database_path: Path, manifest: PuzzleManifest):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise PuzzleValidationError("synthetic rejection")
        return original_validate(database_path, manifest)

    monkeypatch.setattr(generator_module, "validate_puzzle", reject_first_candidate)

    manifest, _ = build_puzzle(0, runtime_paths, max_attempts=2)

    assert attempts == 2
    assert manifest.game_id == 0
    assert GameRepository(runtime_paths).active_game_id() == 0


def test_failed_artifact_install_does_not_activate_partial_game(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_paths = RuntimePaths.from_root(tmp_path / "runtime")
    build_puzzle(0, runtime_paths, seed="active-zero")
    original_replace = Path.replace

    def fail_validation_install(source: Path, target: Path) -> Path:
        if target == runtime_paths.validation_report(1):
            raise PermissionError("synthetic activation failure")
        return original_replace(source, target)

    monkeypatch.setattr(Path, "replace", fail_validation_install)

    with pytest.raises(PermissionError, match="activation failure"):
        build_puzzle(1, runtime_paths, seed="failed-one")

    assert GameRepository(runtime_paths).active_game_id() == 0
    assert not runtime_paths.puzzle_database(1).exists()
    assert not runtime_paths.game_manifest(1).exists()
    assert not runtime_paths.validation_report(1).exists()


def test_controller_playthrough_failure_rejects_candidate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_paths = RuntimePaths.from_root(tmp_path / "runtime")

    def reject_controller(_database_path: Path, _manifest: PuzzleManifest) -> None:
        raise PuzzleValidationError("synthetic controller failure")

    monkeypatch.setattr(
        generator_module,
        "validate_controller_playthroughs",
        reject_controller,
    )

    with pytest.raises(PuzzleValidationError, match="controller failure"):
        build_puzzle(0, runtime_paths, seed="controller-rejected")

    assert not runtime_paths.puzzle_database(0).exists()
    assert not runtime_paths.game_manifest(0).exists()
    assert not runtime_paths.active_game_file.exists()


def test_stage_2_instructions_are_not_stored_in_gameplay_database(
    tmp_path: Path,
) -> None:
    database_path, manifest = _materialize_case(tmp_path)

    raw_database = database_path.read_bytes()

    assert manifest.plan.stage_2_instructions.encode() not in raw_database
    assert manifest.seed.encode() not in raw_database


def test_stage_2_prompt_points_to_culprit_interview_without_copying_clues(
    tmp_path: Path,
) -> None:
    database_path, manifest = _materialize_case(tmp_path)
    with sqlite3.connect(database_path) as connection:
        row = connection.execute(
            "SELECT transcript FROM interview WHERE person_id = ?",
            (manifest.stage_1_answer,),
        ).fetchone()

    assert row is not None
    transcript = str(row[0])
    assert "interview" in manifest.plan.stage_2_instructions.casefold()
    for clue in manifest.plan.stage_2_clues:
        assert clue.source == "interview"
        for value in clue.values.values():
            rendered = f"${value:,}" if clue.clue_id == "income" else str(value)
            assert rendered in transcript
            assert rendered not in manifest.plan.stage_2_instructions


def test_validation_rejects_missing_stage_2_interview_clue(tmp_path: Path) -> None:
    database_path, manifest = _materialize_case(tmp_path)
    vehicle = manifest.plan.clue("vehicle").values
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            UPDATE interview
            SET transcript = REPLACE(transcript, ?, 'unidentified vehicle')
            WHERE person_id = ?
            """,
            (vehicle["car_model"], manifest.stage_1_answer),
        )

    corrupted_manifest = replace(
        manifest,
        database_checksum=database_checksum(database_path),
    )
    with pytest.raises(PuzzleValidationError, match="interview omitted Stage 2 clue"):
        validate_puzzle(database_path, corrupted_manifest)
