"""PostgreSQL connections. Callers commit through explicit transactions."""

from __future__ import annotations

from urllib.parse import urlparse

import psycopg
from psycopg.rows import dict_row


def connect(url: str) -> psycopg.Connection:
    if not url:
        raise RuntimeError("DATABASE_URL is empty")
    conn = psycopg.connect(url, row_factory=dict_row, application_name="caretrace")
    conn.execute("SET TIME ZONE 'UTC'")
    conn.execute("SET statement_timeout = '8s'")
    conn.commit()
    return conn


def database_identity(url: str) -> dict[str, str]:
    """Host, database, and user only. The password is not returned."""
    parsed = urlparse(url)
    return {
        "scheme": parsed.scheme or "postgresql",
        "user": parsed.username or "",
        "host": parsed.hostname or "",
        "port": str(parsed.port or ""),
        "database": parsed.path.lstrip("/"),
    }


def assert_test_database(url: str) -> None:
    name = database_identity(url)["database"]
    if not name.endswith("_test"):
        raise RuntimeError(f"Refusing to use database {name!r} for tests")
