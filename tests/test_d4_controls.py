"""Identity match, early mismatch, duplicate event, and simultaneous draft writes."""

from __future__ import annotations

import json
import threading

import pytest

from app.core.cases import create_case
from app.core.db import connect
from app.core.errors import StaleRevision
from app.core.facts import draft_facts, facts_as_of, parse_ts
from app.core.publish import publish_draft
from app.core.recall import arrive_cited_report
from app.core.scenario import load_scenario, play_scenario


def test_matching_identity_resolves_without_a_recall(conn, fixtures_dir):
    expected = json.loads(
        (fixtures_dir / "d4" / "controls" / "matching_expected.json").read_text(encoding="utf-8")
    )
    scenario = load_scenario(fixtures_dir / "d4" / "controls" / "matching_identity.json")
    played = play_scenario(conn, scenario)
    assert expected["recall_opens"] is False
    assert played["recalls"][-1]["recall"] is None
    assert conn.execute("SELECT COUNT(*) AS n FROM jobs").fetchone()["n"] == expected["jobs"]
    assert sorted(played["artifacts"]) == expected["artifact_logical_ids"]
    before = facts_as_of(
        conn,
        case_id=played["case_id"],
        t=parse_ts(expected["K_before"]),
        k=parse_ts(expected["K_before"]),
        concept="lab:potassium",
    )
    after = draft_facts(
        conn,
        case_id=played["case_id"],
        t=parse_ts(expected["K_after"]),
        k=parse_ts(expected["K_after"]),
        concept="lab:potassium",
    )
    assert [row["state"] for row in before] == [expected["fact_state_at_0915"]]
    assert [row["state"] for row in after] == [expected["fact_state_after_report"]]


def test_early_mismatch_never_reaches_an_artifact(conn, fixtures_dir):
    expected = json.loads(
        (fixtures_dir / "d4" / "controls" / "early_expected.json").read_text(encoding="utf-8")
    )
    scenario = load_scenario(fixtures_dir / "d4" / "controls" / "early_mismatch.json")
    played = play_scenario(conn, scenario)
    assert expected["recall_opens"] is False
    assert played["recalls"] == []
    assert list(played["artifacts"]) == expected["artifacts"]
    fact = conn.execute(
        "SELECT state, suppressed FROM fact_versions WHERE fact_key = 'F1'"
    ).fetchone()
    assert fact["state"] == expected["fact_state"]
    assert fact["suppressed"] is True
    produced = conn.execute(
        "SELECT COUNT(*) AS n FROM edges WHERE relation = 'produced'"
    ).fetchone()["n"]
    assert produced == 0
    assert expected["downstream_exposure"] is False
    assert conn.execute("SELECT COUNT(*) AS n FROM recalls").fetchone()["n"] == 0


def test_duplicate_event_does_not_grow_the_recall(conn, fixtures_dir):
    expected = json.loads(
        (fixtures_dir / "d4" / "controls" / "duplicate_expected.json").read_text(encoding="utf-8")
    )
    scenario = load_scenario(fixtures_dir / "d4" / "scenario.json")
    played = play_scenario(conn, scenario)
    items_before = conn.execute("SELECT COUNT(*) AS n FROM recall_items").fetchone()["n"]
    jobs_before = conn.execute("SELECT COUNT(*) AS n FROM jobs").fetchone()["n"]
    body = (fixtures_dir / "d4" / "sources" / "l7.txt").read_text(encoding="utf-8")
    again = arrive_cited_report(
        conn,
        case_id=played["case_id"],
        run_id=played["run_id"],
        source_ref="L7",
        reported_subject="P02",
        received_at=parse_ts("2026-06-10T10:00:00-04:00"),
        kind="report",
        body_text=body,
        event_key=expected["event_key"],
    )
    assert again["created"] is False
    assert conn.execute("SELECT COUNT(*) AS n FROM recalls").fetchone()["n"] == expected["recall_count"]
    assert conn.execute("SELECT COUNT(*) AS n FROM recall_items").fetchone()["n"] == items_before
    assert conn.execute("SELECT COUNT(*) AS n FROM jobs").fetchone()["n"] == jobs_before
    assert expected["additional_items"] == 0
    assert expected["additional_jobs"] == 0


def test_simultaneous_draft_writes_accept_one(conn, db_url, fixtures_dir):
    expected = json.loads(
        (fixtures_dir / "d4" / "controls" / "simultaneous_expected.json").read_text(encoding="utf-8")
    )
    case = create_case(conn, case_ref="RC-RACE", patient_id="P-RACE", public_alias="alias-race")
    run_id = played_run()
    barrier = threading.Barrier(expected["writers"])
    results: list[str] = []

    def write(logical_id: str) -> None:
        local = connect(db_url)
        try:
            barrier.wait(timeout=5)
            publish_draft(
                local,
                case_id=case["id"],
                run_id=run_id,
                agent="intake",
                attempt_key=logical_id,
                expected_revision=0,
                logical_id=logical_id,
                action_state="draft",
                content={"prose": logical_id, "fields": {}, "citations": []},
                manifest={"facts": [], "artifacts": [], "source_refs": []},
                model="caretrace-fixed-v1",
                prompt_hash="race",
                created_at=parse_ts("2026-06-10T09:00:00-04:00"),
            )
            results.append("ok")
        except StaleRevision:
            results.append("stale")
        finally:
            local.close()

    threads = [threading.Thread(target=write, args=(name,)) for name in ("W1", "W2")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not any(thread.is_alive() for thread in threads)
    assert results.count("ok") == expected["accepted_writes"]
    assert results.count("stale") == expected["rejected_writes"]
    assert expected["rejection"] == "stale_revision"
    stored = conn.execute("SELECT COUNT(*) AS n FROM artifacts").fetchone()["n"]
    assert stored == 1


def played_run():
    import uuid

    return uuid.uuid4()


def test_answer_key_is_not_a_query_of_the_edges(fixtures_dir):
    """The expected affected set is a frozen file, loaded before any database read."""
    expected = json.loads((fixtures_dir / "d4" / "expected.json").read_text(encoding="utf-8"))
    assert expected["affected_logical_ids"] == ["A1", "A2", "A3", "A4"]
    assert "edges" not in expected
    pytest.importorskip("app.core.graph")
