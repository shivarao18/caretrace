"""Offline replay of redacted Meka MCP text envelopes, with synthetic IDs and values."""

import json

import httpx
import pytest

from app.context.http import MekoClientError, MekoHttpClient
from app.core.learning import run_experiment


@pytest.fixture
def replay():
    def make(respond):
        def handler(request):
            rpc = json.loads(request.content)
            if rpc["method"] == "notifications/initialized":
                return httpx.Response(202)
            value = {}
            if rpc["method"] == "tools/call":
                params = rpc["params"]
                value = respond(params["name"], params["arguments"])
            return httpx.Response(200, headers={"mcp-session-id": "offline"}, json={
                "jsonrpc": "2.0", "id": rpc["id"],
                "result": {"content": [{"type": "text", "text": json.dumps(value)}]},
            })

        return MekoHttpClient(mcp_url="https://offline.test/mcp", rest_url="https://offline.test",
                              api_key="offline", http=httpx.Client(transport=httpx.MockTransport(handler)))
    return make


def test_rule_roundtrip_with_agent_scoped_conversations(conn, replay):
    sessions = {}
    hits = []

    def respond(name, args):
        assert args["datapack_id"] == "ct-learnings"
        agent = args["agent_id"]
        if name == "conversation_create":
            sessions[agent] = f"trace-{len(sessions)}"
            return {"id": sessions[agent], "agent_id": agent, "metadata": {}}
        assert args["conversation_id"] == sessions[agent]
        if name == "conversation_add_message":
            return {"status": "accepted", "message_id": "event", "conversation_id": sessions[agent]}
        if name == "memory_add":
            assert json.loads(args["metadata"])["synthetic"]
            row = {"id": "mem-1", "memory": args["text"], "role": "user"}
            hits.append(dict(row, agent_id=agent, score=0.91, metadata={"synthetic": True}))
            return {"results": [dict(row, event="ADD", actor_id=None)]}
        assert name == "memory_search"
        return {"results": hits}

    result = run_experiment(conn, replay(respond))
    assert result["published"]["meko_ref"] == "mem-1"
    assert result["with_rule"]["r1_executed"]
    assert result["after_revoke"]["rejected"]
    assert len({sessions[a] for a in ("reviewer:maria", "intake-clean:maria", "intake-session-2")}) == 3


@pytest.mark.parametrize("rows", [[], [{}], [{"id": "a", "event": "DELETE"}],
                                  [{"id": "a"}, {"id": "b"}]])
def test_unconfirmed_write_fails_closed(replay, rows):
    with pytest.raises(MekoClientError):
        replay(lambda *_: {"results": rows}).memory_add(conversation_id="c", text="test")


def test_search_aliases_preserve_exact_text_and_legacy_fields(replay):
    rows = [{"id": "a", "memory": "  exact\n", "score": 0.9},
            {"memory_id": "b", "text": "original", "memory": "other"}]
    hits = replay(lambda *_: {"results": rows}).memory_search(conversation_id="c", query="test")["results"]
    assert hits == [dict(rows[0], memory_id="a", text="  exact\n"), rows[1]]


def test_discovery_has_trace_without_agent_argument(replay):
    def respond(name, args):
        if name == "conversation_create":
            return {"id": "trace"}
        assert name == "datapack_list"
        assert args == {"conversation_id": "trace"}
        return [{"datapack_id": "p", "datapack_name": "synthetic"}]

    assert replay(respond).call_tool("datapack_list", {})["result"][0]["datapack_id"] == "p"


@pytest.mark.parametrize("name", ["conversation_get", "conversation_add_message"])
def test_agent_mismatch_is_never_retried_as_owner(replay, name):
    calls = []

    def respond(tool, args):
        calls.append((tool, args["agent_id"]))
        return {"error": "agent_id_mismatch"}

    with pytest.raises(MekoClientError):
        replay(respond).call_tool(name, {"conversation_id": "c", "agent_id": "reader"})
    assert calls == [(name, "reader")]


def test_accepted_turn_waits_for_indexing_without_appending_twice(monkeypatch):
    from app.context.memory import InMemoryMeko
    from app.ops.smoke import run_spike

    class Delayed(InMemoryMeko):
        reads = 0
        writes = 0

        def conversation_add_message(self, **kwargs):
            self.writes += 1
            return dict(super().conversation_add_message(**kwargs), status="accepted")

        def conversation_get(self, **kwargs):
            self.reads += 1
            if self.reads == 1:
                return {"id": kwargs["conversation_id"], "message_count": 0, "messages": []}
            return super().conversation_get(**kwargs)

    waits = []
    monkeypatch.setattr("app.ops.smoke.time.sleep", waits.append)
    client = Delayed()
    assert run_spike(client, namespace="synthetic-offline")["ok"]
    assert (client.writes, client.reads, waits) == (1, 2, [1])


def test_inline_artifact_with_separate_reader_trace(replay):
    def respond(name, args):
        if name == "conversation_create":
            return {"id": "trace-" + args["agent_id"]}
        assert args["conversation_id"] == "trace-" + args["agent_id"]
        meta = dict(artifact_id="art", content_hash="digest", filename="ct6f29.txt",
                    content_type="text/plain", size_bytes=6, stored_in="db")
        if name == "artifact_put":
            assert args["content_base64"] == "Q1Q2RjI5"
            return meta
        assert name == "artifact_get" and args["content_hash"] == "digest"
        return dict(meta, content_base64="Q1Q2RjI5")

    client = replay(respond)
    saved = client.artifact_put_bytes(datapack_id="p", agent_id="writer", filename="ct6f29.txt", content=b"CT6F29")
    assert client.artifact_get_bytes(datapack_id="p", agent_id="reader",
                                     content_hash=saved["content_hash"]) == (b"CT6F29", "digest")


def test_budget_counts_automatic_trace_once_per_actor_and_pack(replay):
    from eval.suite import _CountingMeko

    def respond(name, args):
        if name == "conversation_create":
            return {"id": "parent"}
        assert args["conversation_id"] == "parent"
        return {"results": []}

    client = _CountingMeko(replay(respond))
    for _ in range(2):
        client.memory_search(datapack_id="ct-payer", agent_id="reader", query="synthetic")
    assert len(client.calls) == 3
    assert sum(c["tool"] == "conversation_create" for c in client.calls) == 1
