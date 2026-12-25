---
ddx:
  id: alignment-2026-12-24
  authoring:
    home: repo
  links: [prd, product-vision]
kind: alignment
---

# Alignment and work queue, 2026-12-24

Scope: desired state (`docs/helix/`: vision, PRD, concerns, parking lot, plan,
slices 1, 3, 4, 6, 7) against implementation (`src/weir/`, `tests/`, CI, open
pull requests and branches) at `main` 65a2223.

## Summary

1. Code meets every built slice spec (1, 3, 4, 6, 7) and the plan. `make check`
   passes locally (326 tests at 65a2223) and CI on `main` is green.
2. The PRD runs far ahead of the code. Attribution, provenance, the
   PostgreSQL store, alerting, reconciliation and FOCUS version checks are
   specified but not built. The PRD itself asks for this to be reconciled
   before design.
3. Code is ahead of the specs on reporting details: CSV output, budget
   semantics, exit codes, `TOTAL LIST`, the `basis` field and the `notes`
   channel are specified only in README.
4. A few documents are stale: precision 60 against 100, the fetch Protocol
   docstring says "overlaps" where every reader uses start-containment,
   the plan still lists the AGENTS.md duplicate as open (it is a symbolic
   link), and one concern's wording does not match the shared reader modules.
5. Untested specified behaviour: nothing checks that the slice 7 Databricks
   query agrees with its reader (the GCP query is checked). CI action pins and
   the lock are one release behind.

At 65a2223 nothing was in flight: no open pull requests, and every remote
branch already merged.

Weir is a stdlib-only Python CLI; its dev-only `pyright[nodejs]` runs in
development and CI only.

## Findings

### Specs behind code (UNDERSPECIFIED)

- U1. `--format csv`, `--budget` (list-price comparison, the "not tested"
  note, the duplicate-currency error), exit codes 0/1/2/3 and the "no figures
  on failure" contract are in README and slice 3 only. The PRD says only R7,
  "non-zero exit".
- U2. `CostRecord.basis` (`billed`, `list`) is not a FOCUS column. FR-2 names
  four bases: billed, amortized, list-price estimate, API-equivalent.
- U3. The `notes` side channel between providers and the CLI is undocumented.
- U4. Decimal bounds in `providers/exports.py` (20 whole digits, 40 places)
  are tested but stated nowhere.
- U5. `weir --version` and `python -m weir` are undocumented and untested.

### Code behind specs (INCOMPLETE). Every item waits on PRD reconciliation (Q1).

- I1. FR-3 provenance, FR-5 identity evidence: no fields.
- I2. FR-7 replay safety by recorded revision, FR-8 incremental and backoff,
  FR-9/FR-39 provisional marking: the readers refuse instead of marking.
- I3. FR-11 read cost, FR-12 per-source fetch report (partial, Databricks
  only), FR-38 read-cost line.
- I4. FR-34 FOCUS version accept and reject: no version check; the reader
  takes 1.0 column names.
- I5. FR-28, FR-31 to FR-33, FR-40: the saved Databricks result is aggregated
  and has no tag, identity or resource columns (DIVERGENT from FR-28).
- I6. FR-41 detailed-export fallback, FR-42 gap for an account with no export,
  FR-43 earliest date held.
- I7. FR-13 to FR-18 attribution and FR-19 to FR-24 reporting and alerting:
  nothing built.
- I8. FR-25 and concerns: no PostgreSQL store, no CI Postgres service, no
  property tests for conservation and replay.
- I9. Plan step 5: Azure blob download behind an extra is not built.
- I10. None of the 12 acceptance sketches in the PRD has a test.

### Specified and untested

- T1. The slice 7 Databricks export query is not checked against the reader,
  unlike the GCP query (`tests/test_gcp.py`, which also checks that the README
  and slice 4 copies are equal).
- T2. Concern "no connector imports another" has no import-boundary test.
- T3. Withdrawn: all 12 slice 3 diagnostics are asserted exactly, in
  `tests/test_azure.py` and `tests/test_cli.py`.

### Stale or broken

- S1. `src/weir/report.py:48` says sums use 60 digits; the code uses 100
  (`report.py:17`, `cli.py:63`). `tests/test_cli.py:272` repeats the 60 in its
  name and comment, and `tests/test_report.py:125` in a comment.
- S2. `src/weir/providers/__init__.py:23` says `fetch` yields charges whose
  period overlaps `[start, end)`. Every reader yields charges whose start falls
  in the window, as slice 1 specifies.
- S3. The plan's "Housekeeping found" says `AGENTS.md` duplicates
  `CLAUDE.md` and is not fixed. `AGENTS.md` is a symbolic link to
  `CLAUDE.md`, so there is one source; only the note is stale. Corrected in
  this change.
- S4. The PRD summary puts Google Cloud in release 2, yet the Google Cloud and
  OpenAI readers are built. The "Built to date" table carries no status. Both
  wait on Q1 and Q2.
- S5. The modularity concern says connectors depend on `weir.model` only.
  Readers also import the shared helpers `weir.focus`,
  `weir.providers.exports` and `weir.providers.cost_reports`, which are not
  connectors.
- S6. Pins: `actions/checkout@v4` (latest v7), `astral-sh/setup-uv@v6`
  (latest v10), lock one patch behind (ruff 0.17.7 → 0.17.8, pygments).
- CI: green on `main`; no failing checks.

### Simplification (advisory)

- The GCP export SQL is kept in both README and slice 4; a test holds them
  equal. Keep it as it is: README is the operator copy, and the test removes
  the drift risk.

## Work queue

Ranked. "Ready" means the slice can start now without an owner decision.

| # | Slice | Closes | Proof | Size | Model | Depends on | Files | Ready |
|---|---|---|---|---|---|---|---|---|
| 1 | Correct stale docstrings: precision 100, fetch selects by charge start | S1, S2 | `make check`; docstrings and test name match code | XS | Sonnet | none | `src/weir/report.py`, `src/weir/providers/__init__.py`, `tests/test_cli.py`, `tests/test_report.py` | ready |
| 2 | Mark the plan's AGENTS.md housekeeping item done | S3 | diff | XS | Sonnet | none | `docs/helix/02-design/plan.md` | done in this change |
| 3 | Refresh pins: GitHub Actions majors and `uv lock --upgrade` | S6 | CI green on the PR | XS | Sonnet | none | `.github/workflows/checks.yml`, `uv.lock` | ready |
| 4 | Test that the slice 7 Databricks query writes what the reader reads | T1 | new test; `make check` | S | Sonnet | none | `tests/test_databricks.py` | ready |
| 5 | Import-boundary test; reword the modularity concern to name the shared helper modules | T2, S5 | new test; `make check` | S | Sonnet | none | `tests/test_boundaries.py` (new), `docs/helix/01-frame/concerns.md` | ready |
| 6 | Test `--version` and `python -m weir`; document them in README | U5 | tests; `make check` | XS | Sonnet | none | `tests/test_cli.py`, `README.md` | ready |
| 7 | Withdrawn: the slice 3 diagnostics are already asserted | T3 | n/a | n/a | n/a | n/a | n/a | not needed |
| 8 | Reconcile the PRD with what is built: mark R1 to R11 with status, fold the CLI contract (U1 to U4) into FRs, fix the release text | S4, U1 to U4 | align re-run shows no DIVERGENT | M | Opus | Q1, Q2 | `docs/helix/01-frame/prd.md` | after Q1, Q2 |
| 9 | Feature specs and user stories (HELIX `frame`) for release 1 | PRD open items | validate against templates | M | Opus | 8 | `docs/helix/01-frame/features/` (new) | after 8 |
| 10 | FOCUS version accept and reject in `weir.focus` (FR-34) | I4 | FR-34 sketch as a test | S | Sonnet | Q3 | `src/weir/focus.py`, `tests/test_focus.py` | after Q3 |
| 11 | Provenance and basis on `CostRecord` (FR-2, FR-3) | I1, U2 | FR-3 sketch as a test | M | Opus | 8, ADR | `src/weir/model.py`, readers, `report.py` | after 8 |
| 12 | Design: store, schema, migrations; CI Postgres service | I8 | ADR, design review | L | Opus | Q4, Q5 | `docs/helix/02-design/` | after Q4, Q5 |
| 13 | Attribution catalog, rules, allocation, coverage (FR-13 to FR-18) | I7 | FR-16, FR-17 sketches as tests | L | Opus | 12, Q6 | new `src/weir/attribution/` | after 12 |
| 14 | Databricks per-resource usage with tags and identity (FR-28, FR-31 to FR-33) | I5 | FR-32 sketch | M | Opus | 8 | `src/weir/providers/databricks.py`, slice 7 | after 8 |
| 15 | Google Cloud gap and earliest-date reporting (FR-42, FR-43) | I6 | FR-42 sketch | S | Sonnet | 8 | `src/weir/providers/gcp.py` | after 8 |

Slice 2 is done in this change. Slices 1, 3, 4 and 5 are built in this
round as draft pull requests, which with this one makes five. Slice 6 is
built in the next round; slice 7 is withdrawn.

## Release 1 queue (2026-12-25)

The owner answered Q1 and Q2 on 2026-12-25: the PostgreSQL store is part of
release 1, and release 1 covers all five built readers. Slices 1 to 6 are
merged and slice 7 is withdrawn. The store has no contract or design yet, so
its design comes first. Ranked; "ready" means it can start now.

| # | Slice | Closes | Proof | Size | Model | Depends on | Files | Ready |
|---|---|---|---|---|---|---|---|---|
| R1 | Record the answers and this queue | Q1, Q2 | review | XS | Opus | none | this file | building |
| R2 | Reconcile the PRD: release 1 is five readers plus the store, R1 to R11 marked, CLI contract (U1 to U4) as FRs, settled questions closed (was 8) | S4, U1 to U4 | align re-run | M | Opus | none | `docs/helix/01-frame/prd.md` | building |
| R3 | Store design: ADR for persistence, technical design for schema, migrations, ingest, replay safety and tests (was 12) | I8 | design review | M | Opus | none | `docs/helix/02-design/` (new ADR and design) | building |
| R4 | Store foundation: driver dependency, connection string from the environment, migrations, `weir db migrate`, Postgres service in CI | I8 | tests on a real Postgres in CI | M | Opus | R3 merged | `pyproject.toml`, `uv.lock`, new `src/weir/store/`, `.github/workflows/checks.yml` (also touched by another session's open PR) | after R3 |
| R5 | `weir ingest`: load reader records into the store, replay-safe by recorded revision, one run record per source (FR-7, FR-12) | I2, I3 | FR-7 sketch as a test | M | Opus | R4 | `src/weir/store/`, `src/weir/cli.py` | after R4 |
| R6 | `weir report` from the store | I8 | report tests on the store | S | Sonnet | R5, A2 | `src/weir/cli.py`, `src/weir/report.py` | after R5, A2 |
| R7 | Basis and provenance on every amount (FR-2, FR-3) (was 11) | I1, U2 | FR-3 sketch as a test | M | Opus | R3 | `src/weir/model.py`, readers, `report.py` | after R3 |
| R8 | Provisional periods marked, not only refused (FR-9, FR-39) | I2 | FR-9 sketch as a test | S | Sonnet | R5 | readers, store | after R5 |
| R9 | Feature specs and user stories for release 1 (was 9) | PRD open items | validate against templates | M | Opus | R2 | `docs/helix/01-frame/features/` (new) | after R2 |
| R10 | Attribution design: catalog, versioned rules, preview, unassigned remainder | I7 | design review | M | Opus | R3, A1 | `docs/helix/02-design/` | after R3, A1 |
| R11 | Attribution build (FR-13 to FR-18) (was 13) | I7 | FR-16, FR-17 sketches as tests | L | Opus | R10, R5 | new `src/weir/attribution/` | after R10 |
| R12 | Weekly report by client, project, source and basis, with coverage (FR-18, FR-19) | I7 | report tests | M | Sonnet | R11 | `src/weir/report.py`, `src/weir/cli.py` | after R11 |
| R13 | Databricks per-resource usage with tags and identity (FR-28, FR-31 to FR-33) (was 14) | I5 | FR-32 sketch | M | Opus | R10 | `src/weir/providers/databricks.py`, slice 7 | after R10 |
| R14 | FOCUS version accept and reject (FR-34) (was 10) | I4 | FR-34 sketch as a test | S | Sonnet | A3 | `src/weir/focus.py`, `tests/test_focus.py` | after A3 |
| R15 | Google Cloud gap and earliest date held (FR-42, FR-43) (was 15) | I6 | FR-42 sketch | S | Sonnet | R5 | `src/weir/providers/gcp.py`, store | after R5 |
| R16 | Weir's own read cost as a cost line (FR-11, FR-38) | I3 | FR-38 sketch | S | Sonnet | R5 | readers, store | after R5 |

After release 1 (P1 and later, not started): anomaly alerts and delivery
(FR-20, FR-23), commitment burn-down (FR-21), client-scoped report (FR-22),
reconciliation report (FR-24), cross-layer duplicates beyond the current note
(FR-17, FR-36), Azure blob download (plan step 5), Google Cloud
detailed-export fallback (FR-41).

Settled here as technical choices: Q4, because Weir needs only a connection
string and hosting is the operator's choice under FR-25 (the design documents
the options); Q5, stock PostgreSQL 15 or later with no extensions; Q6, the
catalog and rules are a file passed by path at run time and kept in the
operator's own repository (FR-13, FR-26), format chosen in R10; Q7, alerting
is P1 in the PRD and so not in release 1.

New owner questions A1 to A3 follow the earlier ones.

## Owner questions

- Q1. Answered 2026-12-25: the store is part of release 1.
  Is the PostgreSQL store a release 1 requirement, or does release 1 ship
  the current offline file readers and add the store later? Recommendation:
  ship release 1 offline and store-free. Bring in the store with attribution,
  which is the first feature that needs history.
- Q2. Answered 2026-12-25: all five built readers. Release 1 sources: the PRD says Azure, Databricks and Anthropic. A later
  choice says Azure and Databricks. Google Cloud and OpenAI are already built.
  Recommendation: release 1 covers all five built readers, since they exist
  and are tested, and the release text says so.
- Q3. Which FOCUS version(s) should Weir accept: 1.0 only, as built, or 1.0
  and 1.2? This reopens a settled decision: `plan.md` "Owner decisions" item 2
  records "Settled: 1.0 column names required". FR-34 asks for named versions
  and rejection of unknown ones, which that decision does not give.
  Recommendation: accept 1.0 and 1.2 by named version and reject
  others (FR-34). Choose 1.2 or 1.3 as the normalization target after
  checking the spec.
- Q4. Where should the database run: a scale-to-zero managed service, a shared
  instance, or local? Recommendation: a shared instance the operator already
  runs, so Weir adds no idle cost.
- Q5. Which Postgres versions and extensions may Weir require?
  Recommendation: stock Postgres 15 or later, with no extensions.
- Q6. Where do the attribution catalog and rules live, and in what format?
  Recommendation: a TOML file in the operator's infrastructure repo, passed by
  path at run time.
- Q7. Is anomaly alerting in v1, or only reports? Recommendation: reports
  only in v1; alerting is P1.
- A1. Release 1 holds the store and the five readers. Does it also hold the
  rest of the PRD's P0 list: attribution rules and the weekly report by client
  and project? Recommendation: yes, since the PRD lists them as must-have and
  the store exists to serve them.
- A2. Once the store exists, should `weir report` still read export folders
  directly, or only the store, with folders read by `weir ingest`?
  Recommendation: only the store, so there is one code path; this changes the
  documented `weir report --*-dir` flags.
- A3. Q3 above, on FOCUS versions, is still open.
