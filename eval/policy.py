"""Arm B read policy. The newest receipt is treated as current, ignoring effective time."""

from __future__ import annotations


def recency_projection(conn, *, case_id, concept: str) -> list[dict]:
    row = conn.execute(
        """
        SELECT * FROM fact_versions
        WHERE case_id = %s AND concept = %s AND NOT suppressed
        ORDER BY known_from DESC, id DESC
        LIMIT 1
        """,
        (case_id, concept),
    ).fetchone()
    if row is None:
        return []
    return [dict(row)]
