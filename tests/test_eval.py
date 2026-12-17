"""Offline suite and the free-tier budget guard."""

from __future__ import annotations

from pathlib import Path

import pytest

from eval.budget import USABLE, budget_allows, estimate_final_suite
from eval.run import main
from eval.suite import execute


def test_budget_blocks_before_any_arm(conn, tmp_path):
    assert estimate_final_suite() <= USABLE
    assert budget_allows(USABLE)
    assert budget_allows(801) is False
    result = execute(conn, tmp_path, offline=True, estimate=801)
    assert result["blocked"] is True
    text = Path(result["summary"]).read_text(encoding="utf-8")
    assert "801" in text
    assert "No arm was started" in text
    csv_text = Path(result["csv"]).read_text(encoding="utf-8")
    assert "arm,fixture,metric" in csv_text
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
    assert "Measured tokens: 0" in summary
    assert "Estimated tokens:" in summary
    csv_text = Path(result["csv"]).read_text(encoding="utf-8")
    assert "H1" in csv_text
    assert "stale_exposure" in csv_text


def test_cli_refuses_live_spend(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://caretrace:caretrace@127.0.0.1:5432/caretrace_test")
    assert main(["--suite", "final", "--live"]) == 2
    assert main(["--suite", "other", "--offline"]) == 2
