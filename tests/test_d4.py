"""Flagship delayed-source recall, replay order, and the four action outcomes."""

from __future__ import annotations

import json

from app.agents.llm import INTAKE_ORIGINAL, INTAKE_REVISED, OfflineLLM
from app.api.contracts import artifact_contract
from app.core.errors import StaleRevision
from app.core.facts import draft_facts, parse_ts
from app.core.graph import impact
from app.core.publish import publish_draft
from app.core.recall import arrive_cited_report, public_recall
from app.core.recovery import run_recovery
from app.core.scenario import load_scenario, play_scenario


def test_d4_recall_and_recovery_match_the_answer_key(conn, fixtures_dir):
    scenario = load_scenario(fixtures_dir / "d4" / "scenario.json")
    expected = json.loads((fixtures_dir / "d4" / "expected.json").read_text(encoding="utf-8"))
    llm = OfflineLLM()
    played = play_scenario(conn, scenario, llm=llm)
    case_id = played["case_id"]
    run_id = played["run_id"]
    origin = played["facts"]["F1"]["origin_id"]

    for check in expected["knowledge_checks"]:
        if check["name"] != "before_report":
            continue
        rows = draft_facts(
            conn,
            case_id=case_id,
            t=parse_ts(check["T"]),
            k=parse_ts(check["K"]),
            concept=check["concept"],
        )
        assert [row["state"] for row in rows] == check["states"]
        assert len(rows) == check["draft_count"]

    found = impact(conn, case_id=case_id, run_id=run_id, fact_id=origin)
    logical = sorted(artifact["logical_id"] for artifact in found.artifacts)
    assert logical == expected["affected_logical_ids"]
    assert not found.cycle
    assert expected["excluded_logical_ids"][0] not in logical
    assert expected["excluded_logical_ids"][1] not in logical

    opened = played["recalls"][-1]
    assert opened["created"] is True
    assert opened["recall"]["created"] is True
    recall_id = opened["recall"]["recall_id"]
    public = public_recall(conn, recall_id)
    public_text = json.dumps(public)
    for forbidden in expected["forbidden_in_public_recall"]:
        assert forbidden not in public_text
    assert public["reason"] == "identity_mismatch"

    a5_before = _artifact(conn, "A5", 1)
    a5_blob = json.dumps(a5_before["content_json"])
    for forbidden in ("potassium", "P02", "clinical_note", "should-not-leak-to-payer", "meko-poison-snippet"):
        assert forbidden not in a5_blob
    assert a5_before["content_json"]["fields"]["case_alias"] == "alias-4c19"
    assert a5_before["action_state"] == expected["a5_action_state"]
    assert a5_before["version"] == expected["a5_version"]

    manifests = conn.execute("SELECT input_manifest FROM decisions").fetchall()
    for row in manifests:
        assert "meko-poison-snippet" not in json.dumps(row["input_manifest"])

    result = run_recovery(conn, llm, recall_id=recall_id)
    assert result["status"] == "rebuilt"
    assert result["order"] == expected["replay_order"]

    for check in expected["knowledge_checks"]:
        if check["name"] != "after_mismatch":
            continue
        rows = draft_facts(
            conn,
            case_id=case_id,
            t=parse_ts(check["T"]),
            k=parse_ts(check["K"]),
            concept=check["concept"],
        )
        assert len(rows) == check["draft_count"]

    original = _artifact(conn, "A1", 1)
    revised = _artifact(conn, "A1", 2)
    assert original["content_json"]["prose"] == INTAKE_ORIGINAL == expected["a1_original_prose"]
    assert revised["content_json"]["prose"] == INTAKE_REVISED == expected["a1_revised_prose"]
    assert "5.4" not in revised["content_json"]["prose"]
    assert revised["content_json"]["fields"]["amount"] is None
    amount_changes = [
        change
        for change in revised["content_json"]["diff"]["fields"]
        if change["field"] == "amount"
    ]
    assert amount_changes == [{"field": "amount", "before": 5.4, "after": None}]
    assert revised["action_state"] == "draft"
    assert original["action_state"] == "draft"
    assert original["review_state"] == "stale"

    for logical_id, outcome in expected["action_outcomes"].items():
        first = _artifact(conn, logical_id, 1)
        second = _artifact(conn, logical_id, 2)
        item = conn.execute(
            """
            SELECT ri.disposition, ri.owner
            FROM recall_items ri
            JOIN artifacts a ON a.id = ri.artifact_id
            WHERE a.logical_id = %s AND a.version = 1
            """,
            (logical_id,),
        ).fetchone()
        assert first["action_state"] == outcome["original_action_state"]
        assert second["action_state"] == outcome["new_action_state"]
        assert item["disposition"] == outcome["disposition"]
        if "owner" in outcome:
            assert item["owner"] == outcome["owner"]

    followups = conn.execute(
        "SELECT owner FROM recall_items WHERE disposition = 'follow_up_open'"
    ).fetchall()
    assert len(followups) == expected["follow_up_count"]
    assert followups[0]["owner"] == expected["follow_up_owner"]
    audits = conn.execute(
        "SELECT action FROM audit_events WHERE action = 'follow_up_opened'"
    ).fetchall()
    assert len(audits) == 1

    contract = artifact_contract(
        conn,
        case_id=case_id,
        logical_id="A3",
        fact_id=origin,
        run_id=run_id,
    )
    assert contract == expected["a3_contract"]

    a5_after = _artifact(conn, "A5", 1)
    assert a5_after["content_hash"] == a5_before["content_hash"]
    assert a5_after["version"] == 1
    assert a5_after["action_state"] == "unaffected"
    assert conn.execute("SELECT COUNT(*) AS n FROM artifacts WHERE logical_id = 'A5'").fetchone()["n"] == 1
    recalled = {item["logical_id"] for item in public_recall(conn, recall_id)["items"]}
    assert "A5" not in recalled
    assert "A-RETRIEVED" not in recalled

    subject = conn.execute(
        "SELECT reported_subject FROM sources WHERE source_ref = 'L7'"
    ).fetchone()
    assert subject["reported_subject"] == "P02"

    with __import__("pytest").raises(StaleRevision):
        publish_draft(
            conn,
            case_id=case_id,
            run_id=run_id,
            agent="intake",
            attempt_key="STALE",
            expected_revision=0,
            logical_id="STALE",
            action_state="draft",
            content={"prose": "stale", "fields": {}, "citations": []},
            manifest={"facts": [], "artifacts": [], "source_refs": []},
            model="caretrace-fixed-v1",
            prompt_hash="stale",
            created_at=parse_ts("2026-06-10T11:00:00-04:00"),
        )
    assert conn.execute("SELECT COUNT(*) AS n FROM artifacts WHERE logical_id = 'STALE'").fetchone()["n"] == 0


def _artifact(conn, logical_id: str, version: int):
    return conn.execute(
        "SELECT * FROM artifacts WHERE logical_id = %s AND version = %s",
        (logical_id, version),
    ).fetchone()
