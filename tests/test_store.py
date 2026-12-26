"""The store foundation (R4): connection, migrations and ``weir db migrate``."""

from __future__ import annotations

from decimal import Decimal

import pytest
from conftest import TEST_URL_VAR, store_admin_url

from weir.cli import main
from weir.store.connect import ENV_VAR, StoreError, connect
from weir.store.migrate import check_current, migrate, migrations

TABLES = (
    "schema_migration",
    "source",
    "provider_owner",
    "ingest_run",
    "ingest_read",
    "revision",
    "ingest_day",
    "cost_line",
    "current_revision",
)


def test_migrations_ship_in_the_package_numbered_without_gaps() -> None:
    shipped = migrations()
    assert [m.version for m in shipped] == list(range(1, len(shipped) + 1))
    assert shipped[0].label == "0001_foundation"
    assert "CREATE TABLE weir.cost_line" in shipped[0].sql


def test_migrate_empty_database(store_url: str) -> None:
    with connect(store_url) as conn:
        applied = migrate(conn)
        assert [m.label for m in applied] == ["0001_foundation"]
        for table in TABLES:
            row = conn.execute("SELECT to_regclass(%s) IS NOT NULL", (f"weir.{table}",)).fetchone()
            assert row == (True,), table
        check_current(conn)


def test_migrate_twice_is_a_no_op(store_url: str) -> None:
    with connect(store_url) as conn:
        migrate(conn)
    with connect(store_url) as conn:
        assert migrate(conn) == []
        assert conn.execute("SELECT count(*) FROM weir.schema_migration").fetchone() == (1,)


def test_refuses_edited_migration(store_url: str) -> None:
    with connect(store_url) as conn:
        migrate(conn)
        conn.execute("UPDATE weir.schema_migration SET checksum = 'edited' WHERE version = 1")
        conn.commit()
        with pytest.raises(StoreError, match=r"^migration 0001_foundation changed after it"):
            migrate(conn)
        with pytest.raises(StoreError, match="changed after it was applied"):
            check_current(conn)


def test_refuses_newer_schema(store_url: str) -> None:
    with connect(store_url) as conn:
        migrate(conn)
        conn.execute(
            "INSERT INTO weir.schema_migration (version, name, checksum) VALUES (9999, 'x', 'x')"
        )
        conn.commit()
        with pytest.raises(StoreError, match=r"at version 9999, newer than this Weir's"):
            migrate(conn)
        with pytest.raises(StoreError, match="newer than this Weir's"):
            check_current(conn)


def test_check_current_refuses_an_unmigrated_store(store_url: str) -> None:
    with (
        connect(store_url) as conn,
        pytest.raises(
            StoreError, match=r"^the store's schema is out of date; run weir db migrate$"
        ),
    ):
        check_current(conn)


def test_a_failed_migration_leaves_nothing(store_url: str) -> None:
    with connect(store_url) as conn:
        conn.execute("CREATE SCHEMA weir")
        conn.execute("CREATE TABLE weir.source (id integer)")  # 0001 cannot create it again
        conn.commit()
        with pytest.raises(StoreError, match=r"^migration failed: "):
            migrate(conn)
        row = conn.execute("SELECT to_regclass('weir.schema_migration') IS NULL").fetchone()
        assert row == (True,)


def test_cli_db_migrate(
    store_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(ENV_VAR, store_url)
    assert main(["db", "migrate"]) == 0
    assert capsys.readouterr().out == "applied 0001_foundation\n"
    assert main(["db", "migrate"]) == 0
    assert capsys.readouterr().out == "the store is up to date\n"


def test_cli_db_migrate_needs_the_url(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(ENV_VAR, raising=False)
    assert main(["db", "migrate"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"weir: set {ENV_VAR} to the store's connection string\n"


@pytest.mark.parametrize(
    "url",
    [
        # Nothing listens on port 1, so the connection is refused at once.
        "postgresql://weir:synthetic-secret@127.0.0.1:1/weir?connect_timeout=2",
        "postgresql://weir:synthetic-secret@127.0.0.1:notaport/weir",
        "host=127.0.0.1 password=synthetic-secret port",
    ],
)
def test_connection_errors_never_show_the_password(url: str) -> None:
    with pytest.raises(StoreError) as raised:
        connect(url)
    assert "synthetic-secret" not in str(raised.value)
    assert str(raised.value).startswith(("cannot connect to the store: ", f"{ENV_VAR} is not"))


def test_store_tests_fail_in_ci_without_a_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(TEST_URL_VAR, raising=False)
    monkeypatch.setenv("CI", "true")
    with pytest.raises(pytest.fail.Exception, match="store tests must run in CI"):
        store_admin_url()
    monkeypatch.delenv("CI")
    with pytest.raises(pytest.skip.Exception):
        store_admin_url()


def test_numeric_round_trips_exactly(store_url: str) -> None:
    # Money is NUMERIC end to end: the widest bounded amount comes back unchanged.
    amount = Decimal("-99999999999999999999.9999999999999999999999999999999999999999")
    with connect(store_url) as conn:
        row = conn.execute("SELECT %s::numeric", (amount,)).fetchone()
    assert row == (amount,)
