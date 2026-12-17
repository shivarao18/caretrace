"""Application contracts: idempotency, stale revision, and the payer boundary."""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.context.memory import InMemoryMeko
from app.core.cases import create_case
from app.core.facts import ingest_source, parse_ts
from app.core.hashutil import sha256_text
from app.core.scenario import load_scenario, play_scenario


@pytest.fixture
def client(db_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db_url)
    meko = InMemoryMeko()
    app = create_app(meko)
    with TestClient(app) as test_client:
        test_client.meko = meko
        yield test_client


def _headers(case_id, role="reviewer", subject="maria"):
    return {
        "x-caretrace-role": role,
        "x-caretrace-subject": subject,
        "x-caretrace-assigned": str(case_id),
    }


def test_source_is_idempotent_on_event_key_and_can_open_a_recall(conn, client):
    case = create_case(conn, case_ref="API-SRC", patient_id="P01", public_alias="alias-api-src")
    body = "Synthetic source body. Not for clinical use."
    payload = {
        "source_ref": "S-API",
        "hash": sha256_text(body),
        "event_key": "api-source-1",
        "run_id": str(uuid.uuid4()),
        "evidence": {
            "kind": "note",
            "reported_subject": "P01",
            "body_text": body,
            "received_at": "2026-06-01T12:00:00-04:00",
        },
    }
    first = client.post(f"/cases/{case['id']}/sources", json=payload, headers=_headers(case["id"]))
    assert first.status_code == 200
    assert first.json()["created"] is True
    assert first.json()["case_revision"] == 0
    assert first.json()["recall_id"] is None
    again = client.post(
        f"/cases/{case['id']}/sources",
        json={**payload, "hash": sha256_text("different")},
        headers=_headers(case["id"]),
    )
    assert again.status_code == 200
    assert again.json()["created"] is False
    assert again.json()["source_id"] == first.json()["source_id"]

    ingest_source(
        conn,
        case_id=case["id"],
        source_ref="S-CITE",
        reported_subject="P01",
        received_at=parse_ts("2026-06-01T11:00:00-04:00"),
        kind="summary",
        body_text="Synthetic citation. Not for clinical use.",
        facts=[
            {
                "fact_key": "F-cite",
                "concept": "lab:cited",
                "value": {"cited_report": "L7-API"},
                "effective_from": "2026-06-01T11:00:00-04:00",
                "assertion_kind": "citation",
                "unresolved_ref": "L7-API",
            }
        ],
    )
    report = "Synthetic mismatched report. Not for clinical use."
    opened = client.post(
        f"/cases/{case['id']}/sources",
        json={
            "source_ref": "L7-API",
            "hash": sha256_text(report),
            "event_key": "api-l7",
            "run_id": str(uuid.uuid4()),
            "evidence": {
                "kind": "report",
                "reported_subject": "P02",
                "body_text": report,
                "received_at": "2026-06-01T13:00:00-04:00",
            },
        },
        headers=_headers(case["id"]),
    )
    assert opened.status_code == 200
    assert opened.json()["recall_id"]
    assert opened.json()["case_revision"] >= 1
    bad_hash = client.post(
        f"/cases/{case['id']}/sources",
        json={
            "source_ref": "S-BAD",
            "hash": "0" * 64,
            "event_key": "api-bad-hash",
            "run_id": str(uuid.uuid4()),
            "evidence": payload["evidence"],
        },
        headers=_headers(case["id"]),
    )
    assert bad_hash.status_code == 422
    assert bad_hash.json()["error"] == "hash_mismatch"


def test_recall_hides_unauthorized_nodes_and_decision_omits_private_reasoning(conn, client, fixtures_dir):
    scenario = load_scenario(fixtures_dir / "d4" / "scenario.json")
    scenario["case_ref"] = "API-D4"
    scenario["public_alias"] = "alias-api-d4"
    scenario["run_key"] = "api-d4"
    played = play_scenario(conn, scenario)
    recall_id = played["recalls"][-1]["recall"]["recall_id"]
    reviewer = client.get(f"/recalls/{recall_id}", headers=_headers(played["case_id"]))
    assert reviewer.status_code == 200
    body = reviewer.json()
    ids = {node["id"] for node in body["nodes"]}
    assert {"F1", "A1", "A2", "A3", "A4", "A5"} <= ids
    assert body["counts"] == {"nodes": len(body["nodes"]), "edges": len(body["edges"])}
    assert "P02" not in reviewer.text
    payer = client.get(
        f"/recalls/{recall_id}",
        headers=_headers(played["case_id"], role="prior_authorization", subject="payer-1"),
    )
    assert payer.status_code == 200
    hidden = payer.json()
    hidden_ids = {node["id"] for node in hidden["nodes"]}
    assert "A5" in hidden_ids
    assert "A1" not in hidden_ids
    assert "A3" not in hidden_ids
    assert "F1" not in hidden_ids
    assert hidden["counts"]["nodes"] == len(hidden["nodes"])
    assert hidden["counts"]["nodes"] < body["counts"]["nodes"]
    assert "P02" not in payer.text
    assert "clinical_note" not in payer.text
    decision_id = conn.execute(
        """
        SELECT d.id FROM decisions d
        JOIN artifacts a ON a.decision_id = d.id
        WHERE a.case_id = %s AND a.logical_id = 'A1' AND a.version = 1
        """,
        (played["case_id"],),
    ).fetchone()["id"]
    decision = client.get(f"/decisions/{decision_id}", headers=_headers(played["case_id"]))
    assert decision.status_code == 200
    payload = decision.json()
    assert set(payload) == {
        "id",
        "agent",
        "created_at",
        "input_refs",
        "public_rationale",
        "trace_ref",
        "conversation_id",
        "output_version",
        "logical_id",
    }
    assert payload["agent"] == "intake"
    assert payload["trace_ref"]
    assert "prompt" not in decision.text
    denied = client.get(
        f"/decisions/{decision_id}",
        headers=_headers(played["case_id"], role="prior_authorization", subject="payer-1"),
    )
    assert denied.status_code == 403
    assert denied.json() == {}


def test_replay_is_idempotent_and_review_rejects_unowned_or_stale(conn, client, fixtures_dir):
    scenario = load_scenario(fixtures_dir / "d4" / "scenario.json")
    scenario["case_ref"] = "API-REV"
    scenario["public_alias"] = "alias-api-rev"
    scenario["run_key"] = "api-rev"
    played = play_scenario(conn, scenario)
    recall_id = played["recalls"][-1]["recall"]["recall_id"]
    revision = conn.execute("SELECT revision FROM cases WHERE id = %s", (played["case_id"],)).fetchone()["revision"]
    stale = client.post(
        f"/recalls/{recall_id}/replay",
        json={"expected_revision": 0, "idempotency_key": "replay-1"},
        headers=_headers(played["case_id"]),
    )
    assert stale.status_code == 409
    assert stale.json()["error"] == "stale_revision"
    jobs_after_stale = conn.execute("SELECT COUNT(*) AS n FROM jobs WHERE dedupe_key = 'replay:replay-1'").fetchone()["n"]
    assert jobs_after_stale == 0
    first = client.post(
        f"/recalls/{recall_id}/replay",
        json={"expected_revision": revision, "idempotency_key": "replay-1"},
        headers=_headers(played["case_id"]),
    )
    assert first.status_code == 200
    second = client.post(
        f"/recalls/{recall_id}/replay",
        json={"expected_revision": revision, "idempotency_key": "replay-1"},
        headers=_headers(played["case_id"]),
    )
    assert second.status_code == 200
    assert second.json()["job_id"] == first.json()["job_id"]
    assert second.json()["created"] is False
    item = conn.execute(
        """
        SELECT ri.id, a.version
        FROM recall_items ri
        JOIN artifacts a ON a.id = ri.artifact_id
        WHERE ri.recall_id = %s AND a.logical_id = 'A4'
        """,
        (recall_id,),
    ).fetchone()
    unowned = client.post(
        f"/items/{item['id']}/review",
        json={"disposition": "follow_up_closed", "reason": "follow_up_closed", "expected_version": item["version"]},
        headers=_headers(played["case_id"], subject="maria"),
    )
    assert unowned.status_code == 403
    assert unowned.json() == {}
    claimed = client.post(
        f"/items/{item['id']}/review",
        json={"disposition": "claim", "reason": "claim_follow_up", "expected_version": item["version"]},
        headers=_headers(played["case_id"], subject="maria"),
    )
    assert claimed.status_code == 200
    assert claimed.json()["owner"] == "maria"
    stale_review = client.post(
        f"/items/{item['id']}/review",
        json={"disposition": "follow_up_closed", "reason": "follow_up_closed", "expected_version": 99},
        headers=_headers(played["case_id"], subject="maria"),
    )
    assert stale_review.status_code == 409
    other = client.post(
        f"/items/{item['id']}/review",
        json={"disposition": "follow_up_closed", "reason": "follow_up_closed", "expected_version": item["version"]},
        headers=_headers(played["case_id"], subject="other-reviewer"),
    )
    assert other.status_code == 403


def test_rule_approval_does_not_activate_and_payer_routes_stay_empty(conn, client):
    from app.core.learning import confirm_incident, propose_rule

    for key in ("A", "B", "C"):
        case = create_case(
            conn,
            case_ref=f"API-R-{key}",
            patient_id=f"P-{key}",
            public_alias=f"alias-rule-{key.lower()}",
        )
        confirm_incident(conn, case_id=case["id"], template="T2", status="stopped", stop_date=None)
    rule = propose_rule(conn)
    missing = client.post(
        f"/rules/{rule['id']}/approve",
        json={"version": 1, "confirmation": False},
        headers=_headers(case["id"]),
    )
    assert missing.status_code == 422
    stored = conn.execute("SELECT status, meko_ref FROM rules WHERE id = %s", (rule["id"],)).fetchone()
    assert stored["status"] == "proposed"
    assert stored["meko_ref"] is None
    assert client.meko.calls == []
    approved = client.post(
        f"/rules/{rule['id']}/approve",
        json={"version": 1, "confirmation": True},
        headers=_headers(case["id"]),
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["active"] is False
    assert client.meko.calls == []

    clinical = create_case(conn, case_ref="API-D6", patient_id="P01", public_alias="alias-api-d6")
    note = json.loads(((__import__("pathlib").Path(__file__).resolve().parents[1]) / "fixtures" / "d6" / "scenario.json").read_text())
    ingest_source(
        conn,
        case_id=clinical["id"],
        source_ref="NOTE-RESTRICTED",
        reported_subject="P01",
        received_at=parse_ts("2026-06-10T09:00:00-04:00"),
        kind="note",
        body_text=note["note"]["text"],
    )
    ingest_source(
        conn,
        case_id=clinical["id"],
        source_ref="E1",
        reported_subject="P01",
        received_at=parse_ts("2026-06-10T09:05:00-04:00"),
        kind="eligibility",
        body_text="Synthetic eligibility request. Not for clinical use.",
        facts=[
            {
                "fact_key": "F-elig",
                "concept": "eligibility:request",
                "value": note["eligibility"],
                "effective_from": "2026-06-10T09:05:00-04:00",
                "assertion_kind": "state",
            }
        ],
    )
    before = len(client.meko.calls)
    denied = client.get(
        f"/cases/{clinical['id']}/notes/NOTE-RESTRICTED",
        headers=_headers(clinical["id"], role="prior_authorization", subject="payer-1"),
    )
    assert denied.status_code == 403
    assert denied.json() == {}
    assert denied.text == "{}"
    assert not any(call.get("datapack_id") == "ct-clinical" for call in client.meko.calls[before:])
    allowed = client.get(
        f"/cases/{clinical['id']}/eligibility",
        headers=_headers(clinical["id"], role="prior_authorization", subject="payer-1"),
    )
    assert allowed.status_code == 200
    assert list(allowed.json()) == ["case_alias", "request_id", "service_code", "status"]
    assert allowed.json()["case_alias"] == "alias-api-d6"
    assert "clinical_note" not in allowed.text
    assert "SN-77" not in allowed.text
    assert "P02" not in allowed.text
