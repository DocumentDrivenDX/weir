# Weir implementation plan

Status: draft. **(assumption)** marks inferred items. No dates are committed.

## Current state (verified)

The Azure connector reads local FOCUS CSV exports (loose files, gzipped or
plain, plus validated manifest runs selecting the newest run per export and
period), `weir report` totals them by day, provider, sub-account and currency,
and overlapping charge days across sources are refused so nothing counts twice.
The GCP connector reads CSV exports of the BigQuery FOCUS view and checks each
export run against the manifest its query writes. The Anthropic and OpenAI
connectors read saved cost report responses, one folder per report. The
Databricks connector reads saved usage and list-price query results. `weir
providers` lists all five. Tests pass under `make check`; `weir report --budget`
exits with code 3 when a currency's billed-cost or list-price total is over its limit.

## First connector: Azure, from FOCUS CSV exports

Why this one:

- Azure Cost Management exports FOCUS natively, so the connector is parsing
  plus filtering, with almost no mapping logic. It proves the model end to end.
- It can be built and fully tested from a small synthetic CSV and the stdlib.
  No SDK, no account, no network.
- The parser (`weir.focus`) is shared: the GCP FOCUS view and any FOCUS file
  from another vendor reuse it. One slice unlocks two connectors.
- The others need live API or SQL access to verify, or invent more mapping
  (Databricks, Anthropic, OpenAI).

### Later read-only access (do not request now)

When the owner is ready: an Azure Cost Management export in FOCUS format is
written to a storage container (the operator's infrastructure repo creates
it). Weir then needs only a read identity on that container (the built-in
Storage Blob Data Reader role at container scope) and its name in an
environment variable. No subscription-level role is required for the
file-based reader. Direct Cost Management API access (Cost Management Reader)
is a separate, later option. **(assumption: the role names are from Azure's
documentation as remembered; verify before use.)**

## Sequence

1. **Slice 1:** FOCUS CSV reader and Azure connector from local files — **built**
   ([spec](../03-slices/slice-01-azure-focus-csv.md)).
2. `weir report`: totals by provider, sub-account, day, per currency (R3) — **built**.
3. **Slice 3:** overlapping exports and safe re-reads (R6) — **built**
   ([spec](../03-slices/slice-03-overlapping-exports.md)).
4. GCP connector reusing `weir.focus` against a CSV export of the FOCUS view —
   **built**, not yet tried on a real export
   ([spec](../03-slices/slice-04-gcp-focus-csv.md)).
5. Blob download for Azure behind an optional extra (R4).
6. Anthropic cost report connector from recorded JSON responses (R8) —
   **built**, not yet tried on a real response
   ([spec](../03-slices/slice-06-llm-cost-reports.md)). It reads the analytics
   cost report, and the legacy one for older days.
7. OpenAI costs connector from recorded JSON responses (R8) — **built**, not
   yet tried on a real response (same spec).
8. Budgets with exit code (R7) — **built**.
9. Databricks connector from saved query results (R9) — built; reads the
   `system.billing.usage` / `system.billing.list_prices` query as local CSV.

## Store (release 1)

Design: [ADR-001 PostgreSQL store](adr/ADR-001-postgresql-store.md) and [TD-001 store technical design](technical-designs/TD-001-postgresql-store.md).

## Housekeeping found

- Done: `AGENTS.md` is a symbolic link to `CLAUDE.md`, so the instructions
  have one source.

## Owner decisions

1. **Where a path to exports comes from.** Settled: `WEIR_AZURE_FOCUS_DIR`
   or `--azure-dir`; nothing environment-specific is committed.
2. **FOCUS version to support.** Superseded 2026-12-25: accept FOCUS 1.0 and
   1.2 by name and refuse any other version with a clear error (FR-34),
   decided by the coordinator on the owner's behalf. Until slice R14 builds
   it, `read_focus_csv` requires the 1.0 column names and ignores unknown
   columns.
3. **erg integration.** Recommend deferring; keep the boundary document as is.
4. **Python floor.** Weir is 3.11+, erg 3.8+. Recommend leaving as is.
