from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from agent_sql_holmes import __version__
from agent_sql_holmes.game_repository import GameRepository, GameRepositoryError
from agent_sql_holmes.protocol import (
    ACTION_SCHEMA_VERSION,
    AGENT_WALL_CLOCK_SECONDS,
    BENCHMARK_PROTOCOL_VERSION,
    HUMAN_WALL_CLOCK_SECONDS,
    MAX_COMPLETION_TOKENS,
    MAX_COST_USD,
    MAX_MODEL_REQUESTS,
    MAX_PROMPT_TOKENS,
    MAX_TOTAL_TOKENS,
    MODEL_PARAMETERS,
    REFERENCE_AGENT_PROTOCOL_VERSION,
)
from agent_sql_holmes.puzzles.schema import GAMEPLAY_TABLES
from agent_sql_holmes.query_service import (
    QueryError,
    QueryLimitError,
    QueryRejectedError,
    execute_readonly_sql,
)

ParticipantType = Literal["human", "agent"]
RunPurpose = Literal["benchmark", "semantic_validation"]
LeaderboardAggregation = Literal["best", "average"]
LeaderboardRanking = Literal["time", "sql_calls"]


class RunError(Exception):
    """Base error for a gameplay run operation."""


class RunNotFoundError(RunError):
    """The requested run does not exist."""


class RunConflictError(RunError):
    """The requested action is not valid for the run's current state."""


@dataclass(frozen=True)
class AnswerResult:
    correct: bool
    completed: bool
    snapshot: dict[str, Any]


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


class RunService:
    MAX_ANSWER_ATTEMPTS_PER_STAGE = 3
    MAX_SQL_CALLS = 100

    def __init__(self, results_database: Path, games: GameRepository) -> None:
        self._database = results_database
        self._games = games
        self._lock = threading.RLock()
        self._database.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._database)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    game_id INTEGER NOT NULL,
                    participant_type TEXT NOT NULL
                        CHECK (participant_type IN ('human', 'agent')),
                    display_name TEXT NOT NULL,
                    model_id TEXT,
                    status TEXT NOT NULL,
                    current_stage INTEGER NOT NULL,
                    started_at TEXT NOT NULL,
                    started_unix REAL NOT NULL,
                    stage_1_completed_at TEXT,
                    stage_1_completed_unix REAL,
                    completed_at TEXT,
                    completed_unix REAL,
                    sql_calls INTEGER NOT NULL DEFAULT 0,
                    invalid_sql_calls INTEGER NOT NULL DEFAULT 0,
                    incorrect_stage_1 INTEGER NOT NULL DEFAULT 0,
                    incorrect_stage_2 INTEGER NOT NULL DEFAULT 0,
                    model_requests INTEGER NOT NULL DEFAULT 0,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    cost_usd TEXT NOT NULL DEFAULT '0',
                    termination_reason TEXT,
                    database_checksum TEXT NOT NULL DEFAULT '',
                    benchmark_version TEXT NOT NULL DEFAULT '',
                    benchmark_protocol_version TEXT NOT NULL DEFAULT '',
                    schema_version TEXT NOT NULL DEFAULT '',
                    family_id TEXT NOT NULL DEFAULT '',
                    family_version TEXT NOT NULL DEFAULT '',
                    renderer_version TEXT NOT NULL DEFAULT '',
                    difficulty_profile TEXT NOT NULL DEFAULT '',
                    plan_fingerprint TEXT NOT NULL DEFAULT '',
                    reference_agent_version TEXT,
                    action_schema_version TEXT,
                    model_parameters_json TEXT NOT NULL DEFAULT '{}',
                    limits_json TEXT NOT NULL DEFAULT '{}',
                    source_revision TEXT,
                    sql_execution_ms REAL NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS run_events (
                    run_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, sequence),
                    FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS run_requests (
                    run_id TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    correct INTEGER,
                    completed INTEGER,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, request_id),
                    FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_runs_game_participant
                    ON runs (game_id, participant_type, status);
                """
            )
            columns = {
                str(row["name"]) for row in connection.execute("PRAGMA table_info(runs)").fetchall()
            }
            if "run_purpose" not in columns:
                connection.execute(
                    "ALTER TABLE runs ADD COLUMN run_purpose TEXT NOT NULL DEFAULT 'benchmark'"
                )
            if "rank_eligible" not in columns:
                connection.execute(
                    "ALTER TABLE runs ADD COLUMN rank_eligible INTEGER NOT NULL DEFAULT 1"
                )
            migrations = {
                "database_checksum": "TEXT NOT NULL DEFAULT ''",
                "benchmark_version": "TEXT NOT NULL DEFAULT ''",
                "benchmark_protocol_version": "TEXT NOT NULL DEFAULT ''",
                "schema_version": "TEXT NOT NULL DEFAULT ''",
                "family_id": "TEXT NOT NULL DEFAULT ''",
                "family_version": "TEXT NOT NULL DEFAULT ''",
                "renderer_version": "TEXT NOT NULL DEFAULT ''",
                "difficulty_profile": "TEXT NOT NULL DEFAULT ''",
                "plan_fingerprint": "TEXT NOT NULL DEFAULT ''",
                "reference_agent_version": "TEXT",
                "action_schema_version": "TEXT",
                "model_parameters_json": "TEXT NOT NULL DEFAULT '{}'",
                "limits_json": "TEXT NOT NULL DEFAULT '{}'",
                "source_revision": "TEXT",
                "sql_execution_ms": "REAL NOT NULL DEFAULT 0",
            }
            columns = {
                str(row["name"]) for row in connection.execute("PRAGMA table_info(runs)").fetchall()
            }
            for column, definition in migrations.items():
                if column not in columns:
                    connection.execute(f"ALTER TABLE runs ADD COLUMN {column} {definition}")
            active_rows = connection.execute(
                "SELECT run_id FROM runs WHERE status = 'active'"
            ).fetchall()
            for row in active_rows:
                connection.execute(
                    """
                    UPDATE runs
                    SET status = 'failed',
                        completed_at = ?,
                        completed_unix = ?,
                        termination_reason = 'server_restart'
                    WHERE run_id = ?
                    """,
                    (_utc_now(), time.time(), row["run_id"]),
                )
                self._append_event(
                    connection,
                    str(row["run_id"]),
                    "run_failed",
                    {"reason": "server_restart"},
                )

    def _append_event(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        sequence = int(
            connection.execute(
                """
                SELECT COALESCE(MAX(sequence), 0) + 1
                FROM run_events
                WHERE run_id = ?
                """,
                (run_id,),
            ).fetchone()[0]
        )
        connection.execute(
            """
            INSERT INTO run_events (
                run_id, sequence, event_type, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                run_id,
                sequence,
                event_type,
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                _utc_now(),
            ),
        )

    def _run(self, connection: sqlite3.Connection, run_id: str) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            raise RunNotFoundError("Run was not found")
        return row

    @staticmethod
    def _request_hash(operation: str, payload: dict[str, Any]) -> str:
        encoded = json.dumps(
            {"operation": operation, "payload": payload},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        return hashlib.sha256(encoded).hexdigest()

    def _existing_request(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        request_id: str,
        operation: str,
        payload_hash: str,
    ) -> sqlite3.Row | None:
        existing = connection.execute(
            "SELECT * FROM run_requests WHERE run_id = ? AND request_id = ?",
            (run_id, request_id),
        ).fetchone()
        if existing is not None and (
            existing["operation"] != operation or existing["payload_hash"] != payload_hash
        ):
            raise RunConflictError("The request ID was already used for a different operation")
        return existing

    def _record_request(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        request_id: str,
        operation: str,
        payload_hash: str,
        *,
        correct: bool | None = None,
        completed: bool | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO run_requests (
                run_id, request_id, operation, payload_hash,
                correct, completed, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                request_id,
                operation,
                payload_hash,
                None if correct is None else int(correct),
                None if completed is None else int(completed),
                _utc_now(),
            ),
        )

    def _limits(self, participant_type: ParticipantType) -> dict[str, int | str]:
        limits: dict[str, int | str] = {
            "answer_attempts_per_stage": self.MAX_ANSWER_ATTEMPTS_PER_STAGE,
            "sql_calls": self.MAX_SQL_CALLS,
            "wall_clock_seconds": (
                HUMAN_WALL_CLOCK_SECONDS
                if participant_type == "human"
                else AGENT_WALL_CLOCK_SECONDS
            ),
        }
        if participant_type == "agent":
            limits.update(
                {
                    "model_requests": MAX_MODEL_REQUESTS,
                    "prompt_tokens": MAX_PROMPT_TOKENS,
                    "completion_tokens": MAX_COMPLETION_TOKENS,
                    "total_tokens": MAX_TOTAL_TOKENS,
                    "cost_usd": str(MAX_COST_USD),
                }
            )
        return limits

    def create_run(
        self,
        participant_type: ParticipantType,
        *,
        display_name: str,
        model_id: str | None = None,
        purpose: RunPurpose = "benchmark",
    ) -> dict[str, Any]:
        normalized_name = display_name.strip()[:80] or (
            "Local Player" if participant_type == "human" else model_id or "Reference Agent"
        )
        if participant_type == "agent" and not model_id:
            raise ValueError("Agent runs require an exact model ID")
        manifest = self._games.active_manifest()
        limits = self._limits(participant_type)
        run_id = uuid.uuid4().hex
        now_unix = time.time()
        with self._lock, self._connection() as connection:
            connection.execute(
                """
                INSERT INTO runs (
                    run_id, game_id, participant_type, display_name, model_id,
                    status, current_stage, started_at, started_unix,
                    run_purpose, rank_eligible, database_checksum,
                    benchmark_version, benchmark_protocol_version, schema_version,
                    family_id, family_version, renderer_version, difficulty_profile,
                    plan_fingerprint, reference_agent_version, action_schema_version,
                    model_parameters_json, limits_json, source_revision
                ) VALUES (
                    :run_id, :game_id, :participant_type, :display_name, :model_id,
                    'active', 1, :started_at, :started_unix, :run_purpose,
                    :rank_eligible, :database_checksum, :benchmark_version,
                    :benchmark_protocol_version, :schema_version, :family_id,
                    :family_version, :renderer_version, :difficulty_profile,
                    :plan_fingerprint, :reference_agent_version, :action_schema_version,
                    :model_parameters_json, :limits_json, :source_revision
                )
                """,
                {
                    "run_id": run_id,
                    "game_id": manifest.game_id,
                    "participant_type": participant_type,
                    "display_name": normalized_name,
                    "model_id": model_id,
                    "started_at": _utc_now(),
                    "started_unix": now_unix,
                    "run_purpose": purpose,
                    "rank_eligible": int(purpose == "benchmark"),
                    "database_checksum": manifest.database_checksum,
                    "benchmark_version": __version__,
                    "benchmark_protocol_version": BENCHMARK_PROTOCOL_VERSION,
                    "schema_version": manifest.schema_version,
                    "family_id": manifest.plan.family,
                    "family_version": manifest.plan.family_version,
                    "renderer_version": manifest.plan.renderer_version,
                    "difficulty_profile": manifest.plan.difficulty_profile,
                    "plan_fingerprint": manifest.plan.fingerprint,
                    "reference_agent_version": (
                        REFERENCE_AGENT_PROTOCOL_VERSION
                        if participant_type == "agent"
                        else None
                    ),
                    "action_schema_version": (
                        ACTION_SCHEMA_VERSION if participant_type == "agent" else None
                    ),
                    "model_parameters_json": json.dumps(MODEL_PARAMETERS, sort_keys=True)
                    if participant_type == "agent"
                    else "{}",
                    "limits_json": json.dumps(limits, sort_keys=True),
                    "source_revision": os.environ.get("ASH_SOURCE_REVISION") or None,
                },
            )
            self._append_event(
                connection,
                run_id,
                "run_started",
                {
                    "participant_type": participant_type,
                    "display_name": normalized_name,
                    "model_id": model_id,
                    "run_purpose": purpose,
                    "benchmark_protocol_version": BENCHMARK_PROTOCOL_VERSION,
                    "reference_agent_version": (
                        REFERENCE_AGENT_PROTOCOL_VERSION
                        if participant_type == "agent"
                        else None
                    ),
                },
            )
            self._append_event(
                connection,
                run_id,
                "instructions_delivered",
                {"stage": 1},
            )
        return self.snapshot(run_id)

    def active_count(self) -> int:
        with self._lock, self._connection() as connection:
            active_rows = connection.execute(
                "SELECT * FROM runs WHERE status = 'active'"
            ).fetchall()
            for row in active_rows:
                try:
                    self._require_active(connection, row)
                except RunConflictError:
                    pass
            return int(
                connection.execute("SELECT COUNT(*) FROM runs WHERE status = 'active'").fetchone()[
                    0
                ]
            )

    @staticmethod
    def _summary(row: sqlite3.Row) -> dict[str, Any]:
        completed_unix = row["completed_unix"]
        stage_1_completed_unix = row["stage_1_completed_unix"]
        duration_ms = (
            max(0, int((float(completed_unix) - float(row["started_unix"])) * 1_000))
            if completed_unix is not None
            else None
        )
        stage_1_duration_ms = (
            max(
                0,
                int((float(stage_1_completed_unix) - float(row["started_unix"])) * 1_000),
            )
            if stage_1_completed_unix is not None
            else None
        )
        stage_2_duration_ms = (
            max(0, int((float(completed_unix) - float(stage_1_completed_unix)) * 1_000))
            if completed_unix is not None and stage_1_completed_unix is not None
            else None
        )
        return {
            "run_id": str(row["run_id"]),
            "game_id": int(row["game_id"]),
            "participant_type": str(row["participant_type"]),
            "display_name": str(row["display_name"]),
            "model_id": row["model_id"],
            "run_purpose": str(row["run_purpose"]),
            "rank_eligible": bool(row["rank_eligible"]),
            "status": str(row["status"]),
            "termination_reason": row["termination_reason"],
            "started_at": str(row["started_at"]),
            "completed_at": row["completed_at"],
            "duration_ms": duration_ms,
            "stage_1_duration_ms": stage_1_duration_ms,
            "stage_2_duration_ms": stage_2_duration_ms,
            "sql_calls": int(row["sql_calls"]),
            "invalid_sql_calls": int(row["invalid_sql_calls"]),
            "sql_execution_ms": float(row["sql_execution_ms"]),
            "incorrect_attempts": int(row["incorrect_stage_1"]) + int(row["incorrect_stage_2"]),
            "model_requests": int(row["model_requests"]),
            "total_tokens": int(row["total_tokens"]),
            "cost_usd": str(row["cost_usd"]),
        }

    def list_history(
        self,
        *,
        game_id: int | None = None,
        participant_type: ParticipantType | None = None,
        run_status: str | None = None,
        identity: str | None = None,
        started_from: str | None = None,
        started_to: str | None = None,
        limit: int = 250,
    ) -> dict[str, Any]:
        conditions: list[str] = []
        parameters: list[Any] = []
        if game_id is not None:
            conditions.append("game_id = ?")
            parameters.append(game_id)
        if participant_type is not None:
            conditions.append("participant_type = ?")
            parameters.append(participant_type)
        if run_status is not None:
            conditions.append("status = ?")
            parameters.append(run_status)
        if identity:
            conditions.append("COALESCE(model_id, display_name) LIKE ?")
            parameters.append(f"%{identity.strip()}%")
        if started_from:
            conditions.append("started_at >= ?")
            parameters.append(started_from)
        if started_to:
            conditions.append("started_at <= ?")
            parameters.append(started_to)
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        bounded_limit = min(max(limit, 1), 1_000)
        with self._connection() as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM runs {where}",
                    parameters,
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"""
                SELECT *
                FROM runs
                {where}
                ORDER BY started_unix DESC, run_id DESC
                LIMIT ?
                """,
                (*parameters, bounded_limit),
            ).fetchall()
            distribution_rows = connection.execute(
                f"""
                SELECT status, COALESCE(termination_reason, '') AS reason, COUNT(*) AS count
                FROM runs
                {where}
                GROUP BY status, COALESCE(termination_reason, '')
                ORDER BY status, reason
                """,
                parameters,
            ).fetchall()
        return {
            "total": total,
            "runs": [self._summary(row) for row in rows],
            "termination_distribution": [
                {
                    "status": str(row["status"]),
                    "reason": str(row["reason"]) or None,
                    "count": int(row["count"]),
                }
                for row in distribution_rows
            ],
        }

    def list_active_runs(self) -> list[dict[str, Any]]:
        self.active_count()
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM runs
                WHERE status = 'active'
                ORDER BY started_unix DESC, run_id DESC
                """
            ).fetchall()
        return [self._summary(row) for row in rows]

    def leaderboard(
        self,
        game_id: int,
        participant_type: ParticipantType,
        *,
        aggregation: LeaderboardAggregation,
        ranking: LeaderboardRanking,
    ) -> dict[str, Any]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT *
                FROM runs
                WHERE game_id = ? AND participant_type = ?
                  AND run_purpose = 'benchmark' AND rank_eligible = 1
                ORDER BY started_unix
                """,
                (game_id, participant_type),
            ).fetchall()

        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            summary = self._summary(row)
            identity_key = (
                str(summary["display_name"])
                if participant_type == "human"
                else json.dumps(
                    {
                        "model_id": row["model_id"],
                        "reference_agent_version": row["reference_agent_version"],
                        "model_parameters": json.loads(str(row["model_parameters_json"])),
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
            grouped.setdefault(identity_key, []).append(summary)

        result_rows: list[dict[str, Any]] = []
        for identity_key, attempts in grouped.items():
            successful = [run for run in attempts if run["status"] == "completed"]
            if not successful:
                continue
            identity = (
                str(attempts[0]["display_name"])
                if participant_type == "human"
                else str(attempts[0]["model_id"] or attempts[0]["display_name"])
            )

            def key(run: dict[str, Any]) -> tuple[int, int, int]:
                duration = int(run["duration_ms"])
                sql_calls = int(run["sql_calls"])
                incorrect = int(run["incorrect_attempts"])
                return (
                    (duration, sql_calls, incorrect)
                    if ranking == "time"
                    else (sql_calls, duration, incorrect)
                )

            if aggregation == "best":
                selected = min(successful, key=key)
                metrics = {
                    field: selected[field]
                    for field in (
                        "duration_ms",
                        "sql_calls",
                        "incorrect_attempts",
                        "total_tokens",
                        "cost_usd",
                    )
                }
                representative_run_id: str | None = str(selected["run_id"])
            else:
                count = len(successful)
                metrics = {
                    "duration_ms": sum(int(run["duration_ms"]) for run in successful) / count,
                    "sql_calls": sum(int(run["sql_calls"]) for run in successful) / count,
                    "incorrect_attempts": sum(int(run["incorrect_attempts"]) for run in successful)
                    / count,
                    "total_tokens": sum(int(run["total_tokens"]) for run in successful) / count,
                    "cost_usd": str(
                        sum(Decimal(str(run["cost_usd"])) for run in successful) / count
                    ),
                }
                representative_run_id = None
            result_rows.append(
                {
                    "identity": identity,
                    "display_name": identity,
                    "model_id": identity if participant_type == "agent" else None,
                    "configuration_id": identity_key,
                    "successful_runs": len(successful),
                    "total_runs": len(attempts),
                    "representative_run_id": representative_run_id,
                    **metrics,
                }
            )

        result_rows.sort(
            key=lambda row: (
                float(row["duration_ms"]) if ranking == "time" else float(row["sql_calls"]),
                float(row["sql_calls"]) if ranking == "time" else float(row["duration_ms"]),
                float(row["incorrect_attempts"]),
                str(row["identity"]).casefold(),
            )
        )
        for rank, row in enumerate(result_rows, start=1):
            row["rank"] = rank
        return {
            "game_id": game_id,
            "participant_type": participant_type,
            "aggregation": aggregation,
            "ranking": ranking,
            "rows": result_rows,
        }

    def initialize_empty_history(self) -> None:
        self._initialize()

    def _require_active(self, connection: sqlite3.Connection, row: sqlite3.Row) -> None:
        if row["status"] != "active":
            raise RunConflictError("This run is no longer active")
        wall_limit = (
            HUMAN_WALL_CLOCK_SECONDS
            if row["participant_type"] == "human"
            else AGENT_WALL_CLOCK_SECONDS
        )
        if time.time() - float(row["started_unix"]) > wall_limit:
            self._terminate_locked(connection, row, "wall_clock_timeout")
            raise RunConflictError("The run's wall-clock limit has been reached")

    def _require_human_api(self, row: sqlite3.Row) -> None:
        if row["participant_type"] != "human":
            raise RunConflictError("Agent runs are read-only in the spectator UI")

    def execute_sql(
        self,
        run_id: str,
        sql: str,
        *,
        internal_agent: bool = False,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        normalized_request_id = (request_id or uuid.uuid4().hex).strip()[:120]
        if not normalized_request_id:
            raise RunConflictError("A request ID cannot be empty")
        payload_hash = self._request_hash("query", {"sql": sql})
        with self._lock, self._connection() as connection:
            row = self._run(connection, run_id)
            existing = self._existing_request(
                connection,
                run_id,
                normalized_request_id,
                "query",
                payload_hash,
            )
            if existing is not None:
                duplicate = True
            else:
                duplicate = False
            if duplicate:
                game_id = int(row["game_id"])
            else:
                self._require_active(connection, row)
                if not internal_agent:
                    self._require_human_api(row)
                if int(row["sql_calls"]) >= self.MAX_SQL_CALLS:
                    self._terminate_locked(connection, row, "sql_call_limit")
                    raise RunConflictError("The SQL-call limit has been reached")
                game_id = int(row["game_id"])
                connection.execute(
                    "UPDATE runs SET sql_calls = sql_calls + 1 WHERE run_id = ?",
                    (run_id,),
                )
                remaining_sql_calls = self.MAX_SQL_CALLS - int(row["sql_calls"]) - 1
                if remaining_sql_calls <= 10:
                    self._record_budget_warning_locked(
                        connection,
                        run_id,
                        "sql_calls",
                        {"remaining": remaining_sql_calls},
                    )
                self._append_event(
                    connection,
                    run_id,
                    "sql_submitted",
                    {"sql": sql, "request_id": normalized_request_id},
                )

                result_payload: dict[str, Any]
                invalid = False
                query_started = time.perf_counter()
                try:
                    result = execute_readonly_sql(
                        self._games.paths.puzzle_database(game_id),
                        sql,
                        row_limit=250,
                        byte_limit=500_000,
                        timeout_seconds=2.0,
                    )
                    result_payload = {
                        "ok": True,
                        "columns": list(result.columns),
                        "rows": [list(result_row) for result_row in result.rows],
                        "row_count": len(result.rows),
                        "truncated": result.truncated,
                        "returned_bytes": result.returned_bytes,
                        "execution_ms": result.execution_ms,
                    }
                except QueryError as exc:
                    invalid = True
                    category = (
                        "rejected"
                        if isinstance(exc, QueryRejectedError)
                        else "limit"
                        if isinstance(exc, QueryLimitError)
                        else "sql"
                    )
                    result_payload = {
                        "ok": False,
                        "error": str(exc),
                        "error_category": category,
                        "execution_ms": (time.perf_counter() - query_started) * 1_000,
                    }

                connection.execute(
                    """
                    UPDATE runs
                    SET invalid_sql_calls = invalid_sql_calls + ?,
                        sql_execution_ms = sql_execution_ms + ?
                    WHERE run_id = ?
                    """,
                    (int(invalid), float(result_payload["execution_ms"]), run_id),
                )
                self._append_event(
                    connection,
                    run_id,
                    "sql_completed",
                    {"sql": sql, "request_id": normalized_request_id, **result_payload},
                )
                self._record_request(
                    connection,
                    run_id,
                    normalized_request_id,
                    "query",
                    payload_hash,
                )
        return self.snapshot(run_id)

    def submit_answer(
        self,
        run_id: str,
        person_id: int,
        *,
        internal_agent: bool = False,
        stage: int | None = None,
        request_id: str | None = None,
    ) -> AnswerResult:
        normalized_request_id = (request_id or uuid.uuid4().hex).strip()[:120]
        if not normalized_request_id:
            raise RunConflictError("A request ID cannot be empty")
        if stage not in {None, 1, 2}:
            raise RunConflictError("Answer stage must be 1 or 2")
        payload_hash = self._request_hash(
            "answer",
            {"stage": stage, "person_id": person_id},
        )
        with self._lock, self._connection() as connection:
            row = self._run(connection, run_id)
            existing = self._existing_request(
                connection,
                run_id,
                normalized_request_id,
                "answer",
                payload_hash,
            )
            if existing is not None:
                correct = bool(existing["correct"])
                completed = bool(existing["completed"])
            else:
                self._require_active(connection, row)
                if not internal_agent:
                    self._require_human_api(row)
                current_stage = int(row["current_stage"])
                requested_stage = stage or current_stage
                if requested_stage != current_stage:
                    raise RunConflictError(
                        f"Stage {requested_stage} is no longer available for this run"
                    )
                manifest = self._games.load_manifest(int(row["game_id"]))
                expected = (
                    manifest.stage_1_answer
                    if current_stage == 1
                    else manifest.stage_2_answer
                )
                correct = person_id == expected
                self._append_event(
                    connection,
                    run_id,
                    "answer_evaluated",
                    {
                        "stage": current_stage,
                        "person_id": person_id,
                        "correct": correct,
                        "request_id": normalized_request_id,
                    },
                )

                if correct and current_stage == 1:
                    now = time.time()
                    connection.execute(
                        """
                        UPDATE runs
                        SET current_stage = 2,
                            stage_1_completed_at = ?,
                            stage_1_completed_unix = ?
                        WHERE run_id = ?
                        """,
                        (_utc_now(), now, run_id),
                    )
                    self._append_event(
                        connection,
                        run_id,
                        "stage_2_unlocked",
                        {"stage": 2},
                    )
                elif correct:
                    now = time.time()
                    try:
                        checksum_valid = self._games.verify_database(
                            int(row["game_id"]),
                            str(row["database_checksum"]),
                        )
                    except GameRepositoryError:
                        checksum_valid = False
                    if not checksum_valid:
                        self._terminate_locked(connection, row, "puzzle_integrity_error")
                    else:
                        self._reconcile_metrics_locked(connection, run_id)
                        connection.execute(
                            """
                            UPDATE runs
                            SET status = 'completed',
                                completed_at = ?,
                                completed_unix = ?
                            WHERE run_id = ?
                            """,
                            (_utc_now(), now, run_id),
                        )
                        self._append_event(
                            connection,
                            run_id,
                            "run_completed",
                            {"database_checksum_verified": True},
                        )
                else:
                    column = (
                        "incorrect_stage_1" if current_stage == 1 else "incorrect_stage_2"
                    )
                    connection.execute(
                        f"UPDATE runs SET {column} = {column} + 1 WHERE run_id = ?",
                        (run_id,),
                    )
                    updated = self._run(connection, run_id)
                    attempts = int(updated[column])
                    if attempts >= self.MAX_ANSWER_ATTEMPTS_PER_STAGE:
                        self._terminate_locked(connection, updated, "answer_attempt_limit")
                    elif attempts == self.MAX_ANSWER_ATTEMPTS_PER_STAGE - 1:
                        self._record_budget_warning_locked(
                            connection,
                            run_id,
                            f"stage_{current_stage}_answer_attempts",
                            {"remaining": 1},
                        )
                completed = self._run(connection, run_id)["status"] == "completed"
                self._record_request(
                    connection,
                    run_id,
                    normalized_request_id,
                    "answer",
                    payload_hash,
                    correct=correct,
                    completed=completed,
                )

        snapshot = self.snapshot(run_id)
        return AnswerResult(
            correct=correct,
            completed=completed,
            snapshot=snapshot,
        )

    def report_status(self, run_id: str, message: str) -> None:
        bounded = " ".join(message.split())[:240]
        if not bounded:
            return
        with self._lock, self._connection() as connection:
            row = self._run(connection, run_id)
            self._require_active(connection, row)
            self._append_event(
                connection,
                run_id,
                "agent_status",
                {"message": bounded},
            )

    def record_event(
        self,
        run_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        with self._lock, self._connection() as connection:
            self._run(connection, run_id)
            if event_type == "model_request_started":
                connection.execute(
                    "UPDATE runs SET model_requests = model_requests + 1 WHERE run_id = ?",
                    (run_id,),
                )
            self._append_event(connection, run_id, event_type, payload)

    def record_budget_warning(
        self,
        run_id: str,
        budget: str,
        details: dict[str, int | str],
    ) -> None:
        with self._lock, self._connection() as connection:
            self._run(connection, run_id)
            self._record_budget_warning_locked(connection, run_id, budget, details)

    def _record_budget_warning_locked(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        budget: str,
        details: dict[str, int | str],
    ) -> None:
        existing_rows = connection.execute(
            """
            SELECT payload_json FROM run_events
            WHERE run_id = ? AND event_type = 'budget_warning'
            """,
            (run_id,),
        ).fetchall()
        if any(json.loads(row[0]).get("budget") == budget for row in existing_rows):
            return
        self._append_event(
            connection,
            run_id,
            "budget_warning",
            {"budget": budget, **details},
        )

    def add_model_usage(self, run_id: str, usage: dict[str, int | str]) -> None:
        cost = Decimal(str(usage.get("cost_usd", "0")))
        with self._lock, self._connection() as connection:
            row = self._run(connection, run_id)
            existing_cost = Decimal(str(row["cost_usd"]))
            connection.execute(
                """
                UPDATE runs
                SET prompt_tokens = prompt_tokens + ?,
                    completion_tokens = completion_tokens + ?,
                    reasoning_tokens = reasoning_tokens + ?,
                    cached_tokens = cached_tokens + ?,
                    total_tokens = total_tokens + ?,
                    cost_usd = ?
                WHERE run_id = ?
                """,
                (
                    int(usage.get("prompt_tokens", 0)),
                    int(usage.get("completion_tokens", 0)),
                    int(usage.get("reasoning_tokens", 0)),
                    int(usage.get("cached_tokens", 0)),
                    int(usage.get("total_tokens", 0)),
                    str(existing_cost + cost),
                    run_id,
                ),
            )
            self._append_event(
                connection,
                run_id,
                "model_usage",
                {
                    "prompt_tokens": int(usage.get("prompt_tokens", 0)),
                    "completion_tokens": int(usage.get("completion_tokens", 0)),
                    "reasoning_tokens": int(usage.get("reasoning_tokens", 0)),
                    "cached_tokens": int(usage.get("cached_tokens", 0)),
                    "total_tokens": int(usage.get("total_tokens", 0)),
                    "cost_usd": str(cost),
                },
            )

    def _reconcile_metrics_locked(
        self,
        connection: sqlite3.Connection,
        run_id: str,
    ) -> None:
        event_rows = connection.execute(
            "SELECT event_type, payload_json FROM run_events WHERE run_id = ? ORDER BY sequence",
            (run_id,),
        ).fetchall()
        sql_calls = 0
        invalid_sql_calls = 0
        sql_execution_ms = 0.0
        incorrect_stage_1 = 0
        incorrect_stage_2 = 0
        model_requests = 0
        usage_totals = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "reasoning_tokens": 0,
            "cached_tokens": 0,
            "total_tokens": 0,
        }
        cost_usd = Decimal()
        for event in event_rows:
            event_type = str(event["event_type"])
            payload = json.loads(str(event["payload_json"]))
            if event_type == "sql_submitted":
                sql_calls += 1
            elif event_type == "sql_completed":
                invalid_sql_calls += int(payload.get("ok") is not True)
                sql_execution_ms += float(payload.get("execution_ms", 0))
            elif event_type == "answer_evaluated" and payload.get("correct") is False:
                if int(payload.get("stage", 0)) == 1:
                    incorrect_stage_1 += 1
                elif int(payload.get("stage", 0)) == 2:
                    incorrect_stage_2 += 1
            elif event_type == "model_request_started":
                model_requests += 1
            elif event_type == "model_usage":
                for field in usage_totals:
                    usage_totals[field] += int(payload.get(field, 0))
                cost_usd += Decimal(str(payload.get("cost_usd", "0")))
        connection.execute(
            """
            UPDATE runs
            SET sql_calls = ?, invalid_sql_calls = ?, sql_execution_ms = ?,
                incorrect_stage_1 = ?, incorrect_stage_2 = ?, model_requests = ?,
                prompt_tokens = ?, completion_tokens = ?, reasoning_tokens = ?,
                cached_tokens = ?, total_tokens = ?, cost_usd = ?
            WHERE run_id = ?
            """,
            (
                sql_calls,
                invalid_sql_calls,
                sql_execution_ms,
                incorrect_stage_1,
                incorrect_stage_2,
                model_requests,
                usage_totals["prompt_tokens"],
                usage_totals["completion_tokens"],
                usage_totals["reasoning_tokens"],
                usage_totals["cached_tokens"],
                usage_totals["total_tokens"],
                str(cost_usd),
                run_id,
            ),
        )

    def reconcile_run_metrics(self, run_id: str) -> dict[str, Any]:
        with self._lock, self._connection() as connection:
            self._run(connection, run_id)
            self._reconcile_metrics_locked(connection, run_id)
        return self.snapshot(run_id)

    def _terminate_locked(
        self,
        connection: sqlite3.Connection,
        row: sqlite3.Row,
        reason: str,
    ) -> None:
        if row["status"] != "active":
            return
        try:
            checksum_valid = self._games.verify_database(
                int(row["game_id"]),
                str(row["database_checksum"]),
            )
        except GameRepositoryError:
            checksum_valid = False
        if not checksum_valid:
            reason = "puzzle_integrity_error"
        self._reconcile_metrics_locked(connection, str(row["run_id"]))
        connection.execute(
            """
            UPDATE runs
            SET status = 'failed',
                completed_at = ?,
                completed_unix = ?,
                termination_reason = ?
            WHERE run_id = ?
            """,
            (_utc_now(), time.time(), reason, row["run_id"]),
        )
        if reason == "user_stopped":
            event_type = "run_stopped"
        elif reason == "wall_clock_timeout":
            event_type = "run_timed_out"
        elif reason.endswith("_limit"):
            event_type = "budget_exhausted"
        else:
            event_type = "run_failed"
        self._append_event(
            connection,
            str(row["run_id"]),
            event_type,
            {"reason": reason},
        )

    def stop_run(self, run_id: str, *, reason: str = "user_stopped") -> dict[str, Any]:
        with self._lock, self._connection() as connection:
            row = self._run(connection, run_id)
            if row["status"] == "active":
                self._terminate_locked(connection, row, reason)
        return self.snapshot(run_id)

    def fail_agent(self, run_id: str, reason: str) -> None:
        with self._lock, self._connection() as connection:
            row = self._run(connection, run_id)
            self._terminate_locked(connection, row, reason[:80])

    def fail_all_active(self, reason: str = "server_shutdown") -> None:
        with self._lock, self._connection() as connection:
            active_rows = connection.execute(
                "SELECT * FROM runs WHERE status = 'active'"
            ).fetchall()
            for row in active_rows:
                self._terminate_locked(connection, row, reason[:80])

    def snapshot(self, run_id: str) -> dict[str, Any]:
        with self._lock, self._connection() as connection:
            row = self._run(connection, run_id)
            if row["status"] == "active":
                try:
                    self._require_active(connection, row)
                except RunConflictError:
                    row = self._run(connection, run_id)
            event_rows = connection.execute(
                """
                SELECT sequence, event_type, payload_json, created_at
                FROM run_events
                WHERE run_id = ?
                ORDER BY sequence
                """,
                (run_id,),
            ).fetchall()
        manifest = self._games.load_manifest(int(row["game_id"]))
        current_stage = int(row["current_stage"])
        status = str(row["status"])
        now = time.time()
        end = float(row["completed_unix"]) if row["completed_unix"] else now
        duration_ms = max(0, int((end - float(row["started_unix"])) * 1_000))
        summary = self._summary(row)
        events = [
            {
                "sequence": int(event["sequence"]),
                "type": str(event["event_type"]),
                "payload": json.loads(event["payload_json"]),
                "created_at": str(event["created_at"]),
            }
            for event in event_rows
        ]
        model_latency_ms = sum(
            int(event["payload"].get("latency_ms", 0))
            for event in events
            if event["type"] == "model_request_completed"
        )
        return {
            "run_id": run_id,
            "game_id": int(row["game_id"]),
            "participant_type": str(row["participant_type"]),
            "display_name": str(row["display_name"]),
            "model_id": row["model_id"],
            "run_purpose": str(row["run_purpose"]),
            "rank_eligible": bool(row["rank_eligible"]),
            "status": status,
            "termination_reason": row["termination_reason"],
            "current_stage": current_stage,
            "stage_2_unlocked": current_stage == 2,
            "instructions": (
                manifest.plan.stage_1_instructions
                if current_stage == 1
                else manifest.plan.stage_2_instructions
            ),
            "schema": {table: list(columns) for table, columns in sorted(GAMEPLAY_TABLES.items())},
            "limits": json.loads(str(row["limits_json"])),
            "metrics": {
                "duration_ms": duration_ms,
                "stage_1_duration_ms": summary["stage_1_duration_ms"],
                "stage_2_duration_ms": summary["stage_2_duration_ms"],
                "sql_calls": int(row["sql_calls"]),
                "invalid_sql_calls": int(row["invalid_sql_calls"]),
                "sql_execution_ms": float(row["sql_execution_ms"]),
                "incorrect_attempts": int(row["incorrect_stage_1"]) + int(row["incorrect_stage_2"]),
                "model_requests": int(row["model_requests"]),
                "model_latency_ms": model_latency_ms,
                "prompt_tokens": int(row["prompt_tokens"]),
                "completion_tokens": int(row["completion_tokens"]),
                "reasoning_tokens": int(row["reasoning_tokens"]),
                "cached_tokens": int(row["cached_tokens"]),
                "total_tokens": int(row["total_tokens"]),
                "cost_usd": str(row["cost_usd"]),
            },
            "events": events,
        }

    def events_after(self, run_id: str, after_sequence: int) -> dict[str, Any]:
        if after_sequence < 0:
            raise ValueError("after_sequence must be non-negative")
        snapshot = self.snapshot(run_id)
        events = [
            event for event in snapshot["events"] if int(event["sequence"]) > after_sequence
        ]
        public_run = {key: value for key, value in snapshot.items() if key != "events"}
        return {"run": public_run, "events": events}
