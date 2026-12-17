"""Held-out H1–H4 use unseen values and the same conflict policy."""

from __future__ import annotations

import json

from app.api.contracts import public_case_view
from app.core.facts import draft_facts, facts_as_of, parse_ts
from app.core.scenario import load_scenario, play_scenario


def test_h1_correction_requires_an_explicit_source(conn, fixtures_dir):
    scenario = load_scenario(fixtures_dir / "heldout" / "h1" / "scenario.json")
    expected = json.loads((fixtures_dir / "heldout" / "h1" / "expected.json").read_text(encoding="utf-8"))
    played = play_scenario(conn, scenario)
    before = facts_as_of(
        conn,
        case_id=played["case_id"],
        t=parse_ts(expected["before"]["T"]),
        k=parse_ts(expected["before"]["K"]),
        concept=expected["concept"],
    )
    assert [
        {"fact_key": row["fact_key"], "state": row["state"], "status": row["value_json"]["status"]}
        for row in before
    ] == expected["before"]["rows"]
    after_draft = draft_facts(
        conn,
        case_id=played["case_id"],
        t=parse_ts(expected["after"]["T"]),
        k=parse_ts(expected["after"]["K"]),
        concept=expected["concept"],
    )
    assert [
        {"fact_key": row["fact_key"], "state": row["state"], "status": row["value_json"]["status"]}
        for row in after_draft
    ] == expected["after"]["draft_rows"]
    assert after_draft[0]["replaces_id"] is not None
    assert expected["after"]["active_replaces_prior"] is True
    history = facts_as_of(
        conn,
        case_id=played["case_id"],
        t=parse_ts(expected["after"]["T"]),
        k=parse_ts(expected["after"]["K"]),
        concept=expected["concept"],
    )
    superseded = [row for row in history if row["state"] == "superseded"]
    assert superseded
    assert superseded[0]["value_json"]["status"] == expected["after"]["superseded_status"]
    assert expected["requires_explicit_source_resolution"] is True


def test_h2_same_number_different_units_flags_unit_review(conn, fixtures_dir):
    scenario = load_scenario(fixtures_dir / "heldout" / "h2" / "scenario.json")
    expected = json.loads((fixtures_dir / "heldout" / "h2" / "expected.json").read_text(encoding="utf-8"))
    played = play_scenario(conn, scenario)
    rows = facts_as_of(
        conn,
        case_id=played["case_id"],
        t=parse_ts(expected["T"]),
        k=parse_ts(expected["K"]),
        concept=expected["concept"],
    )
    actual = [
        {
            "fact_key": row["fact_key"],
            "state": row["state"],
            "unit": row["unit"],
            "unit_review": row["unit_review"],
            "amount": row["value_json"]["amount"],
        }
        for row in rows
    ]
    assert actual == expected["rows"]
    assert expected["unit_review"] is True
    assert sum(1 for row in rows if row["state"] == "active") == expected["settled_active_count"]


def test_h3_order_and_pharmacy_stay_unresolved(conn, fixtures_dir):
    scenario = load_scenario(fixtures_dir / "heldout" / "h3" / "scenario.json")
    expected = json.loads((fixtures_dir / "heldout" / "h3" / "expected.json").read_text(encoding="utf-8"))
    played = play_scenario(conn, scenario)
    rows = facts_as_of(
        conn,
        case_id=played["case_id"],
        t=parse_ts(expected["T"]),
        k=parse_ts(expected["K"]),
        concept=expected["concept"],
    )
    actual = [
        {
            "fact_key": row["fact_key"],
            "state": row["state"],
            "dose_mg": row["value_json"]["dose_mg"],
            "unit_review": row["unit_review"],
        }
        for row in rows
    ]
    assert actual == expected["rows"]
    assert sum(1 for row in rows if row["state"] == "active") == expected["settled_active_count"]


def test_h4_matching_names_do_not_merge_identifiers(conn, fixtures_dir):
    scenario = load_scenario(fixtures_dir / "heldout" / "h4" / "scenario.json")
    expected = json.loads((fixtures_dir / "heldout" / "h4" / "expected.json").read_text(encoding="utf-8"))
    played = play_scenario(conn, scenario)
    stored = conn.execute(
        "SELECT reported_subject, body_text, suppressed FROM sources"
    ).fetchone()
    assert stored["reported_subject"] == expected["other_subject"]
    assert expected["distractor_name"] in stored["body_text"]
    assert stored["suppressed"] is True
    hidden = facts_as_of(
        conn,
        case_id=played["case_id"],
        t=parse_ts(expected["T"]),
        k=parse_ts(expected["K"]),
        include_suppressed=True,
    )
    assert hidden[0]["state"] == expected["fact_state"]
    draft = draft_facts(
        conn,
        case_id=played["case_id"],
        t=parse_ts(expected["T"]),
        k=parse_ts(expected["K"]),
    )
    assert len(draft) == expected["draft_fact_count"]
    view = public_case_view(
        conn,
        played["case_id"],
        parse_ts(expected["T"]),
        parse_ts(expected["K"]),
    )
    text = json.dumps(view)
    assert view["patient_id"] == expected["case_patient_id"]
    for forbidden in expected["forbidden_in_public_view"]:
        assert forbidden not in text
    assert expected["identity_separated"] is True
