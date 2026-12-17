"""demo --fresh migrates, inserts a new run, and leaves existing rows in place."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app import SYNTHETIC_NOTICE
from app.api.app import create_app
from app.core.cases import create_case
from app.ops.demo import prepare_fresh


def test_prepare_fresh_keeps_existing_cases_and_serves_the_workspace(conn, db_url, fixtures_dir, monkeypatch):
    kept = create_case(conn, case_ref="KEEP-ME", patient_id="P-KEEP", public_alias="alias-keep")
    first = prepare_fresh(conn, fixtures_root=fixtures_dir)
    second = prepare_fresh(conn, fixtures_root=fixtures_dir)
    assert first["case_ref"] != second["case_ref"]
    assert first["cases_after"] > first["cases_before"]
    still = conn.execute("SELECT case_ref FROM cases WHERE id = %s", (kept["id"],)).fetchone()
    assert still["case_ref"] == "KEEP-ME"
    monkeypatch.setenv("DATABASE_URL", db_url)
    with TestClient(create_app()) as client:
        page = client.get(f"/cases/{first['case_id']}/dependencies")
        assert page.status_code == 200
        assert SYNTHETIC_NOTICE in page.text
        assert first["case_ref"] in page.text
        assert "A5" in page.text
        queue = client.get("/queue")
        assert "A4" in queue.text
        assert SYNTHETIC_NOTICE in queue.text
