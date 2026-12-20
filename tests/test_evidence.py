"""Run-scoped evidence, disclosure boundaries and safe replay."""
from app.context.memory import InMemoryMeko
from app.core.evidence import clinical_summary, publish_summary, rule_summary, submitted
from app.core.learning import run_experiment
from app.ops.demo import prepare_fresh


def test_clinical_document_requires_verified_ledger(conn, fixtures_dir):
    m = InMemoryMeko()
    demo = prepare_fresh(conn, fixtures_root=fixtures_dir, meko=m)
    recall = conn.execute("select * from recalls where id=%s", (demo["recall_id"],)).fetchone()
    summary = clinical_summary(conn, recall)
    assert summary and submitted(conn, summary)
    assert len(m.documents) == 1
    doc = next(iter(m.documents.values()))
    assert doc["datapack_id"] == "ct-clinical" and doc["text"] == summary.text
    assert demo["run_id"] in summary.filename
    assert "A5-v1 unchanged" in summary.text and "human reviewer" in summary.text
    assert "F1" in summary.text and "service_code" not in summary.text
    for a in conn.execute("SELECT * FROM artifacts WHERE case_id=%s", (demo["case_id"],)):
        assert (a["content_hash"] in summary.text) == (a["version"] == 2)
    assert clinical_summary(conn, dict(recall, run_id=recall["case_id"])) is None
    count = len(m.calls)
    publish_summary(conn, m, summary)
    assert len(m.calls) == count


def test_lifecycle_is_ordered_scoped_and_repeatable(conn):
    m = InMemoryMeko()
    result = run_experiment(conn, m)
    doc = next(iter(m.documents.values()))
    summary = rule_summary(conn, result["rule_id"])
    assert doc["datapack_id"] == "ct-learnings" and doc["text"] == summary.text
    assert result["rule_id"] in doc["filename"]
    stages = ["Approved.", "Active after", "Revoked.", "Reuse rejected."]
    assert [summary.text.index(s) for s in stages] == sorted(summary.text.index(s) for s in stages)
    assert "Zero tasks" in summary.text and "record_status=stopped" in summary.text
    assert "rule_authorization_status=revoked" in summary.text
    assert "P-D8" not in summary.text and "maria" not in summary.text
    assert rule_summary(conn, "00000000-0000-4000-8000-000000000001") is None
    assert submitted(conn, summary)


def test_upload_outage_does_not_undo_revocation(conn):
    class Outage(InMemoryMeko):
        def knowledge_upload(self, **kwargs):
            raise RuntimeError("offline")

    result = run_experiment(conn, Outage())
    assert result["after_revoke"]["rejected"]
    summary = rule_summary(conn, result["rule_id"])
    assert summary and not submitted(conn, summary)
    assert conn.execute("select id from audit_events where action='summary_upload' and outcome='failed'").fetchone()
    publish_summary(conn, InMemoryMeko(), summary)
    assert submitted(conn, summary)


def test_review_ui_checks_rejection_and_limits_summary_to_reviewer(conn, db_url, fixtures_dir, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.app import create_app
    from app.core.learning import approve_rule, publish_rule, revoke_rule

    monkeypatch.setenv("DATABASE_URL", db_url)
    m = InMemoryMeko()
    demo = prepare_fresh(conn, fixtures_root=fixtures_dir, meko=m)
    rid = demo["rule_id"]
    app = create_app(m)
    app.state.demo_case_id = demo["case_id"]
    app.state.mode = "Live Meko / simulated transport"
    url = f"/cases/{demo['case_id']}/workbench"
    with TestClient(app) as browser:
        assert demo["run_id"] in browser.get(url).text
        assert browser.post(url + "/check", data={"subject": rid}).status_code == 409
        approve_rule(conn, rule_id=rid, version=1, reviewer="maria", confirmed=True)
        assert publish_rule(conn, m, rule_id=rid)["active"]
        revoke_rule(conn, rule_id=rid, meko=m, reviewer="maria")
        assert rule_summary(conn, rid) is None
        assert "Check rejected reuse" in browser.get(url).text
        browser.post("/session", data={"role": "prior_authorization"})
        assert browser.post(url + "/check", data={"subject": rid}).status_code == 403
        browser.post("/session", data={"role": "reviewer"})
        page = browser.post(url + "/check", data={"subject": rid})
        assert page.status_code == 200 and "Zero tasks" in page.text
        assert f"CareTrace-v7-R1-{rid}.txt" in page.text
        assert "Check rejected reuse" not in page.text
        before = len(m.calls)
        assert browser.post(url + "/check", data={"subject": rid}).status_code == 200
        assert len(m.calls) == before


def test_mismatched_a5_does_not_publish_summary(conn, fixtures_dir, monkeypatch):
    from app.core import recovery
    from app.agents.llm import OfflineLLM

    m = InMemoryMeko()
    seed = prepare_fresh(conn, fixtures_root=fixtures_dir, meko=m, pause_for_review=True)
    original = recovery._independent_eligibility
    reads = []

    def snapshot(c, recall):
        row = original(c, recall)
        reads.append(row)
        return row if len(reads) == 1 else dict(row, version=2)

    monkeypatch.setattr(recovery, "_independent_eligibility", snapshot)
    recovery.run_recovery(conn, OfflineLLM(), recall_id=seed["recall_id"], meko=m)
    assert len(reads) == 2 and not m.documents
