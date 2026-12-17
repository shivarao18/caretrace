"""Frozen checksums and the D5/D8 answer key that Pass 2 will execute."""

from __future__ import annotations

import hashlib
import json
import uuid

import psycopg
import pytest


def test_fixture_checksums_match_the_manifest(fixtures_dir):
    manifest_path = fixtures_dir / "checksums.sha256"
    listed: dict[str, str] = {}
    for line in manifest_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, relative = line.split("  ", 1)
        listed[relative] = digest
    actual: dict[str, str] = {}
    for path in fixtures_dir.rglob("*"):
        if not path.is_file() or path.name == "checksums.sha256":
            continue
        relative = path.relative_to(fixtures_dir).as_posix()
        actual[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    assert set(actual) == set(listed)
    for relative, digest in actual.items():
        assert listed[relative] == digest, relative


def test_d5d8_answer_key_freezes_the_five_records(fixtures_dir):
    expected = json.loads((fixtures_dir / "d5d8" / "expected.json").read_text(encoding="utf-8"))
    records = []
    for path in sorted((fixtures_dir / "d5d8" / "records").glob("*.json")):
        records.append(json.loads(path.read_text(encoding="utf-8")))
    by_id = {record["record"]: record for record in records}
    missing = [
        record["record"]
        for record in records
        if record["status"] == "stopped" and record["stop_date"] is None and record["record"] != "D"
    ]
    assert missing == expected["incident_records"]
    assert expected["retry_counts_once"] is True
    assert expected["candidate_count"] == 1
    assert "Never infer a date." in expected["rule"]["text"]
    assert expected["rule"]["action"] == "request_date_verification"
    assert by_id["E"]["stop_date"] == "2026-09-01"
    assert expected["E_with_rule"]["tasks"] == 0
    assert expected["D_without_rule"]["r1_executed"] is False
    assert expected["D_with_rule"]["tasks"] == 1
    assert expected["approval_required_before_activation"] is True


def test_rule_incidents_count_a_case_once(conn):
    from app.core.cases import create_case

    case = create_case(conn, case_ref="D8-C", patient_id="P-D8-C", public_alias="alias-d8-c")
    params = {
        "rule_key": "R1",
        "case_id": case["id"],
        "template": "T2",
        "missing_field": "stop_date",
        "triggering_status": "stopped",
    }
    _incident(conn, params)
    conn.commit()
    with pytest.raises(psycopg.errors.UniqueViolation):
        _incident(conn, params)
    conn.rollback()
    stored = conn.execute("SELECT COUNT(*) AS n FROM rule_incidents").fetchone()["n"]
    assert stored == 1


def _incident(conn, params: dict) -> None:
    conn.execute(
        """
        INSERT INTO rule_incidents (id, rule_key, case_id, template, missing_field, triggering_status)
        VALUES (%(id)s, %(rule_key)s, %(case_id)s, %(template)s, %(missing_field)s, %(triggering_status)s)
        """,
        {"id": uuid.uuid4(), **params},
    )
