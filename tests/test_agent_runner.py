from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from agent_sql_holmes.agent_runner import run_reference_agent, validate_action_arguments
from agent_sql_holmes.game_repository import GameRepository
from agent_sql_holmes.local_settings import LocalSettingsStore
from agent_sql_holmes.openrouter import (
    OpenRouterChatCompletion,
    OpenRouterToolCall,
)
from agent_sql_holmes.puzzles.generator import build_puzzle
from agent_sql_holmes.runs import RunService
from agent_sql_holmes.storage import RuntimePaths


def test_reference_agent_uses_shared_stage_gated_actions(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    paths = RuntimePaths.from_root(tmp_path / "runtime")
    build_puzzle(0, paths, seed="agent-controller-seed")
    games = GameRepository(paths)
    manifest = games.active_manifest()
    runs = RunService(paths.results_database, games)
    settings = LocalSettingsStore(paths)
    settings.store_openrouter_key("test-key")
    run = runs.create_run(
        "agent",
        display_name="example/tool-model",
        model_id="example/tool-model",
    )
    calls = (
        ("query_sql", {"sql": "SELECT id, name FROM person LIMIT 2"}),
        ("submit_stage_1", {"person_id": manifest.stage_1_answer}),
        (
            "query_sql",
            {
                "sql": (
                    f"SELECT transcript FROM interview WHERE person_id = {manifest.stage_1_answer}"
                )
            },
        ),
        ("submit_stage_2", {"person_id": manifest.stage_2_answer}),
    )
    captured_messages: list[list[dict[str, Any]]] = []

    async def fake_chat(
        api_key: str,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> OpenRouterChatCompletion:
        del api_key, model, tools
        captured_messages.append(json.loads(json.dumps(messages)))
        name, arguments = calls[len(captured_messages) - 1]
        tool_call = OpenRouterToolCall(
            id=f"call-{len(captured_messages)}",
            name=name,
            arguments=json.dumps(arguments),
        )
        return OpenRouterChatCompletion(
            assistant_message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": tool_call.id,
                        "type": "function",
                        "function": {
                            "name": tool_call.name,
                            "arguments": tool_call.arguments,
                        },
                    }
                ],
            },
            tool_call=tool_call,
            finish_reason="tool_calls",
            usage={
                "prompt_tokens": 7,
                "completion_tokens": 3,
                "reasoning_tokens": 0,
                "cached_tokens": 0,
                "total_tokens": 10,
                "cost_usd": "0.001",
            },
        )

    monkeypatch.setattr(
        "agent_sql_holmes.agent_runner.send_openrouter_chat",
        fake_chat,
    )

    asyncio.run(
        run_reference_agent(
            run["run_id"],
            model="example/tool-model",
            runs=runs,
            local_settings=settings,
        )
    )

    snapshot = runs.snapshot(run["run_id"])
    assert snapshot["status"] == "completed"
    assert snapshot["metrics"]["model_requests"] == 4
    assert snapshot["metrics"]["total_tokens"] == 40
    assert manifest.plan.stage_2_instructions not in json.dumps(captured_messages[0])
    assert manifest.plan.stage_2_instructions in json.dumps(captured_messages[2])
    assert not any(
        event["type"] == "agent_status" and "reasoning" in json.dumps(event).lower()
        for event in snapshot["events"]
    )


@pytest.mark.parametrize(
    ("name", "arguments"),
    (
        ("query_sql", '{"sql":"SELECT 1","url":"https://example.com"}'),
        ("submit_stage_1", '{"person_id":true}'),
        ("inspect_schema", '{"unexpected":1}'),
        ("unknown_action", "{}"),
    ),
)
def test_agent_action_arguments_are_strictly_validated(name: str, arguments: str) -> None:
    with pytest.raises(ValueError):
        validate_action_arguments(name, arguments)


def test_valid_agent_action_arguments_are_normalized() -> None:
    assert validate_action_arguments("query_sql", '{"sql":"SELECT 1"}') == {
        "sql": "SELECT 1"
    }
