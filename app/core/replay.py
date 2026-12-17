"""Explicit replay requests. The same idempotency key returns the same job."""

from __future__ import annotations

from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from app.core.cases import get_case, new_id
from app.core.errors import StaleRevision


def request_replay(
    conn: psycopg.Connection,
    *,
    recall_id,
    expected_revision: int,
    idempotency_key: str,
) -> dict[str, Any]:
    recall = conn.execute("SELECT * FROM recalls WHERE id = %s", (recall_id,)).fetchone()
    if recall is None:
        raise KeyError(str(recall_id))
    case = get_case(conn, recall["case_id"])
    if int(case["revision"]) != int(expected_revision):
        raise StaleRevision(int(expected_revision), int(case["revision"]))
    dedupe = f"replay:{idempotency_key}"
    existing = conn.execute("SELECT * FROM jobs WHERE dedupe_key = %s", (dedupe,)).fetchone()
    if existing is not None:
        return {"job_id": str(existing["payload"]["job_id"]), "created": False}
    linked = conn.execute(
        """
        SELECT id FROM jobs
        WHERE recall_id = %s AND state = 'queued' AND dedupe_key LIKE 'recover:%%'
        ORDER BY created_at
        LIMIT 1
        """,
        (recall_id,),
    ).fetchone()
    if linked is not None:
        job_id = linked["id"]
        created = False
    else:
        job_id = new_id()
        created = True
    payload = {
        "job_id": str(job_id),
        "recall_id": str(recall_id),
        "expected_revision": int(expected_revision),
        "idempotency_key": idempotency_key,
    }
    with conn.transaction():
        if created:
            conn.execute(
                """
                INSERT INTO jobs (id, dedupe_key, attempts, lease_until, state, recall_id, payload)
                VALUES (%s, %s, 0, NULL, 'queued', %s, %s)
                """,
                (job_id, dedupe, recall_id, Jsonb(payload)),
            )
        else:
            conn.execute(
                """
                INSERT INTO jobs (id, dedupe_key, attempts, lease_until, state, recall_id, payload)
                VALUES (%s, %s, 0, NULL, 'linked', %s, %s)
                """,
                (new_id(), dedupe, recall_id, Jsonb(payload)),
            )
    return {"job_id": str(job_id), "created": created}
