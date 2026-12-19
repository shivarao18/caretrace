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
        assert msg["metadata"]["sha256"] in msg["input"]
        assert msg["metadata"]["sha256"] in {h for p, h in client.artifacts if p == turn["datapack_id"]}
        if turn["datapack_id"] == "ct-payer":
            assert all(s not in msg["input"] for s in ("F1.", "F-elig", "L7", "Removed facts", "Inputs "))
        if "Revised" in turn["title"]:
            revisions[msg["metadata"]["logical_id"]] = msg["input"]
    assert set(revisions) == {"A1-v2", "A2-v2", "A3-v2", "A4-v2"}
    assert "Removed facts F1" in revisions["A1-v2"]
    for i in (2, 3, 4):
        assert f"Replaced inputs A{i-1}" in revisions[f"A{i}-v2"]
    assert "follow_up_open" in revisions["A4-v2"]


def test_rule_discovery_and_legacy_readback(conn):
    client = InMemoryMeko()
    result = run_experiment(conn, client)
    turns = list(client.conversations.values())
    assert [t["metadata"]["event"] for t in turns] == ["approved", "active", "revoked"]
    assert all(t["datapack_id"] == "ct-learnings" and t["messages"] for t in turns)
    assert {t["metadata"]["instance"] for t in turns} == {str(result["rule_id"])}
    rule = json.loads(client.memories[0]["text"])
    assert rule["application"] == "CareTrace"
    legacy = {k: v for k, v in rule.items() if k != "application"}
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
    assert conn.execute("SELECT count(*) AS n FROM audit_events WHERE action='rule_event_unavailable'").fetchone()["n"] == 3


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
