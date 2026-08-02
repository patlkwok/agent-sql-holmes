from __future__ import annotations

import hashlib
import json
import random
import string
from datetime import date, timedelta

from agent_sql_holmes.puzzles.models import CasePlan, ClueSpec, GeneratedCase

FAMILY_ID = "witness-membership"
FAMILY_VERSION = "1.2.0"
RENDERER_VERSION = "1.2.0"
DIFFICULTY_PROFILE = "standard-v1"
PERSON_COUNT = 44

FIRST_NAMES = (
    "Avery",
    "Blair",
    "Cameron",
    "Daria",
    "Elias",
    "Farah",
    "Gideon",
    "Hana",
    "Iris",
    "Jonah",
    "Kira",
    "Leon",
    "Mara",
    "Nolan",
    "Oren",
    "Priya",
    "Quinn",
    "Rhea",
    "Soren",
    "Talia",
    "Uma",
    "Victor",
    "Willa",
    "Xavier",
)

LAST_NAMES = (
    "Abbott",
    "Bennett",
    "Castillo",
    "Dawson",
    "Ellis",
    "Farrell",
    "Garcia",
    "Hughes",
    "Ito",
    "Jensen",
    "Khan",
    "Larsen",
    "Monroe",
    "Navarro",
    "Okafor",
    "Patel",
    "Reed",
    "Sato",
    "Tran",
    "Usman",
    "Vega",
    "Walsh",
    "Xu",
    "Young",
)

STREETS = (
    "Alder Street",
    "Birch Avenue",
    "Cedar Lane",
    "Dogwood Road",
    "Elm Street",
    "Fir Avenue",
    "Juniper Street",
    "Laurel Road",
    "Maple Avenue",
    "Oak Street",
    "Pine Lane",
    "Willow Road",
)

CITIES = ("Bellweather", "Clearwater", "Northbridge", "Redwood", "Stonehaven")
LOCATIONS = (
    "Civic Archive",
    "Maritime Reading Room",
    "Municipal Records Hall",
    "Old Courthouse Gallery",
)
ORGANIZATIONS = (
    "Harbor Athletic Club",
    "Lantern Fitness Center",
    "Northstar Recreation Club",
    "Summit Training Hall",
)
EVENTS = ("Collectors Forum", "Founders Gala", "Patrons Reception", "Winter Benefit")
EMPLOYERS = (
    "Aster Shipping",
    "Bellweather University",
    "Civic Arts Council",
    "Northline Insurance",
    "Redwood Transit",
)
JOB_TITLES = ("Analyst", "Archivist", "Coordinator", "Engineer", "Manager")
CAR_OPTIONS = (
    ("Honda", "Civic"),
    ("Mazda", "CX-5"),
    ("Subaru", "Outback"),
    ("Toyota", "Corolla"),
    ("Volkswagen", "Jetta"),
)
TARGET_CARS = (("Audi", "A6"), ("Lexus", "ES"), ("Tesla", "Model S"))
EYE_COLORS = ("amber", "blue", "brown", "green", "gray")
HAIR_COLORS = ("black", "blond", "brown", "red", "gray")
GENDERS = ("female", "male", "nonbinary")


def _unique_numbers(
    rng: random.Random,
    count: int,
    start: int,
    stop: int,
) -> list[int]:
    return rng.sample(range(start, stop), count)


def _plate(rng: random.Random, forbidden_fragment: str) -> str:
    alphabet = string.ascii_uppercase + string.digits
    while True:
        candidate = "".join(rng.choice(alphabet) for _ in range(7))
        if forbidden_fragment not in candidate:
            return candidate


def _membership_id(rng: random.Random, forbidden_prefix: str) -> str:
    alphabet = string.ascii_uppercase + string.digits
    while True:
        candidate = "".join(rng.choice(alphabet) for _ in range(8))
        if not candidate.startswith(forbidden_prefix):
            return candidate


def _fingerprint() -> str:
    structure = {
        "family": FAMILY_ID,
        "stage_1": {
            "tables": [
                "crime_scene_report",
                "person",
                "interview",
                "membership",
                "membership_checkin",
                "drivers_license",
            ],
            "operators": ["equality", "maximum", "prefix", "contains"],
            "path": [
                "report",
                "witnesses",
                "interviews",
                "membership+checkin+license",
                "person",
            ],
            "decoys": "each-final-clue-omitted",
        },
        "stage_2": {
            "tables": [
                "person",
                "interview",
                "drivers_license",
                "event_checkin",
                "income",
            ],
            "operators": ["between", "greater-than", "group-count", "equality"],
            "path": [
                "stage-1-person",
                "interview",
                "event-aggregation+income+license",
                "person",
            ],
            "decoys": "each-final-clue-omitted",
        },
        "transition": "culprit-identifies-broker",
    }
    encoded = json.dumps(structure, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _canonical_stage_1_sql() -> str:
    return """
SELECT DISTINCT p.id
FROM person AS p
JOIN drivers_license AS d ON d.id = p.license_id
JOIN membership AS m ON m.person_id = p.id
JOIN membership_checkin AS c ON c.membership_id = m.id
WHERE m.organization_name = :organization
  AND m.status = :status
  AND m.id LIKE :membership_prefix
  AND c.checkin_date = :checkin_date
  AND d.plate_number LIKE :plate_fragment
ORDER BY p.id
""".strip()


def _canonical_stage_2_sql() -> str:
    return """
SELECT p.id
FROM person AS p
JOIN drivers_license AS d ON d.id = p.license_id
JOIN income AS i ON i.ssn = p.ssn
WHERE d.car_make = :car_make
  AND d.car_model = :car_model
  AND d.age BETWEEN :age_min AND :age_max
  AND i.annual_income > :income_min
  AND p.id IN (
      SELECT e.person_id
      FROM event_checkin AS e
      WHERE e.event_name = :event_name
        AND e.event_date BETWEEN :month_start AND :month_end
      GROUP BY e.person_id
      HAVING COUNT(*) = :event_count
  )
ORDER BY p.id
""".strip()


def generate_case(seed: str) -> GeneratedCase:
    rng = random.Random(seed)

    incident_city = rng.choice(CITIES)
    incident_location = rng.choice(LOCATIONS)
    incident_date = date(2025, rng.randint(1, 10), rng.randint(2, 24))
    incident_date_text = incident_date.isoformat()
    crime_type = "artifact theft"

    witness_street = rng.choice(("Cedar Lane", "Juniper Street", "Willow Road"))
    named_witness_street = rng.choice(
        tuple(street for street in STREETS if street != witness_street)
    )
    named_witness_first = rng.choice(("Mara", "Priya", "Talia", "Willa"))

    organization = rng.choice(ORGANIZATIONS)
    membership_prefix = rng.choice(("G7", "K9", "Q4", "V8"))
    membership_status = rng.choice(("gold", "premium"))
    checkin_date = (incident_date - timedelta(days=rng.randint(2, 7))).isoformat()
    plate_fragment = rng.choice(("7QX", "K4V", "P9Z", "X6M"))

    event_name = rng.choice(EVENTS)
    event_month_start = date(incident_date.year - 1, rng.randint(1, 11), 1)
    if event_month_start.month == 12:
        event_month_end = date(event_month_start.year + 1, 1, 1) - timedelta(days=1)
    else:
        event_month_end = date(event_month_start.year, event_month_start.month + 1, 1) - timedelta(
            days=1
        )
    event_count = rng.choice((2, 3, 4))
    income_min = rng.choice((165_000, 175_000, 185_000))
    target_make, target_model = rng.choice(TARGET_CARS)
    age_min = rng.choice((38, 40, 42))
    age_max = age_min + rng.choice((6, 7, 8))

    names = [f"{first} {last}" for first in FIRST_NAMES for last in LAST_NAMES]
    rng.shuffle(names)
    names = names[:PERSON_COUNT]
    person_ids = _unique_numbers(rng, PERSON_COUNT, 100_000, 999_999)
    license_ids = _unique_numbers(rng, PERSON_COUNT, 1_000_000, 9_999_999)
    ssns = [f"{value:09d}" for value in _unique_numbers(rng, PERSON_COUNT, 1, 999_999_999)]

    role_indices = rng.sample(range(PERSON_COUNT), 11)
    (
        culprit_idx,
        principal_idx,
        witness_high_idx,
        witness_named_idx,
        stage_1_no_plate_idx,
        stage_1_no_checkin_idx,
        stage_1_no_membership_idx,
        stage_2_no_vehicle_idx,
        stage_2_no_income_idx,
        stage_2_no_event_idx,
        stage_2_no_age_idx,
    ) = role_indices
    protected = set(role_indices)
    filler_indices = [index for index in range(PERSON_COUNT) if index not in protected]
    rng.shuffle(filler_indices)

    people: list[dict[str, str | int]] = []
    licenses: list[dict[str, str | int]] = []
    incomes: list[dict[str, str | int]] = []
    employments: list[dict[str, str | int]] = []

    for index in range(PERSON_COUNT):
        car_make, car_model = rng.choice(CAR_OPTIONS)
        people.append(
            {
                "id": person_ids[index],
                "name": names[index],
                "license_id": license_ids[index],
                "address_number": rng.randint(10, 850),
                "address_street_name": rng.choice(STREETS),
                "ssn": ssns[index],
            }
        )
        licenses.append(
            {
                "id": license_ids[index],
                "age": rng.randint(24, 68),
                "height_cm": rng.randint(154, 195),
                "eye_color": rng.choice(EYE_COLORS),
                "hair_color": rng.choice(HAIR_COLORS),
                "gender": rng.choice(GENDERS),
                "plate_number": _plate(rng, plate_fragment),
                "car_make": car_make,
                "car_model": car_model,
            }
        )
        incomes.append(
            {
                "ssn": ssns[index],
                "annual_income": rng.randint(38_000, income_min - 12_000),
            }
        )
        employments.append(
            {
                "person_id": person_ids[index],
                "employer": rng.choice(EMPLOYERS),
                "job_title": rng.choice(JOB_TITLES),
                "start_date": date(
                    rng.randint(2012, 2023),
                    rng.randint(1, 12),
                    rng.randint(1, 25),
                ).isoformat(),
            }
        )

    people[witness_high_idx]["address_street_name"] = witness_street
    people[witness_high_idx]["address_number"] = 980
    for offset, filler_index in enumerate(filler_indices[:3]):
        people[filler_index]["address_street_name"] = witness_street
        people[filler_index]["address_number"] = 120 + offset * 170

    witness_named_last = str(people[witness_named_idx]["name"]).split(" ", 1)[1]
    people[witness_named_idx]["name"] = f"{named_witness_first} {witness_named_last}"
    people[witness_named_idx]["address_street_name"] = named_witness_street
    people[witness_named_idx]["address_number"] = rng.randint(100, 700)

    same_first_idx, same_street_idx = filler_indices[3:5]
    same_first_last = str(people[same_first_idx]["name"]).split(" ", 1)[1]
    people[same_first_idx]["name"] = f"{named_witness_first} {same_first_last}"
    people[same_first_idx]["address_street_name"] = rng.choice(
        tuple(street for street in STREETS if street != named_witness_street)
    )
    people[same_street_idx]["address_street_name"] = named_witness_street
    if str(people[same_street_idx]["name"]).startswith(f"{named_witness_first} "):
        people[same_street_idx]["name"] = f"Quinn {LAST_NAMES[rng.randrange(len(LAST_NAMES))]}"
    for index, person in enumerate(people):
        if index == witness_named_idx:
            continue
        if person["address_street_name"] == named_witness_street and str(person["name"]).startswith(
            f"{named_witness_first} "
        ):
            last_name = str(person["name"]).split(" ", 1)[1]
            person["name"] = f"Elias {last_name}"

    stage_1_plate_matches = (
        culprit_idx,
        stage_1_no_checkin_idx,
        stage_1_no_membership_idx,
    )
    for suffix, index in enumerate(stage_1_plate_matches):
        licenses[index]["plate_number"] = f"A{plate_fragment}{suffix}B"

    stage_2_vehicle_matches = (
        principal_idx,
        stage_2_no_income_idx,
        stage_2_no_event_idx,
        stage_2_no_age_idx,
    )
    for index in stage_2_vehicle_matches:
        licenses[index]["car_make"] = target_make
        licenses[index]["car_model"] = target_model

    stage_2_age_matches = (
        principal_idx,
        stage_2_no_vehicle_idx,
        stage_2_no_income_idx,
        stage_2_no_event_idx,
    )
    for index in stage_2_age_matches:
        licenses[index]["age"] = rng.randint(age_min, age_max)
    licenses[stage_2_no_age_idx]["age"] = min(78, age_max + 10)

    stage_2_income_matches = (
        principal_idx,
        stage_2_no_vehicle_idx,
        stage_2_no_event_idx,
        stage_2_no_age_idx,
    )
    for offset, index in enumerate(stage_2_income_matches):
        incomes[index]["annual_income"] = income_min + 20_000 + offset * 3_000
    incomes[stage_2_no_income_idx]["annual_income"] = income_min - 1_000

    memberships: list[dict[str, str | int]] = []
    membership_checkins: list[dict[str, str | int]] = []
    membership_ids: dict[int, str] = {}
    matching_membership_indices = {
        culprit_idx,
        stage_1_no_plate_idx,
        stage_1_no_checkin_idx,
    }

    for index in range(PERSON_COUNT):
        if index in matching_membership_indices:
            member_id = f"{membership_prefix}{rng.randint(100_000, 999_999)}"
            member_org = organization
            status = membership_status
        else:
            member_id = _membership_id(rng, membership_prefix)
            member_org = rng.choice(tuple(org for org in ORGANIZATIONS if org != organization))
            status = rng.choice(("standard", "silver"))
        membership_ids[index] = member_id
        memberships.append(
            {
                "id": member_id,
                "person_id": person_ids[index],
                "organization_name": member_org,
                "start_date": date(
                    rng.randint(2018, 2024),
                    rng.randint(1, 12),
                    rng.randint(1, 25),
                ).isoformat(),
                "status": status,
            }
        )

    stage_1_checkin_matches = {
        culprit_idx,
        stage_1_no_plate_idx,
        stage_1_no_membership_idx,
    }
    checkin_ids = iter(_unique_numbers(rng, PERSON_COUNT, 10_000, 999_999))
    for index in range(PERSON_COUNT):
        if index in stage_1_checkin_matches:
            person_checkin_date = checkin_date
        else:
            person_checkin_date = (
                date.fromisoformat(checkin_date) - timedelta(days=rng.randint(8, 28))
            ).isoformat()
        membership_checkins.append(
            {
                "id": next(checkin_ids),
                "membership_id": membership_ids[index],
                "checkin_date": person_checkin_date,
                "checkin_time": f"{rng.randint(6, 21):02d}:{rng.choice((0, 15, 30, 45)):02d}",
            }
        )

    event_checkins: list[dict[str, str | int]] = []
    event_id = 1
    stage_2_event_matches = {
        principal_idx,
        stage_2_no_vehicle_idx,
        stage_2_no_income_idx,
        stage_2_no_age_idx,
    }
    for index in range(PERSON_COUNT):
        if index in stage_2_event_matches:
            count = event_count
        elif index == stage_2_no_event_idx:
            count = event_count - 1
        else:
            count = 0
        for event_offset in range(count):
            event_checkins.append(
                {
                    "id": event_id,
                    "person_id": person_ids[index],
                    "event_name": event_name,
                    "event_date": (
                        event_month_start + timedelta(days=2 + event_offset * 4)
                    ).isoformat(),
                }
            )
            event_id += 1
        if rng.random() < 0.45:
            event_checkins.append(
                {
                    "id": event_id,
                    "person_id": person_ids[index],
                    "event_name": rng.choice(
                        tuple(event for event in EVENTS if event != event_name)
                    ),
                    "event_date": (
                        event_month_end + timedelta(days=rng.randint(20, 120))
                    ).isoformat(),
                }
            )
            event_id += 1

    report_description_variants = (
        (
            "Two witnesses stayed behind. One lives at the highest-numbered address "
            "on {high_street}. The other is named {first_name} and lives on "
            "{named_street}. Their interviews were logged separately."
        ),
        (
            "Investigators recorded two useful witnesses: the resident with the "
            "largest house number on {high_street}, and {first_name}, who lives on "
            "{named_street}. Both gave formal interviews."
        ),
    )
    report_description = rng.choice(report_description_variants).format(
        high_street=witness_street,
        first_name=named_witness_first,
        named_street=named_witness_street,
    )

    interview_one_variants = (
        (
            "I saw a membership card from {organization}. Its ID began with "
            "{prefix}, and the card showed {status} status."
        ),
        (
            "The person dropped a {status} {organization} card. I could read the "
            "first two ID characters: {prefix}."
        ),
    )
    interview_two_variants = (
        (
            "The person checked in on {checkin_date}. Their vehicle plate contained "
            "the characters {plate_fragment}."
        ),
        (
            "I remember the check-in date was {checkin_date}, and {plate_fragment} "
            "appeared together somewhere on the vehicle plate."
        ),
    )
    interviews = [
        {
            "id": 1,
            "person_id": person_ids[witness_high_idx],
            "transcript": rng.choice(interview_one_variants).format(
                organization=organization,
                prefix=membership_prefix,
                status=membership_status,
            ),
        },
        {
            "id": 2,
            "person_id": person_ids[witness_named_idx],
            "transcript": rng.choice(interview_two_variants).format(
                checkin_date=checkin_date,
                plate_fragment=plate_fragment,
            ),
        },
        {
            "id": 3,
            "person_id": person_ids[culprit_idx],
            "transcript": (
                "The organizer I dealt with was between "
                f"{age_min} and {age_max} years old, earned more than "
                f"${income_min:,} annually, and drove a {target_make} "
                f"{target_model}. I saw them check in to {event_name} exactly "
                f"{event_count} times between {event_month_start.isoformat()} "
                f"and {event_month_end.isoformat()}."
            ),
        },
    ]
    for interview_id, filler_index in enumerate(filler_indices[5:9], start=4):
        interviews.append(
            {
                "id": interview_id,
                "person_id": person_ids[filler_index],
                "transcript": rng.choice(
                    (
                        "I noticed nothing unusual that evening.",
                        "The hallway was quiet when I passed through.",
                        "I left before the building closed.",
                    )
                ),
            }
        )

    reports = [
        {
            "id": 1,
            "incident_date": incident_date_text,
            "crime_type": crime_type,
            "city": incident_city,
            "location": incident_location,
            "description": report_description,
        },
        {
            "id": 2,
            "incident_date": incident_date_text,
            "crime_type": crime_type,
            "city": rng.choice(tuple(city for city in CITIES if city != incident_city)),
            "location": rng.choice(LOCATIONS),
            "description": "A storage-room alarm was investigated; no witnesses remained.",
        },
        {
            "id": 3,
            "incident_date": incident_date_text,
            "crime_type": "vandalism",
            "city": incident_city,
            "location": rng.choice(LOCATIONS),
            "description": "A damaged display case was documented.",
        },
    ]
    for report_id in range(4, 16):
        decoy_date = (
            incident_date + timedelta(days=rng.choice((*range(-120, 0), *range(1, 121))))
        ).isoformat()
        reports.append(
            {
                "id": report_id,
                "incident_date": decoy_date,
                "crime_type": rng.choice(("burglary", "fraud", "theft", "vandalism")),
                "city": rng.choice(CITIES),
                "location": rng.choice(LOCATIONS),
                "description": "The responding officer filed an ordinary incident report.",
            }
        )

    stage_1_instruction_variants = (
        (
            "A rare map was stolen from {location} in {city} on {incident_date}. "
            "Find the {crime_type} report, follow the witness evidence, and identify "
            "the responsible person. Submit the stable person ID."
        ),
        (
            "Investigate the {crime_type} reported in {city} on {incident_date} at "
            "{location}. Use the report and subsequent evidence to identify the "
            "responsible person's stable ID."
        ),
    )
    stage_1_instructions = rng.choice(stage_1_instruction_variants).format(
        location=incident_location,
        city=incident_city,
        incident_date=incident_date_text,
        crime_type=crime_type,
    )

    stage_2_instruction_variants = (
        (
            "The responsible person did not act alone. Find that person's interview "
            "record and use the description in its transcript to identify the "
            "organizer. Submit the organizer's stable person ID."
        ),
        (
            "Now examine the interview record belonging to the person you identified "
            "in Stage 1. Follow the evidence in that transcript to determine who "
            "organized the theft, then submit that person's stable ID."
        ),
    )
    stage_2_instructions = rng.choice(stage_2_instruction_variants)

    stage_1_clues = (
        ClueSpec(
            clue_id="incident_lookup",
            stage=1,
            source="stage_1_instructions",
            kind="report_lookup",
            values={
                "incident_date": incident_date_text,
                "crime_type": crime_type,
                "city": incident_city,
                "location": incident_location,
            },
        ),
        ClueSpec(
            clue_id="witness_highest_address",
            stage=1,
            source="crime_scene_report",
            kind="maximum_address",
            values={"street": witness_street},
        ),
        ClueSpec(
            clue_id="witness_named_street",
            stage=1,
            source="crime_scene_report",
            kind="named_address",
            values={"first_name": named_witness_first, "street": named_witness_street},
        ),
        ClueSpec(
            clue_id="membership_profile",
            stage=1,
            source="interview",
            kind="membership_profile",
            values={
                "organization": organization,
                "prefix": membership_prefix,
                "status": membership_status,
            },
        ),
        ClueSpec(
            clue_id="membership_checkin",
            stage=1,
            source="interview",
            kind="checkin_date",
            values={"checkin_date": checkin_date},
        ),
        ClueSpec(
            clue_id="plate_fragment",
            stage=1,
            source="interview",
            kind="contains",
            values={"plate_fragment": plate_fragment},
        ),
    )
    stage_2_clues = (
        ClueSpec(
            clue_id="vehicle",
            stage=2,
            source="interview",
            kind="vehicle",
            values={"car_make": target_make, "car_model": target_model},
        ),
        ClueSpec(
            clue_id="income",
            stage=2,
            source="interview",
            kind="greater_than",
            values={"income_min": income_min},
        ),
        ClueSpec(
            clue_id="event_attendance",
            stage=2,
            source="interview",
            kind="group_count",
            values={
                "event_name": event_name,
                "month_start": event_month_start.isoformat(),
                "month_end": event_month_end.isoformat(),
                "event_count": event_count,
            },
        ),
        ClueSpec(
            clue_id="age_range",
            stage=2,
            source="interview",
            kind="between",
            values={"age_min": age_min, "age_max": age_max},
        ),
    )

    rows: dict[str, list[dict[str, str | int]]] = {
        "crime_scene_report": reports,
        "drivers_license": licenses,
        "employment": employments,
        "event_checkin": event_checkins,
        "income": incomes,
        "interview": interviews,
        "membership": memberships,
        "membership_checkin": membership_checkins,
        "person": people,
        "relationship": [],
    }
    for table_rows in rows.values():
        rng.shuffle(table_rows)

    return GeneratedCase(
        plan=CasePlan(
            family=FAMILY_ID,
            family_version=FAMILY_VERSION,
            renderer_version=RENDERER_VERSION,
            difficulty_profile=DIFFICULTY_PROFILE,
            incident_family="archive-theft",
            stage_1_instructions=stage_1_instructions,
            stage_2_instructions=stage_2_instructions,
            stage_1_clues=stage_1_clues,
            stage_2_clues=stage_2_clues,
            fingerprint=_fingerprint(),
            canonical_stage_1_sql=_canonical_stage_1_sql(),
            canonical_stage_2_sql=_canonical_stage_2_sql(),
        ),
        stage_1_answer=person_ids[culprit_idx],
        stage_2_answer=person_ids[principal_idx],
        rows=rows,
    )
