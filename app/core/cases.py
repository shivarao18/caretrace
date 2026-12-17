"""Case rows and optimistic revision locks."""

from __future__ import annotations

import uuid
from typing import Any

import psycopg


def new_id() -> uuid.UUID:
    return uuid.uuid4()


def create_case(
    conn: psycopg.Connection,
    *,
    case_ref: str,
    patient_id: str,
    public_alias: str,
    case_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    identifier = case_id or new_id()
    with conn.transaction():
        row = conn.execute(
            """
            INSERT INTO cases (id, case_ref, patient_id, public_alias)
            VALUES (%s, %s, %s, %s)
            RETURNING *
            """,
            (identifier, case_ref, patient_id, public_alias),
        ).fetchone()
    conn.commit()
    return row


def get_case(conn: psycopg.Connection, case_id: uuid.UUID) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM cases WHERE id = %s", (case_id,)).fetchone()
    if row is None:
        raise KeyError(str(case_id))
    return row


def lock_case(conn: psycopg.Connection, case_id: uuid.UUID) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM cases WHERE id = %s FOR UPDATE",
        (case_id,),
    ).fetchone()
    if row is None:
        raise KeyError(str(case_id))
    return row


def bump_revision(conn: psycopg.Connection, case_id: uuid.UUID) -> int:
    row = conn.execute(
        """
        UPDATE cases
        SET revision = revision + 1
        WHERE id = %s
        RETURNING revision
        """,
        (case_id,),
    ).fetchone()
    return int(row["revision"])
