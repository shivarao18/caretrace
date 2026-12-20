"""Append-only audit events. Refs carry identifiers and reason codes, not clinical bodies."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from app.core.cases import new_id

SAFE_REF_KEYS = {
    "case_id",
    "source_ref",
    "artifact_id",
    "logical_id",
    "reason",
    "pack",
    "event_key",
    "fact_key",
    "run_id",
    "status_code",
    "rule_key",
    "rule_instance",
    "recall_id",
    "version",
    "job_id",
}


def safe_refs(refs: dict[str, Any] | None) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in (refs or {}).items():
        if key not in SAFE_REF_KEYS:
            continue
        cleaned[key] = str(value) if isinstance(value, uuid.UUID) else value
    return cleaned


def write_audit(
    conn: psycopg.Connection,
    *,
    actor: str,
    action: str,
    outcome: str,
    refs: dict[str, Any] | None = None,
    at: datetime | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO audit_events (id, actor, action, refs, occurred_at, outcome)
        VALUES (%s, %s, %s, %s, COALESCE(%s, now()), %s)
        """,
        (new_id(), actor, action, Jsonb(safe_refs(refs)), at, outcome),
    )
