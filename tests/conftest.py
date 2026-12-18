"""Postgres fixtures. Tests refuse any database whose name does not contain 'test'."""

from __future__ import annotations

import os
import uuid
from urllib.parse import quote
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
def db_url():
    url = os.environ.get("TEST_DATABASE_URL", DEFAULT_URL)
    assert_test_database(url)
    schema = "ct_test_" + uuid.uuid4().hex
    sep = "&" if "?" in url else "?"
    scoped = url + sep + "options=" + quote("-c search_path=" + schema)
    with connect(url) as admin:
        admin.execute(f"CREATE SCHEMA {schema}")
        admin.commit()
        try:
            with connect(scoped) as db:
                if db.execute("SELECT current_schema() AS s").fetchone()["s"] != schema:
                    raise RuntimeError("Could not isolate test schema")
                apply_migrations(db)
                apply_migrations(db)
            yield scoped
        finally:
            admin.execute(f"DROP SCHEMA {schema} CASCADE")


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
