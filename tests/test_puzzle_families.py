import sqlite3
from pathlib import Path

import pytest

from agent_sql_holmes.puzzles.generator import build_puzzle
from agent_sql_holmes.puzzles.plans.varied_cases import FAMILY_IDS
from agent_sql_holmes.storage import RuntimePaths


@pytest.mark.parametrize("round_number", range(3))
def test_release_suite_exercises_every_structural_family(
    tmp_path: Path,
    round_number: int,
) -> None:
    paths = RuntimePaths.from_root(tmp_path / f"runtime-{round_number}")
    manifests = [
        build_puzzle(
            game_id,
            paths,
            seed=f"family-release-suite-{round_number}-{game_id}",
        )[0]
        for game_id in range(len(FAMILY_IDS))
    ]

    assert tuple(manifest.plan.family for manifest in manifests) == FAMILY_IDS
    assert len({manifest.plan.fingerprint for manifest in manifests}) == len(FAMILY_IDS)
    assert len({manifest.plan.canonical_stage_1_sql for manifest in manifests}) == len(FAMILY_IDS)
    assert len({manifest.plan.canonical_stage_2_sql for manifest in manifests}) == len(FAMILY_IDS)
    assert len(
        {str(manifest.plan.clue("incident_lookup").values["crime_type"]) for manifest in manifests}
    ) == len(FAMILY_IDS)
    assert len(
        {str(manifest.plan.clue("incident_lookup").values["location"]) for manifest in manifests}
    ) == len(FAMILY_IDS)


def test_adjacent_reshuffles_do_not_repeat_a_family(tmp_path: Path) -> None:
    paths = RuntimePaths.from_root(tmp_path / "runtime")
    families = [
        build_puzzle(game_id, paths, seed=f"adjacent-{game_id}")[0].plan.family
        for game_id in range(12)
    ]

    assert all(first != second for first, second in zip(families, families[1:], strict=False))


@pytest.mark.parametrize("game_id", (1, 2, 3))
def test_each_new_family_requires_both_witness_interviews(
    tmp_path: Path,
    game_id: int,
) -> None:
    paths = RuntimePaths.from_root(tmp_path / "runtime")
    manifest, report = build_puzzle(game_id, paths, seed=f"split-witnesses-{game_id}")
    with sqlite3.connect(paths.puzzle_database(game_id)) as connection:
        transcripts = tuple(
            str(row[0])
            for witness_id in report.witness_ids
            for row in connection.execute(
                "SELECT transcript FROM interview WHERE person_id = ?",
                (witness_id,),
            ).fetchall()
        )

    clue_values = tuple(
        str(value)
        for clue in manifest.plan.stage_1_clues
        if clue.source == "interview"
        for value in clue.values.values()
    )
    combined = " ".join(transcripts)
    assert all(value in combined for value in clue_values)
    assert all(any(value not in transcript for value in clue_values) for transcript in transcripts)
