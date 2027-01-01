"""Store tests run on a real PostgreSQL named by WEIR_TEST_DATABASE_URL (TD-001)."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

TEST_URL_VAR = "WEIR_TEST_DATABASE_URL"


def store_admin_url() -> str:
    """The server for store tests: skipped locally without one, a failure in CI."""
    url = os.environ.get(TEST_URL_VAR)
    if url:
        return url
    if os.environ.get("CI"):
        pytest.fail(f"{TEST_URL_VAR} is not set; store tests must run in CI")
    pytest.skip(f"{TEST_URL_VAR} is not set")


@pytest.fixture
def store_url() -> Iterator[str]:
    """A new, empty database for one test, dropped afterwards."""
    admin = store_admin_url()
    name = f"weir_test_{uuid.uuid4().hex}"
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield make_conninfo(admin, dbname=name)
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
