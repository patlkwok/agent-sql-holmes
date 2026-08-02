from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class QueryError(Exception):
    """Base error returned by the controlled read-only query service."""


class QueryRejectedError(QueryError):
    """The SQL attempted an operation outside the read-only contract."""


class QueryLimitError(QueryError):
    """The SQL exceeded a configured execution or result limit."""


@dataclass(frozen=True)
class QueryResult:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    truncated: bool
    returned_bytes: int
    execution_ms: float


_ALLOWED_AUTHORIZER_ACTIONS = {
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_PRAGMA,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_RECURSIVE,
    sqlite3.SQLITE_SELECT,
}
_ALLOWED_READ_ONLY_PRAGMAS = {
    "foreign_key_list",
    "index_info",
    "index_list",
    "table_info",
    "table_xinfo",
}


def execute_readonly_sql(
    database_path: Path,
    sql: str,
    parameters: dict[str, str | int] | None = None,
    *,
    row_limit: int = 1_000,
    byte_limit: int = 1_000_000,
    timeout_seconds: float = 2.0,
) -> QueryResult:
    """Execute one bounded read-only SQLite statement."""
    if not sql.strip():
        raise QueryRejectedError("SQL statement cannot be empty")
    if row_limit < 1 or byte_limit < 1 or timeout_seconds <= 0:
        raise ValueError("Query limits must be positive")

    started = time.perf_counter()
    deadline = started + timeout_seconds
    denied = False

    uri = f"{database_path.resolve().as_uri()}?mode=ro&immutable=1"
    connection = sqlite3.connect(uri, uri=True)
    connection.enable_load_extension(False)

    def authorize(
        action: int,
        argument_1: str | None,
        argument_2: str | None,
        database_name: str | None,
        trigger_name: str | None,
    ) -> int:
        del database_name, trigger_name
        nonlocal denied
        if action not in _ALLOWED_AUTHORIZER_ACTIONS:
            denied = True
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_PRAGMA and (
            argument_1 is None or argument_1.lower() not in _ALLOWED_READ_ONLY_PRAGMAS
        ):
            denied = True
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION and argument_2 == "load_extension":
            denied = True
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def check_deadline() -> int:
        return int(time.perf_counter() > deadline)

    connection.set_authorizer(authorize)
    connection.set_progress_handler(check_deadline, 1_000)

    try:
        cursor = connection.execute(sql, parameters or {})
        columns = tuple(description[0] for description in (cursor.description or ()))
        fetched = cursor.fetchmany(row_limit + 1)
    except sqlite3.DatabaseError as exc:
        if denied:
            raise QueryRejectedError("Only one read-only SQL statement is allowed") from exc
        if "one statement" in str(exc).lower():
            raise QueryRejectedError("Only one read-only SQL statement is allowed") from exc
        if time.perf_counter() > deadline or "interrupted" in str(exc).lower():
            raise QueryLimitError("Query execution timed out") from exc
        raise QueryError(str(exc)) from exc
    finally:
        connection.close()

    truncated = len(fetched) > row_limit
    rows = tuple(tuple(row) for row in fetched[:row_limit])
    returned_bytes = len(
        json.dumps(
            {"columns": columns, "rows": rows},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    if returned_bytes > byte_limit:
        raise QueryLimitError("Query result exceeded the byte limit")

    return QueryResult(
        columns=columns,
        rows=rows,
        truncated=truncated,
        returned_bytes=returned_bytes,
        execution_ms=(time.perf_counter() - started) * 1_000,
    )
