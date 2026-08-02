from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Any, Literal

from agent_sql_holmes.agent_runner import validate_action_arguments
from agent_sql_holmes.game_repository import GameRepository
from agent_sql_holmes.puzzles.models import PuzzleManifest
from agent_sql_holmes.puzzles.validator import PuzzleValidationError, canonical_parameters
from agent_sql_holmes.runs import RunService
from agent_sql_holmes.storage import RuntimePaths


def _sql_literal(value: str | int) -> str:
    if isinstance(value, int):
        return str(value)
    return "'" + value.replace("'", "''") + "'"


def _concrete_sql(sql: str, parameters: dict[str, str | int]) -> str:
    rendered = sql
    for name in sorted(parameters, key=len, reverse=True):
        rendered = rendered.replace(f":{name}", _sql_literal(parameters[name]))
    return rendered


def _latest_query_payload(snapshot: dict[str, Any]) -> dict[str, Any]:
    for event in reversed(snapshot["events"]):
        if event["type"] == "sql_completed":
            return dict(event["payload"])
    raise PuzzleValidationError("Controller playthrough did not record a SQL result")


def _require_answer_row(snapshot: dict[str, Any], expected_id: int, stage: int) -> None:
    payload = _latest_query_payload(snapshot)
    rows = payload.get("rows")
    if payload.get("ok") is not True or rows != [[expected_id]]:
        raise PuzzleValidationError(
            f"Controller Stage {stage} canonical query did not return the unique answer"
        )


def _playthrough(
    runs: RunService,
    manifest: PuzzleManifest,
    participant_type: Literal["human", "agent"],
) -> None:
    is_agent = participant_type == "agent"
    run = runs.create_run(
        participant_type,
        display_name="Candidate controller validator",
        model_id="internal/controller-validator" if is_agent else None,
        purpose="semantic_validation" if is_agent else "benchmark",
    )
    run_id = str(run["run_id"])
    if manifest.plan.stage_2_instructions in json.dumps(run):
        raise PuzzleValidationError("Controller exposed Stage 2 before the stage gate")

    stage_1_parameters, stage_2_parameters = canonical_parameters(manifest.plan)
    stage_1_sql = _concrete_sql(manifest.plan.canonical_stage_1_sql, stage_1_parameters)
    stage_2_sql = _concrete_sql(manifest.plan.canonical_stage_2_sql, stage_2_parameters)
    interview_sql = (
        "SELECT transcript FROM interview "
        f"WHERE person_id = {manifest.stage_1_answer}"
    )

    def query(sql: str, request_id: str) -> dict[str, Any]:
        if is_agent:
            arguments = validate_action_arguments("query_sql", json.dumps({"sql": sql}))
            sql = str(arguments["sql"])
        return runs.execute_sql(
            run_id,
            sql,
            internal_agent=is_agent,
            request_id=request_id,
        )

    def answer(stage: int, person_id: int, request_id: str) -> dict[str, Any]:
        if is_agent:
            arguments = validate_action_arguments(
                f"submit_stage_{stage}",
                json.dumps({"person_id": person_id}),
            )
            person_id = int(arguments["person_id"])
        return runs.submit_answer(
            run_id,
            person_id,
            internal_agent=is_agent,
            stage=stage,
            request_id=request_id,
        ).snapshot

    _require_answer_row(
        query(stage_1_sql, f"{participant_type}-stage-1-query"),
        manifest.stage_1_answer,
        1,
    )
    stage_2 = answer(1, manifest.stage_1_answer, f"{participant_type}-stage-1-answer")
    if (
        stage_2["current_stage"] != 2
        or stage_2["instructions"] != manifest.plan.stage_2_instructions
    ):
        raise PuzzleValidationError("Controller did not unlock the correct Stage 2 package")
    interview = query(interview_sql, f"{participant_type}-interview-query")
    interview_payload = _latest_query_payload(interview)
    if interview_payload.get("ok") is not True or len(interview_payload.get("rows", [])) != 1:
        raise PuzzleValidationError("Controller could not retrieve the Stage 1 interview")
    _require_answer_row(
        query(stage_2_sql, f"{participant_type}-stage-2-query"),
        manifest.stage_2_answer,
        2,
    )
    completed = answer(2, manifest.stage_2_answer, f"{participant_type}-stage-2-answer")
    if completed["status"] != "completed":
        raise PuzzleValidationError("Controller playthrough did not complete the puzzle")


def validate_controller_playthroughs(
    database_path: Path,
    manifest: PuzzleManifest,
) -> None:
    """Exercise a candidate through staged public human and reference-action contracts."""
    with tempfile.TemporaryDirectory(prefix="agent-sql-holmes-controller-") as root_text:
        paths = RuntimePaths.from_root(Path(root_text))
        paths.ensure_directories()
        shutil.copy2(database_path, paths.puzzle_database(manifest.game_id))
        paths.game_manifest(manifest.game_id).write_text(
            json.dumps(manifest.to_dict(), sort_keys=True),
            encoding="utf-8",
        )
        paths.validation_report(manifest.game_id).write_text("{}\n", encoding="utf-8")
        paths.active_game_file.write_text(
            json.dumps({"game_id": manifest.game_id}),
            encoding="utf-8",
        )
        games = GameRepository(paths)
        runs = RunService(paths.results_database, games)
        _playthrough(runs, manifest, "human")
        _playthrough(runs, manifest, "agent")
