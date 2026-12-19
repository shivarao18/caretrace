"""Arm B read policy. The newest receipt is treated as current, ignoring effective time."""

from __future__ import annotations


def recency_projection(conn, *, case_id, concept: str) -> list[dict]:
    row = conn.execute(
        """
        SELECT f.* FROM fact_versions f JOIN sources s ON s.id = f.source_id
        WHERE f.case_id = %s AND f.concept = %s AND NOT f.suppressed
        -- A superseded copy and its correction share known_from. Use the
        -- source receipt before stable labels, never a random UUID.
        ORDER BY f.known_from DESC, s.received_at DESC, s.source_ref, f.fact_key
        LIMIT 1
        """,
        (case_id, concept),
    ).fetchone()
    if row is None:
        return []
    return [dict(row)]
