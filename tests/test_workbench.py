"""Workbench discovery, separation and failure behavior."""
import json

from app.context.memory import InMemoryMeko
from app.core.hashutil import canonical_json
from app.core.learning import _verified, run_experiment
from app.ops.demo import prepare_fresh
from app.ops.workbench import publish_guides


def test_discoverable_revisions_and_payer_boundary(conn, fixtures_dir):
    client = InMemoryMeko()
    prepare_fresh(conn, fixtures_root=fixtures_dir, meko=client)
    revisions = {}
    for turn in client.conversations.values():
        msg = turn["messages"][0]
        assert "CareTrace" in turn["title"] and "CareTrace" in msg["input"]
        if turn["metadata"].get("event") == "unchanged":
            assert turn["datapack_id"] == "ct-clinical"
            assert msg["metadata"]["hash_unchanged"]
            assert "F-elig" not in str(turn) and "service_code" not in str(turn)
            continue
        assert msg["metadata"]["sha256"] in msg["input"]
        assert msg["metadata"]["sha256"] in {h for p, h in client.artifacts if p == turn["datapack_id"]}
        if turn["datapack_id"] == "ct-payer":
            assert all(s not in msg["input"] for s in ("F1.", "F-elig", "L7", "Removed facts", "Inputs "))
        if "Revised" in turn["title"]:
            revisions[msg["metadata"]["logical_id"]] = msg["input"]
    assert sum(t["metadata"].get("event") == "unchanged" for t in client.conversations.values()) == 1
    assert set(revisions) == {"A1-v2", "A2-v2", "A3-v2", "A4-v2"}
    assert "Removed facts F1" in revisions["A1-v2"]
    for i in (2, 3, 4):
        assert f"Replaced inputs A{i-1}" in revisions[f"A{i}-v2"]
    assert "follow_up_open" in revisions["A4-v2"]


def test_rule_discovery_and_legacy_readback(conn):
    client = InMemoryMeko()
    result = run_experiment(conn, client)
    turns = list(client.conversations.values())
    assert [t["metadata"]["event"] for t in turns] == ["approved", "active", "revoked", "reuse_rejected"]
    assert all(t["datapack_id"] == "ct-learnings" and t["messages"] for t in turns)
    assert {t["metadata"]["instance"] for t in turns} == {str(result["rule_id"])}
    rule = json.loads(client.memories[0]["text"])
    assert rule["application"] == "CareTrace"
    assert rule["when"] == {"record_status": "stopped", "stop_date": "missing"}
    assert [t["metadata"]["rule_authorization_status"] for t in turns] == ["approved", "active", "revoked", "revoked"]
    assert [t["metadata"]["reuse_authorized_at_event"] for t in turns] == [False, True, False, False]
    assert turns[-1]["metadata"]["tasks_created"] == 0
    v5 = dict(rule, when={"status": "stopped", "stop_date": "missing"})
    assert _verified({"results": [{"memory_id": "old", "text": canonical_json(v5).decode()}]}, rule, "old")
    legacy = {k: v for k, v in v5.items() if k != "application"}
    raw = {"results": [{"memory_id": "old", "text": canonical_json(legacy).decode()}]}
    assert _verified(raw, rule, "old")
    assert not _verified(raw, rule, "old", legacy=False)
    assert not _verified(raw, rule, "different")


def test_event_outage_cannot_reverse_revocation(conn):
    class Unavailable(InMemoryMeko):
        def conversation_add_message(self, **kwargs):
            raise RuntimeError("offline")

    result = run_experiment(conn, Unavailable())
    assert result["after_revoke"]["rejected"]
    assert conn.execute("SELECT count(*) AS n FROM audit_events WHERE action='rule_event_unavailable'").fetchone()["n"] == 4


def test_guides_are_separate_and_repeatable():
    client = InMemoryMeko()
    for _ in range(2):
        assert set(dict(publish_guides(client))) == {"ct-clinical", "ct-learnings"}
    docs = {d["datapack_id"]: d["text"] for d in client.documents.values()}
    assert len(client.documents) == 2
    assert "A1-v2" in docs["ct-clinical"]
    assert "R1" in docs["ct-learnings"] and "A1-v2" not in docs["ct-learnings"]


def test_presigned_form_upload_keeps_credentials_off_storage_host():
    import httpx
    from app.context.http import MekoHttpClient

    def handle(req):
        if req.url.host == "storage.test":
            assert "authorization" not in req.headers
            assert "multipart/form-data" in req.headers["content-type"]
            assert req.content.index(b'name="key"') < req.content.index(b'name="policy"') < req.content.index(b'name="file"')
            assert b"synthetic guide" in req.content
            return httpx.Response(204)
        rpc = json.loads(req.content)
        if rpc["method"] == "notifications/initialized":
            return httpx.Response(202)
        payload = {}
        if rpc["method"] == "tools/call":
            name = rpc["params"]["name"]
            args = rpc["params"]["arguments"]
            if name == "conversation_create":
                payload = {"id": "guide-trace"}
            else:
                assert args["conversation_id"] == "guide-trace"
                if name == "knowledgebase_upload_document":
                    payload = {"url": "https://storage.test/upload", "key": "k",
                               "fields": {"key": "k", "policy": "test"}}
                else:
                    assert name == "knowledgebase_document_status" and args["document_key"] == "k"
                    payload = {"state": "completed"}
        return httpx.Response(200, headers={"mcp-session-id": "test"},
                              json={"result": {"structuredContent": payload}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        client = MekoHttpClient(mcp_url="https://mcp.test", rest_url="https://rest.test",
                                api_key="offline", http=http)
        result = client.knowledge_upload(datapack_id="ct-clinical", agent_id="guides",
                                         filename="guide.txt", content=b"synthetic guide")
        assert result["state"] == "completed"


def test_workbench_is_reviewer_only_and_does_not_call_provider(conn, db_url, fixtures_dir, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.app import create_app

    monkeypatch.setenv("DATABASE_URL", db_url)
    meko = InMemoryMeko()
    seed = prepare_fresh(conn, fixtures_root=fixtures_dir, meko=meko)
    app = create_app(meko)
    app.state.demo_case_id = seed["case_id"]
    path = f"/cases/{seed['case_id']}/workbench"
    before = len(meko.calls)
    with TestClient(app) as browser:
        page = browser.get(path)
        assert page.status_code == 200
        assert "Verified example" in page.text and "36aae377" in page.text
        assert "0509c4e7" in page.text and "Copy rule prompt" in page.text
        app.state.mode = "Live Meko / deterministic drafts"
        assert seed["run_id"][:8] in browser.get(path).text
        assert browser.get("/static/workbench.js").status_code == 200
        browser.post("/session", data={"role": "prior_authorization"})
        assert browser.get(path).status_code == 403
    assert len(meko.calls) == before


def test_record_status_is_independent_of_authorization():
    from app.core.learning import _gap
    assert _gap({"template": "T2", "status": "stopped", "stop_date": None})
    assert not _gap({"template": "T2", "status": "active", "stop_date": None})
    assert not _gap({"template": "T2", "status": "stopped", "stop_date": "2026-09-01"})
    assert not _gap({"template": "T1", "status": "stopped", "stop_date": None})


def test_no_exclusion_claim_without_matching_snapshot(conn, fixtures_dir, monkeypatch):
    from app.core import recovery
    from app.agents.llm import OfflineLLM

    meko = InMemoryMeko()
    seed = prepare_fresh(conn, fixtures_root=fixtures_dir, meko=meko, pause_for_review=True)
    snapshots = iter([{"version": 1, "content_hash": "before"}, {"version": 1, "content_hash": "after"}])
    monkeypatch.setattr(recovery, "_independent_eligibility", lambda *_: next(snapshots))
    recovery.run_recovery(conn, OfflineLLM(), recall_id=seed["recall_id"], meko=meko)
    assert not any(t["metadata"].get("event") == "unchanged" for t in meko.conversations.values())
