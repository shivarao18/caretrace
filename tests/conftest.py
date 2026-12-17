"""Postgres fixtures. Tests refuse any database whose name does not contain 'test'."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.core.db import assert_test_database, connect
from app.core.migrate import apply_migrations

DEFAULT_URL = "postgresql://caretrace:caretrace@127.0.0.1:5432/caretrace_test"
ROOT = Path(__file__).resolve().parents[1]

TRUNCATE = """
TRUNCATE
    recall_items,
    jobs,
    recalls,
    edges,
    artifacts,
    decisions,
    fact_versions,
    sources,
    rule_incidents,
    rules,
    audit_events,
    cases
RESTART IDENTITY CASCADE
"""


@pytest.fixture(scope="session")
def db_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", DEFAULT_URL)
    assert_test_database(url)
    conn = connect(url)
    conn.execute("DROP SCHEMA IF EXISTS public CASCADE")
    conn.execute("CREATE SCHEMA public")
    conn.commit()
    apply_migrations(conn)
    apply_migrations(conn)
    conn.close()
    return url


@pytest.fixture
def conn(db_url: str):
    connection = connect(db_url)
    connection.execute(TRUNCATE)
    connection.commit()
    yield connection
    connection.close()


@pytest.fixture
def fixtures_dir() -> Path:
    return ROOT / "fixtures"
