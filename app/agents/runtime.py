"""Run one agent step: broker manifest, offline or live model, then a locked publish."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

import psycopg

from app.agents.registry import build_request
from app.context.broker import AccessBroker
from app.context.packs import Actor, packs_for
from app.core.audit import write_audit
from app.core.cases import get_case
from app.core.hashutil import canonical_json
from app.core.errors import CitationError
from app.core.publish import publish_draft
from app import SYNTHETIC_NOTICE


def run_agent_step(
    conn: psycopg.Connection,
    *,
    broker: AccessBroker,
    llm,
    case_id,
    run_id,
    agent: str,
    logical_id: str,
    action_state: str,
    attempt_key: str,
    fact_keys: list[str],
    artifact_logical_ids: list[str],
    at: datetime,
    input_relation: str = "supplied",
    actor_subject: str | None = None,
) -> dict | None:
    case = get_case(conn, case_id)
    actor = Actor(
        role=agent,
        subject=actor_subject or f"agent:{agent}",
        assigned_case_ids=frozenset({str(case_id)}),
    )
    created = broker.begin_turn(actor, run_id, logical_id)
    manifest = broker.build_manifest(
        actor,
        conversation_id=created["conversation_id"],
        case_id=case_id,
        run_id=run_id,
        fact_keys=fact_keys,
        artifact_logical_ids=artifact_logical_ids,
    )
    supplied = {fact["fact_key"] for fact in manifest["facts"]}
    if fact_keys and not supplied and not manifest["artifacts"]:
        with conn.transaction():
            write_audit(
                conn,
                actor=f"{agent}:{actor.subject}",
                action="intake_blocked" if agent == "intake" else "agent_blocked",
                outcome="no_artifact",
                refs={"case_id": str(case_id), "fact_key": fact_keys[0], "reason": "fact_not_usable"},
                at=at,
            )
        return None
    request = build_request(agent, manifest, logical_id)
    response = llm.complete(request)
    rejected = [citation for citation in response.citations if citation not in set(manifest["source_refs"])]
    if rejected:
        raise CitationError("citation is not in the input manifest")
    content = {
        "prose": response.prose,
        "fields": response.fields,
        "citations": list(response.citations),
        "notice": SYNTHETIC_NOTICE,
    }
    fact_ids = [UUID(fact["fact_id"]) for fact in manifest["facts"]]
    input_artifacts = [
        (UUID(artifact["artifact_id"]), input_relation) for artifact in manifest["artifacts"]
    ]
    published = publish_draft(
        conn,
        case_id=case_id,
        run_id=run_id,
        agent=agent,
        attempt_key=attempt_key,
        expected_revision=int(case["revision"]),
        logical_id=logical_id,
        action_state=action_state,
        content=content,
        manifest=manifest,
        model=response.model,
        prompt_hash=request.prompt_hash,
        created_at=at,
        fact_ids=fact_ids,
        input_artifacts=input_artifacts,
        conversation_id=None,
        trace_ref=None,
    )
    trace_publication(conn, broker=broker, actor=actor, created=created, run_id=run_id,
                      logical_id=logical_id, content=content, published=published, manifest=manifest)
    return published


def trace_publication(conn, *, broker, actor, created, run_id, logical_id, content, published, manifest, previous=None):
    """Verify the canonical bytes before linking the decision to its agent turn."""
    stored = broker.meko.artifact_put_bytes(
        datapack_id=packs_for(actor.role)[0],
        conversation_id=created["conversation_id"],
        filename=f"{run_id}-{logical_id}.json",
        content=canonical_json(content),
        content_type="application/json",
        agent_id=actor.subject,
    )
    if stored.get("content_hash") != published["content_hash"]:
        raise RuntimeError("Meko artifact hash mismatch")
    # Only share labels already in the role-scoped manifest. Never forward raw facts.
    summary = f"Original draft. State {published['action_state']}."
    if previous is not None:
        summary = (f"Revised after a source correction. Replaces {published['logical_id']}-v{previous}. "
                   f"Disposition {content['diff']['review_status']['after']}.")
    if packs_for(actor.role)[0] == "ct-clinical":
        inputs = [f["fact_key"] for f in manifest.get("facts", [])]
        inputs += [a["logical_id"] for a in manifest.get("artifacts", [])]
        changes = manifest.get("substitutions", {})
        for label, values in (("Inputs", inputs), ("Removed facts", changes.get("removed_facts")),
                              ("Replaced inputs", changes.get("replaced_artifacts"))):
            if values:
                summary += f" {label} {', '.join(values)}."
    evidence = {"summary": summary, "sha256": published["content_hash"], "version": published["version"]}
    _record_turn(
        conn,
        evidence=evidence,
        broker=broker,
        created=created,
        actor=actor,
        run_id=run_id,
        logical_id=logical_id,
        prose=content["prose"],
        decision_id=published["decision_id"],
    )


def _record_turn(conn, *, broker, created, actor, run_id, logical_id, prose: str, decision_id, evidence) -> None:
    """Portal conversations only list threads that received conversation_add_message."""
    pack = packs_for(actor.role)[0]
    try:
        recorded = broker.record_agent_turn(
            created=created,
            actor=actor,
            pack=pack,
            run_id=run_id,
            logical_id=logical_id,
            prose=prose,
            evidence=evidence,
        )
    except Exception:
        with conn.transaction():
            write_audit(
                conn,
                actor=f"{actor.normalized_role()}:{actor.subject}",
                action="conversation_record_failed",
                outcome="degraded",
                refs={"run_id": str(run_id), "logical_id": logical_id, "reason": "meko_turn"},
            )
        raise
    with conn.transaction():
        conn.execute(
            """
            UPDATE decisions
            SET conversation_id = %s, trace_ref = %s
            WHERE id = %s
            """,
            (recorded["conversation_id"], recorded["trace_ref"], decision_id),
        )
