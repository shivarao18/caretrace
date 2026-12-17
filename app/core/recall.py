"""Atomic invalidation. External calls happen only after this transaction commits."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from app.core.audit import write_audit
from app.core.cases import bump_revision, get_case, lock_case, new_id
from app.core.facts import citing_facts, ingest_source, parse_ts, resolve_citations, _spawn
from app.core.graph import impact


def arrive_cited_report(
    conn: psycopg.Connection,
    *,
    case_id,
    run_id,
    source_ref: str,
    reported_subject: str,
    received_at: datetime,
    kind: str,
    body_text: str,
    event_key: str,
    body_json: dict[str, Any] | None = None,
    actor: str = "system:report",
) -> dict[str, Any]:
    ingested = ingest_source(
        conn,
        case_id=case_id,
        source_ref=source_ref,
        reported_subject=reported_subject,
        received_at=received_at,
        kind=kind,
        body_text=body_text,
        facts=[],
        body_json=body_json,
        actor=actor,
    )
    case = get_case(conn, case_id)
    if reported_subject == case["patient_id"] and not ingested["suppressed"]:
        resolved = resolve_citations(
            conn,
            case_id=case_id,
            source_ref=source_ref,
            known_at=received_at,
        )
        return {
            "source_id": ingested["source_id"],
            "recall": None,
            "resolved": len(resolved),
            "created": False,
        }
    opened = open_recall(
        conn,
        case_id=case_id,
        run_id=run_id,
        event_key=event_key,
        source_ref=source_ref,
        at=received_at,
        actor=actor,
    )
    return {
        "source_id": ingested["source_id"],
        "recall": opened,
        "resolved": 0,
        "created": opened.get("created", False),
    }


def open_recall(
    conn: psycopg.Connection,
    *,
    case_id,
    run_id,
    event_key: str,
    source_ref: str,
    at: datetime,
    actor: str = "system:recall",
) -> dict[str, Any]:
    at = parse_ts(at)
    with conn.transaction():
        lock_case(conn, case_id)
        existing = conn.execute(
            "SELECT * FROM recalls WHERE event_key = %s",
            (event_key,),
        ).fetchone()
        if existing:
            return {
                "created": False,
                "recall_id": existing["id"],
                "state": existing["state"],
                "logical_ids": _logical_ids(conn, existing["id"]),
                "cycle": existing["state"] == "needs_review",
            }
        rows = citing_facts(conn, case_id, source_ref)
        if not rows:
            write_audit(
                conn,
                actor=actor,
                action="report_quarantined",
                outcome="no_recall",
                refs={
                    "case_id": str(case_id),
                    "source_ref": source_ref,
                    "event_key": event_key,
                    "reason": "identity_mismatch",
                },
                at=at,
            )
            return {"created": False, "recall_id": None, "state": None, "logical_ids": [], "cycle": False}
        origin_ids = [row["id"] for row in rows]
        spawned = []
        for row in rows:
            spawned.append(
                _spawn(
                    conn,
                    row,
                    known_from=at,
                    state="invalidated",
                    suppressed=True,
                )
            )
        artifacts: list[dict[str, Any]] = []
        seen = set()
        cycle = False
        for origin_id in origin_ids:
            found = impact(conn, case_id=case_id, run_id=run_id, fact_id=origin_id)
            cycle = cycle or found.cycle
            for artifact in found.artifacts:
                if artifact["id"] in seen:
                    continue
                seen.add(artifact["id"])
                artifacts.append(artifact)
        recall_id = new_id()
        state = "needs_review" if cycle else "open"
        conn.execute(
            """
            INSERT INTO recalls (id, trigger_version, event_key, case_id, run_id, state, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (recall_id, spawned[0]["id"], event_key, case_id, run_id, state, at),
        )
        for artifact in artifacts:
            conn.execute(
                """
                INSERT INTO recall_items (id, recall_id, artifact_id, disposition, owner)
                VALUES (%s, %s, %s, %s, NULL)
                """,
                (new_id(), recall_id, artifact["id"], "needs_review" if cycle else "pending"),
            )
            conn.execute(
                "UPDATE artifacts SET frozen = TRUE WHERE id = %s AND frozen = FALSE",
                (artifact["id"],),
            )
        revision = bump_revision(conn, case_id)
        payload = {
            "case_id": str(case_id),
            "run_id": str(run_id),
            "origin_fact_ids": [str(identifier) for identifier in origin_ids],
            "case_revision": revision,
            "event_key": event_key,
            "completed": [],
        }
        conn.execute(
            """
            INSERT INTO jobs (id, dedupe_key, attempts, lease_until, state, recall_id, payload, created_at)
            VALUES (%s, %s, 0, NULL, 'queued', %s, %s, %s)
            """,
            (new_id(), f"recover:{event_key}", recall_id, Jsonb(payload), at),
        )
        write_audit(
            conn,
            actor=actor,
            action="recall_opened",
            outcome=state,
            refs={
                "case_id": str(case_id),
                "source_ref": source_ref,
                "event_key": event_key,
                "fact_key": rows[0]["fact_key"],
                "reason": "identity_mismatch",
            },
            at=at,
        )
        return {
            "created": True,
            "recall_id": recall_id,
            "state": state,
            "logical_ids": [artifact["logical_id"] for artifact in artifacts],
            "cycle": cycle,
            "revision": revision,
        }


def public_recall(conn: psycopg.Connection, recall_id) -> dict[str, Any]:
    """Reviewer payload. Other-patient identifiers and source bodies are omitted."""
    recall = conn.execute("SELECT * FROM recalls WHERE id = %s", (recall_id,)).fetchone()
    if recall is None:
        raise KeyError(str(recall_id))
    items = conn.execute(
        """
        SELECT ri.disposition, ri.owner, a.logical_id, a.version, a.action_state, a.frozen, a.review_state
        FROM recall_items ri
        JOIN artifacts a ON a.id = ri.artifact_id
        WHERE ri.recall_id = %s
        ORDER BY a.logical_id, a.version
        """,
        (recall_id,),
    ).fetchall()
    return {
        "recall_id": str(recall["id"]),
        "state": recall["state"],
        "reason": "identity_mismatch",
        "event_key": recall["event_key"],
        "items": [
            {
                "logical_id": item["logical_id"],
                "version": item["version"],
                "action_state": item["action_state"],
                "review_state": item["review_state"],
                "disposition": item["disposition"],
                "owner": item["owner"],
                "frozen": item["frozen"],
            }
            for item in items
        ],
    }


def _logical_ids(conn, recall_id) -> list[str]:
    rows = conn.execute(
        """
        SELECT a.logical_id
        FROM recall_items ri
        JOIN artifacts a ON a.id = ri.artifact_id
        WHERE ri.recall_id = %s
        ORDER BY a.logical_id
        """,
        (recall_id,),
    ).fetchall()
    return [row["logical_id"] for row in rows]
