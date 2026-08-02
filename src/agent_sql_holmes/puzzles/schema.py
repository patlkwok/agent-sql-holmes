from __future__ import annotations

import sqlite3

SCHEMA_VERSION = "1.0.0"

GAMEPLAY_TABLES: dict[str, tuple[str, ...]] = {
    "crime_scene_report": (
        "id",
        "incident_date",
        "crime_type",
        "city",
        "location",
        "description",
    ),
    "drivers_license": (
        "id",
        "age",
        "height_cm",
        "eye_color",
        "hair_color",
        "gender",
        "plate_number",
        "car_make",
        "car_model",
    ),
    "employment": ("person_id", "employer", "job_title", "start_date"),
    "event_checkin": ("id", "person_id", "event_name", "event_date"),
    "income": ("ssn", "annual_income"),
    "interview": ("id", "person_id", "transcript"),
    "membership": (
        "id",
        "person_id",
        "organization_name",
        "start_date",
        "status",
    ),
    "membership_checkin": (
        "id",
        "membership_id",
        "checkin_date",
        "checkin_time",
    ),
    "person": (
        "id",
        "name",
        "license_id",
        "address_number",
        "address_street_name",
        "ssn",
    ),
    "relationship": ("person_id", "related_person_id", "relationship_type"),
}

GAMEPLAY_INDEXES: dict[str, tuple[str, tuple[str, ...]]] = {
    "idx_event_name_date": ("event_checkin", ("event_name", "event_date")),
    "idx_event_person_date": ("event_checkin", ("person_id", "event_date")),
    "idx_income_amount": ("income", ("annual_income",)),
    "idx_interview_person": ("interview", ("person_id",)),
    "idx_membership_checkin_date": (
        "membership_checkin",
        ("checkin_date", "membership_id"),
    ),
    "idx_membership_org_status": (
        "membership",
        ("organization_name", "status"),
    ),
    "idx_membership_person": ("membership", ("person_id",)),
    "idx_person_address": (
        "person",
        ("address_street_name", "address_number"),
    ),
    "idx_report_lookup": (
        "crime_scene_report",
        ("incident_date", "crime_type", "city"),
    ),
}

GAMEPLAY_FOREIGN_KEYS: dict[str, frozenset[tuple[str, str, str]]] = {
    "crime_scene_report": frozenset(),
    "drivers_license": frozenset(),
    "employment": frozenset({("person_id", "person", "id")}),
    "event_checkin": frozenset({("person_id", "person", "id")}),
    "income": frozenset({("ssn", "person", "ssn")}),
    "interview": frozenset({("person_id", "person", "id")}),
    "membership": frozenset({("person_id", "person", "id")}),
    "membership_checkin": frozenset({("membership_id", "membership", "id")}),
    "person": frozenset({("license_id", "drivers_license", "id")}),
    "relationship": frozenset(
        {
            ("person_id", "person", "id"),
            ("related_person_id", "person", "id"),
        }
    ),
}

DDL = """
PRAGMA foreign_keys = ON;

CREATE TABLE drivers_license (
    id INTEGER PRIMARY KEY,
    age INTEGER NOT NULL,
    height_cm INTEGER NOT NULL,
    eye_color TEXT NOT NULL,
    hair_color TEXT NOT NULL,
    gender TEXT NOT NULL,
    plate_number TEXT NOT NULL UNIQUE,
    car_make TEXT NOT NULL,
    car_model TEXT NOT NULL
);

CREATE TABLE person (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    license_id INTEGER NOT NULL UNIQUE,
    address_number INTEGER NOT NULL,
    address_street_name TEXT NOT NULL,
    ssn TEXT NOT NULL UNIQUE,
    FOREIGN KEY (license_id) REFERENCES drivers_license(id)
);

CREATE TABLE crime_scene_report (
    id INTEGER PRIMARY KEY,
    incident_date TEXT NOT NULL,
    crime_type TEXT NOT NULL,
    city TEXT NOT NULL,
    location TEXT NOT NULL,
    description TEXT NOT NULL
);

CREATE TABLE interview (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL,
    transcript TEXT NOT NULL,
    FOREIGN KEY (person_id) REFERENCES person(id)
);

CREATE TABLE membership (
    id TEXT PRIMARY KEY,
    person_id INTEGER NOT NULL,
    organization_name TEXT NOT NULL,
    start_date TEXT NOT NULL,
    status TEXT NOT NULL,
    FOREIGN KEY (person_id) REFERENCES person(id)
);

CREATE TABLE membership_checkin (
    id INTEGER PRIMARY KEY,
    membership_id TEXT NOT NULL,
    checkin_date TEXT NOT NULL,
    checkin_time TEXT NOT NULL,
    FOREIGN KEY (membership_id) REFERENCES membership(id)
);

CREATE TABLE event_checkin (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL,
    event_name TEXT NOT NULL,
    event_date TEXT NOT NULL,
    FOREIGN KEY (person_id) REFERENCES person(id)
);

CREATE TABLE income (
    ssn TEXT PRIMARY KEY,
    annual_income INTEGER NOT NULL,
    FOREIGN KEY (ssn) REFERENCES person(ssn)
);

CREATE TABLE employment (
    person_id INTEGER PRIMARY KEY,
    employer TEXT NOT NULL,
    job_title TEXT NOT NULL,
    start_date TEXT NOT NULL,
    FOREIGN KEY (person_id) REFERENCES person(id)
);

CREATE TABLE relationship (
    person_id INTEGER NOT NULL,
    related_person_id INTEGER NOT NULL,
    relationship_type TEXT NOT NULL,
    PRIMARY KEY (person_id, related_person_id, relationship_type),
    FOREIGN KEY (person_id) REFERENCES person(id),
    FOREIGN KEY (related_person_id) REFERENCES person(id)
);

CREATE INDEX idx_report_lookup
    ON crime_scene_report (incident_date, crime_type, city);
CREATE INDEX idx_person_address
    ON person (address_street_name, address_number);
CREATE INDEX idx_interview_person
    ON interview (person_id);
CREATE INDEX idx_membership_person
    ON membership (person_id);
CREATE INDEX idx_membership_org_status
    ON membership (organization_name, status);
CREATE INDEX idx_membership_checkin_date
    ON membership_checkin (checkin_date, membership_id);
CREATE INDEX idx_event_person_date
    ON event_checkin (person_id, event_date);
CREATE INDEX idx_event_name_date
    ON event_checkin (event_name, event_date);
CREATE INDEX idx_income_amount
    ON income (annual_income);
"""


def create_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(DDL)
