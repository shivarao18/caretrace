"""Recovery worker. Rebuilds affected drafts in dependency order from saved manifests."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from app import SYNTHETIC_NOTICE
from app.agents.registry import build_request
from app.agents.runtime import trace_publication
from app.context.broker import AccessBroker
from app.context.packs import Actor
from app.core.audit import write_audit
from app.core.evidence import clinical_summary, publish_summary
from app.core.errors import CitationError, StaleRevision, TransientLLMError
from app.core.facts import current_by_key
from app.core.graph import artifact_order, impact
from app.core.publish import publish_draft

ORIGINAL_REVIEW = {
    "draft": "stale",
    "approved": "approval_suspended",
    "queued": "paused",
    "delivered": "delivered_pending_follow_up",
    "completed": "escalated",
}
DISPOSITION = {
    "draft": "revision_proposed",
    "approved": "approval_suspended",
    "queued": "dispatch_paused",
    "delivered": "follow_up_open",
    "completed": "escalated",
}
OWNER = {
    "delivered": "reviewer",
    "completed": "reviewer",
}
NEW_REVIEW = {
    "draft": "proposed",
    "approved": "needs_approval",
    "queued": "paused",
    "delivered": "suggested_correction",
    "completed": "suggested_correction",
}
MAX_ATTEMPTS = 3


def run_recovery(conn: psycopg.Connection, llm, *, recall_id=None, meko=None) -> dict[str, Any] | None:
    with conn.transaction():
        job = _lease(conn, recall_id)
        if job is None:
            return None
        recall = conn.execute("SELECT * FROM recalls WHERE id = %s", (job["recall_id"],)).fetchone()
        payload = job["payload"]
        origin_ids = [UUID(value) for value in payload["origin_fact_ids"]]
        cycle = False
        collected: list[dict[str, Any]] = []
        seen = set()
        for fact_id in origin_ids:
            found = impact(conn, case_id=recall["case_id"], run_id=recall["run_id"], fact_id=fact_id)
            cycle = cycle or found.cycle
            for artifact in found.artifacts:
                if artifact["id"] not in seen:
                    seen.add(artifact["id"])
                    collected.append(artifact)
        if cycle:
            _stop_for_cycle(conn, recall, job)
            return {"status": "needs_review", "cycle": True, "order": [], "recall_id": recall["id"]}
        ordered, parents, topo_cycle = artifact_order(
            conn,
            case_id=recall["case_id"],
            run_id=recall["run_id"],
            artifacts=collected,
        )
        if topo_cycle:
            _stop_for_cycle(conn, recall, job)
            return {"status": "needs_review", "cycle": True, "order": [], "recall_id": recall["id"]}
        plan = [
            {
                "artifact_id": artifact["id"],
                "logical_id": artifact["logical_id"],
                "action_state": artifact["action_state"],
                "version": artifact["version"],
                "decision_id": artifact["decision_id"],
                "content_json": artifact["content_json"],
            }
            for artifact in ordered
        ]
        # Exclusion requires positive evidence, not an absent search result.
        unaffected = None
        if meko is not None and not any(row["logical_id"] == "A5" for row in collected):
            unaffected = _independent_eligibility(conn, recall)
        parent_map = {key: sorted(value) for key, value in parents.items()}
        expected_revision = int(payload["case_revision"])
        completed = set(payload.get("completed") or [])
        job_id = job["id"]
        attempts = int(job["attempts"])
    blocked: set[str] = set()
    order: list[str] = []
    for step in plan:
        logical_id = step["logical_id"]
        if logical_id in completed:
            order.append(logical_id)
            continue
        if any(parent in blocked for parent in parent_map.get(logical_id, [])):
            _set_disposition(conn, recall["id"], step["artifact_id"], "blocked_parent", None)
            blocked.add(logical_id)
            continue
        decision = conn.execute(
            "SELECT * FROM decisions WHERE id = %s",
            (step["decision_id"],),
        ).fetchone()
        manifest = rebuild_manifest(conn, decision, recall["case_id"])
        manifest["case_revision"] = expected_revision
        request = build_request(decision["agent"], manifest, logical_id)
        try:
            response = llm.complete(request)
            validate_citations(response.citations, manifest["source_refs"])
        except TransientLLMError:
            result = _retry_or_hold(conn, job_id, attempts, payload, completed, recall["id"])
            conn.commit()
            return result
        except CitationError:
            _set_disposition(conn, recall["id"], step["artifact_id"], "citation_rejected", None)
            blocked.add(logical_id)
            continue
        try:
            expected_revision = _store_revision(
                conn,
                recall=recall,
                step=step,
                meko=meko,
                decision=decision,
                manifest=manifest,
                response=response,
                expected_revision=expected_revision,
            )
        except StaleRevision:
            _set_disposition(conn, recall["id"], step["artifact_id"], "stale_hold", None)
            blocked.add(logical_id)
            with conn.transaction():
                conn.execute(
                    "UPDATE jobs SET state = 'held', lease_until = NULL WHERE id = %s",
                    (job_id,),
                )
            conn.commit()
            return {
                "status": "stale_hold",
                "cycle": False,
                "order": order,
                "recall_id": recall["id"],
            }
        # Each successful publication advances the case clock. A retry must resume
        # from our last successful write, never adopt an unrelated later revision.
        payload["case_revision"] = expected_revision
        completed.add(logical_id)
        order.append(logical_id)
        _remember_progress(conn, job_id, payload, completed)
    with conn.transaction():
        conn.execute(
            """
            UPDATE jobs
            SET state = 'succeeded', lease_until = NULL, payload = %s
            WHERE id = %s
            """,
            (Jsonb({**payload, "completed": sorted(completed)}), job_id),
        )
        conn.execute(
            "UPDATE recalls SET state = 'awaiting_review' WHERE id = %s AND state = 'open'",
            (recall["id"],),
        )
    verified = unaffected is not None and unaffected == _independent_eligibility(conn, recall)
    if verified:
        write_audit(conn, actor="worker:recovery", action="a5_verified", outcome="unchanged",
                    refs={"recall_id": recall["id"], "run_id": recall["run_id"], "version": unaffected["version"]})
    conn.commit()
    if verified:
        _publish_exclusion(conn, meko, recall, unaffected["version"])
        publish_summary(conn, meko, clinical_summary(conn, recall))
        conn.commit()
    return {"status": "rebuilt", "cycle": False, "order": order, "recall_id": recall["id"]}


def _independent_eligibility(conn, recall):
    return conn.execute("""
        SELECT a.id, a.version, a.content_hash
        FROM artifacts a JOIN decisions d ON d.id=a.decision_id
        WHERE a.case_id=%s AND d.run_id=%s AND a.logical_id='A5'
          AND d.agent='prior_authorization'
        ORDER BY a.version DESC LIMIT 1
    """, (recall["case_id"], recall["run_id"])).fetchone()


def _publish_exclusion(conn, meko, recall, version):
    # Never copy payer fields, content, hashes or storage references to clinical.
    run = str(recall["run_id"])
    seed = f"{run}:exclusion:{recall['id']}:A5"
    args = dict(datapack_id="ct-clinical", agent_id="caretrace:recovery")
    proof = {"application": "CareTrace", "synthetic": True, "logical_id": "A5",
             "event": "unchanged", "version": version, "in_impact_set": False,
             "same_artifact": True, "hash_unchanged": True}
    try:
        turn = meko.conversation_create(**args, run_id=run, session_id=seed, metadata=proof,
                                        title=f"CareTrace v6 | A5 unchanged | {run[:8]}")
        meko.conversation_add_message(
            **args, conversation_id=turn["conversation_id"], seed=seed, metadata=proof,
            input=f"CareTrace synthetic run {run}. Why was A5 unchanged after correction?",
            output=(f"A5-v{version} was outside the correction dependency graph. "
                    "The independent eligibility output had the same ID, version and SHA-256 "
                    "before and after recovery. This check establishes no change, not clinical validity."))
    except Exception:
        write_audit(conn, actor="worker:recovery", action="exclusion_event_unavailable",
                    outcome="degraded", refs={"run_id": run, "logical_id": "A5"})
        conn.commit()


def rebuild_manifest(conn: psycopg.Connection, decision: dict[str, Any], case_id) -> dict[str, Any]:
    original = decision["input_manifest"] or {}
    facts = []
    removed = []
    for fact in original.get("facts") or []:
        rows = [
            row
            for row in current_by_key(conn, case_id, fact["fact_key"])
            if row["state"] in ("active", "unresolved") and not row["suppressed"]
        ]
        if not rows:
            removed.append(fact["fact_key"])
            continue
        for row in rows:
            facts.append(_public_fact(conn, row))
    artifacts = []
    replaced = []
    for artifact in original.get("artifacts") or []:
        latest = latest_artifact(conn, case_id, artifact["logical_id"])
        if latest is None:
            continue
        artifacts.append(_public_artifact(latest))
        if latest["version"] != artifact.get("version"):
            replaced.append(artifact["logical_id"])
    source_refs: list[str] = []
    for fact in facts:
        ref = fact.get("source_ref")
        if ref and ref not in source_refs:
            source_refs.append(ref)
    learnings = [
        item for item in (original.get("learnings") or [])
        if item.get("status") == "active" and conn.execute(
            "SELECT 1 FROM rules WHERE rule_key=%s AND version=%s AND status='active' AND meko_ref IS NOT NULL",
            (item["rule_key"], item["version"]),
        ).fetchone()
    ]
    return {
        "facts": facts,
        "artifacts": artifacts,
        "source_refs": source_refs,
        "packs": list(original.get("packs") or []),
        "learnings": learnings,
        "substitutions": {"removed_facts": removed, "replaced_artifacts": replaced},
        "decoding": original.get("decoding") or {"temperature": 0, "top_p": 1},
    }


def latest_artifact(conn: psycopg.Connection, case_id, logical_id: str) -> dict[str, Any] | None:
    return conn.execute(
        """
        SELECT * FROM artifacts
        WHERE case_id = %s AND logical_id = %s
        ORDER BY version DESC
        LIMIT 1
        """,
        (case_id, logical_id),
    ).fetchone()


def validate_citations(citations: list[str], source_refs: list[str]) -> None:
    allowed = set(source_refs)
    rejected = [citation for citation in citations if citation not in allowed]
    if rejected:
        raise CitationError("citation is not in the input manifest")


def field_diff(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    changes = []
    for key in sorted(set(before) | set(after)):
        if before.get(key) != after.get(key):
            changes.append({"field": key, "before": before.get(key), "after": after.get(key)})
    return changes


def _store_revision(
    conn,
    *,
    recall,
    step,
    meko,
    decision,
    manifest,
    response,
    expected_revision: int,
) -> int:
    before_fields = (step["content_json"] or {}).get("fields") or {}
    before_citations = (step["content_json"] or {}).get("citations") or []
    disposition = DISPOSITION[step["action_state"]]
    diff = {
        "fields": field_diff(before_fields, response.fields),
        "source_ids": {"before": before_citations, "after": list(response.citations)},
        "review_status": {"before": step["action_state"], "after": disposition},
    }
    content = {
        "prose": response.prose,
        "fields": response.fields,
        "citations": list(response.citations),
        "notice": SYNTHETIC_NOTICE,
        "diff": diff,
    }
    fact_ids = []
    for fact in manifest["facts"]:
        rows = [
            row
            for row in current_by_key(conn, recall["case_id"], fact["fact_key"])
            if row["state"] in ("active", "unresolved") and not row["suppressed"]
        ]
        if rows:
            fact_ids.append(rows[0]["id"])
    input_artifacts = []
    for artifact in manifest["artifacts"]:
        relation = _parent_relation(conn, decision["id"], artifact["logical_id"])
        input_artifacts.append((UUID(str(artifact["artifact_id"])), relation))
    published = publish_draft(
        conn,
        case_id=recall["case_id"],
        run_id=recall["run_id"],
        agent=decision["agent"],
        attempt_key=f"{decision['attempt_key']}:replay:{step['version'] + 1}",
        expected_revision=expected_revision,
        logical_id=step["logical_id"],
        action_state="draft",
        content=content,
        manifest=manifest,
        model=response.model,
        prompt_hash=decision["prompt_hash"],
        created_at=_now(conn),
        fact_ids=fact_ids,
        input_artifacts=input_artifacts,
        predecessor_id=step["artifact_id"],
        review_state=NEW_REVIEW[step["action_state"]],
        version=step["version"] + 1,
    )
    if meko is not None:
        broker = AccessBroker(meko, conn)
        agent = decision["agent"]
        actor = Actor(role=agent, subject=f"agent:{agent}",
                      assigned_case_ids=frozenset({str(recall["case_id"])}))
        # Stable across retries, distinct from the original and every later revision.
        label = f"{step['logical_id']}-v{step['version'] + 1}"
        created = broker.begin_turn(actor, recall["run_id"], label, revised=True)
        trace_publication(conn, broker=broker, actor=actor, created=created,
                          run_id=recall["run_id"], logical_id=label,
                          content=content, published=published, manifest=manifest, previous=step["version"])
    with conn.transaction():
        conn.execute(
            "UPDATE artifacts SET review_state = %s WHERE id = %s",
            (ORIGINAL_REVIEW[step["action_state"]], step["artifact_id"]),
        )
        _set_disposition(
            conn,
            recall["id"],
            step["artifact_id"],
            disposition,
            OWNER.get(step["action_state"]),
            in_transaction=True,
        )
        if step["action_state"] == "delivered":
            write_audit(
                conn,
                actor="worker:recovery",
                action="follow_up_opened",
                outcome="follow_up_open",
                refs={
                    "case_id": str(recall["case_id"]),
                    "logical_id": step["logical_id"],
                    "reason": "delivered_output",
                },
            )
        if step["action_state"] == "completed":
            write_audit(
                conn,
                actor="worker:recovery",
                action="correction_escalated",
                outcome="escalated",
                refs={
                    "case_id": str(recall["case_id"]),
                    "logical_id": step["logical_id"],
                    "reason": "completed_output",
                },
            )
    return int(published["revision"])


def _parent_relation(conn, decision_id, logical_id: str) -> str:
    row = conn.execute(
        """
        SELECT e.relation
        FROM edges e
        JOIN artifacts a ON a.id = e.parent_id
        WHERE e.child_type = 'decision'
          AND e.child_id = %s
          AND e.parent_type = 'artifact'
          AND a.logical_id = %s
          AND e.relation IN ('supplied', 'derived')
        ORDER BY CASE e.relation WHEN 'derived' THEN 0 ELSE 1 END
        LIMIT 1
        """,
        (decision_id, logical_id),
    ).fetchone()
    return row["relation"] if row else "supplied"


def _public_fact(conn, row: dict[str, Any]) -> dict[str, Any]:
    source = conn.execute(
        "SELECT source_ref, suppressed FROM sources WHERE id = %s",
        (row["source_id"],),
    ).fetchone()
    return {
        "fact_key": row["fact_key"],
        "fact_id": str(row["id"]),
        "concept": row["concept"],
        "value": row["value_json"],
        "unit": row["unit"],
        "state": row["state"],
        "source_ref": None if source is None or source["suppressed"] else source["source_ref"],
        "suppressed": False,
    }


def _public_artifact(row: dict[str, Any]) -> dict[str, Any]:
    content = row["content_json"] or {}
    return {
        "logical_id": row["logical_id"],
        "artifact_id": str(row["id"]),
        "version": row["version"],
        "content_hash": row["content_hash"],
        "action_state": row["action_state"],
        "fields": content.get("fields") or {},
        "prose": content.get("prose") or "",
    }


def _lease(conn, recall_id):
    return conn.execute(
        """
        UPDATE jobs
        SET state = 'leased',
            attempts = attempts + 1,
            lease_until = now() + interval '5 minutes'
        WHERE id = (
            SELECT id
            FROM jobs
            WHERE state = 'queued' AND payload ? 'origin_fact_ids'
              AND (%(recall_id)s::uuid IS NULL OR recall_id = %(recall_id)s)
            ORDER BY created_at
            FOR UPDATE SKIP LOCKED
            LIMIT 1
        )
        RETURNING *
        """,
        {"recall_id": recall_id},
    ).fetchone()


def _stop_for_cycle(conn, recall, job) -> None:
    conn.execute("UPDATE recalls SET state = 'needs_review' WHERE id = %s", (recall["id"],))
    conn.execute(
        """
        UPDATE recall_items
        SET disposition = 'needs_review'
        WHERE recall_id = %s AND disposition = 'pending'
        """,
        (recall["id"],),
    )
    conn.execute(
        "UPDATE jobs SET state = 'held', lease_until = NULL WHERE id = %s",
        (job["id"],),
    )
    write_audit(
        conn,
        actor="worker:recovery",
        action="replay_stopped",
        outcome="needs_review",
        refs={"case_id": str(recall["case_id"]), "reason": "cycle"},
    )


def _set_disposition(conn, recall_id, artifact_id, disposition: str, owner: str | None, in_transaction: bool = False) -> None:
    statement = """
        UPDATE recall_items
        SET disposition = %s, owner = %s
        WHERE recall_id = %s AND artifact_id = %s
    """
    params = (disposition, owner, recall_id, artifact_id)
    if in_transaction:
        conn.execute(statement, params)
        return
    with conn.transaction():
        conn.execute(statement, params)


def _retry_or_hold(conn, job_id, attempts: int, payload: dict, completed: set[str], recall_id) -> dict[str, Any]:
    stored = {**payload, "completed": sorted(completed)}
    with conn.transaction():
        if attempts < MAX_ATTEMPTS:
            conn.execute(
                """
                UPDATE jobs
                SET state = 'queued', lease_until = NULL, payload = %s
                WHERE id = %s
                """,
                (Jsonb(stored), job_id),
            )
            status = "requeued"
        else:
            conn.execute(
                """
                UPDATE jobs
                SET state = 'held', lease_until = NULL, payload = %s
                WHERE id = %s
                """,
                (Jsonb(stored), job_id),
            )
            status = "held"
    return {"status": status, "cycle": False, "order": sorted(completed), "recall_id": recall_id, "attempts": attempts}


def _remember_progress(conn, job_id, payload: dict, completed: set[str]) -> None:
    with conn.transaction():
        conn.execute(
            "UPDATE jobs SET payload = %s WHERE id = %s",
            (Jsonb({**payload, "completed": sorted(completed)}), job_id),
        )


def _now(conn):
    return conn.execute("SELECT now() AS ts").fetchone()["ts"]
