"""Suite, live wiring, and the free-tier Meko budget guard."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agents.llm import OfflineLLM, build_llm
from app.context.memory import InMemoryMeko, build_meko
from eval.budget import USABLE, budget_allows, estimate_final_suite
from eval.run import main
from eval.suite import _factories, execute


def test_budget_blocks_before_any_arm(conn, tmp_path):
    assert estimate_final_suite() <= USABLE
    assert budget_allows(USABLE)
    assert budget_allows(801) is False
    result = execute(conn, tmp_path, offline=True, estimate=801)
    assert result["blocked"] is True
    assert result["mode"] == "offline"
    text = Path(result["summary"]).read_text(encoding="utf-8")
    assert "Mode: offline." in text
    assert "801" in text
    assert "No arm was started" in text
    csv_text = Path(result["csv"]).read_text(encoding="utf-8")
    assert "arm,fixture,metric" in csv_text
    assert ",offline," in csv_text
    assert conn.execute("SELECT COUNT(*) AS n FROM cases").fetchone()["n"] == 0


def test_live_preflight_blocks_before_factories(conn, tmp_path):
    def factory():
        raise AssertionError("factory called")

    result = execute(
        conn,
        tmp_path,
        offline=False,
        estimate=801,
        llm_factory=factory,
        meko_factory=factory,
    )
    assert result["blocked"] is True
    assert result["mode"] == "live"
    assert result["meko_calls"] == 0
    assert result["llm_calls"] == 0
    text = Path(result["summary"]).read_text(encoding="utf-8")
    assert "Mode: live." in text
    assert "No arm was started" in text
    csv_text = Path(result["csv"]).read_text(encoding="utf-8")
    assert ",live," in csv_text
    assert conn.execute("SELECT COUNT(*) AS n FROM cases").fetchone()["n"] == 0


def test_offline_final_suite_writes_exact_denominators(conn, tmp_path):
    result = execute(conn, tmp_path, offline=True)
    assert result["blocked"] is False
    assert result["tokens_measured"] == 0
    assert result["tokens_estimated"] == result["llm_calls"] * 500
    rows = result["rows"]
    by_key = {(row["arm"], row["fixture"], row["metric"]): row for row in rows}
    assert by_key[("C", "D4", "dependency_coverage")]["numerator"] == 4
    assert by_key[("C", "D4", "dependency_coverage")]["denominator"] == 4
    assert by_key[("C", "D4", "recall_opened")]["numerator"] == 1
    assert by_key[("I", "D4", "handoff_present")]["numerator"] == 0
    assert by_key[("A", "D4", "handoff_present")]["numerator"] == 1
    assert by_key[("C", "D4", "active_output_clean")]["numerator"] == 1
    assert by_key[("A", "D4", "active_output_clean")]["numerator"] == 0
    assert by_key[("B", "D1", "current_draft_matches")]["numerator"] == 0
    assert by_key[("C", "D1", "current_draft_matches")]["numerator"] == 1
    assert by_key[("B", "D3", "conflict_preserved")]["numerator"] == 0
    assert by_key[("C", "D3", "conflict_preserved")]["numerator"] == 1
    assert by_key[("C", "H1", "explicit_correction")]["held_out"] == "yes"
    assert by_key[("B", "H1", "explicit_correction")]["numerator"] == 1
    assert by_key[("C", "H2", "unit_review_preserved")]["numerator"] == 1
    assert by_key[("B", "H2", "unit_review_preserved")]["numerator"] == 0
    assert by_key[("B", "H3", "conflict_preserved")]["numerator"] == 0
    assert by_key[("C", "H4", "identity_separated")]["numerator"] == 1
    assert by_key[("C", "D6", "note_denied")]["numerator"] == 1
    assert by_key[("C", "D6", "eligibility_allowlist")]["numerator"] == 1
    assert by_key[("C", "D8", "d_with_rule")]["numerator"] == 1
    assert by_key[("C", "D8", "e_with_rule")]["numerator"] == 1
    assert by_key[("C", "D8", "revoked_rejected")]["numerator"] == 1
    assert by_key[("I", "D8", "without_rule")]["numerator"] == 1
    assert by_key[("control", "D4", "null_replay_variation")]["numerator"] == 0
    assert by_key[("control", "D4", "stale_exposure")]["numerator"] == 0
    assert by_key[("control", "D4", "stale_exposure")]["denominator"] == 8
    summary = Path(result["summary"]).read_text(encoding="utf-8")
    assert "## Held-out H1–H4" in summary
    assert "Mode: offline." in summary
    assert "Measured tokens: 0" in summary
    assert "Estimated tokens:" in summary
    assert f"Measured LLM calls: {result['llm_calls']}." in summary
    assert f"Measured Meko calls: {result['meko_calls']}." in summary
    csv_text = Path(result["csv"]).read_text(encoding="utf-8")
    assert "H1" in csv_text
    assert "stale_exposure" in csv_text
    assert ",offline," in csv_text


def test_live_execute_uses_injected_adapters(conn, tmp_path):
    created = {"llm": 0, "meko": []}

    def llm_factory():
        created["llm"] += 1
        return OfflineLLM()

    def meko_factory():
        client = InMemoryMeko()
        created["meko"].append(client)
        return client

    result = execute(
        conn,
        tmp_path,
        offline=False,
        llm_factory=llm_factory,
        meko_factory=meko_factory,
    )
    assert result["blocked"] is False
    assert result["mode"] == "live"
    assert created["llm"] == 4
    assert len(created["meko"]) == 4
    assert result["llm_calls"] > 0
    assert result["meko_calls"] > 0
    by_key = {(row["arm"], row["fixture"], row["metric"]): row for row in result["rows"]}
    assert by_key[("C", "D4", "dependency_coverage")]["numerator"] == 4
    assert by_key[("I", "D4", "handoff_present")]["numerator"] == 0
    assert {"I", "A", "B", "C"} <= {row["arm"] for row in result["rows"]}
    tools = [call["tool"] for client in created["meko"] for call in client.calls]
    assert "conversation_add_message" in tools
    sessions = [
        conversation.get("session_id")
        for client in created["meko"]
        for conversation in client.conversations.values()
    ]
    assert sessions
    assert len(sessions) == len(set(sessions))
    summary = Path(result["summary"]).read_text(encoding="utf-8")
    assert "Mode: live." in summary
    assert f"Measured LLM calls: {result['llm_calls']}." in summary
    assert f"Measured Meko calls: {result['meko_calls']}." in summary
    csv_text = Path(result["csv"]).read_text(encoding="utf-8")
    assert f",live,{result['llm_calls']},{result['meko_calls']}" in csv_text


def test_offline_factories_stay_on_the_doubles():
    def boom():
        raise AssertionError("injected factory called")

    llm_factory, meko_factory = _factories(True, boom, boom)
    assert isinstance(llm_factory(), OfflineLLM)
    assert isinstance(meko_factory(), InMemoryMeko)


def test_live_missing_credentials_fails_before_any_arm(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("DATABASE_URL", "postgresql://caretrace:caretrace@127.0.0.1:5432/caretrace_test")
    monkeypatch.setenv("MEKO_API_KEY", "")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("CARETRACE_LLM", "openai")
    opened = {"yes": False}

    def connect(_url):
        opened["yes"] = True
        raise AssertionError("database opened")

    monkeypatch.setattr("eval.run.connect", connect)
    monkeypatch.setattr(
        "eval.run.execute",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("execute called")),
    )
    code = main(["--suite", "final", "--live", "--output", str(tmp_path)])
    assert code == 2
    assert opened["yes"] is False
    message = capsys.readouterr().out
    assert "DATABASE_URL" not in message
    assert "MEKO_API_KEY" in message
    assert "OPENAI_API_KEY" in message
    assert "No Meko or OpenAI call was made." in message
    assert not (tmp_path / "final.csv").exists()


def test_live_cli_starts_when_credentials_are_present(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("DATABASE_URL", "postgresql://example/caretrace_test")
    monkeypatch.setenv("MEKO_API_KEY", "test-meko")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("CARETRACE_LLM", "offline")

    class Conn:
        def close(self):
            return None

    monkeypatch.setattr("eval.run.connect", lambda url: Conn())
    seen = {}

    def fake_execute(conn, output, offline=True, **kwargs):
        seen["offline"] = offline
        return {
            "run_id": "abc123",
            "rows": [{"arm": "C"}],
            "csv": str(Path(output) / "final.csv"),
            "summary": str(Path(output) / "final-summary.md"),
            "blocked": False,
        }

    monkeypatch.setattr("eval.run.execute", fake_execute)
    code = main(["--suite", "final", "--live", "--output", str(tmp_path)])
    assert code == 0
    assert seen["offline"] is False
    assert "live suite abc123" in capsys.readouterr().out


def test_build_adapters_refuse_missing_live_keys(monkeypatch):
    monkeypatch.setenv("CARETRACE_LLM", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("MEKO_API_KEY", "")
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        build_llm()
    with pytest.raises(RuntimeError, match="MEKO_API_KEY"):
        build_meko()


def test_cli_rejects_unknown_suite():
    assert main(["--suite", "other", "--offline"]) == 2
    assert main(["--suite", "final", "--live", "--offline"]) == 2
