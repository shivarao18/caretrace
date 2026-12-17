"""Draft publication under the case revision lock."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from app.core.cases import bump_revision, lock_case, new_id
from app.core.errors import StaleRevision
from app.core.graph import record_edge
from app.core.hashutil import content_hash
from app import SYNTHETIC_NOTICE


def publish_draft(
    conn: psycopg.Connection,
    *,
    case_id,
    run_id,
    agent: str,
    attempt_key: str,
    expected_revision: int,
    logical_id: str,
    action_state: str,
    content: dict[str, Any],
    manifest: dict[str, Any],
    model: str,
    prompt_hash: str,
    created_at: datetime,
    fact_ids: list | None = None,
    input_artifacts: list[tuple[Any, str]] | None = None,
    predecessor_id=None,
    review_state: str = "recorded",
    version: int | None = None,
    conversation_id: str | None = None,
    trace_ref: str | None = None,
) -> dict[str, Any]:
    """Insert one immutable decision and artifact. A revision mismatch aborts the write."""
    body = dict(content)
    body.setdefault("notice", SYNTHETIC_NOTICE)
    digest = content_hash(body)
    with conn.transaction():
        case = lock_case(conn, case_id)
        if int(case["revision"]) != int(expected_revision):
            raise StaleRevision(int(expected_revision), int(case["revision"]))
        if version is None:
            current = conn.execute(
                """
                SELECT COALESCE(MAX(version), 0) AS version
                FROM artifacts
                WHERE case_id = %s AND logical_id = %s
                """,
                (case_id, logical_id),
            ).fetchone()
            version = int(current["version"]) + 1
        decision_id = new_id()
        artifact_id = new_id()
        conn.execute(
            """
            INSERT INTO decisions (
                id, case_id, run_id, agent, input_manifest, model, prompt_hash,
                conversation_id, trace_ref, created_at, attempt_key, case_revision
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                decision_id,
                case_id,
                run_id,
                agent,
                Jsonb(manifest),
                model,
                prompt_hash,
                conversation_id,
                trace_ref,
                created_at,
                attempt_key,
                expected_revision,
            ),
        )
        conn.execute(
            """
            INSERT INTO artifacts (
                id, case_id, logical_id, version, decision_id, content_hash,
                predecessor_id, action_state, content_json, frozen, review_state
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, FALSE, %s)
            """,
            (
                artifact_id,
                case_id,
                logical_id,
                version,
                decision_id,
                digest,
                predecessor_id,
                action_state,
                Jsonb(body),
                review_state,
            ),
        )
        for fact_id in fact_ids or []:
            record_edge(
                conn,
                case_id=case_id,
                run_id=run_id,
                parent_type="fact",
                parent_id=fact_id,
                child_type="decision",
                child_id=decision_id,
                relation="cited",
            )
            record_edge(
                conn,
                case_id=case_id,
                run_id=run_id,
                parent_type="fact",
                parent_id=fact_id,
                child_type="decision",
                child_id=decision_id,
                relation="supplied",
            )
            source = conn.execute(
                "SELECT source_id FROM fact_versions WHERE id = %s",
                (fact_id,),
            ).fetchone()
            if source:
                record_edge(
                    conn,
                    case_id=case_id,
                    run_id=run_id,
                    parent_type="source",
                    parent_id=source["source_id"],
                    child_type="decision",
                    child_id=decision_id,
                    relation="supplied",
                )
        for artifact_parent, relation in input_artifacts or []:
            record_edge(
                conn,
                case_id=case_id,
                run_id=run_id,
                parent_type="artifact",
                parent_id=artifact_parent,
                child_type="decision",
                child_id=decision_id,
                relation=relation,
            )
        record_edge(
            conn,
            case_id=case_id,
            run_id=run_id,
            parent_type="decision",
            parent_id=decision_id,
            child_type="artifact",
            child_id=artifact_id,
            relation="produced",
        )
        revision = bump_revision(conn, case_id)
    return {
        "decision_id": decision_id,
        "artifact_id": artifact_id,
        "logical_id": logical_id,
        "version": version,
        "content_hash": digest,
        "revision": revision,
        "action_state": action_state,
    }
