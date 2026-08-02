from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from agent_sql_holmes.config import settings
from agent_sql_holmes.game_repository import GameRepository
from agent_sql_holmes.main import _model_is_eligible, app
from agent_sql_holmes.openrouter import OpenRouterModel
from agent_sql_holmes.puzzles.generator import build_puzzle
from agent_sql_holmes.runs import RunService
from agent_sql_holmes.storage import RuntimePaths


def test_human_gameplay_api_playthrough_preserves_stage_gate(tmp_path: Path) -> None:
    paths = RuntimePaths.from_root(tmp_path / "runtime")
    build_puzzle(0, paths, seed="api-playthrough-seed")
    games = GameRepository(paths)
    manifest = games.active_manifest()
    runs = RunService(paths.results_database, games)

    app.state.runtime_root_override = tmp_path / "app-runtime"
    try:
        with TestClient(app) as client:
            client.app.state.games = games
            client.app.state.runs = runs

            game_response = client.get("/api/game")
            start_response = client.post(
                "/api/runs/human",
                json={"display_name": "API Detective"},
            )
            run_id = start_response.json()["run_id"]
            query_response = client.post(
                f"/api/runs/{run_id}/query",
                json={"sql": "SELECT id, name FROM person LIMIT 2"},
            )
            wrong_response = client.post(
                f"/api/runs/{run_id}/answer",
                json={"person_id": -1},
            )
            stage_1_response = client.post(
                f"/api/runs/{run_id}/answer",
                json={"person_id": manifest.stage_1_answer},
            )
            stage_2_response = client.post(
                f"/api/runs/{run_id}/answer",
                json={"person_id": manifest.stage_2_answer},
            )
    finally:
        del app.state.runtime_root_override

    assert game_response.status_code == 200
    assert start_response.status_code == 200
    assert query_response.status_code == 200
    assert query_response.json()["metrics"]["sql_calls"] == 1
    assert manifest.plan.stage_2_instructions not in json.dumps(wrong_response.json())
    assert stage_1_response.json()["run"]["instructions"] == (manifest.plan.stage_2_instructions)
    assert stage_2_response.json()["completed"] is True


def test_history_leaderboard_and_reshuffle_endpoints(tmp_path: Path) -> None:
    runtime_root = tmp_path / "app-runtime"
    app.state.runtime_root_override = runtime_root
    try:
        with TestClient(app) as client:
            games: GameRepository = client.app.state.games
            manifest = games.active_manifest()
            start = client.post("/api/runs/human", json={"display_name": "API Detective"})
            run_id = start.json()["run_id"]
            client.post(
                f"/api/runs/{run_id}/answer",
                json={"person_id": manifest.stage_1_answer},
            )
            client.post(
                f"/api/runs/{run_id}/answer",
                json={"person_id": manifest.stage_2_answer},
            )

            history = client.get("/api/history")
            leaderboard = client.get(
                "/api/games/0/leaderboard",
                params={
                    "participant_type": "human",
                    "aggregation": "best",
                    "ranking": "time",
                },
            )
            reshuffle = client.post("/api/game/reshuffle")
            games_after = client.get("/api/games")
    finally:
        del app.state.runtime_root_override

    assert history.status_code == 200
    assert history.json()["runs"][0]["run_id"] == run_id
    assert leaderboard.status_code == 200
    assert leaderboard.json()["rows"][0]["identity"] == "API Detective"
    assert reshuffle.status_code == 200
    assert reshuffle.json()["game_id"] == 1
    assert (runtime_root / "puzzles" / "puzzle_0.db").is_file()
    assert (runtime_root / "puzzles" / "puzzle_1.db").is_file()
    assert [game["game_id"] for game in games_after.json()["games"]] == [1, 0]


def test_clear_history_endpoint_reopens_empty_results_and_fresh_game_zero(
    tmp_path: Path,
) -> None:
    runtime_root = tmp_path / "app-runtime"
    app.state.runtime_root_override = runtime_root
    try:
        with TestClient(app) as client:
            games: GameRepository = client.app.state.games
            manifest = games.active_manifest()
            start = client.post("/api/runs/human", json={"display_name": "Reset Me"})
            run_id = start.json()["run_id"]
            client.post(
                f"/api/runs/{run_id}/answer",
                json={"person_id": manifest.stage_1_answer},
            )
            client.post(
                f"/api/runs/{run_id}/answer",
                json={"person_id": manifest.stage_2_answer},
            )
            client.put(
                "/api/settings/openrouter-key",
                json={"api_key": "preserved-test-key"},
            )

            reset = client.post(
                "/api/settings/clear-history",
                json={"confirmation": "CLEAR ALL HISTORY"},
            )
            history = client.get("/api/history")
            game = client.get("/api/game")
            settings = client.get("/api/settings")
    finally:
        del app.state.runtime_root_override

    assert reset.status_code == 200
    assert history.json()["total"] == 0
    assert game.json()["game_id"] == 0
    assert settings.json()["api_key_configured"] is True
    assert tuple(path.name for path in (runtime_root / "puzzles").iterdir()) == ("puzzle_0.db",)


def test_application_starts_in_recovery_mode_when_puzzles_are_missing(
    tmp_path: Path,
) -> None:
    runtime_root = tmp_path / "app-runtime"
    paths = RuntimePaths.from_root(runtime_root)
    build_puzzle(0, paths, seed="interrupted-reset-game")
    paths.puzzle_database(0).unlink()

    app.state.runtime_root_override = runtime_root
    try:
        with TestClient(app) as client:
            unavailable_game = client.get("/api/game")
            settings = client.get("/api/settings")
            reset = client.post(
                "/api/settings/clear-history",
                json={"confirmation": "CLEAR ALL HISTORY"},
            )
            recovered_game = client.get("/api/game")
    finally:
        del app.state.runtime_root_override

    assert unavailable_game.status_code == 503
    assert "Clear All History again" in unavailable_game.json()["detail"]
    assert settings.status_code == 200
    assert reset.status_code == 200
    assert recovered_game.status_code == 200
    assert recovered_game.json()["game_id"] == 0


def test_agent_model_is_selected_per_run_and_rechecked_for_tool_support(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    async def fake_models(_api_key: str) -> tuple[OpenRouterModel, ...]:
        return (
            OpenRouterModel("example/tool", "Tool Model", None, None, None, True),
            OpenRouterModel("example/text", "Text Model", None, None, None, False),
        )

    async def fake_agent(*args: Any, **kwargs: Any) -> None:
        del args, kwargs

    monkeypatch.setattr("agent_sql_holmes.main.fetch_openrouter_models", fake_models)
    monkeypatch.setattr("agent_sql_holmes.main.run_reference_agent", fake_agent)
    app.state.runtime_root_override = tmp_path / "app-runtime"
    try:
        with TestClient(app) as client:
            client.app.state.local_settings.store_openrouter_key("test-key")
            selected = client.post(
                "/api/runs/agent",
                json={"model_id": "example/tool"},
            )
            rejected = client.post(
                "/api/runs/agent",
                json={"model_id": "example/text"},
            )
    finally:
        del app.state.runtime_root_override

    assert selected.status_code == 200
    assert selected.json()["model_id"] == "example/tool"
    assert rejected.status_code == 422
    assert "supports tools" in rejected.json()["detail"]


def test_optional_model_allowlist_restricts_other_tool_models(monkeypatch: Any) -> None:
    allowed = OpenRouterModel("example/allowed", "Allowed", None, None, None, True)
    blocked = OpenRouterModel("example/blocked", "Blocked", None, None, None, True)
    monkeypatch.setattr(settings, "allowed_openrouter_models", "example/allowed")

    assert _model_is_eligible(allowed) is True
    assert _model_is_eligible(blocked) is False


def test_reshuffle_can_start_an_unranked_semantic_playthrough(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    async def fake_models(_api_key: str) -> tuple[OpenRouterModel, ...]:
        return (OpenRouterModel("example/validator", "Validator", None, None, None, True),)

    async def fake_agent(run_id: str, **kwargs: Any) -> None:
        runs: RunService = kwargs["runs"]
        runs.fail_agent(run_id, "test_finished")

    monkeypatch.setattr("agent_sql_holmes.main.fetch_openrouter_models", fake_models)
    monkeypatch.setattr("agent_sql_holmes.main.run_reference_agent", fake_agent)
    app.state.runtime_root_override = tmp_path / "app-runtime"
    try:
        with TestClient(app) as client:
            store = client.app.state.local_settings
            store.store_openrouter_key("test-key")
            store.save_preferences(
                default_agent_model="example/validator",
                default_validation_model="example/validator",
                semantic_validation_enabled=True,
            )
            response = client.post("/api/game/reshuffle")
            run_id = response.json()["semantic_validation_run_id"]
            run = client.get(f"/api/history/{run_id}")
            leaderboard = client.get("/api/games/1/leaderboard?participant_type=agent")
    finally:
        del app.state.runtime_root_override

    assert response.status_code == 200
    assert run.json()["run_purpose"] == "semantic_validation"
    assert run.json()["rank_eligible"] is False
    assert leaderboard.json()["rows"] == []


def test_active_run_discovery_incremental_events_and_clean_shutdown(
    tmp_path: Path,
) -> None:
    runtime_root = tmp_path / "app-runtime"
    app.state.runtime_root_override = runtime_root
    try:
        with TestClient(app) as client:
            created = client.post(
                "/api/runs/human",
                json={"display_name": "Reconnect Me"},
            ).json()
            run_id = created["run_id"]
            active = client.get("/api/runs/active")
            client.post(
                f"/api/runs/{run_id}/query",
                json={"sql": "SELECT 1", "request_id": "reconnect-query"},
            )
            delta = client.get(
                f"/api/runs/{run_id}/events",
                params={"after_sequence": 2},
            )
    finally:
        del app.state.runtime_root_override

    assert active.status_code == 200
    assert active.json()["runs"][0]["run_id"] == run_id
    assert delta.status_code == 200
    assert all(event["sequence"] > 2 for event in delta.json()["events"])
    paths = RuntimePaths.from_root(runtime_root)
    shutdown_run = RunService(paths.results_database, GameRepository(paths)).snapshot(run_id)
    assert shutdown_run["termination_reason"] == "server_shutdown"
    assert shutdown_run["events"][-1]["type"] == "run_failed"


def test_history_filters_and_termination_distribution(tmp_path: Path) -> None:
    runtime_root = tmp_path / "app-runtime"
    app.state.runtime_root_override = runtime_root
    try:
        with TestClient(app) as client:
            games: GameRepository = client.app.state.games
            manifest = games.active_manifest()
            alice = client.post(
                "/api/runs/human",
                json={"display_name": "Alice Investigator"},
            ).json()
            client.post(
                f"/api/runs/{alice['run_id']}/answer",
                json={
                    "person_id": manifest.stage_1_answer,
                    "stage": 1,
                    "request_id": "alice-stage-1",
                },
            )
            client.post(
                f"/api/runs/{alice['run_id']}/answer",
                json={
                    "person_id": manifest.stage_2_answer,
                    "stage": 2,
                    "request_id": "alice-stage-2",
                },
            )
            bob = client.post(
                "/api/runs/human",
                json={"display_name": "Bob Investigator"},
            ).json()
            client.post(f"/api/runs/{bob['run_id']}/stop")
            started_date = datetime.now(UTC).date().isoformat()
            filtered = client.get(
                "/api/history",
                params={
                    "game_id": 0,
                    "identity": "Alice",
                    "participant_type": "human",
                    "run_status": "completed",
                    "started_from": started_date,
                    "started_to": started_date,
                },
            )
            all_history = client.get("/api/history", params={"game_id": 0})
    finally:
        del app.state.runtime_root_override

    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["runs"][0]["display_name"] == "Alice Investigator"
    distribution = all_history.json()["termination_distribution"]
    assert {item["status"] for item in distribution} == {"completed", "failed"}
    assert any(item["reason"] == "user_stopped" for item in distribution)
