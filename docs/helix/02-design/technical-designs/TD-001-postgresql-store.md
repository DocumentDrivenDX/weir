---
ddx:
  id: TD-001
  authoring:
    home: repo
  links: [ADR-001, prd, concerns, alignment-2026-12-24, AR-2026-12-25-release-1]
kind: technical-design
---

# Technical Design: the PostgreSQL store for release 1

Status: Proposed. **(assumption)** marks what is inferred, not yet confirmed.

## Scope

This design covers alignment slice R3 (finding I8). It rests on two owner
decisions of 2026-12-25: the store is part of release 1, and release 1
covers all five built readers (Azure, Google Cloud, Databricks, Anthropic,
OpenAI). [ADR-001](../adr/ADR-001-postgresql-store.md) fixes the engine, driver,
connection and migrations. This document fixes the schema, ingest, reporting,
tests and rollout.

Governing requirements are FR-2, FR-3, FR-7, FR-9, FR-10, FR-12, FR-25 to
FR-27 and FR-30. There are no user stories or solution design yet, because
HELIX `frame` (release 1 queue slices R2 and R9) has not run. When those exist, they
link to this design rather than the reverse.

Release 1 needs this design and nothing more. The following are **out of
scope**:

- Attribution tables (catalog, rules, allocations, FR-13 to FR-18), which
  are slice R10.
- Incremental fetch with backoff (FR-8), reconciliation (FR-24), currency
  conversion (FR-4), identity evidence (FR-5).
- Reporting Weir's own costs, its database and its provider-side reads
  (the FR-25 risk, FR-11, FR-38): slice R16, after R5.

## Technical Approach

**Strategy**: The readers stay as they are. A new `weir sync` command runs
them and writes what they yield into PostgreSQL as immutable revisions. Each
revision covers one source and one charge day. `weir report` can then total the
current revisions; whether it reads only the store is owner question A2.

The command is `weir sync`, the name the vision uses. The vision's `weir sync`
also applies attribution and writes a report. In release 1 it reads the
sources, writes the store and prints a run summary; attribution joins it with
R11 if the owner puts attribution in release 1 (A1), and the report stays
`weir report`.

**Key decisions**:

- **The unit of revision is one source and one charge day.** The charge day
  is the UTC date of `charge_period_start`, the same day `weir report`
  already uses. This matches how the readers already work: slice 3 refuses
  overlapping charge days, cost reports come in daily buckets, and Databricks
  results are per day. It also avoids the need for a unique key per line,
  which the `CostRecord` columns cannot give, since two genuine FOCUS rows can
  agree on every modelled column.
- **Revisions are compared by content hash, not by when they arrived.** A
  re-read whose lines hash the same as the current revision records
  "unchanged" and writes nothing (FR-7). A different hash creates the next
  revision, which supersedes the current one. Nothing is ever updated in place
  or deleted (FR-30).
- **A day with no lines is a gap, never a revision to zero.** Unknown is never
  zero (FR-3). If a re-read yields no lines for a day that already has a
  revision, the run records an empty day and the earlier revision stays
  current. A restatement to zero needs a reader that reports which days it
  covered. No reader exposes that today, so it is deferred.
- **Each source is all or nothing.** A source's lines are written in one
  transaction that commits only after its `fetch` has finished. Readers can
  raise late, and their docstrings forbid using a read that has not finished.
  A refusal rolls back everything for that source and is recorded in its own
  transaction. Other sources in the same run go ahead. The command exits 1 if
  any source was refused.
- **One aggregation path.** `weir report` streams current lines back out as
  `CostRecord`s into the existing `weir.report.totals`. Money therefore
  follows one tested, exact path whether it comes from files or the store.

**Trade-offs**: Hashing whole days means one changed line in a restated day
produces a whole new revision of that day. Storage grows with restatements,
not with re-reads. At release 1 volumes this is small **(assumption: tens of
thousands of lines per month)**. Reading the store back through Python is
slower than `GROUP BY` in SQL, but it keeps a single aggregation path.

## Component Changes

### New: `weir.store` package

- **Purpose**: Connect, migrate, ingest and read. It imports `weir.model`,
  the standard library and `psycopg` only. It never imports `weir.cli`,
  `weir.providers` or `weir.focus`. `weir.cli` wires readers to the store.
- **Files**: `src/weir/store/__init__.py`, `connect.py` (reads
  `WEIR_DATABASE_URL` and never prints it), `migrate.py`,
  `migrations/0001_foundation.sql` and the migrations after it, `ingest.py`,
  `read.py`.
- **Boundary**: `tests/test_boundaries.py` gains a rule that no module in
  `weir.providers`, `weir.focus` or `weir.model` imports `weir.store` or
  `psycopg`. Connectors keep depending only on `weir.model` and the shared
  readers.

### Modified: `weir.cli`

- **Current state**: `weir report` reads the five folders through `_sources`
  and `_fetch_all`.
- **Changes**:
  - `weir db migrate` is added.
  - `weir sync --from --to` is added. It takes the folder flags and
    environment variables that `report` uses today, plus `--scope` (default
    `default`) **(assumption)**.
  - `weir report` reads the store (R6). With the recommended answer to owner
    question A2 it loses its folder flags; with the other answer it keeps
    them as a second mode (see Report Flow).
  - The folder checks move to `sync` unchanged: the same folder given for
    two sources, and one provider found in two folders.
- **Files**: `src/weir/cli.py`, `README.md`. The exact command surface is
  written into README with each slice. There is no contract document yet
  **(assumption: README stays the CLI contract, as U1 records)**.

### Modified: `weir.model` and the readers (R7 only)

`CostRecord` gains `provenance`. `basis` widens to the four FR-2 values.
Amounts become optional only when `provenance == "unknown"`. Readers set
provenance: billed amounts are `reported`, and the Databricks list-price
amounts are `estimated`. The readers' refusals do not change.

## Data Model

Release 1 needs the following schema, all in schema `weir`. Comments mark the
migration that adds each part. `NUMERIC` has no precision or scale limit, so
the database stores exactly what the reader parsed; the Databricks, Anthropic and
OpenAI readers bound amounts to fewer than 20 whole digits and at most 40
places. The FOCUS readers (Azure, Google Cloud) check only that a cost is
finite today, so a cost such as `1E+200` is accepted; slice R17 adds the same
bound to them before R5 loads anything. There is no `float` anywhere.

```sql
-- 0001_foundation (R4)
CREATE SCHEMA IF NOT EXISTS weir;

CREATE TABLE weir.schema_migration (
    version     integer PRIMARY KEY,
    name        text NOT NULL,
    checksum    text NOT NULL,            -- sha256 of the file as applied
    applied_at  timestamptz NOT NULL DEFAULT now()
);

-- A source is one connector reading one billing scope (FR-10).
CREATE TABLE weir.source (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    connector   text NOT NULL,            -- 'azure', 'gcp', 'databricks', 'anthropic', 'openai'
    scope       text NOT NULL DEFAULT 'default',
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (connector, scope)
);

-- One provider's charges come from one connector only, as `_fetch_all` enforces
-- today for folders. Several scopes of that connector may each hold them (FR-10).
CREATE TABLE weir.provider_owner (
    provider_name text PRIMARY KEY,
    connector     text NOT NULL
);

CREATE TABLE weir.ingest_run (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    weir_version  text NOT NULL,
    window_start  date NOT NULL,
    window_end    date NOT NULL CHECK (window_end > window_start),   -- half-open
    started_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz
);

-- FR-12: per source, the period fetched (the run window), rows read, outcome, notes.
CREATE TABLE weir.ingest_read (
    run_id     bigint NOT NULL REFERENCES weir.ingest_run,
    source_id  bigint NOT NULL REFERENCES weir.source,
    location   text NOT NULL,             -- the folder as given; lives only in the operator's database
    outcome    text NOT NULL CHECK (outcome IN ('ingested', 'refused')),
    rows_read  integer NOT NULL CHECK (rows_read >= 0),
    error      text,
    notes      text[] NOT NULL DEFAULT '{}',   -- the reader's `notes`, e.g. uncovered days
    PRIMARY KEY (run_id, source_id),
    CHECK ((outcome = 'refused') = (error IS NOT NULL))
);

-- FR-7: an immutable snapshot of one source's lines for one charge day.
CREATE TABLE weir.revision (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id     bigint NOT NULL REFERENCES weir.source,
    charge_day    date NOT NULL,
    revision_no   integer NOT NULL CHECK (revision_no >= 1),
    content_hash  text NOT NULL,          -- hex sha256, see "Natural key and content hash"
    hash_version  smallint NOT NULL,
    line_count    integer NOT NULL CHECK (line_count > 0),
    run_id        bigint NOT NULL REFERENCES weir.ingest_run,
    UNIQUE (source_id, charge_day, revision_no)
);

-- FR-12 per day: what this run did to each day of its window.
CREATE TABLE weir.ingest_day (
    run_id       bigint NOT NULL,
    source_id    bigint NOT NULL,
    charge_day   date NOT NULL,
    outcome      text NOT NULL CHECK (outcome IN ('first', 'unchanged', 'revised', 'empty')),
    rows_read    integer NOT NULL CHECK (rows_read >= 0),
    revision_id  bigint REFERENCES weir.revision,   -- current revision after this read, if any
    PRIMARY KEY (run_id, source_id, charge_day),
    FOREIGN KEY (run_id, source_id) REFERENCES weir.ingest_read
);

CREATE TABLE weir.cost_line (
    revision_id          bigint NOT NULL REFERENCES weir.revision,
    line_no              integer NOT NULL,   -- order as read; not part of identity
    line_hash            text NOT NULL,
    provider_name        text NOT NULL,
    service_name         text NOT NULL,
    charge_period_start  timestamptz NOT NULL,
    charge_period_end    timestamptz NOT NULL,
    billed_cost          numeric NOT NULL,   -- NOT NULL dropped in 0002
    effective_cost       numeric NOT NULL,   -- NOT NULL dropped in 0002
    billing_currency     text NOT NULL CHECK (billing_currency ~ '^[A-Z]{3}$'),
    sub_account_id       text,
    resource_id          text,
    tags                 jsonb NOT NULL DEFAULT '{}',
    basis                text NOT NULL
        CHECK (basis IN ('billed', 'amortized', 'list', 'api_equivalent')),   -- FR-2
    PRIMARY KEY (revision_id, line_no),
    CHECK (charge_period_end > charge_period_start)
);

CREATE VIEW weir.current_revision AS
    SELECT DISTINCT ON (source_id, charge_day) *
    FROM weir.revision
    ORDER BY source_id, charge_day, revision_no DESC;

-- 0002_provenance (R7): FR-3
ALTER TABLE weir.cost_line
    ADD COLUMN provenance text NOT NULL DEFAULT 'reported'
        CHECK (provenance IN ('reported', 'configured', 'estimated', 'unknown')),
    ALTER COLUMN billed_cost DROP NOT NULL,
    ALTER COLUMN effective_cost DROP NOT NULL,
    ADD CHECK ((provenance = 'unknown') = (billed_cost IS NULL AND effective_cost IS NULL));
UPDATE weir.cost_line SET provenance = 'estimated' WHERE basis = 'list';
ALTER TABLE weir.cost_line ALTER COLUMN provenance DROP DEFAULT;

-- 0003_provisional (R8): FR-9
ALTER TABLE weir.revision ADD COLUMN provisional_until timestamptz;  -- NULL: final
-- The backfill applies the same per-connector rule as ingest (see R8).
```

Notes:

- Every period is half-open. `ingest_run.window_*` are UTC dates: `--from`
  is included and `--to` is not, exactly as in `weir report`.
- FR-30: no statement deletes or updates `revision`, `cost_line` or the run
  tables. Superseded revisions stay as history.
- Indexes in 0001: `revision (source_id, charge_day, revision_no)` comes from
  the unique constraint, plus `revision (charge_day)` and
  `cost_line (revision_id)`, which the primary key prefix already covers.
  At release 1 volumes, nothing else is needed **(assumption)**.

### Natural key and content hash

- **Natural key** of a revision unit: `(source_id, charge_day)`, where a source
  is `(connector, scope)`. Of a revision: `(source_id, charge_day, revision_no)`.
- **Line hash**: the SHA-256 of a canonical JSON array of the line's
  `CostRecord` fields:
  - `provider_name`, `service_name`;
  - the start and end as UTC ISO 8601;
  - both amounts as normalized fixed-point strings, so `1.10` and `1.1` hash
    alike;
  - `billing_currency`, `sub_account_id`, `resource_id`;
  - the tags as a sorted object;
  - `basis`, and `provenance` from R7.
- **Content hash** of a day: `sha256` over its line hashes, sorted and
  concatenated. It is computed in SQL from the staged lines. Because the lines
  are sorted first, it treats them as a multiset: the order of rows and files
  does not matter, but a duplicated line does.
- **When the encoding changes.** `hash_version` records which encoding was
  used. If it differs from the code's (for example, when R7 adds
  provenance), ingest recomputes the current revision's hash from its stored
  lines before comparing. A re-read after an upgrade is then "unchanged"
  whenever the backfill matches what the reader now emits.

## Ingest Flow (`weir sync`)

For each source given, in a fixed order:

1. Begin a transaction. Take `pg_advisory_xact_lock` on the source, so that two
   runs at once serialize instead of racing for `revision_no`.
2. Run the reader's `fetch(start, end)` unchanged. Compute each line's hash in
   Python and stream the line into a temporary staging table with `COPY`.
3. If `fetch` raises (`RuntimeError`, `ValueError`, `OSError`, as the CLI
   catches today), roll back. In a new transaction, record `ingest_read` with
   outcome `refused`, the message, and the number of rows read before the
   refusal. Nothing from that source is kept.
4. Check provider ownership. A staged provider owned by another connector
   refuses this source with the message `_fetch_all` gives today. An unowned
   provider is claimed for this source's connector. Another scope of the same
   connector may hold the same provider; each scope keeps its own revision
   series, so two Azure billing scopes that both report `Microsoft` both load.
   Two scopes must never hold the same charges, though. A staged charge day
   whose (provider, sub-account) key already has lines in the current
   revision of another scope of the same connector refuses this source, as
   the Azure reader refuses overlapping files today (slice 3). A missing
   sub-account is a key value of its own. The message follows slice 3:
   `sync: overlapping charge days in scopes '<a>' and '<b>' for <provider> /
   <sub-account> on <day>`. This catches an Azure billing-account export
   loaded beside a subscription export under it, and one folder loaded under
   two scope names. A scope reloading its own days is not an overlap.
5. For each charge day in the window, compare the staged content hash with
   `current_revision`. Then record `ingest_day`:
   - **first**: no current revision exists. Insert revision 1 and its lines.
   - **unchanged**: same hash. Insert nothing.
   - **revised**: a different hash. Insert revision n+1 and its lines.
   - **empty**: no staged lines. Insert nothing, and keep any earlier revision.
6. Record `ingest_read` as `ingested` with the rows read and the reader's
   `notes`, then commit.

When every source is done, set `finished_at` and print a run summary
(FR-12). For each source, it gives:

- the window;
- the rows read;
- the days first seen, unchanged, revised and empty;
- the reader's notes;
- any refusal.

The command exits 0 when every source was ingested, 1 when any source was
refused, and 2 on usage errors, as `argparse` already does.

This differs on purpose from `weir report`'s all-or-nothing output (FR-49):
a refused source keeps nothing, while the other sources in the run commit.
R5 adds this behaviour to the PRD as a new requirement.

## Report Flow (`weir report`, R6)

1. Connect, and check that the schema is at the code's migration version.
   Otherwise exit 1 with "run weir db migrate".
2. Stream the current lines whose `charge_day` falls in `[from, to)` through a
   server-side cursor, as `CostRecord`s, into `weir.report.totals`. Output
   formats, `--budget` and exit codes 0, 1 and 3 do not change.
3. Notes are derived from the data rather than from reader objects:
   - "Databricks amounts are list prices" when list-basis Databricks lines are
     present;
   - the Azure Databricks double-count note when both kinds are present;
   - one line per source with days in the window that have no revision (gaps);
   - one line per source whose latest load in the window was refused, saying
     its figures are from earlier revisions and may be stale.
4. R7: lines with provenance `unknown` are left out of the totals, and each
   currency's count of them is printed. R8: the table and the CSV gain a
   `provisional` column. A row is provisional when any revision behind it has
   `provisional_until` later than now.

**Owner question A2 is open.** This design follows the recommendation that
`weir report` reads only the store and folders go through `weir sync`, so
there is one code path. If the owner chooses instead to let `weir report` keep
reading folders directly, R6 keeps today's folder path as a second mode. In
that mode, it cannot show revisions, provisional marks or gaps, so FR-7,
FR-9 and FR-12 hold only on the store path. The cross-source provider check
must then either refuse a report that mixes folders and the store or span
both. Every report test runs twice, once for each mode. `psycopg` could then
become an optional extra, so that folder-only users keep a standard-library
install. Nothing in the schema or ingest changes.

## Security

- **Authentication**: `WEIR_DATABASE_URL` comes only from the environment.
  The password goes in the URL or the driver's standard variables, which the
  operator's infrastructure sets. Weir never logs the URL. Error messages print
  the driver's message, which libpq writes without the password
  **(assumption, to be checked by a test in R4)**.
- **Authorization**: one role that owns schema `weir` is enough for release 1.
  An operator may give `weir report` a read-only role, since it issues only
  `SELECT` **(assumption)**.
- **Data protection**: the operator sets TLS through `sslmode` in the URL, and
  `verify-full` is recommended for remote hosts. Queries use bound parameters
  only. Migrations are static files.
- **Public repository**: tests use synthetic fixtures and a throwaway database
  named by the test harness. No real URL, host or figure is committed
  (FR-27).

## Testing

- **CI**: `.github/workflows/checks.yml` gains a `services: postgres` container
  (`postgres:15`, with a health check) and sets `WEIR_TEST_DATABASE_URL` for
  the job. The job steps stay `uv sync --locked` and `make check`.
- **Local skip, CI failure**: `tests/conftest.py` skips store tests when
  `WEIR_TEST_DATABASE_URL` is unset. When `CI` is set and the URL is missing,
  it fails them instead, so CI cannot pass by skipping. Tests use their own
  variable, so they can never touch an operator's `WEIR_DATABASE_URL`.
- **Isolation**: each test module creates a database with a random name,
  migrates it, and drops it afterwards.
- **Property tests** (Hypothesis, added as a dev-only dependency
  **(assumption)**), over generated synthetic `CostRecord` sets:
  - *Replay*: any number of re-ingests of the same records gives the totals of
    a single pass, and no new revisions.
  - *Conservation*: the totals from the store equal `weir.report.totals` over
    the latest records read directly.
  - *Restatement*: reading A then B gives B's totals, with A kept as the
    previous revision.
  - *Order*: shuffling rows and files does not change the content hash.
- **Migration tests**: migrating an empty database; migrating a second time
  does nothing; refusing a migration whose checksum differs from the one
  applied; refusing a database newer than the code; each migration applies on
  top of data written by the previous one; the migration files are loaded
  from the installed package.
- **Boundary test**: the extended `tests/test_boundaries.py` rule described
  above.

## Migration and Rollback

- **Backward compatibility**: R4 and R5 add commands but change nothing.
  With the recommended answer to A2, R6 is the breaking step for
  `weir report` users, who must run `weir sync` first. With the other answer,
  nothing breaks.
  README and the release notes say so.
- **Data migration**: none from files. The first `weir sync` over the
  operator's existing folders loads their history.
- **Rollback**: migrations run in transactions (PostgreSQL DDL is
  transactional), so a failed migration leaves the schema as it was.
  There are no reverse migrations. A bad migration is followed by a corrective
  one. Dropping schema `weir` and re-ingesting from the folders rebuilds
  everything except revision history whose files the operator no longer holds.

## Rollout

Each slice is one small draft pull request on `main`, in this order.

| Slice | Delivers | Acceptance tests (named after the PRD sketches) |
|---|---|---|
| R4 foundation | `psycopg` dependency, `weir.store` connect and migrate, `0001_foundation`, `weir db migrate`, CI Postgres service, `conftest.py` skip and fail rule, boundary rule | `test_migrate_empty_database`, `test_migrate_twice_is_a_no_op`, `test_refuses_edited_migration`, `test_refuses_newer_schema`, `test_store_tests_fail_in_ci_without_database` |
| R5 ingest | `weir sync`, staging, revisions, provider ownership, run summary; `report` still reads folders; needs R17 | `test_fr10_two_scopes_of_one_connector_both_load`, `test_fr10_overlapping_scopes_are_refused`, `test_fr7_same_export_ingested_twice` (a 3-line fixture: totals equal a single pass, no second revision), `test_fr7_restatement_is_a_recorded_revision`, `test_fr12_run_reports_periods_rows_and_gaps`, `test_refused_source_keeps_nothing`, replay and order property tests |
| R6 report from the store | `weir report` reads the store; reads only the store if A2 takes the recommended option, or keeps folders as a second mode otherwise; notes derived from data | `test_fr7_report_unchanged_after_reingest`, a conservation property test (store totals equal folder totals for every fixture already in `tests/data`) |
| R7 basis and provenance | `CostRecord.provenance`, four bases, `0002_provenance`, unknown left out of totals and counted | `test_fr3_line_with_no_price` (shown unknown, excluded from totals, counted), `test_fr2_bases_never_summed_together` |
| R8 provisional periods | `0003_provisional`, a per-connector revision window applied at ingest, `provisional` column in the report | `test_fr9_latest_day_incomplete` (a day still inside the window is marked provisional) |

The per-connector revision windows in R8 are still to be confirmed against
each provider's documentation **(assumption)**. Proposed values:

- Azure and Google Cloud: until the 5th day after the month closes;
- Databricks: 3 days (FR-39);
- Anthropic and OpenAI: 2 days.

**Prerequisites**: R4 waits for this design to merge. R5 to R8 each wait for
the one before. R7 also closes alignment slice 11.

## Risks

| Risk | Prob | Impact | Mitigation |
|------|------|--------|------------|
| Day-level hashing revises whole days for one changed line | M | L | Storage only; the totals stay correct; revisit if volume grows |
| A reader's empty day hides a real restatement to zero | L | M | Recorded as an empty day in the run and shown as a gap in the report; fixed once readers report coverage |
| The scale-to-zero wake time exceeds the connect timeout | M | L | A generous `connect_timeout` in the URL; documented in README |
| The R7 backfill does not match what the readers emit | L | L | A one-time recorded revision per day, which is still correct; a test pins the backfill |
| Owner chooses the other A2 option | M | M | The paragraph above; schema and ingest do not change |
