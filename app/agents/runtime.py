"""Run one agent step: broker manifest, offline or live model, then a locked publish."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

import psycopg

from app.agents.registry import build_request
from app.context.broker import AccessBroker
from app.context.packs import Actor
from app.core.audit import write_audit
from app.core.cases import get_case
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
    manifest = broker.build_manifest(
        actor,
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
    return publish_draft(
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
        model=request.model,
        prompt_hash=request.prompt_hash,
        created_at=at,
        fact_ids=fact_ids,
        input_artifacts=input_artifacts,
        conversation_id=None,
        trace_ref=None,
    )
