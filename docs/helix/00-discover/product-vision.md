---
ddx:
  id: product-vision
  authoring:
    home: repo
  links: [weir.research.requirement-sources]
---

# Product Vision

## Mission Statement

Weir puts every usage-billed cost (clouds, data platforms, AI APIs, coding agents) into one record format and attributes each to a user, client and project, so a team learns what it spends while the spend is happening, not from the invoice.

## Positioning

For small engineering teams and consultancies that spend on several clouds, data platforms, AI providers and coding agents and cannot say who or what caused last month's bill,
Weir is a lightweight cost ledger that normalizes billing data to the FOCUS open standard and joins it to an attribution model.
Unlike a cloud console (one vendor), a commercial FinOps platform (a service to buy and run) or erg (agent sessions on machines only),
Weir spans every billing source, keeps its own cost near zero, and keeps client and project attribution in the operator's rules, not in the vendor's tags.

## Vision

Every dollar of consumption spend is a `CostRecord` with a known basis (billed, amortized, estimated or unknown) and a known owner (user, client, project, or explicitly unattributed). A change in spend is visible within days. A commitment that is burning down faster than planned is visible long before it runs out. A client can be shown exactly their own cost and no one else's.

**North Star**: Any usage-billed charge, from any source, is attributed and reportable within one day of the provider publishing it.

## User Experience

An operator points Weir at read-only credentials for each source and runs `weir sync` on a schedule. Weir reads each provider's billing export or usage report, writes FOCUS records to a PostgreSQL database, applies the operator's attribution rules and writes a short report.
On Monday the operator sees spend by client and project for the past week, what changed against the baseline, how much of each prepaid commitment remains, and a list of charges nobody owns. One of those is a new always-on service that began on Thursday. The operator assigns it to a project with a rule, previews the effect, and applies it. The same view, filtered to one client, goes to that client.

## Target Market

| Attribute | Description |
|-----------|-------------|
| Who | Engineering leads and operators at teams of about 5 to 50 who run consumption-billed services for themselves and for clients |
| Pain | Costs sit in several consoles and invoices, in different units. Attribution takes hand-written queries. Budgets alert on the wrong thing. |
| Current Solution | Provider consoles, spreadsheets, one-off investigations, monthly invoice review |
| Why They Switch | A surprise bill. Weir-class tooling is out of reach for a small team, and the surprise cost hours of expert time to explain. |

## Key Value Propositions

| Value Proposition | Customer Benefit |
|-------------------|------------------|
| One FOCUS-shaped record for every source | Sum and compare spend across Azure, Google Cloud, Databricks, Anthropic, OpenAI and coding agents without translating units |
| Attribution rules the operator owns | Answer "which client, which project, which person" the same way for every provider |
| Billed and amortized cost side by side, with commitment burn-down | Prepaid commitments stop hiding growth |
| Explicit basis and provenance on every amount | Unknown stays visible; estimates are never added to invoices |
| Near-zero idle cost | The tool that watches spend does not become spend |

## Success Definition

These goals guide priorities and imply no delivery gate.

| Metric | Target |
|--------|--------|
| Time from a provider publishing a charge to Weir attributing it | Under one day |
| Spend with a known owner | 95% or more of cost, with the rest listed as unattributed |
| Reconciliation to the provider's own invoice or report, per source and period | Within 1%, with the gap itemized |
| Weir's own running cost | Under 1% of the spend it reports |
| Time to add a source | Days, not weeks, by writing one connector |

## Non-Goals

- Not an agent session or host-telemetry collector. erg owns capture; Weir may read erg's records.
- Not a dashboard server or hosted service in its first versions. Weir is a command-line tool and files.
- Not billing-grade chargeback or invoicing. Weir supports showback with reconciliation.
- Not a cost-optimization or architecture-modelling tool. It supplies real costs to such analysis.
- Not a monitor of resource configuration (idle compute, schedules). That reads provisioning APIs, not billing. See the parking lot.
- Not a place to create billing exports, identities or budgets in providers. That is the operator's infrastructure work.
- No real account data in this repository.

## Why Now

FOCUS now covers SaaS and PaaS billing data and, from version 1.3, commitments and data recency, so a common record format exists for the first time. AI APIs and agents have made consumption billing the fastest-growing and least predictable line item for small teams. A recent investigation showed how costly late discovery is, and how long it takes to explain by hand.

## Carried from the earlier draft

An earlier, lighter draft of this vision was written alongside the first connectors. Its principles and boundaries still hold and are kept here.

- Billed data is the source of truth; estimates are labelled as such.
- FOCUS columns, `Decimal` money, half-open timezone-aware periods.
- Read-only access, credentials from the environment at run time.
- The repository is public: synthetic fixtures only, no deployment configuration.
- Weir is not a local usage ledger for coding agents. That is erg (see [boundary](../01-frame/erg-boundary.md)).
- Weir is not a hosted service. It is a library and a command line.

