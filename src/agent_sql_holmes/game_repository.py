from __future__ import annotations

import json
import re
from typing import Any

from agent_sql_holmes.puzzles.generator import build_puzzle
from agent_sql_holmes.puzzles.models import CasePlan, ClueSpec, PuzzleManifest
from agent_sql_holmes.puzzles.schema import GAMEPLAY_TABLES
from agent_sql_holmes.storage import RuntimePaths


class GameRepositoryError(Exception):
    """The active puzzle or its private manifest could not be loaded."""


_MANIFEST_PATTERN = re.compile(r"^manifest_(\d+)\.json$")


def _clue_from_dict(value: dict[str, Any]) -> ClueSpec:
    return ClueSpec(
        clue_id=str(value["clue_id"]),
        stage=int(value["stage"]),
        source=str(value["source"]),
        kind=str(value["kind"]),
        values={
            str(key): item
            for key, item in dict(value["values"]).items()
            if isinstance(item, (str, int))
        },
    )


def _manifest_from_dict(value: dict[str, Any]) -> PuzzleManifest:
    plan_value = dict(value["plan"])
    plan = CasePlan(
        family=str(plan_value["family"]),
        family_version=str(plan_value["family_version"]),
        renderer_version=str(plan_value["renderer_version"]),
        difficulty_profile=str(plan_value["difficulty_profile"]),
        incident_family=str(plan_value["incident_family"]),
        stage_1_instructions=str(plan_value["stage_1_instructions"]),
        stage_2_instructions=str(plan_value["stage_2_instructions"]),
        stage_1_clues=tuple(_clue_from_dict(dict(clue)) for clue in plan_value["stage_1_clues"]),
        stage_2_clues=tuple(_clue_from_dict(dict(clue)) for clue in plan_value["stage_2_clues"]),
        fingerprint=str(plan_value["fingerprint"]),
        canonical_stage_1_sql=str(plan_value["canonical_stage_1_sql"]),
        canonical_stage_2_sql=str(plan_value["canonical_stage_2_sql"]),
    )
    return PuzzleManifest(
        game_id=int(value["game_id"]),
        seed=str(value["seed"]),
        schema_version=str(value["schema_version"]),
        database_checksum=str(value["database_checksum"]),
        stage_1_answer=int(value["stage_1_answer"]),
        stage_2_answer=int(value["stage_2_answer"]),
        plan=plan,
    )


class GameRepository:
    def __init__(self, runtime_paths: RuntimePaths) -> None:
        self.paths = runtime_paths

    def ensure_active_game(self) -> PuzzleManifest:
        try:
            return self.active_manifest()
        except GameRepositoryError:
            if any(self.paths.state.glob("manifest_*.json")):
                raise
            build_puzzle(0, self.paths)
            return self.active_manifest()

    def active_game_id(self) -> int:
        game_ids: list[int] = []
        for path in self.paths.state.glob("manifest_*.json"):
            match = _MANIFEST_PATTERN.fullmatch(path.name)
            if match and self.paths.puzzle_database(int(match.group(1))).is_file():
                game_ids.append(int(match.group(1)))
        if not game_ids:
            raise GameRepositoryError("No validated active puzzle is available")
        return max(game_ids)

    def active_manifest(self) -> PuzzleManifest:
        return self.load_manifest(self.active_game_id())

    def load_manifest(self, game_id: int) -> PuzzleManifest:
        path = self.paths.game_manifest(game_id)
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            manifest = _manifest_from_dict(dict(value))
        except (FileNotFoundError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise GameRepositoryError(f"Private manifest for game {game_id} is invalid") from exc
        if manifest.game_id != game_id:
            raise GameRepositoryError("Manifest game ID does not match its filename")
        if not self.paths.puzzle_database(game_id).is_file():
            raise GameRepositoryError(f"Puzzle database for game {game_id} is missing")
        return manifest

    def public_game(self) -> dict[str, object]:
        manifest = self.active_manifest()
        return self.public_manifest(manifest)

    def public_games(self) -> list[dict[str, object]]:
        games: list[dict[str, object]] = []
        for game_id in range(self.active_game_id(), -1, -1):
            try:
                games.append(self.public_manifest(self.load_manifest(game_id)))
            except GameRepositoryError:
                continue
        return games

    @staticmethod
    def public_manifest(manifest: PuzzleManifest) -> dict[str, object]:
        return {
            "game_id": manifest.game_id,
            "difficulty": manifest.plan.difficulty_profile,
            "schema_version": manifest.schema_version,
            "schema": {table: list(columns) for table, columns in sorted(GAMEPLAY_TABLES.items())},
        }
