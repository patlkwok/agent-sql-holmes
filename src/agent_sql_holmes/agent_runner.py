from __future__ import annotations

import json
import time
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx2

from agent_sql_holmes.local_settings import LocalSettingsStore
from agent_sql_holmes.openrouter import send_openrouter_chat
from agent_sql_holmes.runs import RunConflictError, RunService

MAX_MODEL_REQUESTS = 24
MAX_TOTAL_TOKENS = 100_000
MAX_COST_USD = Decimal("10")


def _tools() -> list[dict[str, Any]]:
    empty_parameters = {"type": "object", "properties": {}, "additionalProperties": False}
    return [
        {
            "type": "function",
            "function": {
                "name": "inspect_schema",
                "description": "Inspect all available gameplay tables and columns.",
                "parameters": empty_parameters,
            },
        },
        {
            "type": "function",
            "function": {
                "name": "query_sql",
                "description": (
                    "Execute one read-only SQLite SELECT statement against the mystery "
                    "database. Use SQL evidence to identify stable person IDs."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "sql": {
                            "type": "string",
                            "description": "One read-only SQLite SELECT statement.",
                        }
                    },
                    "required": ["sql"],
                    "additionalProperties": False,
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "submit_stage_1",
                "description": "Submit the stable person ID that solves Stage 1.",
                "parameters": {
                    "type": "object",
                    "properties": {"person_id": {"type": "integer"}},
                    "required": ["person_id"],
                    "additionalProperties": False,
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "submit_stage_2",
                "description": (
                    "Submit the stable person ID that solves Stage 2. This is valid only "
                    "after Stage 1 has been answered correctly."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"person_id": {"type": "integer"}},
                    "required": ["person_id"],
                    "additionalProperties": False,
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "report_status",
                "description": (
                    "Report a concise spectator-visible progress update without private "
                    "reasoning or chain-of-thought."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "message": {
                            "type": "string",
                            "maxLength": 240,
                        }
                    },
                    "required": ["message"],
                    "additionalProperties": False,
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "finish",
                "description": "Stop only if the task cannot be completed.",
                "parameters": {
                    "type": "object",
                    "properties": {"reason": {"type": "string", "maxLength": 200}},
                    "additionalProperties": False,
                },
            },
        },
    ]


def _tool_result_message(call_id: str, name: str, value: dict[str, Any]) -> dict[str, Any]:
    return {
        "role": "tool",
        "tool_call_id": call_id,
        "name": name,
        "content": json.dumps(value, ensure_ascii=False, separators=(",", ":")),
    }


def _latest_sql_payload(snapshot: dict[str, Any]) -> dict[str, Any]:
    for event in reversed(snapshot["events"]):
        if event["type"] == "sql_completed":
            return dict(event["payload"])
    return {"ok": False, "error": "No SQL result was recorded"}


async def run_reference_agent(
    run_id: str,
    *,
    model: str,
    runs: RunService,
    local_settings: LocalSettingsStore,
) -> None:
    api_key = local_settings.resolve_openrouter_key()
    if api_key is None:
        runs.fail_agent(run_id, "openrouter_key_missing")
        return

    initial = runs.snapshot(run_id)
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                "You are the reference SQL investigator in Agent SQL Holmes. Solve both "
                "stages using only the supplied instructions and application tools. "
                "Use inspect_schema and query_sql to gather evidence, then submit stable "
                "person IDs. Do not guess. Do not request or reveal hidden reasoning. "
                "Use report_status only for short factual progress updates."
            ),
        },
        {
            "role": "user",
            "content": (
                "Stage 1 instructions:\n"
                f"{initial['instructions']}\n\n"
                "Begin the investigation. Only Stage 1 is available."
            ),
        },
    ]
    malformed_actions = 0
    try:
        for request_number in range(1, MAX_MODEL_REQUESTS + 1):
            snapshot = runs.snapshot(run_id)
            if snapshot["status"] != "active":
                return
            runs.record_event(
                run_id,
                "model_request_started",
                {"request_number": request_number, "model_id": model},
            )
            request_started = time.perf_counter()
            completion = await send_openrouter_chat(
                api_key,
                model=model,
                messages=messages,
                tools=_tools(),
            )
            latency_ms = int((time.perf_counter() - request_started) * 1_000)
            runs.add_model_usage(run_id, completion.usage)
            runs.record_event(
                run_id,
                "model_request_completed",
                {
                    "request_number": request_number,
                    "finish_reason": completion.finish_reason,
                    "tool_name": (completion.tool_call.name if completion.tool_call else None),
                    "latency_ms": latency_ms,
                },
            )
            current = runs.snapshot(run_id)
            try:
                cost = Decimal(str(current["metrics"]["cost_usd"]))
            except InvalidOperation:
                cost = Decimal()
            if current["metrics"]["total_tokens"] > MAX_TOTAL_TOKENS:
                runs.fail_agent(run_id, "token_limit")
                return
            if cost > MAX_COST_USD:
                runs.fail_agent(run_id, "cost_limit")
                return

            messages.append(completion.assistant_message)
            call = completion.tool_call
            if call is None:
                malformed_actions += 1
                if malformed_actions >= 3:
                    runs.fail_agent(run_id, "missing_tool_action")
                    return
                messages.append(
                    {
                        "role": "user",
                        "content": "Choose exactly one available tool action to continue.",
                    }
                )
                continue

            try:
                arguments_value = json.loads(call.arguments or "{}")
                arguments = arguments_value if isinstance(arguments_value, dict) else {}
            except json.JSONDecodeError:
                arguments = {}
            runs.record_event(
                run_id,
                "agent_action",
                {"tool_name": call.name},
            )

            if call.name == "inspect_schema":
                schema = runs.snapshot(run_id)["schema"]
                observation = {"schema": schema}
            elif call.name == "query_sql" and isinstance(arguments.get("sql"), str):
                query_snapshot = runs.execute_sql(
                    run_id,
                    str(arguments["sql"]),
                    internal_agent=True,
                )
                observation = _latest_sql_payload(query_snapshot)
            elif call.name in {"submit_stage_1", "submit_stage_2"} and isinstance(
                arguments.get("person_id"), int
            ):
                expected_stage = 1 if call.name == "submit_stage_1" else 2
                stage_before = int(runs.snapshot(run_id)["current_stage"])
                if stage_before != expected_stage:
                    observation = {
                        "accepted": False,
                        "error": f"Stage {expected_stage} is not currently available",
                    }
                else:
                    answer = runs.submit_answer(
                        run_id,
                        int(arguments["person_id"]),
                        internal_agent=True,
                    )
                    observation = {
                        "accepted": True,
                        "correct": answer.correct,
                        "completed": answer.completed,
                    }
                    if answer.correct and expected_stage == 1:
                        observation["stage_2_instructions"] = answer.snapshot["instructions"]
                    if answer.completed:
                        return
            elif call.name == "report_status" and isinstance(arguments.get("message"), str):
                runs.report_status(run_id, str(arguments["message"]))
                observation = {"accepted": True}
            elif call.name == "finish":
                runs.fail_agent(run_id, "agent_finished_without_solution")
                return
            else:
                malformed_actions += 1
                observation = {
                    "accepted": False,
                    "error": "Malformed or unsupported tool action",
                }
                if malformed_actions >= 3:
                    runs.fail_agent(run_id, "malformed_tool_actions")
                    return

            messages.append(_tool_result_message(call.id, call.name, observation))
        runs.fail_agent(run_id, "model_request_limit")
    except RunConflictError:
        return
    except httpx2.HTTPStatusError as exc:
        reason = (
            "openrouter_authentication"
            if exc.response.status_code in {401, 403}
            else "openrouter_provider_error"
        )
        runs.fail_agent(run_id, reason)
    except (httpx2.HTTPError, ValueError, TypeError):
        runs.fail_agent(run_id, "agent_internal_error")
