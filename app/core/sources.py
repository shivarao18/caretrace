"""Idempotent source intake. The event key is the duplicate boundary."""

from __future__ import annotations

from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from app.core.cases import get_case, new_id
from app.core.errors import HashMismatch
from app.core.facts import ingest_source, parse_ts, resolve_citations
from app.core.hashutil import sha256_text
from app.core.recall import open_recall


def accept_source(
    conn: psycopg.Connection,
    *,
    case_id,
    source_ref: str,
    digest: str,
    event_key: str,
    run_id,
    evidence: dict[str, Any],
    actor: str = "api:source",
) -> dict[str, Any]:
    existing = _load_receipt(conn, event_key)
    if existing is not None:
        payload = dict(existing)
        payload["created"] = False
        return payload
    body = evidence.get("body_text") or ""
    if sha256_text(body) != digest:
        raise HashMismatch()
    received_at = parse_ts(evidence["received_at"])
    ingested = ingest_source(
        conn,
        case_id=case_id,
        source_ref=source_ref,
        reported_subject=evidence["reported_subject"],
        received_at=received_at,
        kind=evidence.get("kind") or "note",
        body_text=body,
        facts=list(evidence.get("facts") or []),
        body_json=evidence.get("body_json") or {},
        actor=actor,
    )
    case = get_case(conn, case_id)
    recall_id = None
    revision = int(case["revision"])
    mismatched = evidence["reported_subject"] != case["patient_id"] or ingested["suppressed"]
    if mismatched:
        opened = open_recall(
            conn,
            case_id=case_id,
            run_id=run_id,
            event_key=event_key,
            source_ref=source_ref,
            at=received_at,
            actor=actor,
        )
        recall_id = opened.get("recall_id")
        if opened.get("revision") is not None:
            revision = int(opened["revision"])
        else:
            revision = int(get_case(conn, case_id)["revision"])
    else:
        resolve_citations(
            conn,
            case_id=case_id,
            source_ref=source_ref,
            known_at=received_at,
        )
        revision = int(get_case(conn, case_id)["revision"])
    payload = {
        "case_revision": revision,
        "recall_id": None if recall_id is None else str(recall_id),
        "source_id": str(ingested["source_id"]),
        "event_key": event_key,
        "created": True,
    }
    try:
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO jobs (id, dedupe_key, attempts, lease_until, state, recall_id, payload)
                VALUES (%s, %s, 0, NULL, 'recorded', %s, %s)
                """,
                (
                    new_id(),
                    f"source:{event_key}",
                    recall_id,
                    Jsonb(payload),
                ),
            )
    except psycopg.errors.UniqueViolation:
        stored = _load_receipt(conn, event_key)
        if stored is None:
            raise
        stored = dict(stored)
        stored["created"] = False
        return stored
    return payload


def _load_receipt(conn, event_key: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT payload FROM jobs WHERE dedupe_key = %s",
        (f"source:{event_key}",),
    ).fetchone()
    if row is None:
        return None
    return dict(row["payload"])
