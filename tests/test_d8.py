"""Five-record process learning. Activation waits for approval and a read-back."""

from __future__ import annotations

import json

import pytest

from app.context.memory import InMemoryMeko
from app.core.learning import UnsafeRule, load_records, reject_unsafe, run_experiment, serialize_rule


def test_five_records_publish_only_after_read_back_and_revocation_rejects_the_cache(conn, fixtures_dir):
    expected = json.loads((fixtures_dir / "d5d8" / "expected.json").read_text(encoding="utf-8"))
    meko = InMemoryMeko()
    result = run_experiment(conn, meko)
    assert result["confirmed_created"] == 3
    assert result["incident_count"] == 3
    assert result["retry_created"] is False
    assert result["before"]["r1_executed"] is False
    assert result["approved_active"] is False
    assert result["still_inactive"]["r1_executed"] is False
    assert result["published"]["active"] is True
    assert result["published"]["meko_ref"]
    assert result["with_rule"]["tasks"] == expected["D_with_rule"]["tasks"]
    assert result["with_rule"]["flag"] == expected["D_with_rule"]["flag"]
    assert result["with_rule"]["agent"] == "intake-session-2"
    assert result["complete"]["tasks"] == expected["E_with_rule"]["tasks"]
    assert result["complete"]["hold"] is False
    assert result["after_revoke"]["rejected"] is True
    assert result["after_revoke"]["r1_executed"] is False
    assert result["after_revoke"]["tasks"] == 0
    approval = conn.execute("SELECT approval, status FROM rules WHERE id = %s", (result["rule_id"],)).fetchone()
    assert approval["status"] == "revoked"
    assert set(approval["approval"]) == {"reviewer", "confirmed"}
    published = [
        call
        for call in meko.calls
        if call["tool"] == "memory_add" and call.get("datapack_id") == "ct-learnings"
    ]
    assert len(published) == 1
    text = published[0]["arguments"]["text"]
    for forbidden in ("P-D8", "patient", "L7", "headache", "5.4"):
        assert forbidden not in text


def test_serialization_rejects_identifiers_and_free_text():
    records = {record["record"]: record for record in load_records()}
    assert records["E"]["stop_date"] == "2026-09-01"
    rule = {
        "rule_key": "R1",
        "version": 1,
        "template": "T2",
        "condition": {"status": "stopped", "stop_date": "missing", "patient_id": "P01"},
        "action": "request_date_verification",
        "scope": "intake",
    }
    with pytest.raises(UnsafeRule):
        serialize_rule(rule)
    with pytest.raises(UnsafeRule):
        reject_unsafe(
            {
                "rule_id": "R1",
                "version": 1,
                "template": "T2",
                "when": {"status": "stopped", "stop_date": "missing"},
                "action": "request_date_verification",
                "scope": "intake",
                "note": "free text",
            }
        )
