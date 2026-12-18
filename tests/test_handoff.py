"""Regression tests for verified handoffs, rule activation and the demo UI."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.config import Settings
from app.context.http import MekoHttpClient, MekoClientError
from app.context.memory import InMemoryMeko
from app.ops.demo import prepare_fresh


def test_review_workflow(conn, db_url, fixtures_dir, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db_url)
    meko = InMemoryMeko()
    seed = prepare_fresh(conn, fixtures_root=fixtures_dir, meko=meko)
    readers = [c["arguments"]["agent_id"] for c in meko.calls if c["tool"] == "artifact_get"]
    assert readers == ["agent:reconciliation", "agent:call_preparation", "agent:call_preparation"]
    rule = "/rules/" + seed["rule_id"]
    app = create_app(meko)
    app.state.demo_case_id = seed["case_id"]
    with TestClient(app) as client:
        assert client.get("/queue").status_code == 200
        assert client.post(rule + "/demonstrate").status_code == 409
        approved = client.post(rule + "/approve", data={"version": 1, "confirmation": "true"})
        assert "Publish and check" in approved.text
        result = client.post(rule + "/demonstrate")
        assert "Verify missing stop date" in result.text
        assert "Complete, no hold" in result.text
        meko.memories[0]["text"] = json.dumps({"rule_id": "R1", "version": 99})
        rejected = client.post(rule + "/demonstrate")
        assert "Manual review required" in rejected.text
        assert "Verify missing stop date" not in rejected.text
        client.post("/session", data={"role": "prior_authorization"})
        for path in ("/queue", "/cases/" + seed["case_id"] + "/dependencies?select=A3",
                     "/cases/" + seed["case_id"] + "/timeline"):
            assert client.get(path).status_code == 403
        assert client.post(rule + "/demonstrate").status_code == 403


def test_corrupt_handoff_fails_closed(conn, fixtures_dir):
    class Corrupt(InMemoryMeko):
        def artifact_get_bytes(self, **kwargs):
            return b"{}", kwargs["content_hash"]
    with pytest.raises(RuntimeError, match="Unverified Meko"):
        prepare_fresh(conn, fixtures_root=fixtures_dir, meko=Corrupt())


def test_live_pack_mapping():
    with pytest.raises(RuntimeError):
        Settings(_env_file=None, meko_clinical_id="A", meko_payer_id="A", meko_learnings_id="B").pack_ids()
    calls = []

    def respond(request):
        msg = json.loads(request.content)
        if msg["method"] == "tools/call":
            args = msg["params"]["arguments"]
            if msg["params"]["name"] == "conversation_create":
                return httpx.Response(200, json={"result": {"structuredContent": {"id": "trace-1"}}})
            assert args["conversation_id"] == "trace-1"
            calls.append(args["datapack_id"])
        return httpx.Response(200, headers={"mcp-session-id": "fixture"},
                              json={"result": {"structuredContent": {"results": []}}})

    client = MekoHttpClient(mcp_url="https://example.invalid", rest_url="", api_key="fake",
                            pack_ids={"ct-payer": "pack-p"},
                            http=httpx.Client(transport=httpx.MockTransport(respond)))
    assert client.memory_search(datapack_id="ct-payer", query="synthetic") == {"results": []}
    with pytest.raises(MekoClientError):
        client.memory_search(datapack_id="ct-clinical", query="synthetic")
    assert calls == ["pack-p"]
    client.close()


def test_active_fields_exclude_audit_history():
    from eval.suite import _active_clean
    draft = {"prose": "Verify source", "fields": {"potassium_cited": False, "amount": None},
             "diff": {"before": 5.4}}
    assert _active_clean(draft)
    assert not _active_clean({**draft, "prose": "Old value 5.4"})
    assert not _active_clean({})
