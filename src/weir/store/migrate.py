"""Forward-only SQL migrations, applied only by ``weir db migrate`` (ADR-001)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from importlib import resources

import psycopg
from psycopg.rows import TupleRow

from weir.store.connect import StoreError, first_line

_FILE = re.compile(r"([0-9]{4})_([a-z0-9_]+)\.sql", re.ASCII)
_LOCK = 0x77656972  # one advisory lock key for every migrating process


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    sql: str

    @property
    def label(self) -> str:
        return f"{self.version:04d}_{self.name}"

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode("utf-8")).hexdigest()


def migrations() -> list[Migration]:
    """The migrations shipped in the package, numbered 1, 2, 3 ... without gaps."""
    found: list[Migration] = []
    for entry in (resources.files("weir.store") / "migrations").iterdir():
        if not entry.name.endswith(".sql"):
            continue
        match = _FILE.fullmatch(entry.name)
        if match is None:
            raise StoreError(f"migration file {entry.name!r} is not named NNNN_name.sql")
        found.append(Migration(int(match[1]), match[2], entry.read_text(encoding="utf-8")))
    found.sort(key=lambda migration: migration.version)
    if [migration.version for migration in found] != list(range(1, len(found) + 1)):
        raise StoreError("migration files must be numbered 0001, 0002, ... without gaps")
    return found


def migrate(conn: psycopg.Connection[TupleRow]) -> list[Migration]:
    """Apply every pending migration in one transaction; return those applied."""
    try:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK,))
            pending = _pending(conn)
            for migration in pending:
                conn.execute(migration.sql.encode("utf-8"))
                conn.execute(
                    "INSERT INTO weir.schema_migration (version, name, checksum)"
                    " VALUES (%s, %s, %s)",
                    (migration.version, migration.name, migration.checksum),
                )
    except psycopg.Error as exc:
        raise StoreError(f"migration failed: {first_line(exc)}") from None
    return pending


def check_current(conn: psycopg.Connection[TupleRow]) -> None:
    """Refuse a store whose schema is older or newer than this Weir."""
    try:
        pending = _pending(conn)
    except psycopg.Error as exc:
        raise StoreError(f"cannot read the store's schema: {first_line(exc)}") from None
    if pending:
        raise StoreError("the store's schema is out of date; run weir db migrate")


def _pending(conn: psycopg.Connection[TupleRow]) -> list[Migration]:
    known = migrations()
    applied = _applied(conn)
    newest = len(known)
    newer = [version for version in applied if version > newest]
    if newer:
        raise StoreError(
            f"the store's schema is at version {max(newer)}, newer than this Weir's "
            f"{newest}; use a newer Weir"
        )
    for migration in known:
        if migration.version in applied and applied[migration.version] != migration.checksum:
            raise StoreError(f"migration {migration.label} changed after it was applied")
    return [migration for migration in known if migration.version not in applied]


def _applied(conn: psycopg.Connection[TupleRow]) -> dict[int, str]:
    row = conn.execute("SELECT to_regclass('weir.schema_migration') IS NOT NULL").fetchone()
    if row is None or not row[0]:
        return {}
    rows = conn.execute("SELECT version, checksum FROM weir.schema_migration").fetchall()
    return {int(str(version)): str(checksum) for version, checksum in rows}
