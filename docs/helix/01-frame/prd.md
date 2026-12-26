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
Release 1 covers the five built readers (Azure, Google Cloud, Databricks, Anthropic, OpenAI) and the PostgreSQL store; the owner decided both on 2026-12-25. Release 1 also includes attribution rules and the weekly report (P0 items 4 and 5), and `weir report` reads only from the store; the owner decided both on 2026-12-25. Alerting comes after release 1.
This document is a first draft from the sources recorded in the research note. Every number is a hypothesis until the operator confirms it.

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

1. Release 1: connectors for Azure, Google Cloud, Databricks, Anthropic and OpenAI that yield `CostRecord`s (owner decision, 2026-12-25: all five built readers).
2. Release 1: the PostgreSQL store of FR-25 (owner decision, 2026-12-25: the store is part of release 1).
3. Basis and provenance on every amount; unknown is never zero.
4. Attribution rules with preview, versioning, an unattributed remainder and conservation of totals.
5. A weekly spend report by client, project and source, with attribution coverage.
6. Replay-safe, incremental ingest that tolerates rate limits and late data.
7. The built report command contract (FR-44 to FR-51). Built; owner to confirm it as P0, since it includes `--budget`, which R7 below lists as P1.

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

### Subsystem: Azure Connector

- **FR-34** — The Azure connector reads the FOCUS cost and usage details files that the operator's own Azure export writes to storage. Weir documents the export but never creates it. The connector names the FOCUS versions it accepts and rejects a file in a version it does not know. Azure offers more than one version of this file, and they differ in details such as date formatting.
- **FR-35** — The Azure cost query API is a fallback that fills a gap the files leave, never the main path. It is called with backoff and one scope at a time, because it rate-limits.
- **FR-36** — For spend on Azure Databricks, Azure's invoiced amount is the money of record. Databricks usage rows attribute that amount to workspaces, jobs, identities and tags, and never add to the total (FR-17).
- **FR-37** — Tags on Azure charges, including tags that serverless usage policies add to Azure billing records, are attribution evidence. A charge with no tag is unknown, not unassigned by default.

### Subsystem: Databricks Connector

These requirements rest on Databricks' own documentation, captured in the evidence project (see References). The pages are the AWS editions; the Azure editions are not yet compared (see Open Questions).

- **FR-28** — The Databricks connector reads the billable usage system table, whose records attribute usage to resources, identities and products, and keeps the resource, identity, tag and product columns as attribution evidence.
- **FR-29** — Where a usage line carries no cost, the connector estimates it from the list price in force over the usage period and labels it a list-price estimate, and it prefers the platform's precomputed cost table once its coverage is confirmed.
- **FR-30** — The platform's usage data is subject to retention policies, so Weir keeps its own history from the first run.
- **FR-31** — Weir reports, for each product, the share of usage that carries an attribution tag and lists the largest untagged usage.
- **FR-32** — Tags from serverless usage policies reach only serverless usage that starts after a policy change, are not applied to classic compute, and are not inherited by pipelines triggered by jobs, so Weir treats a missing tag as unknown attribution and resolves classic compute by other evidence such as the compute owner.
- **FR-33** — A user who holds several usage policies and selects none gets the first one alphabetically, so Weir treats a policy tag as evidence of attribution and not as proof of it.
- **FR-38** — Weir reads the usage tables with one incremental query per run on an existing smallest-size warehouse, and records the cost of that read as a cost line of its own, so the tool's overhead is visible.
- **FR-39** — Usage records reach the platform's tables after a delay, so recent days are provisional.
- **FR-40** — Usage that ran before a tag was added stays untagged. Weir does not back-fill tags into history; a later mapping rule may attribute it.

### Subsystem: Google Cloud Connector

- **FR-41** — The Google Cloud connector reads the FOCUS usage cost export in BigQuery, which is in Preview. It falls back to the detailed usage cost export, which carries resource-level cost, when the FOCUS export is absent.
- **FR-42** — The operator enables the export for each billing account. Weir never enables it. A billing account with no export is reported as a gap, not as zero cost.
- **FR-43** — An export holds data only from when it was enabled, unless the dataset is in a multi-region location, which exports from the start of the previous month. Weir cannot recover earlier history and states the earliest date it holds for each billing account.

### Subsystem: Attribution

- **FR-13** — The operator maintains a catalog of users, clients and projects with stable IDs; names are labels, not keys. The catalog is configuration owned by the operator, not by this repository.
- **FR-14** — Versioned rules bind observed resources, tags, accounts and identities to catalog entries. A rule change is previewed before it applies.
- **FR-15** — Allocation resolves per charge and effective time. A resource that moves between projects contributes to each in turn. Explicit weighted splits are supported.
- **FR-16** — The sum of allocated amounts plus the unassigned remainder equals the source total. Conflicting rules leave a charge unassigned with a reason.
- **FR-17** — Duplicates are removed before allocation. Spend visible at more than one layer is counted once, with the layers recorded. Where a cloud invoice and a platform's own usage report describe the same spend, the invoice is the money of record and the platform rows only attribute it (FR-36).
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

### Subsystem: Report Command

These requirements state the command-line contract that is built and that README describes.

- **FR-44** — `weir report --from YYYY-MM-DD --to YYYY-MM-DD` reads a half-open window: both dates are midnight UTC, `--from` is included and `--to` is not. A charge is in the window when its charge period starts inside it, and it counts in full on the UTC day it starts. A `--to` that is not after `--from` is a bad argument.
- **FR-45** — The report groups amounts by day, provider, sub-account, billing currency and basis (`billed` or `list`), prints each amount exactly as summed, never rounded and never as a float, and never adds two currencies or two bases together. Table output ends with one `TOTAL <currency>` line per currency for billed amounts and a separate `TOTAL LIST <currency>` line for list-price amounts.
- **FR-46** — `--format csv` writes the same rows as CSV under the header `day,provider,account,currency,billed,effective,basis`, with an empty account where there is no sub-account and no total lines. A window with no costs writes only the header in CSV and nothing in table output, and says so on stderr.
- **FR-47** — `--budget CURRENCY=AMOUNT` sets a limit for one currency over the window: three capital letters, then digits with an optional decimal part. It is repeated for other currencies; one currency given twice is a bad argument. The billed total and the list-price total of that currency are each compared with the limit, separately and never summed. A total strictly over the limit is a breach and is reported on stderr. A budget whose currency has no costs in the report is reported on stderr as not tested and does not change the exit code. Budgets are compared after the report is printed.
- **FR-48** — The exit code is 0 on success with no budget breached, 1 when the data could not be read, 2 for a bad argument and 3 when a budget is breached. Reading fails, among other causes, when no source folder is given, when two sources share one folder, and when one provider's charges appear in two sources' folders.
- **FR-49** — Output is all or nothing. Every record from every source is read and checked before anything is printed, so a read failure prints one `weir:` line naming the cause on stderr, no figures, and exits 1.
- **FR-50** — A reader can pass notes to the operator, such as that Databricks amounts are list prices, that a run folder holds files its manifest does not list, that days in the window have no saved Databricks run, or that Azure's bill may already hold Azure Databricks costs. After a successful read Weir prints each note on stderr as a `weir:` line and never on stdout, so CSV output stays clean; a note does not change the exit code.
- **FR-51** — Sums keep 100 significant digits, so nothing rounds away. Every reader refuses an amount with more than 20 whole digits or more than 40 decimal places; the Anthropic reader's own bound on amounts in cents falls within this. A refused amount is a read failure (FR-49). Not yet built for the FOCUS readers (Azure, Google Cloud), which today refuse only a cost that is not a finite number, so a cost such as `1E+200` is accepted and can round at 100 digits.

## Acceptance Test Sketches

| Requirement | Scenario | Input | Expected Output |
|-------------|----------|-------|-----------------|
| FR-7 | Same export ingested twice | Fixture export with 3 lines | Totals equal a single pass |
| FR-3 | Line with no price | Usage line missing a rate | Shown unknown, excluded from totals, counted |
| FR-16 | Overlapping rules | Two rules claim one resource | Charge unassigned with reason; totals conserved |
| FR-17 | Same call in two layers | A cloud invoice line and a platform line for one serving call | One counted, both layers recorded |
| FR-21 | Prepay running out | Amortized draw exceeds plan | Projected exhaustion date shown; billed cost still near zero |
| FR-20 | Two runs after one spike | Daily series with one jump | One alert, not two |
| FR-32 | Classic compute usage with no policy tag | A usage line with a cluster ID and no tags | Attribution unknown from tags; owner evidence offered; not assigned silently |
| FR-9 | Latest day incomplete | Export dated yesterday | Marked provisional |
| FR-34 | Export in an unknown FOCUS version | A fixture file with an unrecognized version | Rejected with the version named; nothing ingested |
| FR-36 | Databricks spend seen on the invoice and in usage rows | A fixture invoice line and three usage rows for it | Invoice total counted once; the rows split it by workspace; totals conserved |
| FR-38 | A day's usage read | A fixture warehouse run | One incremental query; a read-cost line recorded |
| FR-42 | Billing account with no export | A fixture account list with no export dataset | Reported as a gap; cost not shown as zero |
| FR-49 | One damaged file among good ones | A folder with one valid and one malformed export | Exit 1, one `weir:` line on stderr, nothing on stdout |
| FR-47 | Billed and list totals under one budget | USD billed 10 and USD list 10 with `--budget USD=15` | Exit 0; neither total is over, and they are not summed |

## Technical Context

Current decisions, recorded without making them.

- **Language/Runtime**: Python 3.11+, uv, strict pyright, ruff, pytest (scaffold).
- **Data/Storage**: PostgreSQL, decided by the operator on 2026-12-10. Weir connects through a connection string taken from the environment at run time and owns its schema and migrations. Weir is hosting-agnostic and needs only the connection string; where the database runs is the operator's deployment choice. ADR-001 (`docs/helix/02-design/adr/ADR-001-postgresql-store.md`, proposed) chooses stock PostgreSQL 15 or later with no extensions. See the idle-cost risk.
- **APIs**: Azure Cost Management exports (FOCUS), Google Cloud Billing export to BigQuery, Databricks `system.billing.usage` and `system.billing.list_prices`, Anthropic Admin API cost and usage reports, OpenAI organization usage and cost APIs, erg ledger.
- **Platform Targets**: macOS and Linux; run from cron, a CI schedule or a small cloud job.

## Constraints, Assumptions, Dependencies

### Constraints

- **Technical**: Provider APIs rate-limit and publish late. Some usage tables need a compute resource to read.
- **Technical**: Persistence is PostgreSQL. Tests need a real Postgres (service container in CI), not a substitute engine.
- **Business**: Single maintainer; open source, MIT OR Apache-2.0.
- **Legal/Compliance**: Public repository. No real account data, no content capture.

### Assumptions

- FOCUS 1.2 or later is the right schema, but Azure's export tops out at a preview of 1.2 and Google Cloud's FOCUS export is in Preview (see open question).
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
| Azure cost query API throttles a multi-scope pass | High | Medium | FR-34 and FR-35: read exports first; the API only fills gaps, with backoff |
| The operator's Google Cloud billing export starts late, so history before it cannot be recovered | High | Medium | FR-42 and FR-43; the operator enables the export early so history starts accumulating |
| Usage policy and tag gaps leave much Databricks spend untagged | High | Medium | FR-31, FR-32, FR-37 and FR-40; report coverage and treat missing tags as unknown |
| Real data reaches the public repo | Medium | High | CLAUDE.md rules, synthetic fixtures, pre-commit review |

## Open Questions

- [x] Which Postgres hosting meets FR-25 (nothing billing while idle): scale-to-zero managed service, a shared instance the operator already runs, or local? — not Weir's to decide: Weir is hosting-agnostic, needs only a connection string from the environment and keeps no always-on process (ADR-001, `docs/helix/02-design/adr/ADR-001-postgresql-store.md`). Where the database runs is the operator's deployment choice.
- [ ] Which Postgres versions and extensions may Weir require (for example partitioning, `pg_cron`)? — proposed in ADR-001 (`docs/helix/02-design/adr/ADR-001-postgresql-store.md`): stock PostgreSQL 15 or later, with no extensions. Settles when that ADR is accepted.
- [ ] Which FOCUS release does Weir normalize to (1.2 or 1.3)? — blocks FR-1; a technical choice for slice R14, now that the accepted input versions are decided (below)
- [ ] How does Weir read erg: its SQLite ledger read-only, an export file, or an API? — blocks the erg connector
- [ ] Can Anthropic and OpenAI reports attribute by key, project or user without extra mapping? — blocks FR-14 for those sources
- [x] Can Databricks billing be exported without a running warehouse? — decided 2026-12-11: no; read with one daily incremental query on an existing smallest warehouse and record its cost (FR-38). An export job inside the operator's Databricks is parked.
- [ ] Where do the attribution catalog and rules live, and in what format? — blocks FR-13
- [ ] Where do alerts go in the first version that has alerting (email, Slack webhook, file)? — blocks FR-23; not needed for release 1, since alerting comes later
- [ ] Is showback enough, or must a client invoice rest on Weir's numbers? — changes FR-24's bar
- [ ] The Azure Databricks pages on tagging and serverless usage policies agree with the AWS pages for the points in FR-32, FR-33, FR-37 and FR-40. Does the Azure edition of the system-table cost page, including the precomputed cost table, also agree? — blocks FR-28 to FR-31 being final
- [ ] The platform's precomputed cost table is in Beta: does it cover what Weir needs, and is it stable enough to depend on? — blocks FR-29
- [ ] Two Databricks cost-control videos were supplied but their text is not captured. Supply transcripts if requirements should rest on them. — blocks nothing
- [x] Is anomaly alerting in scope for release 1, or only reports? — decided 2026-12-25 by the owner: alerting comes later; release 1 reports only.
- [x] Reconcile this PRD with what is built. The connectors on `main` read saved export files and query results offline, use only the standard library and keep no database; this PRD calls for a PostgreSQL store (FR-25) and Azure exports read from storage (FR-34). Which of FR-1 to FR-43 does the built code already meet, and is the store a release 1 requirement or a later one? — decided 2026-12-25 by the owner: the store is part of release 1. What is built is marked in "Built to date", and the built report contract is FR-44 to FR-51.
- [x] Release 1 sources: the operator chose Azure and Databricks on 2026-12-11. Does release 1 still include Anthropic, as the P0 list and the three-source success criterion assume? — decided 2026-12-25 by the owner: release 1 covers all five built readers (Azure, Google Cloud, Databricks, Anthropic, OpenAI).
- [ ] Do the operator's Databricks workspaces share one metastore, so that one query per metastore covers all of them (FR-38)? — blocks the Databricks read design
- [ ] How much of the Azure bill for classic compute (VMs, disks, network) can be tied to a Databricks workspace or job through Azure tags and managed resource groups? — blocks FR-36 for classic compute
- [ ] Which Azure export scope should Weir read: one per billing account, or one per subscription? — blocks FR-10 for Azure
- [x] Which FOCUS versions does Weir accept? — decided 2026-12-25 by the coordinator on the owner's behalf, the owner having no view: accept FOCUS 1.0 and 1.2 by name and refuse any other version with a clear error (FR-34). This replaces the plan's earlier "1.0 column names required".
- [x] A1. Is attribution (FR-13 to FR-18, P0 item 4) and the weekly report (P0 item 5) part of release 1? — decided 2026-12-25 by the owner: yes, include them.
- [x] A2. Once the store exists, does `weir report` read only the store? — decided 2026-12-25 by the owner: yes, store only. Export folders are loaded with `weir sync`; `weir report` loses its folder flags when it moves to the store (slice R6).

## Built to date

A lighter draft of the requirements was written alongside the first connectors, which are already on `main`. Its table is kept here as a record, with the status of each item checked against the code on 2026-12-25; the functional requirements above are the governing ones. The built report contract is stated as FR-44 to FR-51. The plan in `docs/helix/02-design/plan.md` and the specs in `docs/helix/03-slices/` describe the built connectors.

Priority: P0 = needed for the first useful release, P1 = next, P2 = later.

| ID | Requirement | P | Status |
|---|---|---|---|
| R1 | Each connector yields `CostRecord` for a half-open period `[start, end)` | P0 | built: every reader selects charges that start in the window |
| R2 | Connectors work offline from recorded or exported files, so they are testable without accounts | P0 | built: all five readers take a local folder |
| R3 | `weir report` totals cost by provider, sub-account and day, per currency | P0 | built: also by basis, as table or CSV |
| R4 | Live access is read-only; credentials come from the environment | P0 | not built: Weir makes no network call and takes no key |
| R5 | Money is `Decimal`; no silent currency mixing | P0 | built: currencies and bases are totalled apart |
| R6 | Records are deduplicated when an export is re-read | P1 | built: the newest run is chosen and overlapping data refused, never counted twice |
| R7 | Budgets and thresholds with a non-zero exit code when breached | P1 | built: `--budget`, exit code 3 |
| R8 | Anthropic and OpenAI connectors via their admin cost APIs | P1 | partly built: readers of saved report responses, no API call |
| R9 | Databricks connector via billing system tables | P1 | partly built: reads saved query results, aggregated, no live query |
| R10 | Reconciliation against erg estimates ([boundary](erg-boundary.md)) | P2 | not built |
| R11 | Acting on a breach (alerts, key limits) | P2 | not built: a breach only sets the exit code |

## References

Captured into the evidence project at `evidence/` on 2026-12-10 (Databricks, AWS editions) and 2026-12-11 (Azure and Google Cloud pages). Page dates are as the pages state them.

- Databricks, "Monitor costs using system tables", <https://docs.databricks.com/aws/en/admin/usage/system-tables> (page updated 2026-12-04).
- Databricks, "Usage dashboards", <https://docs.databricks.com/aws/en/admin/account-settings/usage> (page updated 2026-10-26).
- Databricks, "Attribute usage with serverless usage policies", <https://docs.databricks.com/aws/en/admin/usage/budget-policies> (page updated 2026-09-28; Public Preview).
- Databricks, "Empower Your Workspace with Databricks Compute Policies" (product tour page), <https://www.databricks.com/resources/demos/tours/lakehouse-platform/create-cluster-policy-to-restrict-users>.
- Microsoft, "FOCUS cost and usage details file schema", <https://learn.microsoft.com/en-us/azure/cost-management-billing/dataset-schema/cost-usage-details-focus>.
- Microsoft, "Tag compute and workloads for cost attribution" (Azure Databricks), <https://learn.microsoft.com/en-us/azure/databricks/getting-started/starter-journey/cost-monitoring/tag-compute-and-jobs>.
- Microsoft, "Attribute usage with serverless usage policies" (Azure Databricks), <https://learn.microsoft.com/en-us/azure/databricks/admin/usage/budget-policies>.
- Google, "Export Cloud Billing data to BigQuery", <https://docs.cloud.google.com/billing/docs/how-to/export-data-bigquery>.
- Google, "Understand the Cloud Billing data tables in BigQuery", <https://docs.cloud.google.com/billing/docs/how-to/export-data-bigquery-tables>.
- Two Databricks videos on cost control and on system tables were supplied. Their text is not captured, so nothing here rests on them.

## Success Criteria

- One report shows a week of spend across at least three sources, with every amount's basis and provenance.
- Re-running ingest changes no totals.
- Allocated amounts plus the unassigned remainder equal each source total.
- The repository holds no real account data.
