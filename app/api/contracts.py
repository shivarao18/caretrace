"""Reviewer-facing shapes. HTTP routes that return them arrive in Build Pass 2."""

from __future__ import annotations

from app.core.cases import get_case
from app.core.facts import draft_facts
from app.core.graph import direct_inputs, label_path

NEXT_ACTION = {
    "revision_proposed": "review_revision",
    "approval_suspended": "review_revision",
    "dispatch_paused": "review_revision",
    "follow_up_open": "assign_follow_up",
    "escalated": "escalate_review",
    "needs_review": "review_cycle",
    "blocked_parent": "review_parent",
    "citation_rejected": "review_citations",
    "stale_hold": "retry_revision",
    "pending": "review_revision",
}


def public_case_view(conn, case_id, t, k) -> dict:
    case = get_case(conn, case_id)
    rows = draft_facts(conn, case_id=case_id, t=t, k=k)
    return {
        "case_ref": case["case_ref"],
        "patient_id": case["patient_id"],
        "public_alias": case["public_alias"],
        "facts": [
            {
                "fact_key": row["fact_key"],
                "concept": row["concept"],
                "state": row["state"],
                "value": row["value_json"],
                "unit": row["unit"],
                "unit_review": row["unit_review"],
            }
            for row in rows
        ],
    }


def artifact_contract(conn, *, case_id, logical_id: str, fact_id, run_id) -> dict:
    row = conn.execute(
        """
        SELECT a.*, d.agent, ri.disposition
        FROM artifacts a
        JOIN decisions d ON d.id = a.decision_id
        LEFT JOIN recall_items ri ON ri.artifact_id = a.id
        WHERE a.case_id = %s AND a.logical_id = %s
        ORDER BY CASE WHEN ri.id IS NULL THEN 1 ELSE 0 END, a.version
        LIMIT 1
        """,
        (case_id, logical_id),
    ).fetchone()
    if row is None:
        raise KeyError(logical_id)
    disposition = row["disposition"] or "pending"
    return {
        "artifact": row["logical_id"],
        "version": row["version"],
        "agent": row["agent"],
        "direct_inputs": direct_inputs(conn, row["id"]),
        "affected_path": label_path(
            conn,
            case_id=case_id,
            run_id=run_id,
            fact_id=fact_id,
            target_artifact_id=row["id"],
        ),
        "action_state": row["action_state"],
        "review_state": row["review_state"],
        "next_action": NEXT_ACTION.get(disposition, "review_revision"),
    }
