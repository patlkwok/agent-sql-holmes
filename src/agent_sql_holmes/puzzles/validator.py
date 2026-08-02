from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from agent_sql_holmes.puzzles.models import CasePlan, PuzzleManifest
from agent_sql_holmes.puzzles.schema import (
    GAMEPLAY_FOREIGN_KEYS,
    GAMEPLAY_INDEXES,
    GAMEPLAY_TABLES,
)
from agent_sql_holmes.query_service import execute_readonly_sql


class PuzzleValidationError(Exception):
    """A candidate puzzle failed a release-blocking validation check."""


@dataclass(frozen=True)
class ValidationReport:
    database_checksum: str
    stage_1_candidates: tuple[int, ...]
    stage_2_candidates: tuple[int, ...]
    stage_1_clue_counts: dict[str, int]
    stage_2_clue_counts: dict[str, int]
    stage_1_without_clue_counts: dict[str, int]
    stage_2_without_clue_counts: dict[str, int]
    stage_1_prefix_counts: dict[str, int]
    stage_2_prefix_counts: dict[str, int]
    report_id: int
    witness_ids: tuple[int, int]
    plan_fingerprint: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_FORBIDDEN_SCHEMA_TERMS = (
    "answer",
    "culprit",
    "expected",
    "generator",
    "is_principal",
    "seed",
    "solution",
    "stage_2",
    "validation",
)


def database_checksum(database_path: Path) -> str:
    digest = hashlib.sha256()
    with database_path.open("rb") as database_file:
        for chunk in iter(lambda: database_file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_only_connection(database_path: Path) -> sqlite3.Connection:
    uri = f"{database_path.resolve().as_uri()}?mode=ro&immutable=1"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _clue_values(plan: CasePlan, clue_id: str) -> dict[str, str | int]:
    return plan.clue(clue_id).values


def _rendered_clue_values(clue: Any) -> tuple[str, ...]:
    if clue.clue_id == "income":
        return (f"${int(clue.values['income_min']):,}",)
    return tuple(
        str(value)
        for key, value in clue.values.items()
        if not (clue.clue_id == "relationship_link" and key == "stage_1_person_id")
    )


def _validate_schema(connection: sqlite3.Connection) -> None:
    objects = connection.execute(
        """
        SELECT type, name, COALESCE(sql, '') AS sql
        FROM sqlite_master
        WHERE type IN ('table', 'view', 'trigger')
        ORDER BY type, name
        """
    ).fetchall()
    tables = {str(row["name"]) for row in objects if row["type"] == "table"}
    expected_tables = set(GAMEPLAY_TABLES)
    if tables != expected_tables:
        raise PuzzleValidationError(
            f"Gameplay tables differ from the allowlist: {sorted(tables ^ expected_tables)}"
        )
    if any(row["type"] in {"view", "trigger"} for row in objects):
        raise PuzzleValidationError("Views and triggers are not allowed in gameplay databases")

    for row in objects:
        schema_text = f"{row['name']} {row['sql']}".lower()
        leaked = [term for term in _FORBIDDEN_SCHEMA_TERMS if term in schema_text]
        if leaked:
            raise PuzzleValidationError(
                f"Forbidden schema metadata in {row['name']}: {', '.join(leaked)}"
            )

    for table, expected_columns in GAMEPLAY_TABLES.items():
        columns = tuple(
            str(row["name"])
            for row in connection.execute(f'PRAGMA table_info("{table}")').fetchall()
        )
        if columns != expected_columns:
            raise PuzzleValidationError(
                f"Unexpected columns for {table}: expected {expected_columns}, got {columns}"
            )

        foreign_keys = frozenset(
            (
                str(row["from"]),
                str(row["table"]),
                str(row["to"]),
            )
            for row in connection.execute(f'PRAGMA foreign_key_list("{table}")').fetchall()
        )
        if foreign_keys != GAMEPLAY_FOREIGN_KEYS[table]:
            raise PuzzleValidationError(f"Unexpected foreign-key definition for {table}")

    explicit_indexes: dict[str, tuple[str, tuple[str, ...]]] = {}
    for table in GAMEPLAY_TABLES:
        for index in connection.execute(f'PRAGMA index_list("{table}")').fetchall():
            if index["origin"] != "c":
                continue
            index_name = str(index["name"])
            columns = tuple(
                str(row["name"])
                for row in connection.execute(f'PRAGMA index_info("{index_name}")').fetchall()
            )
            explicit_indexes[index_name] = (table, columns)
    if explicit_indexes != GAMEPLAY_INDEXES:
        raise PuzzleValidationError("Gameplay indexes differ from the allowlist")

    foreign_key_failures = connection.execute("PRAGMA foreign_key_check").fetchall()
    if foreign_key_failures:
        raise PuzzleValidationError("Foreign-key integrity check failed")


def _single_id(rows: Iterable[sqlite3.Row], label: str) -> int:
    ids = tuple(int(row[0]) for row in rows)
    if len(ids) != 1:
        raise PuzzleValidationError(f"{label} expected one row, found {len(ids)}")
    return ids[0]


def _validate_evidence_path(
    connection: sqlite3.Connection,
    plan: CasePlan,
) -> tuple[int, tuple[int, int]]:
    incident = _clue_values(plan, "incident_lookup")
    report_rows = connection.execute(
        """
        SELECT id, location, description
        FROM crime_scene_report
        WHERE incident_date = ?
          AND crime_type = ?
          AND city = ?
        """,
        (
            incident["incident_date"],
            incident["crime_type"],
            incident["city"],
        ),
    ).fetchall()
    if len(report_rows) != 1:
        raise PuzzleValidationError(
            f"Incident lookup expected one report, found {len(report_rows)}"
        )
    report = report_rows[0]
    if report["location"] != incident["location"]:
        raise PuzzleValidationError("Rendered incident location does not match the report")

    high_address = _clue_values(plan, "witness_highest_address")
    witness_high = _single_id(
        connection.execute(
            """
            SELECT id
            FROM person
            WHERE address_street_name = ?
              AND address_number = (
                  SELECT MAX(address_number)
                  FROM person
                  WHERE address_street_name = ?
              )
            """,
            (high_address["street"], high_address["street"]),
        ).fetchall(),
        "Highest-address witness",
    )

    named_address = _clue_values(plan, "witness_named_street")
    witness_named = _single_id(
        connection.execute(
            """
            SELECT id
            FROM person
            WHERE name LIKE ?
              AND address_street_name = ?
            """,
            (f"{named_address['first_name']} %", named_address["street"]),
        ).fetchall(),
        "Named witness",
    )
    if witness_high == witness_named:
        raise PuzzleValidationError("The two witness paths resolved to the same person")

    interview_rows = connection.execute(
        """
        SELECT person_id, transcript
        FROM interview
        WHERE person_id IN (?, ?)
        """,
        (witness_high, witness_named),
    ).fetchall()
    if {int(row["person_id"]) for row in interview_rows} != {witness_high, witness_named}:
        raise PuzzleValidationError("Both witnesses must have accessible interviews")
    interview_text = " ".join(str(row["transcript"]) for row in interview_rows)

    required_interview_values = tuple(
        rendered
        for clue in plan.stage_1_clues
        if clue.source == "interview"
        for rendered in _rendered_clue_values(clue)
    )
    for value in required_interview_values:
        if str(value) not in interview_text:
            raise PuzzleValidationError(f"Interview text omitted generated clue value: {value}")

    report_text = str(report["description"])
    for value in (
        high_address["street"],
        named_address["first_name"],
        named_address["street"],
    ):
        if str(value) not in report_text:
            raise PuzzleValidationError(f"Report text omitted generated witness clue: {value}")

    return int(report["id"]), (witness_high, witness_named)


def _stage_1_candidates(
    connection: sqlite3.Connection,
    plan: CasePlan,
    included_clues: frozenset[str],
) -> tuple[int, ...]:
    if plan.family == "employment-event":
        employment = _clue_values(plan, "employment_profile")
        event = _clue_values(plan, "event_presence")
        appearance = _clue_values(plan, "appearance")
        clauses: list[str] = []
        parameters: list[str | int] = []
        if "employment_profile" in included_clues:
            clauses.extend(("e.employer = ?", "e.job_title = ?"))
            parameters.extend((employment["employer"], employment["job_title"]))
        if "appearance" in included_clues:
            clauses.extend(("d.eye_color = ?", "d.height_cm BETWEEN ? AND ?"))
            parameters.extend(
                (appearance["eye_color"], appearance["height_min"], appearance["height_max"])
            )
        if "event_presence" in included_clues:
            clauses.append(
                "EXISTS (SELECT 1 FROM event_checkin AS v WHERE v.person_id = p.id "
                "AND v.event_name = ? AND v.event_date = ?)"
            )
            parameters.extend((event["event_name"], event["event_date"]))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = connection.execute(
            f"""SELECT DISTINCT p.id FROM person AS p
            JOIN employment AS e ON e.person_id = p.id
            JOIN drivers_license AS d ON d.id = p.license_id
            {where} ORDER BY p.id""",
            parameters,
        ).fetchall()
        return tuple(int(row[0]) for row in rows)

    if plan.family == "address-ledger":
        address = _clue_values(plan, "address_band")
        income = _clue_values(plan, "income_band")
        event = _clue_values(plan, "event_presence")
        clauses = []
        parameters = []
        if "address_band" in included_clues:
            clauses.extend(("p.address_street_name = ?", "p.address_number BETWEEN ? AND ?"))
            parameters.extend((address["street"], address["number_min"], address["number_max"]))
        if "income_band" in included_clues:
            clauses.append("i.annual_income BETWEEN ? AND ?")
            parameters.extend((income["income_min"], income["income_max"]))
        if "event_presence" in included_clues:
            clauses.append(
                "EXISTS (SELECT 1 FROM event_checkin AS e WHERE e.person_id = p.id "
                "AND e.event_name = ? AND e.event_date = ?)"
            )
            parameters.extend((event["event_name"], event["event_date"]))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = connection.execute(
            f"""SELECT p.id FROM person AS p JOIN income AS i ON i.ssn = p.ssn
            {where} ORDER BY p.id""",
            parameters,
        ).fetchall()
        return tuple(int(row[0]) for row in rows)

    if plan.family == "relationship-checkin":
        relationship = _clue_values(plan, "relationship_named")
        plate = _clue_values(plan, "plate_suffix")
        income = _clue_values(plan, "income_minimum")
        clauses = []
        parameters = []
        if "relationship_named" in included_clues:
            clauses.append(
                "EXISTS (SELECT 1 FROM relationship AS r JOIN person AS known "
                "ON known.id = r.related_person_id WHERE r.person_id = p.id "
                "AND known.name = ? AND r.relationship_type = ?)"
            )
            parameters.extend((relationship["reference_name"], relationship["relationship_type"]))
        if "plate_suffix" in included_clues:
            clauses.append("d.plate_number LIKE ?")
            parameters.append(f"%{plate['plate_suffix']}")
        if "income_minimum" in included_clues:
            clauses.append("i.annual_income > ?")
            parameters.append(income["income_min"])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = connection.execute(
            f"""SELECT p.id FROM person AS p
            JOIN drivers_license AS d ON d.id = p.license_id
            JOIN income AS i ON i.ssn = p.ssn
            {where} ORDER BY p.id""",
            parameters,
        ).fetchall()
        return tuple(int(row[0]) for row in rows)

    membership = _clue_values(plan, "membership_profile")
    checkin = _clue_values(plan, "membership_checkin")
    plate = _clue_values(plan, "plate_fragment")
    clauses: list[str] = []
    parameters: list[str | int] = []

    if "membership_profile" in included_clues:
        clauses.extend(
            (
                "m.organization_name = ?",
                "m.status = ?",
                "m.id LIKE ?",
            )
        )
        parameters.extend(
            (
                membership["organization"],
                membership["status"],
                f"{membership['prefix']}%",
            )
        )
    if "membership_checkin" in included_clues:
        clauses.append("c.checkin_date = ?")
        parameters.append(checkin["checkin_date"])
    if "plate_fragment" in included_clues:
        clauses.append("d.plate_number LIKE ?")
        parameters.append(f"%{plate['plate_fragment']}%")

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = connection.execute(
        f"""
        SELECT DISTINCT p.id
        FROM person AS p
        JOIN drivers_license AS d ON d.id = p.license_id
        JOIN membership AS m ON m.person_id = p.id
        JOIN membership_checkin AS c ON c.membership_id = m.id
        {where}
        ORDER BY p.id
        """,
        parameters,
    ).fetchall()
    return tuple(int(row[0]) for row in rows)


def _stage_2_candidates(
    connection: sqlite3.Connection,
    plan: CasePlan,
    included_clues: frozenset[str],
) -> tuple[int, ...]:
    if plan.family == "employment-event":
        relationship = _clue_values(plan, "relationship_link")
        vehicle = _clue_values(plan, "vehicle")
        income = _clue_values(plan, "income_band")
        clauses: list[str] = []
        parameters: list[str | int] = []
        if "relationship_link" in included_clues:
            clauses.append(
                "EXISTS (SELECT 1 FROM relationship AS r WHERE r.related_person_id = p.id "
                "AND r.person_id = ? AND r.relationship_type = ?)"
            )
            parameters.extend(
                (relationship["stage_1_person_id"], relationship["relationship_type"])
            )
        if "vehicle" in included_clues:
            clauses.extend(("d.car_make = ?", "d.car_model = ?"))
            parameters.extend((vehicle["car_make"], vehicle["car_model"]))
        if "income_band" in included_clues:
            clauses.append("i.annual_income BETWEEN ? AND ?")
            parameters.extend((income["income_min"], income["income_max"]))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = connection.execute(
            f"""SELECT p.id FROM person AS p
            JOIN drivers_license AS d ON d.id = p.license_id
            JOIN income AS i ON i.ssn = p.ssn {where} ORDER BY p.id""",
            parameters,
        ).fetchall()
        return tuple(int(row[0]) for row in rows)

    if plan.family == "address-ledger":
        employment = _clue_values(plan, "employment_tenure")
        membership = _clue_values(plan, "membership_profile")
        appearance = _clue_values(plan, "appearance")
        clauses = []
        parameters = []
        if "employment_tenure" in included_clues:
            clauses.extend(("e.employer = ?", "e.start_date < ?"))
            parameters.extend((employment["employer"], employment["start_before"]))
        if "membership_profile" in included_clues:
            clauses.extend(("m.organization_name = ?", "m.status = ?"))
            parameters.extend((membership["organization"], membership["membership_status"]))
        if "appearance" in included_clues:
            clauses.extend(("d.hair_color = ?", "d.gender = ?"))
            parameters.extend((appearance["hair_color"], appearance["gender"]))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = connection.execute(
            f"""SELECT DISTINCT p.id FROM person AS p
            JOIN employment AS e ON e.person_id = p.id
            JOIN membership AS m ON m.person_id = p.id
            JOIN drivers_license AS d ON d.id = p.license_id
            {where} ORDER BY p.id""",
            parameters,
        ).fetchall()
        return tuple(int(row[0]) for row in rows)

    if plan.family == "relationship-checkin":
        membership = _clue_values(plan, "membership_profile")
        checkin = _clue_values(plan, "checkin_count")
        employment = _clue_values(plan, "employment_profile")
        clauses = []
        parameters = []
        if "membership_profile" in included_clues:
            clauses.extend(("m.organization_name = ?", "m.status = ?"))
            parameters.extend((membership["organization"], membership["membership_status"]))
        if "employment_profile" in included_clues:
            clauses.extend(("e.employer = ?", "e.job_title = ?"))
            parameters.extend((employment["employer"], employment["job_title"]))
        checkin_where = ""
        having = ""
        if "checkin_count" in included_clues:
            checkin_where = "AND c.checkin_date BETWEEN ? AND ?"
            parameters.extend((checkin["range_start"], checkin["range_end"]))
            having = "HAVING COUNT(*) = ?"
            parameters.append(checkin["checkin_count"])
        where = (
            f"WHERE {' AND '.join(clauses)} {checkin_where}"
            if clauses
            else (f"WHERE 1 = 1 {checkin_where}")
        )
        rows = connection.execute(
            f"""SELECT p.id FROM person AS p
            JOIN membership AS m ON m.person_id = p.id
            JOIN membership_checkin AS c ON c.membership_id = m.id
            JOIN employment AS e ON e.person_id = p.id
            {where} GROUP BY p.id {having} ORDER BY p.id""",
            parameters,
        ).fetchall()
        return tuple(int(row[0]) for row in rows)

    vehicle = _clue_values(plan, "vehicle")
    income = _clue_values(plan, "income")
    attendance = _clue_values(plan, "event_attendance")
    age = _clue_values(plan, "age_range")
    clauses: list[str] = []
    parameters: list[str | int] = []

    if "vehicle" in included_clues:
        clauses.extend(("d.car_make = ?", "d.car_model = ?"))
        parameters.extend((vehicle["car_make"], vehicle["car_model"]))
    if "income" in included_clues:
        clauses.append("i.annual_income > ?")
        parameters.append(income["income_min"])
    if "age_range" in included_clues:
        clauses.append("d.age BETWEEN ? AND ?")
        parameters.extend((age["age_min"], age["age_max"]))
    if "event_attendance" in included_clues:
        clauses.append(
            """
            p.id IN (
                SELECT e.person_id
                FROM event_checkin AS e
                WHERE e.event_name = ?
                  AND e.event_date BETWEEN ? AND ?
                GROUP BY e.person_id
                HAVING COUNT(*) = ?
            )
            """
        )
        parameters.extend(
            (
                attendance["event_name"],
                attendance["month_start"],
                attendance["month_end"],
                attendance["event_count"],
            )
        )

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = connection.execute(
        f"""
        SELECT p.id
        FROM person AS p
        JOIN drivers_license AS d ON d.id = p.license_id
        JOIN income AS i ON i.ssn = p.ssn
        {where}
        ORDER BY p.id
        """,
        parameters,
    ).fetchall()
    return tuple(int(row[0]) for row in rows)


def _validate_stage_candidates(
    connection: sqlite3.Connection,
    manifest: PuzzleManifest,
) -> tuple[
    tuple[int, ...],
    tuple[int, ...],
    dict[str, int],
    dict[str, int],
    dict[str, int],
    dict[str, int],
    dict[str, int],
    dict[str, int],
]:
    stage_1_order = tuple(
        clue.clue_id for clue in manifest.plan.stage_1_clues if clue.source == "interview"
    )
    stage_2_order = tuple(clue.clue_id for clue in manifest.plan.stage_2_clues)
    stage_1_ids = frozenset(stage_1_order)
    stage_2_ids = frozenset(stage_2_order)

    stage_1_counts = {
        clue_id: len(_stage_1_candidates(connection, manifest.plan, frozenset({clue_id})))
        for clue_id in stage_1_ids
    }
    stage_2_counts = {
        clue_id: len(_stage_2_candidates(connection, manifest.plan, frozenset({clue_id})))
        for clue_id in stage_2_ids
    }
    if any(count <= 1 for count in stage_1_counts.values()):
        raise PuzzleValidationError("A Stage 1 final clue identifies at most one candidate")
    if any(count <= 1 for count in stage_2_counts.values()):
        raise PuzzleValidationError("A Stage 2 clue identifies at most one candidate")

    stage_1_full = _stage_1_candidates(connection, manifest.plan, stage_1_ids)
    stage_2_full = _stage_2_candidates(connection, manifest.plan, stage_2_ids)
    if len(stage_1_full) != 1:
        raise PuzzleValidationError(f"Stage 1 expected one candidate, found {len(stage_1_full)}")
    if len(stage_2_full) != 1:
        raise PuzzleValidationError(f"Stage 2 expected one candidate, found {len(stage_2_full)}")

    stage_1_without = {
        clue_id: len(_stage_1_candidates(connection, manifest.plan, stage_1_ids - {clue_id}))
        for clue_id in stage_1_ids
    }
    stage_2_without = {
        clue_id: len(_stage_2_candidates(connection, manifest.plan, stage_2_ids - {clue_id}))
        for clue_id in stage_2_ids
    }
    if any(count <= 1 for count in stage_1_without.values()):
        raise PuzzleValidationError("Every Stage 1 final clue must contribute to uniqueness")
    if any(count <= 1 for count in stage_2_without.values()):
        raise PuzzleValidationError("Every Stage 2 clue must contribute to uniqueness")

    stage_1_prefixes = {
        "+".join(stage_1_order[:index]): len(
            _stage_1_candidates(
                connection,
                manifest.plan,
                frozenset(stage_1_order[:index]),
            )
        )
        for index in range(1, len(stage_1_order) + 1)
    }
    stage_2_prefixes = {
        "+".join(stage_2_order[:index]): len(
            _stage_2_candidates(
                connection,
                manifest.plan,
                frozenset(stage_2_order[:index]),
            )
        )
        for index in range(1, len(stage_2_order) + 1)
    }
    if any(count <= 1 for count in tuple(stage_1_prefixes.values())[:-1]):
        raise PuzzleValidationError("A Stage 1 clue prefix resolves the answer too early")
    if any(count <= 1 for count in tuple(stage_2_prefixes.values())[:-1]):
        raise PuzzleValidationError("A Stage 2 clue prefix resolves the answer too early")

    if stage_1_full[0] != manifest.stage_1_answer:
        raise PuzzleValidationError("Stage 1 generator answer disagrees with independent solver")
    if stage_2_full[0] != manifest.stage_2_answer:
        raise PuzzleValidationError("Stage 2 generator answer disagrees with independent solver")

    return (
        stage_1_full,
        stage_2_full,
        stage_1_counts,
        stage_2_counts,
        stage_1_without,
        stage_2_without,
        stage_1_prefixes,
        stage_2_prefixes,
    )


def _stage_2_interview_values(plan: CasePlan) -> tuple[str, ...]:
    return tuple(
        rendered for clue in plan.stage_2_clues for rendered in _rendered_clue_values(clue)
    )


def _validate_stage_2_interview(
    connection: sqlite3.Connection,
    plan: CasePlan,
    stage_1_person_id: int,
) -> None:
    rows = connection.execute(
        """
        SELECT transcript
        FROM interview
        WHERE person_id = ?
        """,
        (stage_1_person_id,),
    ).fetchall()
    if len(rows) != 1:
        raise PuzzleValidationError(
            "The independently solved Stage 1 person must have one interview"
        )
    transcript = str(rows[0]["transcript"])
    for rendered in _stage_2_interview_values(plan):
        if rendered not in transcript:
            raise PuzzleValidationError(
                f"Stage 1 person's interview omitted Stage 2 clue value: {rendered}"
            )


def _canonical_parameters(plan: CasePlan) -> tuple[dict[str, str | int], dict[str, str | int]]:
    if plan.family == "employment-event":
        employment = _clue_values(plan, "employment_profile")
        event = _clue_values(plan, "event_presence")
        appearance = _clue_values(plan, "appearance")
        relationship = _clue_values(plan, "relationship_link")
        vehicle = _clue_values(plan, "vehicle")
        income = _clue_values(plan, "income_band")
        return (
            {**employment, **event, **appearance},
            {**relationship, **vehicle, **income},
        )
    if plan.family == "address-ledger":
        address = _clue_values(plan, "address_band")
        income = _clue_values(plan, "income_band")
        event = _clue_values(plan, "event_presence")
        employment = _clue_values(plan, "employment_tenure")
        membership = _clue_values(plan, "membership_profile")
        appearance = _clue_values(plan, "appearance")
        return (
            {**address, **income, **event},
            {**employment, **membership, **appearance},
        )
    if plan.family == "relationship-checkin":
        relationship = _clue_values(plan, "relationship_named")
        plate = _clue_values(plan, "plate_suffix")
        income = _clue_values(plan, "income_minimum")
        membership = _clue_values(plan, "membership_profile")
        checkin = _clue_values(plan, "checkin_count")
        employment = _clue_values(plan, "employment_profile")
        return (
            {**relationship, "plate_suffix": f"%{plate['plate_suffix']}", **income},
            {**membership, **checkin, **employment},
        )
    membership = _clue_values(plan, "membership_profile")
    checkin = _clue_values(plan, "membership_checkin")
    plate = _clue_values(plan, "plate_fragment")
    vehicle = _clue_values(plan, "vehicle")
    income = _clue_values(plan, "income")
    attendance = _clue_values(plan, "event_attendance")
    age = _clue_values(plan, "age_range")
    return (
        {
            "organization": membership["organization"],
            "status": membership["status"],
            "membership_prefix": f"{membership['prefix']}%",
            "checkin_date": checkin["checkin_date"],
            "plate_fragment": f"%{plate['plate_fragment']}%",
        },
        {
            "car_make": vehicle["car_make"],
            "car_model": vehicle["car_model"],
            "age_min": age["age_min"],
            "age_max": age["age_max"],
            "income_min": income["income_min"],
            "event_name": attendance["event_name"],
            "month_start": attendance["month_start"],
            "month_end": attendance["month_end"],
            "event_count": attendance["event_count"],
        },
    )


def _validate_controlled_query_reachability(
    database_path: Path,
    manifest: PuzzleManifest,
    stage_1_candidates: tuple[int, ...],
    stage_2_candidates: tuple[int, ...],
) -> None:
    stage_1_parameters, stage_2_parameters = _canonical_parameters(manifest.plan)
    stage_1_result = execute_readonly_sql(
        database_path,
        manifest.plan.canonical_stage_1_sql,
        stage_1_parameters,
    )
    interview_result = execute_readonly_sql(
        database_path,
        "SELECT transcript FROM interview WHERE person_id = :person_id",
        {"person_id": stage_1_candidates[0]},
    )
    stage_2_result = execute_readonly_sql(
        database_path,
        manifest.plan.canonical_stage_2_sql,
        stage_2_parameters,
    )
    if tuple(int(row[0]) for row in stage_1_result.rows) != stage_1_candidates:
        raise PuzzleValidationError("Controlled query returned the wrong Stage 1 candidates")
    if len(interview_result.rows) != 1:
        raise PuzzleValidationError(
            "Controlled query could not reach the Stage 1 person's interview"
        )
    interview_text = str(interview_result.rows[0][0])
    if any(value not in interview_text for value in _stage_2_interview_values(manifest.plan)):
        raise PuzzleValidationError("Controlled query interview omitted a Stage 2 clue")
    if tuple(int(row[0]) for row in stage_2_result.rows) != stage_2_candidates:
        raise PuzzleValidationError("Controlled query returned the wrong Stage 2 candidates")


def _validate_rendered_instructions(plan: CasePlan) -> None:
    incident = _clue_values(plan, "incident_lookup")
    for value in incident.values():
        if str(value) not in plan.stage_1_instructions:
            raise PuzzleValidationError(
                f"Stage 1 instructions omitted generated incident value: {value}"
            )

    if "interview" not in plan.stage_2_instructions.casefold():
        raise PuzzleValidationError("Stage 2 instructions must direct play to an interview")
    leaked_values = [
        value for value in _stage_2_interview_values(plan) if value in plan.stage_2_instructions
    ]
    if leaked_values:
        raise PuzzleValidationError(
            f"Stage 2 instructions directly exposed interview clues: {leaked_values}"
        )


def validate_puzzle(
    database_path: Path,
    manifest: PuzzleManifest,
) -> ValidationReport:
    if database_path.name != f"puzzle_{manifest.game_id}.db":
        raise PuzzleValidationError("Puzzle filename does not match its game ID")
    if not database_path.is_file():
        raise PuzzleValidationError("Puzzle database does not exist")

    checksum_before = database_checksum(database_path)
    if checksum_before != manifest.database_checksum:
        raise PuzzleValidationError("Database checksum does not match the manifest")

    with closing(_read_only_connection(database_path)) as connection:
        _validate_schema(connection)
        report_id, witness_ids = _validate_evidence_path(connection, manifest.plan)
        (
            stage_1_candidates,
            stage_2_candidates,
            stage_1_counts,
            stage_2_counts,
            stage_1_without,
            stage_2_without,
            stage_1_prefixes,
            stage_2_prefixes,
        ) = _validate_stage_candidates(connection, manifest)
        _validate_stage_2_interview(
            connection,
            manifest.plan,
            stage_1_candidates[0],
        )

    _validate_rendered_instructions(manifest.plan)
    _validate_controlled_query_reachability(
        database_path,
        manifest,
        stage_1_candidates,
        stage_2_candidates,
    )

    checksum_after = database_checksum(database_path)
    if checksum_after != checksum_before:
        raise PuzzleValidationError("Validation modified the immutable puzzle database")

    return ValidationReport(
        database_checksum=checksum_after,
        stage_1_candidates=stage_1_candidates,
        stage_2_candidates=stage_2_candidates,
        stage_1_clue_counts=stage_1_counts,
        stage_2_clue_counts=stage_2_counts,
        stage_1_without_clue_counts=stage_1_without,
        stage_2_without_clue_counts=stage_2_without,
        stage_1_prefix_counts=stage_1_prefixes,
        stage_2_prefix_counts=stage_2_prefixes,
        report_id=report_id,
        witness_ids=witness_ids,
        plan_fingerprint=manifest.plan.fingerprint,
    )
