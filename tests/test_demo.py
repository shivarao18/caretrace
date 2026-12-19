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


def test_revised_drafts_have_distinct_verified_turns(conn, fixtures_dir):
    from app.context.memory import InMemoryMeko
    from app.context.packs import packs_for
    from app.core.hashutil import canonical_json
    from app.core.recovery import run_recovery
    from app.agents.llm import OfflineLLM

    meko = InMemoryMeko()
    demo = prepare_fresh(conn, fixtures_root=fixtures_dir, meko=meko, pause_for_review=True)
    run_recovery(conn, OfflineLLM(), recall_id=demo["recall_id"], meko=meko)
    rows = conn.execute("""
        SELECT a.*, d.agent, d.conversation_id, d.trace_ref, prev.conversation_id AS original
        FROM artifacts a JOIN decisions d ON d.id=a.decision_id
        JOIN artifacts p ON p.id=a.predecessor_id JOIN decisions prev ON prev.id=p.decision_id
        WHERE a.case_id=%s AND a.version=2
    """, (demo["case_id"],)).fetchall()
    assert len(rows) == len({r["conversation_id"] for r in rows}) == 4
    for row in rows:
        cid = row["conversation_id"]
        assert cid and cid != row["original"] and row["trace_ref"]
        turn = meko.conversations[cid]
        pack = packs_for(row["agent"])[0]
        assert turn["agent_id"] == "agent:" + row["agent"]
        assert turn["datapack_id"] == pack
        assert [m["output"] for m in turn["messages"]] == [row["content_json"]["prose"]]
        assert meko.artifacts[pack, row["content_hash"]]["content"] == canonical_json(row["content_json"])
    count = len(meko.calls)
    assert run_recovery(conn, OfflineLLM(), recall_id=demo["recall_id"], meko=meko) is None
    assert len(meko.calls) == count


def test_revision_hash_mismatch_cannot_record_a_successful_turn(conn, fixtures_dir):
    import pytest
    from app.context.memory import InMemoryMeko
    from app.core.recovery import run_recovery
    from app.agents.llm import OfflineLLM

    class BadHash(InMemoryMeko):
        def artifact_put_bytes(self, **kwargs):
            result = super().artifact_put_bytes(**kwargs)
            if kwargs["filename"].endswith("-v2.json"):
                result["content_hash"] = "corrupt"
            return result

    meko = BadHash()
    demo = prepare_fresh(conn, fixtures_root=fixtures_dir, meko=meko, pause_for_review=True)
    before = len(meko.calls)
    with pytest.raises(RuntimeError, match="hash mismatch"):
        run_recovery(conn, OfflineLLM(), recall_id=demo["recall_id"], meko=meko)
    conn.rollback()
    assert not any(c["tool"] == "conversation_add_message" for c in meko.calls[before:])
    assert not conn.execute("SELECT id FROM artifacts WHERE case_id=%s AND version=2",
                            (demo["case_id"],)).fetchone()
