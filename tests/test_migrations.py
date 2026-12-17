"""Fresh migrations, idempotency, and ledger invariants."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from app.core.cases import create_case
from app.core.db import assert_test_database, connect
from app.core.facts import ingest_source, parse_ts
from app.core.graph import record_edge
from app.core.migrate import apply_migrations

MIG_URL = "postgresql://caretrace:caretrace@127.0.0.1:5432/caretrace_migtest"
TABLES = {
    "cases",
    "sources",
    "fact_versions",
    "decisions",
    "artifacts",
    "edges",
    "recalls",
    "recall_items",
    "jobs",
    "audit_events",
    "rules",
    "rule_incidents",
    "schema_migrations",
}


def test_migrations_are_idempotent_on_a_fresh_database():
    assert_test_database(MIG_URL)
    conn = connect(MIG_URL)
    conn.execute("DROP SCHEMA IF EXISTS public CASCADE")
    conn.execute("CREATE SCHEMA public")
    conn.commit()
    first = apply_migrations(conn)
    second = apply_migrations(conn)
    names = {
        row["table_name"]
        for row in conn.execute(
            """
            SELECT table_name FROM information_schema.tables
            WHERE table_schema = 'public'
            """
        )
    }
    indexes = {
        row["indexname"]
        for row in conn.execute("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")
    }
    conn.close()
    assert first == ["0001_ledger.sql"]
    assert second == []
    assert TABLES <= names
    assert "edges_traversal_idx" in indexes
    assert "fact_versions_bitemporal_idx" in indexes


def test_audit_is_append_only_and_edges_stay_in_one_case(conn):
    case_a = create_case(conn, case_ref="RC-A", patient_id="P-A", public_alias="alias-a")
    case_b = create_case(conn, case_ref="RC-B", patient_id="P-B", public_alias="alias-b")
    audit_id = uuid.uuid4()
    conn.execute(
        """
        INSERT INTO audit_events (id, actor, action, refs, outcome)
        VALUES (%s, 'tester', 'probe', '{}'::jsonb, 'ok')
        """,
        (audit_id,),
    )
    conn.commit()
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("UPDATE audit_events SET outcome = 'changed' WHERE id = %s", (audit_id,))
    conn.rollback()
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("DELETE FROM audit_events WHERE id = %s", (audit_id,))
    conn.rollback()

    left = ingest_source(
        conn,
        case_id=case_a["id"],
        source_ref="S",
        reported_subject="P-A",
        received_at=parse_ts("2026-01-01T00:00:00+00:00"),
        kind="note",
        body_text="left synthetic source",
        facts=[
            {
                "fact_key": "F",
                "concept": "demo:left",
                "value": {"status": "active"},
                "effective_from": "2026-01-01T00:00:00+00:00",
                "assertion_kind": "state",
            }
        ],
    )
    right = ingest_source(
        conn,
        case_id=case_b["id"],
        source_ref="S",
        reported_subject="P-B",
        received_at=parse_ts("2026-01-01T00:00:00+00:00"),
        kind="note",
        body_text="right synthetic source",
        facts=[],
    )
    with pytest.raises(psycopg.errors.RaiseException):
        record_edge(
            conn,
            case_id=case_a["id"],
            run_id=uuid.uuid4(),
            parent_type="source",
            parent_id=left["source_id"],
            child_type="source",
            child_id=right["source_id"],
            relation="supplied",
        )
    conn.rollback()

    again = ingest_source(
        conn,
        case_id=case_a["id"],
        source_ref="S",
        reported_subject="P-A",
        received_at=parse_ts("2026-01-02T00:00:00+00:00"),
        kind="note",
        body_text="left synthetic source",
        facts=[],
    )
    assert again["created"] is False
    assert again["source_id"] == left["source_id"]
