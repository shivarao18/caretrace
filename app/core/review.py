"""Reviewer dispositions. The actor comes from the session, not the request body."""

from __future__ import annotations

import re
from typing import Any

import psycopg

from app.core.audit import write_audit
from app.core.errors import BrokerDenied, StaleRevision

_REASON = re.compile(r"^[a-z0-9_]{1,40}$")
_CONTENT = {"acknowledged", "follow_up_closed", "approved_revision"}


def review_item(
    conn: psycopg.Connection,
    *,
    item_id,
    actor_role: str,
    actor_subject: str,
    assigned_case_ids: set[str],
    disposition: str,
    reason: str,
    expected_version: int,
) -> dict[str, Any]:
    if actor_role != "reviewer":
        raise BrokerDenied("role_forbidden")
    if not _REASON.fullmatch(reason or ""):
        raise ValueError("reason_code")
    row = conn.execute(
        """
        SELECT ri.id, ri.owner, ri.disposition, ri.recall_id,
               a.id AS artifact_id, a.version, a.logical_id, a.case_id
        FROM recall_items ri
        JOIN artifacts a ON a.id = ri.artifact_id
        WHERE ri.id = %s
        """,
        (item_id,),
    ).fetchone()
    if row is None:
        raise KeyError(str(item_id))
    if str(row["case_id"]) not in assigned_case_ids:
        raise BrokerDenied("case_not_assigned")
    if disposition == "claim":
        if row["owner"] not in (None, "", "reviewer"):
            raise BrokerDenied("unowned")
        with conn.transaction():
            conn.execute(
                "UPDATE recall_items SET owner = %s WHERE id = %s",
                (actor_subject, item_id),
            )
            write_audit(
                conn,
                actor=f"reviewer:{actor_subject}",
                action="review_claimed",
                outcome="claimed",
                refs={
                    "case_id": str(row["case_id"]),
                    "logical_id": row["logical_id"],
                    "reason": reason,
                },
            )
        return {"item_id": str(item_id), "owner": actor_subject, "disposition": row["disposition"]}
    if disposition not in _CONTENT:
        raise ValueError("disposition")
    if row["owner"] != actor_subject:
        raise BrokerDenied("unowned")
    if int(row["version"]) != int(expected_version):
        raise StaleRevision(int(expected_version), int(row["version"]))
    with conn.transaction():
        conn.execute(
            "UPDATE recall_items SET disposition = %s WHERE id = %s",
            (disposition, item_id),
        )
        write_audit(
            conn,
            actor=f"reviewer:{actor_subject}",
            action="review_recorded",
            outcome=disposition,
            refs={
                "case_id": str(row["case_id"]),
                "logical_id": row["logical_id"],
                "reason": reason,
            },
        )
    return {
        "item_id": str(item_id),
        "owner": actor_subject,
        "disposition": disposition,
        "version": int(row["version"]),
    }
