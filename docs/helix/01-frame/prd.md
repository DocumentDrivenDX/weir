---
ddx:
  id: prd
  authoring:
    home: repo
  links: [product-vision, weir.research.requirement-sources]
kind: product
---

# Product Requirements Document

## Summary

Weir is a command-line tool that reads billing data from clouds (Azure, Google Cloud), a data platform (Databricks), AI APIs (Anthropic, OpenAI) and coding-agent ledgers (erg), normalizes it to FOCUS records, and attributes each charge to a user, client and project through operator-owned rules.
It serves operators of small teams and consultancies. It exists because spend is discovered at invoice time, prepaid commitments hide growth, and attribution takes hand-written queries.
It runs as a scheduled one-shot job on PostgreSQL with near-zero idle cost. Top measures: charges attributed within a day, 95% of cost with a known owner, reconciliation within 1% of provider totals.
This document is a first draft from two sources, recorded in the research note. Every number is a hypothesis until the operator confirms it.

## Problem and Goals

### Problem

A team using several clouds, a data platform, two AI providers and coding agents has spend in five consoles with different units, dimensions and delays. Cost is explained only by hand: in the observed case an operator spent hours of queries to learn that one prepaid commitment had masked four months of growth, and that a handful of always-on services under person-level identities caused most of the bill. The budgets that existed fired every month and were ignored. The same investigation could not say which client or project the spend belonged to without more queries.

### Goals

1. One FOCUS-shaped record for every charge from every supported source, with an explicit basis and provenance.
2. Attribution of each charge to user, client and project by rules the operator owns, with unattributed spend visible.
3. Spend changes and commitment burn-down visible within days, routed where several people see them.
4. Weir costs almost nothing to run and holds no real account data in its repository.

### Success Metrics

All targets are hypotheses for the operator to confirm.

| Metric | Target | Measurement Method |
|--------|--------|--------------------|
| Publish-to-attributed latency | Under 1 day | Compare provider publish time to ledger time per source |
| Cost with a known owner | 95% or more | Attribution coverage report |
| Reconciliation to provider totals | Within 1% per source and period, gap itemized | Reconciliation report |
| Weir running cost | Under 1% of reported spend | Operator's own bill, counted by Weir |
| Time to add a connector | Days | Contributor trial |

### Non-Goals

See the vision. In short: no session or host capture, no server or dashboard in early versions, no chargeback-grade invoicing, no optimization modelling, no resource-configuration monitoring, no creating provider exports or budgets. Deferred items are in `docs/helix/01-frame/parking-lot.md`.

## Users and Scope

### Primary Persona: Platform operator

**Role**: Engineer who owns cloud and AI accounts for a small team or a consultancy.
**Goals**: Know weekly what was spent, by whom and for which client. Catch a bad trend in days.
**Pain Points**: Hand-built queries per provider. Alerts that fire constantly. Prepaid commitments that hide growth.

### Secondary Persona: Client or project lead

**Role**: Person who owns a client engagement or a project.
**Goals**: See the cost of their own work and nothing else.
**Pain Points**: Learns of cost from the operator after the fact.

### User Needs

| Need | Importance | Evidence | Confidence | Status |
|------|------------|----------|------------|--------|
| See all spend in one place and one unit | high | Source 1 findings 5, 10, 12 | high | assumed |
| Spot a spend change within days | high | Source 1 findings 1, 3 | high | assumed |
| Know commitment balance and burn rate | high | Source 1 finding 2 | high | assumed |
| Attribute to client and project | high | Source 1 finding 11; erg attribution model | medium | assumed |
| Show a client only their own cost | medium | Source 1 finding 11 | low | assumed |

## Requirements

### Must Have (P0)

1. Connectors for Azure, Databricks and Anthropic that yield `CostRecord`s; one more for Google Cloud or OpenAI if the first three prove the model.
2. Basis and provenance on every amount; unknown is never zero.
3. Attribution rules with preview, versioning, an unattributed remainder and conservation of totals.
4. A weekly spend report by client, project and source, with attribution coverage.
5. Replay-safe, incremental ingest that tolerates rate limits and late data.

### Should Have (P1)

1. Anomaly detection on daily spend against an observed baseline, with alert delivery to a shared channel.
2. Commitment burn-down and projected exhaustion.
3. Cross-layer duplicate detection (the same spend seen in a cloud invoice, a data platform and an AI provider).
4. A connector for erg's records and the remaining listed providers.
5. A client-scoped report.

### Nice to Have (P2)

1. A per-unit-of-work view when sources report units.
2. Export of the FOCUS dataset for other tools.

## Functional Requirements

### Subsystem: Cost Record and Provenance

- **FR-1** — Every charge is a `CostRecord` whose columns follow a named FOCUS release; provider-specific columns are not added.
- **FR-2** — Each amount states its basis: billed, amortized (effective), list-price estimate, or API-equivalent. Amounts of different bases are never summed into one total.
- **FR-3** — Each amount states its provenance: reported, configured, estimated or unknown. Unknown is excluded from totals and counted.
- **FR-4** — Money is decimal in the billing currency. A currency conversion states its rate and date; unconverted currencies are reported separately.
- **FR-5** — A charge keeps the caller or creator identity as evidence, separate from the billing owner. Conflicting identity evidence stays unknown.

### Subsystem: Ingestion and Connectors

- **FR-6** — A connector reads a provider's own billing export or usage report with read-only credentials taken from the environment at run time. It never reads credential files and never captures prompt or response content.
- **FR-7** — Ingest is replay-safe: re-reading a source, or a provider restating a period, never changes totals except through a recorded revision.
- **FR-8** — Ingest is incremental by charge period. A connector backs off when rate-limited and resumes where it stopped.
- **FR-9** — Periods the provider may still revise are marked provisional in every report.
- **FR-10** — Several billing scopes per provider (accounts, profiles, subscriptions, organizations) are supported and kept separable.
- **FR-11** — Each connector states what its read costs on the provider side. A read that needs a compute resource is one batched, incremental query.
- **FR-12** — A run reports, per source, the periods fetched, the rows read and any gap.

### Subsystem: Attribution

- **FR-13** — The operator maintains a catalog of users, clients and projects with stable IDs; names are labels, not keys. The catalog is configuration owned by the operator, not by this repository.
- **FR-14** — Versioned rules bind observed resources, tags, accounts and identities to catalog entries. A rule change is previewed before it applies.
- **FR-15** — Allocation resolves per charge and effective time. A resource that moves between projects contributes to each in turn. Explicit weighted splits are supported.
- **FR-16** — The sum of allocated amounts plus the unassigned remainder equals the source total. Conflicting rules leave a charge unassigned with a reason.
- **FR-17** — Duplicates are removed before allocation. Spend visible at more than one layer is counted once, with the layers recorded.
- **FR-18** — A report states attribution coverage and lists the largest unattributed charges.

### Subsystem: Reporting and Alerting

- **FR-19** — A weekly report shows spend by client, project, source and basis, change against the prior period, and attribution coverage.
- **FR-20** — Daily spend is compared with an observed baseline. A significant departure raises one alert per new condition, not one per run.
- **FR-21** — For each commitment, the report shows balance, burn rate and projected exhaustion, using amortized cost.
- **FR-22** — Reports can be scoped to one client and show nothing about others.
- **FR-23** — Alerts and the weekly report can be delivered to a shared destination, not only to one person.
- **FR-24** — Reconciliation compares Weir's totals to each provider's own totals for the same period and itemizes the difference.

### Subsystem: Operation

- **FR-25** — Weir runs as a scheduled one-shot command and holds no always-on process of its own. Its PostgreSQL database may be one the operator already runs or one that scales to zero; Weir never requires a database that bills while idle for Weir alone.
- **FR-26** — Deployment-specific configuration (which accounts, budgets, credential sources) is supplied at run time and is never committed here.
- **FR-27** — Tests and examples use synthetic data. The repository carries no real tenant, account, workspace or project identifiers, no real cost figures and no real billing export.

## Acceptance Test Sketches

| Requirement | Scenario | Input | Expected Output |
|-------------|----------|-------|-----------------|
| FR-7 | Same export ingested twice | Fixture export with 3 lines | Totals equal a single pass |
| FR-3 | Line with no price | Usage line missing a rate | Shown unknown, excluded from totals, counted |
| FR-16 | Overlapping rules | Two rules claim one resource | Charge unassigned with reason; totals conserved |
| FR-17 | Same call in two layers | A cloud invoice line and a platform line for one serving call | One counted, both layers recorded |
| FR-21 | Prepay running out | Amortized draw exceeds plan | Projected exhaustion date shown; billed cost still near zero |
| FR-20 | Two runs after one spike | Daily series with one jump | One alert, not two |
| FR-9 | Latest day incomplete | Export dated yesterday | Marked provisional |

## Technical Context

Current decisions, recorded without making them.

- **Language/Runtime**: Python 3.11+, uv, strict pyright, ruff, pytest (scaffold).
- **Data/Storage**: PostgreSQL, decided by the operator on 2026-12-10. Weir connects through a connection string taken from the environment at run time and owns its schema and migrations. Hosting is the operator's choice; see Open Questions and the idle-cost risk.
- **APIs**: Azure Cost Management exports (FOCUS), Google Cloud Billing export to BigQuery, Databricks `system.billing.usage` and `system.billing.list_prices`, Anthropic Admin API cost and usage reports, OpenAI organization usage and cost APIs, erg ledger.
- **Platform Targets**: macOS and Linux; run from cron, a CI schedule or a small cloud job.

## Constraints, Assumptions, Dependencies

### Constraints

- **Technical**: Provider APIs rate-limit and publish late. Some usage tables need a compute resource to read.
- **Technical**: Persistence is PostgreSQL. Tests need a real Postgres (service container in CI), not a substitute engine.
- **Business**: Single maintainer; open source, MIT OR Apache-2.0.
- **Legal/Compliance**: Public repository. No real account data, no content capture.

### Assumptions

- FOCUS 1.2 or later is the right schema (see open question).
- Providers publish at least daily.
- No open tool already covers Databricks and AI-provider usage in FOCUS (one search, weak evidence).

### Dependencies

- The FOCUS specification.
- Operator-created read-only identities and exports in each provider.
- A PostgreSQL database and a Python driver (Weir's first runtime dependency).
- erg for agent-session records.

## Risks

| Risk | Probability | Impact | Mitigation |
|------|-------------|--------|------------|
| Scope grows toward erg's size | High | High | Non-goals and parking lot; scope-discipline concern |
| AI-provider reports lack the dimensions needed to attribute | Medium | High | Attribution by key, project or workspace mapping; report unattributed spend explicitly |
| Reading Databricks usage needs a warehouse and costs money | Medium | Medium | Prefer exports; one batched daily query |
| Double counting across layers | High | High | FR-17 and a fixture for each known pair |
| A dedicated Postgres instance bills by the hour and becomes the idle cost Weir exists to expose | Medium | Medium | FR-25; document scale-to-zero and shared-instance options; Weir reports its own database cost |
| Real data reaches the public repo | Medium | High | CLAUDE.md rules, synthetic fixtures, pre-commit review |

## Open Questions

- [ ] Which Postgres hosting meets FR-25 (nothing billing while idle): scale-to-zero managed service, a shared instance the operator already runs, or local? — blocks deployment design, ask the operator
- [ ] Which Postgres versions and extensions may Weir require (for example partitioning, `pg_cron`)? — blocks the schema design
- [ ] Which FOCUS release to target (1.2 or 1.3)? — blocks FR-1, check the spec
- [ ] How does Weir read erg: its SQLite ledger read-only, an export file, or an API? — blocks the erg connector
- [ ] Can Anthropic and OpenAI reports attribute by key, project or user without extra mapping? — blocks FR-14 for those sources
- [ ] Can Databricks billing be exported without a running warehouse? — blocks FR-11 for that connector
- [ ] Where do the attribution catalog and rules live, and in what format? — blocks FR-13
- [ ] Where do alerts go in the first version (email, Slack webhook, file)? — blocks FR-23
- [ ] Is showback enough, or must a client invoice rest on Weir's numbers? — changes FR-24's bar
- [ ] Is anomaly alerting in scope for v1, or only reports? — sets P0 against P1

## Success Criteria

- One report shows a week of spend across at least three sources, with every amount's basis and provenance.
- Re-running ingest changes no totals.
- Allocated amounts plus the unassigned remainder equal each source total.
- The repository holds no real account data.
