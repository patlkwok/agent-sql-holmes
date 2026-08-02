from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class ClueSpec:
    clue_id: str
    stage: int
    source: str
    kind: str
    values: dict[str, str | int]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CasePlan:
    family: str
    family_version: str
    renderer_version: str
    difficulty_profile: str
    incident_family: str
    stage_1_instructions: str
    stage_2_instructions: str
    stage_1_clues: tuple[ClueSpec, ...]
    stage_2_clues: tuple[ClueSpec, ...]
    fingerprint: str
    canonical_stage_1_sql: str
    canonical_stage_2_sql: str

    def clue(self, clue_id: str) -> ClueSpec:
        for clue in (*self.stage_1_clues, *self.stage_2_clues):
            if clue.clue_id == clue_id:
                return clue
        raise KeyError(f"Unknown clue: {clue_id}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PuzzleManifest:
    game_id: int
    seed: str
    schema_version: str
    database_checksum: str
    stage_1_answer: int
    stage_2_answer: int
    plan: CasePlan

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GeneratedCase:
    plan: CasePlan
    stage_1_answer: int
    stage_2_answer: int
    rows: dict[str, list[dict[str, str | int]]]
