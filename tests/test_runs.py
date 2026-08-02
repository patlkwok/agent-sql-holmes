from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

import agent_sql_holmes.runs as runs_module
from agent_sql_holmes.game_repository import GameRepository
from agent_sql_holmes.puzzles.generator import build_puzzle
from agent_sql_holmes.runs import RunConflictError, RunService
from agent_sql_holmes.storage import RuntimePaths


@pytest.fixture
def run_environment(tmp_path: Path) -> tuple[RunService, GameRepository]:
    paths = RuntimePaths.from_root(tmp_path / "runtime")
    build_puzzle(0, paths, seed="run-service-seed")
    games = GameRepository(paths)
    return RunService(paths.results_database, games), games


def test_human_run_hides_stage_2_until_correct_stage_1(
    run_environment: tuple[RunService, GameRepository],
) -> None:
    runs, games = run_environment
    manifest = games.active_manifest()
    run = runs.create_run("human", display_name="Detective")

    assert run["current_stage"] == 1
    assert run["instructions"] == manifest.plan.stage_1_instructions
    assert manifest.plan.stage_2_instructions not in json.dumps(run)

    wrong = runs.submit_answer(run["run_id"], -1)
    assert wrong.correct is False
    assert wrong.snapshot["current_stage"] == 1
    assert manifest.plan.stage_2_instructions not in json.dumps(wrong.snapshot)

    stage_1 = runs.submit_answer(run["run_id"], manifest.stage_1_answer)
    assert stage_1.correct is True
    assert stage_1.snapshot["current_stage"] == 2
    assert stage_1.snapshot["instructions"] == manifest.plan.stage_2_instructions

    stage_2 = runs.submit_answer(run["run_id"], manifest.stage_2_answer)
    assert stage_2.correct is True
    assert stage_2.completed is True
    assert stage_2.snapshot["status"] == "completed"
    assert runs.active_count() == 0


def test_semantic_validation_run_is_persisted_but_not_ranked(
    run_environment: tuple[RunService, GameRepository],
) -> None:
    runs, games = run_environment
    manifest = games.active_manifest()
    validation_run = runs.create_run(
        "agent",
        display_name="example/validator",
        model_id="example/validator",
        purpose="semantic_validation",
    )

    runs.submit_answer(
        validation_run["run_id"],
        manifest.stage_1_answer,
        internal_agent=True,
    )
    completed = runs.submit_answer(
        validation_run["run_id"],
        manifest.stage_2_answer,
        internal_agent=True,
    )

    assert completed.completed is True
    assert completed.snapshot["run_purpose"] == "semantic_validation"
    assert completed.snapshot["rank_eligible"] is False
    assert runs.list_history()["total"] == 1
    assert (
        runs.leaderboard(
            manifest.game_id,
            "agent",
            aggregation="best",
            ranking="time",
        )["rows"]
        == []
    )


def test_queries_and_failures_are_counted_without_modifying_puzzle(
    run_environment: tuple[RunService, GameRepository],
) -> None:
    runs, games = run_environment
    run = runs.create_run("human", display_name="Detective")
    database_path = games.paths.puzzle_database(0)
    checksum_before = database_path.read_bytes()

    successful = runs.execute_sql(run["run_id"], "SELECT id, name FROM person LIMIT 2")
    rejected = runs.execute_sql(run["run_id"], "DELETE FROM person")

    assert successful["metrics"]["sql_calls"] == 1
    assert rejected["metrics"]["sql_calls"] == 2
    assert rejected["metrics"]["invalid_sql_calls"] == 1
    assert rejected["events"][-1]["payload"]["ok"] is False
    assert database_path.read_bytes() == checksum_before


def test_duplicate_sql_request_is_counted_and_executed_once(
    run_environment: tuple[RunService, GameRepository],
) -> None:
    runs, _ = run_environment
    run = runs.create_run("human", display_name="Idempotent Query")

    first = runs.execute_sql(run["run_id"], "SELECT 1", request_id="same-query")
    duplicate = runs.execute_sql(run["run_id"], "SELECT 1", request_id="same-query")

    assert first["metrics"]["sql_calls"] == 1
    assert duplicate["metrics"]["sql_calls"] == 1
    assert sum(event["type"] == "sql_submitted" for event in duplicate["events"]) == 1
    assert sum(event["type"] == "sql_completed" for event in duplicate["events"]) == 1
    with pytest.raises(RunConflictError, match="different operation"):
        runs.execute_sql(run["run_id"], "SELECT 2", request_id="same-query")


def test_duplicate_and_concurrent_stage_one_answers_do_not_reach_stage_two(
    run_environment: tuple[RunService, GameRepository],
) -> None:
    runs, games = run_environment
    manifest = games.active_manifest()
    run = runs.create_run("human", display_name="Idempotent Answer")

    first = runs.submit_answer(
        run["run_id"],
        manifest.stage_1_answer,
        stage=1,
        request_id="stage-one",
    )
    duplicate = runs.submit_answer(
        run["run_id"],
        manifest.stage_1_answer,
        stage=1,
        request_id="stage-one",
    )

    assert first.correct is True
    assert duplicate.correct is True
    assert duplicate.snapshot["current_stage"] == 2
    assert sum(event["type"] == "answer_evaluated" for event in duplicate.snapshot["events"]) == 1

    second_run = runs.create_run("human", display_name="Concurrent Answer")

    def submit(request_id: str) -> str:
        try:
            runs.submit_answer(
                second_run["run_id"],
                manifest.stage_1_answer,
                stage=1,
                request_id=request_id,
            )
            return "accepted"
        except RunConflictError:
            return "rejected"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = tuple(executor.map(submit, ("concurrent-a", "concurrent-b")))

    concurrent_snapshot = runs.snapshot(second_run["run_id"])
    assert sorted(outcomes) == ["accepted", "rejected"]
    assert concurrent_snapshot["current_stage"] == 2
    assert concurrent_snapshot["metrics"]["incorrect_attempts"] == 0
    assert sum(
        event["type"] == "answer_evaluated" for event in concurrent_snapshot["events"]
    ) == 1


def test_agent_run_is_read_only_to_external_gameplay_actions(
    run_environment: tuple[RunService, GameRepository],
) -> None:
    runs, _ = run_environment
    run = runs.create_run(
        "agent",
        display_name="example/model",
        model_id="example/model",
    )

    with pytest.raises(RunConflictError, match="read-only"):
        runs.execute_sql(run["run_id"], "SELECT 1")
    with pytest.raises(RunConflictError, match="read-only"):
        runs.submit_answer(run["run_id"], 1)


def test_three_wrong_answers_end_run_without_stage_2_leakage(
    run_environment: tuple[RunService, GameRepository],
) -> None:
    runs, games = run_environment
    manifest = games.active_manifest()
    run = runs.create_run("human", display_name="Detective")

    for _ in range(3):
        result = runs.submit_answer(run["run_id"], -1)

    assert result.snapshot["status"] == "failed"
    assert result.snapshot["termination_reason"] == "answer_attempt_limit"
    assert manifest.plan.stage_2_instructions not in json.dumps(result.snapshot)


def test_history_and_separate_leaderboards_include_saved_metrics(
    run_environment: tuple[RunService, GameRepository],
) -> None:
    runs, games = run_environment
    manifest = games.active_manifest()

    human = runs.create_run("human", display_name="Detective")
    runs.execute_sql(human["run_id"], "SELECT id FROM person LIMIT 1")
    runs.submit_answer(human["run_id"], manifest.stage_1_answer)
    runs.submit_answer(human["run_id"], manifest.stage_2_answer)

    agent = runs.create_run(
        "agent",
        display_name="example/model",
        model_id="example/model",
    )
    runs.execute_sql(agent["run_id"], "SELECT id FROM person LIMIT 1", internal_agent=True)
    runs.add_model_usage(agent["run_id"], {"total_tokens": 123, "cost_usd": "0.0042"})
    runs.submit_answer(
        agent["run_id"],
        manifest.stage_1_answer,
        internal_agent=True,
    )
    runs.submit_answer(
        agent["run_id"],
        manifest.stage_2_answer,
        internal_agent=True,
    )

    history = runs.list_history()
    human_board = runs.leaderboard(
        0,
        "human",
        aggregation="best",
        ranking="time",
    )
    agent_board = runs.leaderboard(
        0,
        "agent",
        aggregation="average",
        ranking="sql_calls",
    )

    assert history["total"] == 2
    assert {run["status"] for run in history["runs"]} == {"completed"}
    assert human_board["rows"][0]["identity"] == "Detective"
    assert human_board["rows"][0]["sql_calls"] == 1
    assert agent_board["rows"][0]["identity"] == "example/model"
    assert agent_board["rows"][0]["total_tokens"] == 123
    assert agent_board["rows"][0]["cost_usd"] == "0.0042"
    agent_detail = runs.snapshot(agent["run_id"])
    assert agent_detail["metrics"]["stage_1_duration_ms"] is not None
    assert agent_detail["metrics"]["stage_2_duration_ms"] is not None
    assert agent_detail["metrics"]["sql_execution_ms"] > 0
    assert any(event["type"] == "sql_submitted" for event in agent_detail["events"])
    with sqlite3.connect(games.paths.results_database) as connection:
        metadata = connection.execute(
            """
            SELECT database_checksum, reference_agent_version, model_parameters_json
            FROM runs WHERE run_id = ?
            """,
            (agent["run_id"],),
        ).fetchone()
    assert metadata is not None
    assert metadata[0] == manifest.database_checksum
    assert metadata[1] == "reference-agent-v1"
    assert json.loads(metadata[2])["temperature"] == 0


def test_terminal_run_rejects_a_changed_puzzle_database(
    run_environment: tuple[RunService, GameRepository],
) -> None:
    runs, games = run_environment
    manifest = games.active_manifest()
    run = runs.create_run("human", display_name="Integrity Test")
    runs.submit_answer(run["run_id"], manifest.stage_1_answer)
    with games.paths.puzzle_database(manifest.game_id).open("ab") as puzzle_file:
        puzzle_file.write(b"changed")

    result = runs.submit_answer(run["run_id"], manifest.stage_2_answer)

    assert result.completed is False
    assert result.snapshot["status"] == "failed"
    assert result.snapshot["termination_reason"] == "puzzle_integrity_error"


def test_terminal_events_and_metric_reconciliation_are_specific(
    run_environment: tuple[RunService, GameRepository],
) -> None:
    runs, _ = run_environment
    stopped = runs.create_run("human", display_name="Stopped")
    stopped_snapshot = runs.stop_run(stopped["run_id"])
    assert stopped_snapshot["events"][-1]["type"] == "run_stopped"

    exhausted = runs.create_run("human", display_name="Exhausted")
    for attempt in range(3):
        result = runs.submit_answer(
            exhausted["run_id"],
            -1,
            stage=1,
            request_id=f"wrong-{attempt}",
        )
    event_types = [event["type"] for event in result.snapshot["events"]]
    assert "budget_warning" in event_types
    assert event_types[-1] == "budget_exhausted"

    queried = runs.create_run("human", display_name="Reconciled")
    runs.execute_sql(queried["run_id"], "SELECT 1", request_id="reconcile-query")
    with sqlite3.connect(runs._database) as connection:
        connection.execute(
            "UPDATE runs SET sql_calls = 99, sql_execution_ms = 0 WHERE run_id = ?",
            (queried["run_id"],),
        )
    reconciled = runs.reconcile_run_metrics(queried["run_id"])
    assert reconciled["metrics"]["sql_calls"] == 1
    assert reconciled["metrics"]["sql_execution_ms"] > 0


def test_results_connections_are_explicitly_closed(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    paths = RuntimePaths.from_root(tmp_path / "runtime")
    build_puzzle(0, paths, seed="connection-lifecycle-seed")
    games = GameRepository(paths)
    original_connect = sqlite3.connect
    open_connections = 0

    class TrackingConnection(sqlite3.Connection):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            nonlocal open_connections
            super().__init__(*args, **kwargs)
            open_connections += 1

        def close(self) -> None:
            nonlocal open_connections
            if open_connections > 0:
                open_connections -= 1
            super().close()

    def tracking_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        kwargs["factory"] = TrackingConnection
        return original_connect(*args, **kwargs)

    monkeypatch.setattr(runs_module.sqlite3, "connect", tracking_connect)
    runs = RunService(paths.results_database, games)
    run = runs.create_run("human", display_name="Connection Test")
    runs.list_history()
    runs.leaderboard(0, "human", aggregation="best", ranking="time")
    runs.snapshot(run["run_id"])
    runs.stop_run(run["run_id"])

    assert open_connections == 0
