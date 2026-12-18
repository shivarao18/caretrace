"""Doctor redaction, offline spike, mocked HTTP spike, health, and metric guards."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import SYNTHETIC_NOTICE
from app.__main__ import main
from app.api.app import create_app
from app.config import Settings
from app.context.http import MekoHttpClient
from app.context.memory import InMemoryMeko
from app.ops.doctor import run_doctor
from app.ops.smoke import run_spike
from app.ui import render_notice
from eval.metrics import coverage, precision, stale_exposure


def test_doctor_redacts_secrets_and_accepts_postgres(db_url, monkeypatch):
    monkeypatch.delenv("MEKO_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    settings = Settings(
        database_url=db_url,
        meko_api_key="mko_tkn_SUPERSECRET",
        openai_api_key="sk-SUPERSECRET",
        allowed_packs="ct-clinical,ct-payer,ct-learnings",
        demo_timezone="America/New_York",
        caretrace_llm="offline",
    )
    code, text = run_doctor(
        settings,
        probe=lambda _settings: {
            "configured": True,
            "connectivity": "health_200",
            "quota": "skipped",
        },
    )
    assert code == 0
    assert SYNTHETIC_NOTICE in text
    assert "migrations: 0001_ledger.sql" in text
    assert "mko_tkn_SUPERSECRET" not in text
    assert "sk-SUPERSECRET" not in text
    assert "caretrace:caretrace" not in text
    assert "postgresql://" not in text
    assert f"db={db_url.split('?')[0].rsplit('/', 1)[1]}" in text


def test_doctor_rejects_unknown_packs_and_timezones(db_url):
    bad_zone = Settings(database_url=db_url, demo_timezone="Not/AZone", meko_api_key="")
    code, text = run_doctor(
        bad_zone,
        probe=lambda _settings: {"configured": False, "connectivity": "not_configured", "quota": "unknown"},
    )
    assert code == 1
    assert "timezone: invalid" in text
    bad_packs = Settings(database_url=db_url, allowed_packs="ct-secret", meko_api_key="")
    code, text = run_doctor(
        bad_packs,
        probe=lambda _settings: {"configured": False, "connectivity": "not_configured", "quota": "unknown"},
    )
    assert code == 1
    assert "packs: invalid" in text


def test_smoke_refuses_to_call_the_network_without_a_live_key(monkeypatch):
    monkeypatch.delenv("MEKO_API_KEY", raising=False)
    assert main(["smoke"]) == 2
    assert main(["smoke", "--live"]) == 2


def test_offline_spike_round_trip():
    report = run_spike(InMemoryMeko(), namespace="caretrace-smoke-offline01")
    assert report["ok"] is True
    assert report["notice"] == SYNTHETIC_NOTICE
    assert report["artifact"]["sha256_match"] is True
    assert report["trace"]["trace_ref"].startswith("meko-session:")
    assert "patient" not in report["namespace"]


def test_http_client_spike_uses_the_same_protocol():
    double = InMemoryMeko()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "uploads.test":
            double.accept_upload(request.url.path.strip("/"), request.content)
            return httpx.Response(200, content=b"stored")
        body = json.loads(request.content.decode("utf-8") or "{}")
        method = body.get("method")
        if method == "initialize":
            return httpx.Response(
                200,
                json={"jsonrpc": "2.0", "id": body.get("id"), "result": {"protocolVersion": "2025-03-26"}},
                headers={"mcp-session-id": "sess-test"},
            )
        if method == "notifications/initialized":
            return httpx.Response(202, content=b"")
        name = body["params"]["name"]
        arguments = body["params"]["arguments"]
        if name in {"artifact_put", "artifact_get", "memory_search", "memory_add",
                    "knowledgebase_search", "conversation_add_message"}:
            assert arguments["conversation_id"] in double.conversations
        if "metadata" in arguments:
            assert isinstance(json.loads(arguments["metadata"]), dict)
        result = getattr(double, name)(**arguments)
        if name == "conversation_create":
            result = {"id": result["conversation_id"]}
        payload = {
            "jsonrpc": "2.0",
            "id": body["id"],
            "result": {"content": [{"type": "text", "text": json.dumps(result)}]},
        }
        return httpx.Response(200, json=payload)

    client = MekoHttpClient(
        mcp_url="https://mcp.test/mcp",
        rest_url="https://api.test/api/v1",
        api_key="mko_tkn_TESTKEY",
        http=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    report = run_spike(client, namespace="caretrace-smoke-http0001")
    client.close()
    assert report["ok"] is True
    assert "mko_tkn_TESTKEY" not in json.dumps(report)
    assert any(call["tool"] == "artifact_put" for call in double.calls)
    assert any(call["tool"] == "memory_add" for call in double.calls)


def test_health_and_notice():
    client = TestClient(create_app())
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["notice"] == SYNTHETIC_NOTICE
    assert response.json()["pass"] == "2"
    assert SYNTHETIC_NOTICE in render_notice()


def test_metrics_treat_an_empty_denominator_as_missing():
    assert precision(0, 0) is None
    assert coverage(0, 0) is None
    assert stale_exposure(0, 0) is None
    assert precision(4, 4) == 1
    assert coverage(3, 4) == 0.75
    assert stale_exposure(1, 4) == 0.25
