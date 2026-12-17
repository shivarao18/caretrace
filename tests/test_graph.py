"""Recursive impact: diamonds, cycles, case isolation, and retrieved edges."""

from __future__ import annotations

import uuid

import pytest

from app.agents.llm import OfflineLLM
from app.core.cases import create_case
from app.core.facts import ingest_source, parse_ts
from app.core.graph import impact, record_edge
from app.core.publish import publish_draft
from app.core.recall import arrive_cited_report
from app.core.recovery import run_recovery

AT = "2026-06-10T09:00:00-04:00"


def _case(conn, suffix: str):
    return create_case(
        conn,
        case_ref=f"RC-G-{suffix}",
        patient_id=f"P-{suffix}",
        public_alias=f"alias-g-{suffix}",
    )


def _fact(conn, case, ref: str = "S1"):
    ingested = ingest_source(
        conn,
        case_id=case["id"],
        source_ref=ref,
        reported_subject=case["patient_id"],
        received_at=parse_ts(AT),
        kind="summary",
        body_text=f"Synthetic citation of L-{ref}. Not for clinical use.",
        facts=[
            {
                "fact_key": "F1",
                "concept": "lab:potassium",
                "value": {"amount": 4.0, "cited_report": f"L-{ref}"},
                "unit": "mmol/L",
                "effective_from": AT,
                "assertion_kind": "citation",
                "unresolved_ref": f"L-{ref}",
            }
        ],
    )
    return ingested["facts"][0]["origin_id"]


def _publish(conn, case, run_id, logical_id, *, fact_id=None, parents=None, revision=None):
    case_row = conn.execute("SELECT revision FROM cases WHERE id = %s", (case["id"],)).fetchone()
    return publish_draft(
        conn,
        case_id=case["id"],
        run_id=run_id,
        agent="intake",
        attempt_key=logical_id,
        expected_revision=int(case_row["revision"] if revision is None else revision),
        logical_id=logical_id,
        action_state="draft",
        content={"prose": logical_id, "fields": {}, "citations": []},
        manifest={"facts": [], "artifacts": [], "source_refs": []},
        model="caretrace-fixed-v1",
        prompt_hash="graph",
        created_at=parse_ts(AT),
        fact_ids=[fact_id] if fact_id else [],
        input_artifacts=parents or [],
    )


def test_diamond_visits_the_join_twice_and_lists_it_once(conn):
    case = _case(conn, "diamond")
    run_id = uuid.uuid4()
    fact_id = _fact(conn, case, "DIA")
    left = _publish(conn, case, run_id, "L", fact_id=fact_id)
    right = _publish(conn, case, run_id, "R", fact_id=fact_id)
    join = _publish(
        conn,
        case,
        run_id,
        "J",
        parents=[(left["artifact_id"], "supplied"), (right["artifact_id"], "supplied")],
    )
    found = impact(conn, case_id=case["id"], run_id=run_id, fact_id=fact_id)
    logical = sorted(row["logical_id"] for row in found.artifacts)
    assert logical == ["J", "L", "R"]
    assert found.visits[join["artifact_id"]] >= 2
    assert len({row["id"] for row in found.artifacts}) == 3
    assert not found.cycle


def test_cycle_stops_replay_without_calling_the_model(conn):
    case = _case(conn, "cycle")
    run_id = uuid.uuid4()
    fact_id = _fact(conn, case, "CYC")
    first = _publish(conn, case, run_id, "C1", fact_id=fact_id)
    second = _publish(
        conn,
        case,
        run_id,
        "C2",
        parents=[(first["artifact_id"], "supplied")],
    )
    record_edge(
        conn,
        case_id=case["id"],
        run_id=run_id,
        parent_type="artifact",
        parent_id=second["artifact_id"],
        child_type="decision",
        child_id=first["decision_id"],
        relation="derived",
    )
    found = impact(conn, case_id=case["id"], run_id=run_id, fact_id=fact_id)
    assert found.cycle is True
    opened = arrive_cited_report(
        conn,
        case_id=case["id"],
        run_id=run_id,
        source_ref="L-CYC",
        reported_subject="P-OTHER",
        received_at=parse_ts("2026-06-10T10:00:00-04:00"),
        kind="report",
        body_text="Synthetic mismatched report. Not for clinical use.",
        event_key="cycle-mismatch",
    )
    assert opened["recall"]["state"] == "needs_review"
    llm = OfflineLLM()
    result = run_recovery(conn, llm, recall_id=opened["recall"]["recall_id"])
    assert result["status"] == "needs_review"
    assert result["cycle"] is True
    assert llm.calls == 0
    versions = conn.execute(
        "SELECT COUNT(*) AS n FROM artifacts WHERE logical_id = 'C1' AND version = 2"
    ).fetchone()["n"]
    assert versions == 0
    job = conn.execute("SELECT state FROM jobs").fetchone()
    assert job["state"] == "held"


def test_impact_stays_inside_one_case_and_one_run(conn):
    left = _case(conn, "left")
    right = _case(conn, "right")
    run_left = uuid.uuid4()
    run_right = uuid.uuid4()
    fact_left = _fact(conn, left, "LEFT")
    fact_right = _fact(conn, right, "RIGHT")
    _publish(conn, left, run_left, "A-LEFT", fact_id=fact_left)
    _publish(conn, right, run_right, "A-RIGHT", fact_id=fact_right)
    found = impact(conn, case_id=left["id"], run_id=run_left, fact_id=fact_left)
    assert [row["logical_id"] for row in found.artifacts] == ["A-LEFT"]
    empty = impact(conn, case_id=left["id"], run_id=run_right, fact_id=fact_left)
    assert empty.artifacts == []
    with pytest.raises(ValueError):
        impact(conn, case_id=right["id"], run_id=run_left, fact_id=fact_left)


def test_retrieved_edges_are_not_impacts(conn):
    case = _case(conn, "hit")
    run_id = uuid.uuid4()
    fact_id = _fact(conn, case, "HIT")
    kept = _publish(conn, case, run_id, "A-KEPT", fact_id=fact_id)
    decoy = _publish(conn, case, run_id, "A-HIT")
    record_edge(
        conn,
        case_id=case["id"],
        run_id=run_id,
        parent_type="fact",
        parent_id=fact_id,
        child_type="artifact",
        child_id=decoy["artifact_id"],
        relation="retrieved",
    )
    found = impact(conn, case_id=case["id"], run_id=run_id, fact_id=fact_id)
    assert [row["logical_id"] for row in found.artifacts] == ["A-KEPT"]
    assert kept["artifact_id"] != decoy["artifact_id"]
