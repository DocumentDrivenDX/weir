---
ddx:
  id: ADR-001
  authoring:
    home: repo
  links: [prd, concerns, alignment-2026-12-24, AR-2026-12-25-release-1, TD-001]
kind: adr
---

# ADR-001: PostgreSQL is Weir's store for release 1

Status: Proposed. **(assumption)** marks what is inferred, not yet confirmed.

## Problem

The owner decided on 2026-12-25 that the store is part of release 1 and that
release 1 covers all five built readers (alignment Q1 and Q2). The PRD already
names PostgreSQL (Technical Context, decided by the operator on 2026-12-10),
but nothing about it is designed (alignment finding I8). Today every reader
works offline on saved files, `weir report` reads folders on each run, and
Weir has no runtime dependency at all.

Several requirements cannot be met without a store: replay safety through
recorded revisions (FR-7), provisional periods (FR-9), a per-source run record
(FR-12) and Weir's own history from the first run (FR-30), because the
platform's usage data expires. FR-25 forbids a store that bills while idle for
Weir alone, and FR-26 and FR-27 forbid committing connection details. This
record fixes the store, the driver, schema ownership, migrations and how Weir
connects. The schema itself is in the
[store technical design](../technical-designs/TD-001-postgresql-store.md).

## Decision

We will keep Weir's cost history in PostgreSQL, as follows.

1. **Engine.** Stock PostgreSQL 15 or later, with no extensions. Weir uses
   plain tables, views, `jsonb`, `NUMERIC` and built-in functions such as
   `sha256()`. It does not use partitioning, `pg_cron` or anything else that
   a managed service might not offer. This is the technical choice for
   alignment Q5; it settles when this ADR is accepted.
2. **Connection.** Weir reads one connection string, `WEIR_DATABASE_URL`
   (a libpq URI or key/value string), from the environment each time a
   command runs. It never comes from a file in this repository or from a
   command-line flag, and Weir never prints it. Any other connection settings
   (TLS mode, timeouts, the password) go in that string or in the driver's
   own standard variables. These are set in the operator's infrastructure.
3. **Driver.** psycopg 3 (`psycopg[binary]`, major version 3) becomes Weir's
   first runtime dependency. It is added with `uv add` and pinned in `uv.lock`.
4. **Schema ownership.** Weir owns its schema, named `weir` **(assumption)**,
   so that it can share a database with other applications. Weir creates every
   table it uses and touches nothing outside its schema.
5. **Migrations.** Migrations are plain SQL files, numbered and forward-only.
   They ship in the package at `src/weir/store/migrations/NNNN_name.sql`, and
   one command, `weir db migrate`, applies them. Weir never migrates on its
   own initiative: `weir sync` and `weir report` refuse to run against a
   schema that is older or newer than the code and tell the operator to run
   `weir db migrate`.
6. **Hosting.** Where the database runs is the operator's choice: an instance
   the operator already runs, or a managed service that scales to zero.
   Weir opens one connection per command and closes it when the command
   exits. It keeps no pool and runs no process between runs, so it never
   needs an always-on instance of its own (FR-25). Where the database runs is
   therefore not Weir's to decide (alignment Q4).

### Driver choice

| Option | Decimal for NUMERIC | Typed for strict pyright | Sync CLI fit | Install | Verdict |
|---|---|---|---|---|---|
| psycopg 3 | yes, by default | ships type hints | yes, sync API; COPY for bulk load; server-side cursors | binary wheel bundles libpq | **chosen** |
| psycopg2 | yes | no hints (stubs are separate) | yes | needs a C build, or a `-binary` wheel its authors discourage for production | maintenance mode; superseded by psycopg 3 |
| asyncpg | yes | partial | async only, so a one-shot CLI would need an event loop for nothing | own protocol, so libpq environment variables and URIs work only in part | rejected |
| pg8000 | yes | partial | yes | pure Python | slower on bulk loads and less widely used; the fallback if psycopg 3 fails strict typing |

## Why We Chose This

### Over SQLite, or SQLite for tests only

The operator chose PostgreSQL on 2026-12-10. The testing concern requires
store tests to run against a real Postgres in a CI service container,
not SQLite. The two engines differ in exactly the places this design relies
on: exact `NUMERIC`, `jsonb`, transactional DDL, `timestamptz` and advisory
locks. A test suite that passes on SQLite would not prove the store works.
An embedded file also does not fit a scheduled job that may run on
a different machine each time.

### Over an ORM or query toolkit (SQLAlchemy, Django ORM, Peewee)

The schema has about eight tables, and the money arithmetic has to be
visibly exact. Plain SQL in a few modules keeps every query reviewable.
It adds one dependency instead of two or more, and it leaves the migration
files as the only description of the schema. An ORM would add a model layer
alongside `CostRecord` and an autogenerating migration tool whose output still
needs review. It also makes it easy to slip a `float` into the code.

### Over keeping raw files as the store

The readers already refuse bad folders, but files alone cannot record
a revision, mark a period provisional, or keep history once the operator's
storage retention deletes old exports (FR-30). Copying raw files into the
database would make Weir hold provider data that it never needs. Weir stores
normalized `CostRecord` lines with their run and revision, and the provider's
own files remain the source of truth for raw detail.

### Over a hosted ledger or managed analytics service

That would bill while idle or require Weir to run a service, which goes against
FR-25 and the vision's non-goals.

## Consequences

**Good**: FR-7, FR-9, FR-12 and FR-30 become buildable. One runtime dependency
and plain SQL keep the tool small. Because the connection string comes only
from the environment, deployment details stay in the operator's infrastructure
repository (FR-26). A shared instance or a scale-to-zero service both meet
FR-25.

**Trade-offs**: Weir stops being standard-library only. `weir sync` and
`weir report` both need a database: the owner decided on 2026-12-25 that
`weir report` reads only from the store (A2). CI gains
a Postgres service container, and a contributor who wants to run the store
tests locally needs a local Postgres. Forward-only migrations mean a bad
migration is fixed by another migration or by restoring a backup, never by
running it in reverse. A scale-to-zero service may take seconds to wake, so
connections need a generous timeout **(assumption)**.

**Drift signals to watch**: a connector importing `weir.store` or `psycopg`;
a `float`, `real` or `double precision` column or value on a money path;
a migration file edited after it merged; a command that migrates on its own
initiative; a connection string, host name or password in a test, an example
or a log line; a store test that runs on anything other than Postgres; a
long-running Weir process or connection pool.

## Assumptions

- PostgreSQL 15 with no extensions is enough. A required feature that needs a
  newer version or an extension would invalidate this.
- psycopg 3's type hints pass pyright in strict mode without wide
  suppressions. R4 checks this. If they do not, fall back to a thin typed
  wrapper or to pg8000.
- A scale-to-zero managed Postgres wakes within a timeout that a scheduled job
  can tolerate. The operator's first deployment will show whether this holds.
- Hatchling ships the `.sql` files inside the wheel. R4 proves this with a test
  that loads the migrations through `importlib.resources`.

## Validation

**Result**: not tested
**Evidence**: R4 (CI service container, migration tests) and R5 (FR-7 replay
property test) settle it.

## Concern Impact

- **No concern impact**: This record realizes the existing selections, the
  `datastore` slot (PostgreSQL), `relational-data-modeling` and `testing`
  (real Postgres in CI). It overrides none of them.
