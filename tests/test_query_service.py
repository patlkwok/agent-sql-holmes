from __future__ import annotations

from pathlib import Path

import pytest

from agent_sql_holmes.puzzles.generator import create_puzzle_database
from agent_sql_holmes.puzzles.plans.witness_membership import generate_case
from agent_sql_holmes.query_service import (
    QueryRejectedError,
    execute_readonly_sql,
)


@pytest.fixture
def puzzle_database(tmp_path: Path) -> Path:
    database_path = tmp_path / "puzzle_0.db"
    create_puzzle_database(database_path, generate_case("query-service-seed"))
    return database_path


def test_controlled_query_returns_bounded_rows(puzzle_database: Path) -> None:
    result = execute_readonly_sql(
        puzzle_database,
        "SELECT id, name FROM person ORDER BY id",
        row_limit=3,
    )

    assert result.columns == ("id", "name")
    assert len(result.rows) == 3
    assert result.truncated is True
    assert result.returned_bytes > 0


@pytest.mark.parametrize(
    "sql",
    (
        "UPDATE person SET name = 'changed'",
        "ATTACH DATABASE ':memory:' AS other",
        "PRAGMA journal_mode",
        "SELECT id FROM person; SELECT id FROM person",
    ),
)
def test_controlled_query_rejects_non_select_or_multiple_statements(
    puzzle_database: Path,
    sql: str,
) -> None:
    before = puzzle_database.read_bytes()

    with pytest.raises(QueryRejectedError):
        execute_readonly_sql(puzzle_database, sql)

    assert puzzle_database.read_bytes() == before


def test_controlled_query_allows_read_only_schema_pragma(
    puzzle_database: Path,
) -> None:
    result = execute_readonly_sql(puzzle_database, "PRAGMA table_info(person)")

    assert "name" in result.columns
    assert any(row[1] == "id" for row in result.rows)
