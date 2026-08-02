from __future__ import annotations

import hashlib
import json
import random
from dataclasses import replace
from datetime import date, timedelta

from agent_sql_holmes.puzzles.models import CasePlan, ClueSpec, GeneratedCase
from agent_sql_holmes.puzzles.plans.witness_membership import generate_case as generate_base_case

FAMILY_IDS = (
    "witness-membership",
    "employment-event",
    "address-ledger",
    "relationship-checkin",
)


def _clue(clue_id: str, stage: int, kind: str, values: dict[str, str | int]) -> ClueSpec:
    return ClueSpec(clue_id, stage, "interview", kind, values)


def _fingerprint(
    family: str,
    incident_family: str,
    stage_1_sql: str,
    stage_2_sql: str,
) -> str:
    encoded = json.dumps(
        {
            "family": family,
            "incident_family": incident_family,
            "stage_1_sql": stage_1_sql,
            "stage_2_sql": stage_2_sql,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _roles(case: GeneratedCase, rng: random.Random) -> tuple[tuple[int, ...], tuple[int, ...]]:
    witness_ids = {
        int(row["person_id"]) for row in case.rows["interview"] if int(row["id"]) in {1, 2}
    }
    available = [
        int(row["id"])
        for row in case.rows["person"]
        if int(row["id"]) not in {case.stage_1_answer, case.stage_2_answer, *witness_ids}
    ]
    rng.shuffle(available)
    return tuple(available[:3]), tuple(available[3:6])


def _pass_set(target: int, decoys: tuple[int, ...], failed_clue: int) -> set[int]:
    return {target, *(person_id for index, person_id in enumerate(decoys) if index != failed_clue)}


def _replace_interviews(
    case: GeneratedCase,
    stage_1_texts: tuple[str, str],
    stage_2_text: str,
) -> None:
    for row in case.rows["interview"]:
        if int(row["id"]) == 1:
            row["transcript"] = stage_1_texts[0]
        elif int(row["id"]) == 2:
            row["transcript"] = stage_1_texts[1]
        elif int(row["person_id"]) == case.stage_1_answer:
            row["transcript"] = stage_2_text


def _plan(
    case: GeneratedCase,
    *,
    family: str,
    incident_family: str,
    incident_type: str,
    incident_location: str,
    incident_subject: str,
    stage_1_clues: tuple[ClueSpec, ...],
    stage_2_clues: tuple[ClueSpec, ...],
    stage_1_sql: str,
    stage_2_sql: str,
) -> GeneratedCase:
    original_evidence_clues = case.plan.stage_1_clues[:3]
    original_incident = original_evidence_clues[0].values
    for report in case.rows["crime_scene_report"]:
        if (
            str(report["incident_date"]) == str(original_incident["incident_date"])
            and str(report["crime_type"]) == str(original_incident["crime_type"])
            and str(report["city"]) == str(original_incident["city"])
        ):
            report["crime_type"] = incident_type
            report["location"] = incident_location
            break
    incident = {
        **original_incident,
        "crime_type": incident_type,
        "location": incident_location,
    }
    evidence_clues = (
        replace(original_evidence_clues[0], values=incident),
        *original_evidence_clues[1:],
    )
    instructions = (
        f"{incident_subject} Investigate the {incident_type} reported in "
        f"{incident['city']} on {incident['incident_date']} at {incident_location}. "
        "Find the report, follow the witness evidence, and submit the responsible "
        "person's stable person ID."
    )
    stage_2_instructions = (
        "Now examine the interview record belonging to the person you identified in "
        "Stage 1. Follow the evidence in that transcript to identify the organizer, then "
        "submit that person's stable person ID."
    )
    plan = CasePlan(
        family=family,
        family_version="1.1.0",
        renderer_version="1.1.0",
        difficulty_profile=case.plan.difficulty_profile,
        incident_family=incident_family,
        stage_1_instructions=instructions,
        stage_2_instructions=stage_2_instructions,
        stage_1_clues=(*evidence_clues, *stage_1_clues),
        stage_2_clues=stage_2_clues,
        fingerprint=_fingerprint(family, incident_family, stage_1_sql, stage_2_sql),
        canonical_stage_1_sql=stage_1_sql,
        canonical_stage_2_sql=stage_2_sql,
    )
    return replace(case, plan=plan)


def _by_person(
    rows: list[dict[str, str | int]], key: str = "person_id"
) -> dict[int, dict[str, str | int]]:
    return {int(row[key]): row for row in rows}


def _licenses(case: GeneratedCase) -> dict[int, dict[str, str | int]]:
    by_license = {int(row["id"]): row for row in case.rows["drivers_license"]}
    return {
        int(person["id"]): by_license[int(person["license_id"])] for person in case.rows["person"]
    }


def _incomes(case: GeneratedCase) -> dict[int, dict[str, str | int]]:
    by_ssn = {str(row["ssn"]): row for row in case.rows["income"]}
    return {int(person["id"]): by_ssn[str(person["ssn"])] for person in case.rows["person"]}


def _add_event(case: GeneratedCase, person_ids: set[int], name: str, event_date: str) -> None:
    case.rows["event_checkin"][:] = [
        row
        for row in case.rows["event_checkin"]
        if not (str(row["event_name"]) == name and str(row["event_date"]) == event_date)
    ]
    next_id = max((int(row["id"]) for row in case.rows["event_checkin"]), default=0) + 1
    for person_id in person_ids:
        case.rows["event_checkin"].append(
            {"id": next_id, "person_id": person_id, "event_name": name, "event_date": event_date}
        )
        next_id += 1


def _employment_event(seed: str) -> GeneratedCase:
    rng = random.Random(f"employment-event:{seed}")
    case = generate_base_case(f"employment-event:{seed}")
    stage_1_decoys, stage_2_decoys = _roles(case, rng)
    employment = _by_person(case.rows["employment"])
    licenses = _licenses(case)
    incomes = _incomes(case)

    employer, job_title = "Northwind Observatory", "Security Analyst"
    event_name, event_date = "Municipal Technology Expo", "2024-06-14"
    eye_color, height_min, height_max = "green", 168, 176
    for row in employment.values():
        row["employer"], row["job_title"] = "General Services", "Associate"
    for row in licenses.values():
        row["eye_color"], row["height_cm"] = "brown", 160
    for person_id in _pass_set(case.stage_1_answer, stage_1_decoys, 0):
        employment[person_id]["employer"], employment[person_id]["job_title"] = employer, job_title
    _add_event(case, _pass_set(case.stage_1_answer, stage_1_decoys, 1), event_name, event_date)
    for person_id in _pass_set(case.stage_1_answer, stage_1_decoys, 2):
        licenses[person_id]["eye_color"], licenses[person_id]["height_cm"] = eye_color, 172

    relationship_type = "business partner"
    car_make, car_model = "Volvo", "S90"
    income_min, income_max = 142000, 168000
    case.rows["relationship"][:] = []
    for person_id in _pass_set(case.stage_2_answer, stage_2_decoys, 0):
        case.rows["relationship"].append(
            {
                "person_id": case.stage_1_answer,
                "related_person_id": person_id,
                "relationship_type": relationship_type,
            }
        )
    for row in licenses.values():
        row["car_make"], row["car_model"] = "Ford", "Focus"
    for person_id in _pass_set(case.stage_2_answer, stage_2_decoys, 1):
        licenses[person_id]["car_make"], licenses[person_id]["car_model"] = car_make, car_model
    for row in incomes.values():
        row["annual_income"] = 70000
    for person_id in _pass_set(case.stage_2_answer, stage_2_decoys, 2):
        incomes[person_id]["annual_income"] = 155000

    _replace_interviews(
        case,
        (
            f"The person worked as a {job_title} at {employer} and attended "
            f"{event_name} on {event_date}.",
            f"The person had {eye_color} eyes and stood between {height_min} and "
            f"{height_max} centimeters tall.",
        ),
        f"My {relationship_type} drove a {car_make} {car_model} and earned between "
        f"{income_min} and {income_max} dollars annually.",
    )
    stage_1_sql = """
SELECT DISTINCT p.id FROM person AS p
JOIN employment AS e ON e.person_id = p.id
JOIN drivers_license AS d ON d.id = p.license_id
WHERE e.employer = :employer AND e.job_title = :job_title
  AND d.eye_color = :eye_color AND d.height_cm BETWEEN :height_min AND :height_max
  AND EXISTS (SELECT 1 FROM event_checkin AS v WHERE v.person_id = p.id
              AND v.event_name = :event_name AND v.event_date = :event_date)
ORDER BY p.id
""".strip()
    stage_2_sql = """
SELECT p.id FROM relationship AS r
JOIN person AS p ON p.id = r.related_person_id
JOIN drivers_license AS d ON d.id = p.license_id
JOIN income AS i ON i.ssn = p.ssn
WHERE r.person_id = :stage_1_person_id AND r.relationship_type = :relationship_type
  AND d.car_make = :car_make AND d.car_model = :car_model
  AND i.annual_income BETWEEN :income_min AND :income_max
ORDER BY p.id
""".strip()
    return _plan(
        case,
        family="employment-event",
        incident_family="records-fraud",
        incident_type="credential fraud",
        incident_location="Municipal Data Center",
        incident_subject="A restricted archive credential was used to alter public records.",
        stage_1_clues=(
            _clue(
                "employment_profile",
                1,
                "employment",
                {"employer": employer, "job_title": job_title},
            ),
            _clue(
                "event_presence",
                1,
                "event_date",
                {"event_name": event_name, "event_date": event_date},
            ),
            _clue(
                "appearance",
                1,
                "appearance",
                {"eye_color": eye_color, "height_min": height_min, "height_max": height_max},
            ),
        ),
        stage_2_clues=(
            _clue(
                "relationship_link",
                2,
                "relationship",
                {
                    "relationship_type": relationship_type,
                    "stage_1_person_id": case.stage_1_answer,
                },
            ),
            _clue("vehicle", 2, "vehicle", {"car_make": car_make, "car_model": car_model}),
            _clue(
                "income_band", 2, "between", {"income_min": income_min, "income_max": income_max}
            ),
        ),
        stage_1_sql=stage_1_sql,
        stage_2_sql=stage_2_sql,
    )


def _address_ledger(seed: str) -> GeneratedCase:
    rng = random.Random(f"address-ledger:{seed}")
    case = generate_base_case(f"address-ledger:{seed}")
    stage_1_decoys, stage_2_decoys = _roles(case, rng)
    people = {int(row["id"]): row for row in case.rows["person"]}
    incomes = _incomes(case)
    employment = _by_person(case.rows["employment"])
    licenses = _licenses(case)
    memberships = _by_person(case.rows["membership"])

    street, number_min, number_max = "Sycamore Way", 300, 380
    income_min, income_max = 92000, 108000
    event_name, event_date = "Civic Ledger Workshop", "2024-03-09"
    for person_id in _pass_set(case.stage_1_answer, stage_1_decoys, 0):
        people[person_id]["address_street_name"], people[person_id]["address_number"] = street, 340
    for row in incomes.values():
        row["annual_income"] = 60000
    for person_id in _pass_set(case.stage_1_answer, stage_1_decoys, 1):
        incomes[person_id]["annual_income"] = 100000
    _add_event(case, _pass_set(case.stage_1_answer, stage_1_decoys, 2), event_name, event_date)

    employer, start_before = "Halcyon Logistics", "2018-01-01"
    organization, membership_status = "Meridian Historical Society", "active"
    hair_color, gender = "red", "female"
    for row in employment.values():
        row["employer"], row["start_date"] = "General Services", "2022-01-01"
    for person_id in _pass_set(case.stage_2_answer, stage_2_decoys, 0):
        employment[person_id]["employer"], employment[person_id]["start_date"] = (
            employer,
            "2016-05-01",
        )
    for row in memberships.values():
        row["organization_name"], row["status"] = "Community Club", "standard"
    for person_id in _pass_set(case.stage_2_answer, stage_2_decoys, 1):
        memberships[person_id]["organization_name"], memberships[person_id]["status"] = (
            organization,
            membership_status,
        )
    for row in licenses.values():
        row["hair_color"], row["gender"] = "brown", "male"
    for person_id in _pass_set(case.stage_2_answer, stage_2_decoys, 2):
        licenses[person_id]["hair_color"], licenses[person_id]["gender"] = hair_color, gender

    _replace_interviews(
        case,
        (
            f"The person lived on {street} at a number between {number_min} and "
            f"{number_max}, and earned between {income_min} and {income_max} dollars.",
            f"I saw the same person attend {event_name} on {event_date}.",
        ),
        f"The organizer worked for {employer} from before {start_before}, held {membership_status} "
        f"status at {organization}, and had {hair_color} hair with gender listed as {gender}.",
    )
    stage_1_sql = """
SELECT p.id FROM person AS p JOIN income AS i ON i.ssn = p.ssn
WHERE p.address_street_name = :street
  AND p.address_number BETWEEN :number_min AND :number_max
  AND i.annual_income BETWEEN :income_min AND :income_max
  AND EXISTS (SELECT 1 FROM event_checkin AS e WHERE e.person_id = p.id
              AND e.event_name = :event_name AND e.event_date = :event_date)
ORDER BY p.id
""".strip()
    stage_2_sql = """
SELECT DISTINCT p.id FROM person AS p
JOIN employment AS e ON e.person_id = p.id
JOIN membership AS m ON m.person_id = p.id
JOIN drivers_license AS d ON d.id = p.license_id
WHERE e.employer = :employer AND e.start_date < :start_before
  AND m.organization_name = :organization AND m.status = :membership_status
  AND d.hair_color = :hair_color AND d.gender = :gender
ORDER BY p.id
""".strip()
    return _plan(
        case,
        family="address-ledger",
        incident_family="document-burglary",
        incident_type="document burglary",
        incident_location="Land Registry Annex",
        incident_subject="A historic property ledger disappeared from a secured cabinet.",
        stage_1_clues=(
            _clue(
                "address_band",
                1,
                "address",
                {"street": street, "number_min": number_min, "number_max": number_max},
            ),
            _clue(
                "income_band", 1, "between", {"income_min": income_min, "income_max": income_max}
            ),
            _clue(
                "event_presence",
                1,
                "event_date",
                {"event_name": event_name, "event_date": event_date},
            ),
        ),
        stage_2_clues=(
            _clue(
                "employment_tenure",
                2,
                "employment",
                {"employer": employer, "start_before": start_before},
            ),
            _clue(
                "membership_profile",
                2,
                "membership",
                {"organization": organization, "membership_status": membership_status},
            ),
            _clue("appearance", 2, "appearance", {"hair_color": hair_color, "gender": gender}),
        ),
        stage_1_sql=stage_1_sql,
        stage_2_sql=stage_2_sql,
    )


def _relationship_checkin(seed: str) -> GeneratedCase:
    rng = random.Random(f"relationship-checkin:{seed}")
    case = generate_base_case(f"relationship-checkin:{seed}")
    stage_1_decoys, stage_2_decoys = _roles(case, rng)
    people = {int(row["id"]): row for row in case.rows["person"]}
    licenses = _licenses(case)
    incomes = _incomes(case)
    employment = _by_person(case.rows["employment"])
    memberships = _by_person(case.rows["membership"])

    reference_id = int(
        next(row["person_id"] for row in case.rows["interview"] if int(row["id"]) == 1)
    )
    reference_name = str(people[reference_id]["name"])
    relationship_type = "former coworker"
    plate_suffix, income_min = "R8K", 125000
    case.rows["relationship"][:] = []
    for person_id in _pass_set(case.stage_1_answer, stage_1_decoys, 0):
        case.rows["relationship"].append(
            {
                "person_id": person_id,
                "related_person_id": reference_id,
                "relationship_type": relationship_type,
            }
        )
    for index, row in enumerate(licenses.values()):
        row["plate_number"] = f"Z{index:03d}000"
    for person_id in _pass_set(case.stage_1_answer, stage_1_decoys, 1):
        licenses[person_id]["plate_number"] = (
            str(licenses[person_id]["plate_number"])[:4] + plate_suffix
        )
    for row in incomes.values():
        row["annual_income"] = 80000
    for person_id in _pass_set(case.stage_1_answer, stage_1_decoys, 2):
        incomes[person_id]["annual_income"] = 140000

    organization, membership_status = "Atlas Rowing Cooperative", "active"
    range_start, range_end, checkin_count = "2024-08-01", "2024-08-31", 3
    employer, job_title = "Orchid Biotech", "Operations Director"
    for row in memberships.values():
        row["organization_name"], row["status"] = "Community Club", "standard"
    for person_id in _pass_set(case.stage_2_answer, stage_2_decoys, 0):
        memberships[person_id]["organization_name"], memberships[person_id]["status"] = (
            organization,
            membership_status,
        )
    case.rows["membership_checkin"][:] = [
        row
        for row in case.rows["membership_checkin"]
        if not range_start <= str(row["checkin_date"]) <= range_end
    ]
    next_id = max(int(row["id"]) for row in case.rows["membership_checkin"]) + 1
    checkin_pass = _pass_set(case.stage_2_answer, stage_2_decoys, 1)
    for person_id in checkin_pass:
        for offset in range(checkin_count):
            case.rows["membership_checkin"].append(
                {
                    "id": next_id,
                    "membership_id": memberships[person_id]["id"],
                    "checkin_date": (
                        date.fromisoformat(range_start) + timedelta(days=offset * 5)
                    ).isoformat(),
                    "checkin_time": "18:00",
                }
            )
            next_id += 1
    for row in employment.values():
        row["employer"], row["job_title"] = "General Services", "Associate"
    for person_id in _pass_set(case.stage_2_answer, stage_2_decoys, 2):
        employment[person_id]["employer"], employment[person_id]["job_title"] = employer, job_title

    _replace_interviews(
        case,
        (
            f"The person was a {relationship_type} of {reference_name} and had a plate "
            f"ending in {plate_suffix}.",
            f"The person I saw earned more than {income_min} dollars.",
        ),
        f"The organizer held {membership_status} status at {organization}, checked in exactly "
        f"{checkin_count} times between {range_start} and {range_end}, and worked as a "
        f"{job_title} at {employer}.",
    )
    stage_1_sql = """
SELECT DISTINCT p.id FROM person AS p
JOIN relationship AS r ON r.person_id = p.id
JOIN person AS known ON known.id = r.related_person_id
JOIN drivers_license AS d ON d.id = p.license_id
JOIN income AS i ON i.ssn = p.ssn
WHERE known.name = :reference_name AND r.relationship_type = :relationship_type
  AND d.plate_number LIKE :plate_suffix AND i.annual_income > :income_min
ORDER BY p.id
""".strip()
    stage_2_sql = """
SELECT p.id FROM person AS p
JOIN membership AS m ON m.person_id = p.id
JOIN membership_checkin AS c ON c.membership_id = m.id
JOIN employment AS e ON e.person_id = p.id
WHERE m.organization_name = :organization AND m.status = :membership_status
  AND e.employer = :employer AND e.job_title = :job_title
  AND c.checkin_date BETWEEN :range_start AND :range_end
GROUP BY p.id HAVING COUNT(*) = :checkin_count
ORDER BY p.id
""".strip()
    return _plan(
        case,
        family="relationship-checkin",
        incident_family="gallery-burglary",
        incident_type="provenance forgery",
        incident_location="City Gallery Conservation Lab",
        incident_subject="A sculpture's provenance certificate was replaced with a forgery.",
        stage_1_clues=(
            _clue(
                "relationship_named",
                1,
                "relationship",
                {"reference_name": reference_name, "relationship_type": relationship_type},
            ),
            _clue("plate_suffix", 1, "suffix", {"plate_suffix": plate_suffix}),
            _clue("income_minimum", 1, "greater_than", {"income_min": income_min}),
        ),
        stage_2_clues=(
            _clue(
                "membership_profile",
                2,
                "membership",
                {"organization": organization, "membership_status": membership_status},
            ),
            _clue(
                "checkin_count",
                2,
                "group_count",
                {
                    "range_start": range_start,
                    "range_end": range_end,
                    "checkin_count": checkin_count,
                },
            ),
            _clue(
                "employment_profile",
                2,
                "employment",
                {"employer": employer, "job_title": job_title},
            ),
        ),
        stage_1_sql=stage_1_sql,
        stage_2_sql=stage_2_sql,
    )


def generate_case(seed: str, family: str) -> GeneratedCase:
    if family == "witness-membership":
        return generate_base_case(seed)
    if family == "employment-event":
        return _employment_event(seed)
    if family == "address-ledger":
        return _address_ledger(seed)
    if family == "relationship-checkin":
        return _relationship_checkin(seed)
    raise ValueError(f"Unknown puzzle family: {family}")
