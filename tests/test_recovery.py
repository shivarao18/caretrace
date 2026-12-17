"""Action-state dispositions, retries, citation rejection, and a stale revision hold."""

from __future__ import annotations

import json

from app.agents.llm import OfflineLLM
from app.core.recovery import run_recovery
from app.core.scenario import load_scenario, play_scenario


def test_completed_output_is_escalated_and_stays_completed(conn, fixtures_dir):
    expected = json.loads(
        (fixtures_dir / "recovery" / "completed_expected.json").read_text(encoding="utf-8")
    )
    scenario = load_scenario(fixtures_dir / "recovery" / "completed.json")
    played = play_scenario(conn, scenario)
    result = run_recovery(conn, OfflineLLM(), recall_id=played["recalls"][-1]["recall"]["recall_id"])
    assert result["order"] == [expected["logical_id"]]
    original = _version(conn, expected["logical_id"], 1)
    revised = _version(conn, expected["logical_id"], 2)
    item = conn.execute(
        """
        SELECT disposition, owner FROM recall_items
        WHERE artifact_id = %s
        """,
        (original["id"],),
    ).fetchone()
    assert original["action_state"] == expected["original_action_state"]
    assert revised["action_state"] == expected["new_action_state"]
    assert item["disposition"] == expected["disposition"]
    assert item["owner"] == expected["owner"]
    audit = conn.execute(
        "SELECT action FROM audit_events WHERE action = %s",
        (expected["audit_action"],),
    ).fetchone()
    assert audit is not None


def test_transient_errors_requeue_twice_then_rebuild(conn, fixtures_dir):
    scenario = load_scenario(fixtures_dir / "recovery" / "completed.json")
    played = play_scenario(conn, scenario)
    recall_id = played["recalls"][-1]["recall"]["recall_id"]
    llm = OfflineLLM(fail_times=2)
    first = run_recovery(conn, llm, recall_id=recall_id)
    second = run_recovery(conn, llm, recall_id=recall_id)
    third = run_recovery(conn, llm, recall_id=recall_id)
    assert first["status"] == "requeued"
    assert second["status"] == "requeued"
    assert third["status"] == "rebuilt"
    assert _version(conn, "C1", 2) is not None


def test_third_transient_error_holds_the_job(conn, fixtures_dir):
    scenario = load_scenario(fixtures_dir / "recovery" / "completed.json")
    played = play_scenario(conn, scenario)
    recall_id = played["recalls"][-1]["recall"]["recall_id"]
    llm = OfflineLLM(fail_times=3)
    statuses = [run_recovery(conn, llm, recall_id=recall_id)["status"] for _ in range(3)]
    assert statuses == ["requeued", "requeued", "held"]
    assert _version(conn, "C1", 2) is None
    assert conn.execute("SELECT state FROM jobs").fetchone()["state"] == "held"


def test_bad_citation_blocks_children(conn, fixtures_dir):
    scenario = load_scenario(fixtures_dir / "d4" / "scenario.json")
    played = play_scenario(conn, scenario)
    llm = OfflineLLM(bad_agent="reconciliation")
    result = run_recovery(conn, llm, recall_id=played["recalls"][-1]["recall"]["recall_id"])
    assert result["order"] == ["A1"]
    assert llm.calls == 2
    assert _disposition(conn, "A1") == "revision_proposed"
    assert _disposition(conn, "A2") == "citation_rejected"
    assert _disposition(conn, "A3") == "blocked_parent"
    assert _disposition(conn, "A4") == "blocked_parent"
    assert _version(conn, "A1", 2) is not None
    assert _version(conn, "A2", 2) is None
    assert _version(conn, "A3", 2) is None
    assert _version(conn, "A4", 2) is None


def test_stale_revision_during_recovery_holds_the_job(conn, fixtures_dir):
    scenario = load_scenario(fixtures_dir / "recovery" / "completed.json")
    played = play_scenario(conn, scenario)
    conn.execute("UPDATE cases SET revision = revision + 1 WHERE id = %s", (played["case_id"],))
    conn.commit()
    result = run_recovery(
        conn,
        OfflineLLM(),
        recall_id=played["recalls"][-1]["recall"]["recall_id"],
    )
    assert result["status"] == "stale_hold"
    assert _version(conn, "C1", 2) is None
    assert conn.execute("SELECT state FROM jobs").fetchone()["state"] == "held"
    assert _disposition(conn, "C1") == "stale_hold"


def _version(conn, logical_id: str, version: int):
    return conn.execute(
        "SELECT * FROM artifacts WHERE logical_id = %s AND version = %s",
        (logical_id, version),
    ).fetchone()


def _disposition(conn, logical_id: str) -> str:
    row = conn.execute(
        """
        SELECT ri.disposition
        FROM recall_items ri
        JOIN artifacts a ON a.id = ri.artifact_id
        WHERE a.logical_id = %s AND a.version = 1
        """,
        (logical_id,),
    ).fetchone()
    return row["disposition"]
