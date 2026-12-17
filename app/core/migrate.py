"""Idempotent SQL migration runner."""

from __future__ import annotations

from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "db" / "migrations"


def split_sql(sql: str) -> list[str]:
    """Split a script on semicolons, keeping dollar-quoted function bodies intact."""
    parts: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(sql)
    dollar: str | None = None
    while i < n:
        if dollar is not None:
            if sql.startswith(dollar, i):
                buf.append(dollar)
                i += len(dollar)
                dollar = None
                continue
            buf.append(sql[i])
            i += 1
            continue
        if sql.startswith("--", i):
            newline = sql.find("\n", i)
            if newline == -1:
                break
            i = newline + 1
            buf.append("\n")
            continue
        ch = sql[i]
        if ch == "'":
            buf.append(ch)
            i += 1
            while i < n:
                buf.append(sql[i])
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        buf.append(sql[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == "$":
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            if j < n and sql[j] == "$":
                dollar = sql[i : j + 1]
                buf.append(dollar)
                i = j + 1
                continue
        if ch == ";":
            statement = "".join(buf).strip()
            if statement:
                parts.append(statement)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def apply_migrations(conn: psycopg.Connection, directory: Path | None = None) -> list[str]:
    """Apply pending migrations. Running twice on the same database is a no-op."""
    folder = directory or MIGRATIONS
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version text PRIMARY KEY,
            applied_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    conn.commit()
    applied: list[str] = []
    for path in sorted(folder.glob("*.sql")):
        version = path.name
        existing = conn.execute(
            "SELECT version FROM schema_migrations WHERE version = %s",
            (version,),
        ).fetchone()
        if existing:
            continue
        statements = split_sql(path.read_text(encoding="utf-8"))
        with conn.transaction():
            for statement in statements:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations (version) VALUES (%s)",
                (version,),
            )
        applied.append(version)
    return applied
