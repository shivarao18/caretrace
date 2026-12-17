"""Half-open effective and knowledge intervals, including open ends."""

from __future__ import annotations

import uuid

from app.core.cases import create_case, new_id
from app.core.facts import draft_facts, facts_as_of, ingest_source, parse_ts
from psycopg.types.json import Jsonb


def test_interval_bounds_and_open_ends(conn):
    case = create_case(conn, case_ref="RC-TIME", patient_id="P-TIME", public_alias="alias-time")
    source_id = new_id()
    fact_id = new_id()
    with conn.transaction():
        conn.execute(
            """
            INSERT INTO sources (
                id, case_id, source_ref, reported_subject, received_at, hash, kind, body_text
            )
            VALUES (%s, %s, 'S', 'P-TIME', '2026-01-01T00:00:00Z', 'abc', 'note', 'synthetic')
            """,
            (source_id, case["id"]),
        )
        conn.execute(
            """
            INSERT INTO fact_versions (
                id, case_id, fact_key, concept, value_json, unit, source_id,
                effective_from, effective_to, known_from, known_to, state, assertion_kind
            )
            VALUES (
                %s, %s, 'F', 'demo:bound', %s, NULL, %s,
                '2026-01-01T00:00:00Z', '2026-01-10T00:00:00Z',
                '2026-02-01T00:00:00Z', '2026-02-10T00:00:00Z',
                'active', 'state'
            )
            """,
            (fact_id, case["id"], Jsonb({"status": "inside"}), source_id),
        )
        conn.execute(
            """
            INSERT INTO fact_versions (
                id, case_id, fact_key, concept, value_json, source_id,
                effective_from, known_from, state, assertion_kind
            )
            VALUES (
                %s, %s, 'F-open', 'demo:open', %s, %s,
                '2026-03-01T00:00:00Z', '2026-03-01T00:00:00Z', 'active', 'state'
            )
            """,
            (new_id(), case["id"], Jsonb({"status": "open"}), source_id),
        )
    start = parse_ts("2026-01-01T00:00:00+00:00")
    end = parse_ts("2026-01-10T00:00:00+00:00")
    known_start = parse_ts("2026-02-01T00:00:00+00:00")
    known_end = parse_ts("2026-02-10T00:00:00+00:00")
    assert facts_as_of(conn, case_id=case["id"], t=start, k=known_start, concept="demo:bound")
    assert facts_as_of(conn, case_id=case["id"], t=parse_ts("2026-01-09T00:00:00+00:00"), k=known_start, concept="demo:bound")
    assert not facts_as_of(conn, case_id=case["id"], t=end, k=known_start, concept="demo:bound")
    assert not facts_as_of(
        conn,
        case_id=case["id"],
        t=start,
        k=parse_ts("2026-01-31T00:00:00+00:00"),
        concept="demo:bound",
    )
    assert not facts_as_of(conn, case_id=case["id"], t=start, k=known_end, concept="demo:bound")
    far = parse_ts("2030-01-01T00:00:00+00:00")
    opened = facts_as_of(conn, case_id=case["id"], t=far, k=far, concept="demo:open")
    assert len(opened) == 1
    assert opened[0]["effective_to"] is None
    assert opened[0]["known_to"] is None


def test_later_claim_does_not_settle(conn):
    case = create_case(conn, case_ref="RC-LATER", patient_id="P-LATER", public_alias="alias-later")
    ingest_source(
        conn,
        case_id=case["id"],
        source_ref="S1",
        reported_subject="P-LATER",
        received_at=parse_ts("2026-04-01T00:00:00+00:00"),
        kind="note",
        body_text="first synthetic claim",
        facts=[
            {
                "fact_key": "F1",
                "concept": "demo:later",
                "value": {"status": "one"},
                "effective_from": "2026-04-01T00:00:00+00:00",
                "assertion_kind": "claim",
            }
        ],
    )
    ingest_source(
        conn,
        case_id=case["id"],
        source_ref="S2",
        reported_subject="P-LATER",
        received_at=parse_ts("2026-04-02T00:00:00+00:00"),
        kind="note",
        body_text="second synthetic claim",
        facts=[
            {
                "fact_key": "F2",
                "concept": "demo:later",
                "value": {"status": "two"},
                "effective_from": "2026-04-01T00:00:00+00:00",
                "assertion_kind": "claim",
            }
        ],
    )
    rows = draft_facts(
        conn,
        case_id=case["id"],
        t=parse_ts("2026-04-03T00:00:00+00:00"),
        k=parse_ts("2026-04-03T00:00:00+00:00"),
        concept="demo:later",
    )
    assert {row["state"] for row in rows} == {"unresolved"}
    assert {row["value_json"]["status"] for row in rows} == {"one", "two"}
    assert not any(row["state"] == "superseded" for row in rows)
    _ = uuid.uuid4()
