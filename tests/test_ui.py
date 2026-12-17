"""Reviewer workspace: timeline, dependency graph, queue, and the payer switch."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import SYNTHETIC_NOTICE
from app.api.app import create_app
from app.core.facts import ingest_source, parse_ts
from app.core.recovery import run_recovery
from app.core.scenario import load_scenario, play_scenario
from app.agents.llm import OfflineLLM


@pytest.fixture
def workspace(conn, db_url, fixtures_dir, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db_url)
    scenario = load_scenario(fixtures_dir / "d4" / "scenario.json")
    scenario["case_ref"] = "UI-D4"
    scenario["public_alias"] = "alias-ui-d4"
    scenario["run_key"] = "ui-d4"
    played = play_scenario(conn, scenario, llm=OfflineLLM())
    recall_id = played["recalls"][-1]["recall"]["recall_id"]
    run_recovery(conn, OfflineLLM(), recall_id=recall_id)
    ingest_source(
        conn,
        case_id=played["case_id"],
        source_ref="NOTE-RESTRICTED",
        reported_subject="P01",
        received_at=parse_ts("2026-06-10T09:04:00-04:00"),
        kind="note",
        body_text="Synthetic restricted note SN-77: fictional headache after demo compound CT-NULL. Not for clinical use.",
    )
    with TestClient(create_app()) as client:
        yield client, played


def test_timeline_dependency_queue_and_role_switch(workspace):
    client, played = workspace
    case_id = played["case_id"]
    timeline = client.get(f"/cases/{case_id}/timeline")
    assert timeline.status_code == 200
    assert SYNTHETIC_NOTICE in timeline.text
    assert "ET" in timeline.text
    assert "UTC" in timeline.text
    assert "P02" not in timeline.text
    assert "quarantined" in timeline.text

    graph = client.get(f"/cases/{case_id}/dependencies")
    assert graph.status_code == 200
    assert SYNTHETIC_NOTICE in graph.text
    assert "<svg" in graph.text
    assert "<table" in graph.text
    assert "F1 → A1 → A2 → A3" in graph.text
    assert 'data-node="A3"' in graph.text
    assert 'data-selected="1"' in graph.text
    assert 'tabindex="0"' in graph.text
    assert "unchanged" in graph.text
    assert "A5" in graph.text
    assert "Call script refers to the discharge summary potassium result from report L7." in graph.text
    assert "Call script: the cited report could not be matched to this record." in graph.text
    assert "meko-session:" in graph.text
    assert "P02" not in graph.text
    assert "Show before and after" in graph.text

    selected = client.get(f"/cases/{case_id}/dependencies?select=A5")
    assert "unchanged" in selected.text
    assert 'data-node="A5"' in selected.text
    assert 'data-selected="1"' in selected.text

    queue = client.get("/queue")
    assert queue.status_code == 200
    assert SYNTHETIC_NOTICE in queue.text
    assert "A4" in queue.text
    assert "Claim" in queue.text

    switched = client.post("/session", data={"role": "prior_authorization", "next": f"/cases/{case_id}/access"})
    assert switched.status_code == 200
    access = client.get(f"/cases/{case_id}/access?note=1&eligibility=1")
    assert "Prior-auth payer" in access.text
    assert "403. No clinical payload was returned." in access.text
    assert "SN-77" not in access.text
    assert "headache" not in access.text
    assert "case_alias" in access.text
    assert "alias-ui-d4" in access.text
    assert "SVC-DEMO-44" in access.text
    assert "clinical_note" not in access.text
    assert SYNTHETIC_NOTICE in access.text

    script = client.get("/static/graph.js")
    assert script.status_code == 200
    assert "keydown" in script.text
