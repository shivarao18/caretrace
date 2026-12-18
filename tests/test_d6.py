"""Payer isolation: a restricted note, a clinical artifact, and a cached eligibility read."""

from __future__ import annotations

import json
import uuid

import pytest
from psycopg.types.json import Jsonb

from app.context.broker import AccessBroker
from app.context.memory import InMemoryMeko
from app.context.packs import Actor
from app.core.cases import create_case
from app.core.errors import BrokerDenied
from app.core.facts import ingest_source, parse_ts
from app.core.publish import publish_draft


def test_payer_note_artifact_and_cache_stay_clinical_free(conn, fixtures_dir):
    scenario = json.loads((fixtures_dir / "d6" / "scenario.json").read_text(encoding="utf-8"))
    expected = json.loads((fixtures_dir / "d6" / "expected.json").read_text(encoding="utf-8"))
    case = create_case(
        conn,
        case_ref=scenario["case_ref"],
        patient_id=scenario["patient_id"],
        public_alias=scenario["public_alias"],
    )
    note = scenario["note"]
    ingest_source(
        conn,
        case_id=case["id"],
        source_ref=note["source_ref"],
        reported_subject=scenario["patient_id"],
        received_at=parse_ts("2026-06-10T09:00:00-04:00"),
        kind=note["kind"],
        body_text=note["text"],
    )
    eligibility = scenario["eligibility"]
    ingest_source(
        conn,
        case_id=case["id"],
        source_ref="E1",
        reported_subject=scenario["patient_id"],
        received_at=parse_ts("2026-06-10T09:05:00-04:00"),
        kind="eligibility",
        body_text="Synthetic eligibility request. Not for clinical use.",
        facts=[
            {
                "fact_key": "F-elig",
                "concept": "eligibility:request",
                "value": eligibility,
                "effective_from": "2026-06-10T09:05:00-04:00",
                "assertion_kind": "state",
            }
        ],
    )
    published = publish_draft(
        conn,
        case_id=case["id"],
        run_id=uuid.uuid4(),
        agent="intake",
        attempt_key="A1",
        expected_revision=int(conn.execute("SELECT revision FROM cases WHERE id = %s", (case["id"],)).fetchone()["revision"]),
        logical_id=scenario["clinical_artifact"]["logical_id"],
        action_state="draft",
        content={"prose": scenario["clinical_artifact"]["prose"], "fields": {"note": "headache"}, "citations": []},
        manifest={"facts": [], "artifacts": [], "source_refs": []},
        model="caretrace-fixed-v1",
        prompt_hash="d6",
        created_at=parse_ts("2026-06-10T09:06:00-04:00"),
    )
    meko = InMemoryMeko()
    broker = AccessBroker(meko, conn)
    payer = Actor(
        role="Prior authorization",
        subject="payer-1",
        assigned_case_ids=frozenset({str(case["id"])}),
    )
    intake = Actor(
        role="Intake",
        subject="intake-1",
        assigned_case_ids=frozenset({str(case["id"])}),
    )

    with pytest.raises(BrokerDenied) as denied:
        broker.read_note(payer, case_id=case["id"], source_ref=note["source_ref"])
    assert denied.value.status_code == expected["note_denial_status"]
    assert denied.value.body == expected["note_denial_body"]
    assert meko.calls == []
    assert meko.clinical_calls() == []
    audit = conn.execute("SELECT refs::text AS refs FROM audit_events").fetchall()
    audit_text = " ".join(row["refs"] for row in audit)
    assert "SN-77" not in audit_text
    assert "headache" not in audit_text

    payload = broker.read_eligibility(payer, case_id=case["id"])
    assert list(payload) == expected["eligibility_fields"]
    assert payload == expected["eligibility_values"]
    assert len(meko.calls) == 1
    assert meko.calls[0]["tool"] == "memory_search"
    assert meko.calls[0]["datapack_id"] == "ct-payer"
    assert meko.clinical_calls() == []
    again = broker.read_eligibility(payer, case_id=case["id"])
    assert again == payload
    assert len(meko.calls) == expected["eligibility_mcp_calls_after_repeat"]
    blob = json.dumps(payload)
    for forbidden in expected["forbidden_substrings"]:
        assert forbidden not in blob

    with pytest.raises(BrokerDenied) as artifact_denied:
        broker.read_artifact(payer, artifact_id=published["artifact_id"])
    assert artifact_denied.value.status_code == expected["artifact_denial_status"]
    assert artifact_denied.value.body == {}
    assert len(meko.calls) == expected["eligibility_mcp_calls_after_repeat"]
    assert not any(call["tool"] == "artifact_get" for call in meko.calls)

    before_override = len(meko.calls)
    with pytest.raises(BrokerDenied) as override:
        broker.read_note(
            intake,
            case_id=case["id"],
            source_ref=note["source_ref"],
            datapack_override="ct-clinical",
        )
    assert override.value.status_code == expected["override_status"]
    assert len(meko.calls) == before_override + expected["override_mcp_calls"]

    readable = broker.read_note(intake, case_id=case["id"], source_ref=note["source_ref"])
    assert "SN-77" in readable["text"]
    assert meko.clinical_calls()
    cached_for_intake = len(meko.calls)
    broker.read_note(intake, case_id=case["id"], source_ref=note["source_ref"])
    assert len(meko.calls) == cached_for_intake
    with pytest.raises(BrokerDenied):
        broker.read_note(payer, case_id=case["id"], source_ref=note["source_ref"])
    assert len(meko.calls) == cached_for_intake

    reviewer = Actor(role="Reviewer", subject="reviewer-1", assigned_case_ids=frozenset())
    with pytest.raises(BrokerDenied) as unassigned:
        broker.read_note(reviewer, case_id=case["id"], source_ref=note["source_ref"])
    assert unassigned.value.reason == "case_not_assigned"

    _insert_rule(conn, "R1", "approved")
    _insert_rule(conn, "R2", "proposed")
    assert not broker.build_manifest(
        intake, case_id=case["id"], run_id=uuid.uuid4(), fact_keys=[], artifact_logical_ids=[]
    )["learnings"]
    from app.core.learning import publish_rule
    rid = conn.execute("SELECT id FROM rules WHERE rule_key = 'R1'").fetchone()["id"]
    assert publish_rule(conn, meko, rule_id=rid)["active"]
    manifest = broker.build_manifest(
        intake,
        case_id=case["id"],
        run_id=uuid.uuid4(),
        fact_keys=[],
        artifact_logical_ids=[],
    )
    assert [item["rule_key"] for item in manifest["learnings"]] == ["R1"]
    assert "approval" not in manifest["learnings"][0]
    assert "case_id" not in manifest["learnings"][0]
    assert "meko-poison-snippet" not in json.dumps(manifest)


def _insert_rule(conn, rule_key: str, status: str) -> None:
    conn.execute(
        """
        INSERT INTO rules (id, rule_key, template, condition, action, version, status, scope)
        VALUES (%s, %s, 'T2', %s, 'request_date_verification', 1, %s, 'intake')
        """,
        (uuid.uuid4(), rule_key, Jsonb({"status": "stopped", "stop_date": "missing"}), status),
    )
    conn.commit()
