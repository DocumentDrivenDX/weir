---
ddx:
  id: concerns
  authoring:
    home: repo
  links: [prd]
---
# Project Concerns: Weir

Selections follow `workflows/references/concern-resolution.md`. Source is
`shipped-default` unless stated. The repository's CLAUDE.md and CONTRIBUTING.md
already fix the stack, so those rows are `operator-override`.

## Active Concerns

| Concern | Source | Areas | Why Active | Key Practices |
|---------|--------|-------|------------|---------------|
| python-uv (operator-override) | library | all | Scaffold is Python 3.11+ with uv, ruff, strict pyright, pytest | `make check` gates every commit; locked dependencies; connectors read credentials from the environment |
| testing | library (shipped-default) | all | Money and attribution arithmetic must be proven | Synthetic fixtures only; property tests for conservation and replay safety; store tests run against real Postgres (CI service container), not SQLite |
| verification | library (shipped-default) | all | Reports must reconcile to provider totals | Reconciliation checks per source |
| modularity-and-encapsulation | library (shipped-default) | all | Connectors must stay independent of the core | Connectors depend on `weir.model` and the shared reader helpers (`weir.focus`, `weir.providers.exports`, `weir.providers.cost_reports`); the helpers import only the model and each other, never `weir.cli` or the registry; no connector imports another, directly or through a helper; `tests/test_boundaries.py` checks static imports and refuses relative and dynamic ones |
| code-shape-ceilings | library (shipped-default) | all | Keeps a small tool small | Greenfield ceilings |
| security-owasp | library | area:connector | Reads credentials and sensitive spend data | Read-only identities; no secrets in the repo; no real billing data in fixtures |
| scope-discipline | library | all | The goal is "tightly scoped"; erg's growth is the cautionary case | Non-goals in the vision are enforced; new capability enters through the parking lot |
| resilience | library | area:connector | Provider APIs rate-limit and publish late | Backoff, incremental fetch, provisional recent periods; prefer file exports to rate-limited query APIs |
| relational-data-modeling | library (shipped-default) | area:store | PostgreSQL holds charges, attribution catalog and rule versions | Stable keys; numeric(money) columns, never float; migrations in the repo; idempotent upserts on source identity and revision |

## Project Overrides

| Concern | Practice | Override | Authority |
|---------|----------|----------|-----------|
| python-uv | Build backend | hatchling, distribution `novirhiza-weir`, import and CLI `weir` | Existing scaffold |

## Slot Selections

| Slot | Filler | Source |
|------|--------|--------|
| language-runtime | python-uv | operator-override (scaffold) |
| datastore | PostgreSQL (project-owned filler) | operator-override, 2026-12-10 |
| architecture-style | None selected | No signal yet |

## Pruned From Seeded Defaults

| Concern | Reason |
|---------|--------|
| o11y-otel | Run-to-completion CLI, no service. Revisit if a scheduled service is added. |
| a11y-wcag-aa, e2e-playwright | No user interface in scope |

## Area Labels

- `area:connector` — one provider or source reader
- `area:model` — CostRecord and FOCUS mapping
- `area:attribution` — rules, allocation, projects
- `area:store` — local persistence
- `area:report` — reports, alerts, exports
- `area:cli` — command line

## Concern Conflicts

| Conflict | Resolution |
|----------|------------|
| Postgres as the store vs near-zero idle cost | Weir takes a connection string and owns only its schema; the operator picks scale-to-zero or an existing instance (PRD FR-25) |
| Zero idle cost vs reading a warehouse-backed usage table | Prefer exports; any warehouse read is one batched, incremental query with its cost stated in the connector docs. Databricks is read by one daily query on an existing smallest warehouse and Weir records that cost as a line of its own (PRD FR-38) |
