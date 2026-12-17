---
ddx:
  id: weir.research.requirement-sources
  authoring:
    home: repo
  links: [product-vision]
---

# Research note: where Weir's requirements come from

Two sources shaped the first requirements: an incident-driven cost investigation
of a Microsoft Azure bill that was mostly Databricks, and the design of erg, a
sibling tool that measures coding-agent usage. This note records what each
source showed, without real account identifiers or cost figures; the repository
is public. Figures are described by shape ("an order of magnitude over the
monthly budget"), never copied.

## Source 1: an Azure bill investigation (2026-12)

An operator asked why a cloud bill had risen about twenty-fold in two months.
The investigation took many hours of manual queries and produced these
findings, each a requirement on Weir.

| # | What happened | What Weir must therefore do |
|---|---|---|
| 1 | The bill was understood only when the invoice arrived, weeks after the spend began. | Ingest at daily grain or finer and flag a change within days, not at month end. |
| 2 | A prepaid commitment paid for growing usage for four months. Invoices and budgets counted billed cost, so growth was invisible until the prepay ran out. | Carry billed and amortized (effective) cost side by side; track commitment burn-down and projected exhaustion. |
| 3 | Budgets were set far below normal spend, fired every month, and were ignored. | Alert against an observed baseline and forecast, not a fixed number; one alert per new problem. |
| 4 | Alerts went to one person's inbox. | Route to a shared channel; produce a periodic summary. |
| 5 | Cost was attributable to a workspace only after hand-written queries. The real drivers were a SQL warehouse, always-on apps, a scheduled job and model serving, each under an identity or tag. | Attribute each line to the finest dimension the source gives (resource, product, run-as identity, tag) and map those to user, client and project. |
| 6 | The same Anthropic usage appeared in the cloud invoice, in the data platform's usage table and (potentially) in the AI provider's own report. | Detect and net out spend seen at two layers; never add them. |
| 7 | Automated tools running under a person's identity made agent traffic look like human use. | Keep the caller identity as evidence and report "unattributed or ambiguous" explicitly instead of guessing. |
| 8 | The cost API rate-limited the investigation (HTTP 429), and the latest day or two were incomplete. | Read from exports where possible, fetch incrementally, back off, and mark recent periods as provisional. |
| 9 | The usage table for the data platform sits behind a SQL warehouse. A poller that wakes it every few minutes was itself the cost problem. | Weir must have near-zero idle cost: scheduled, batched, one-shot reads; no always-on service; no warehouse in any automated path without a stated cost. |
| 10 | Several billing accounts and profiles, including a separate legal entity's, were involved. | Model many billing scopes and keep them separable. |
| 11 | A client-facing stack had to be handed over to a client. | Produce a client-scoped view that reveals nothing about other clients. |
| 12 | Cost list prices (per unit) and invoiced amounts differed. | Label every amount with its basis: billed, amortized, list-price estimate. |
| 13 | A further cost-comparison exercise (which storage design is cheapest for a workload) took the same hand-built effort. | Out of scope as modelling, but in scope as inputs: cost per workload and per unit of work from real records. |
| 14 | A check for compute left running (warehouses without short auto-stop, long-running apps, frequent schedules) was proposed. | This reads resource configuration, not billing. Parked, see below. |

## Source 2: the erg project

erg is a local-first ledger of coding-agent sessions (Claude Code, Codex and
others). Its PRD and contracts hold decisions Weir should reuse instead of
re-deriving.

- **Cost provenance.** Every cost is reported, configured, estimated or unknown. Unknown is never summed as zero. Weir adopts the same four labels.
- **Distinct money bases.** Billed usage, observed or reported cost, API-equivalent value, and fixed subscription charges are shown separately and never added as if all were incurred spend.
- **Dated prices.** A charge is priced at the rate in force when it happened.
- **Replay-safe ingest.** Delivery is at least once; identity is (source, record, revision) plus content hash. Re-reading a source never changes totals.
- **Attribution model.** Usage resolves to resources, which bind through versioned, previewable rules to human projects with stable IDs; names are labels, not keys. Allocation is temporal, supports weighted splits, keeps an explicit unassigned remainder, and conserves totals. Records are deduplicated before allocation. Conflicting rules stay unresolved rather than silently winning.
- **Identity.** The creator of usage and the owner of the bill are different facts. Conflicting identity evidence stays unknown.
- **Privacy.** No prompt or response content, no credential files.
- **What erg learned about scope.** erg grew to cover host telemetry, desktop activity, fleet delivery and a central warehouse. Its own cost analysis (Source 1, item 9) found that the central path was the expensive part. Weir keeps erg's accounting ideas and none of its capture or delivery machinery.
- **Boundary.** erg captures agent sessions on machines. Weir should read erg's cost and usage records as one more connector. How it reads them is an open question in the PRD.

## Source 3: Databricks cost-control resources (2026-12)

The operator supplied six Databricks resources: two videos, two documentation pages, a product tour and a serverless-policy page. The four pages were captured with Stemma; the source records and cited passages are in `evidence/` (the full page text is not committed, see its README); the videos were not captured, because their text is not available to Stemma without a transcript. The pages are the AWS editions.

What they add to the requirements, each now in the PRD's Databricks Connector subsystem:

- Usage is attributed through resource, identity, tag and product columns, which Weir keeps as evidence.
- Costs come from a price table joined by time window, or from a precomputed cost table that is still in Beta.
- The platform limits how long usage data stays available, which is a reason for Weir to keep its own history.
- The platform's preventive controls (compute policies, serverless usage policies, budgets) work by tagging, and they have gaps: classic compute, pipelines started by jobs, existing assets and a default policy chosen alphabetically. Weir does not manage these controls. It reports how well tags cover the usage, which is the measurable part.
- The platform offers alerts on its own queries. They cover one platform only, so they do not replace cross-provider anomaly detection.

## Source 4: the operator's estate and the data it generates (2026-12-11)

The operator's own Azure, Databricks and Google Cloud accounts were surveyed with read-only calls. Counts, names, identifiers and amounts are deliberately left out of this public note; only patterns are kept. The raw findings stay outside the repository.

- Azure: several subscriptions under Microsoft Customer Agreements, with more than one billing account visible. One subscription holds nearly all of the Databricks workspaces and, by a wide margin, most of the observed monthly spend. Budgets exist on most subscriptions but not all. Azure OpenAI accounts exist.
- Azure Databricks: several workspaces, mostly in a hybrid mode with one serverless-only. The billing, compute, lakeflow, query and access system schemas are enabled, so usage records are already being generated. The SQL warehouses are small and serverless, and all were stopped at survey time, so reading usage wakes one and bills for it.
- Azure cost API: a pass over every subscription was throttled on about half of the calls even with a pause between them, which matches the earlier session's experience.
- Azure cost exports: not confirmed either way.
- Google Cloud: very many projects, few with billing enabled, spread over several billing accounts. No billing export dataset was found in any project that could be listed, so no Google Cloud cost data is being generated for Weir to read yet.

What follows from it, now in the PRD: release 1 reads Azure and Databricks (the data exists); Azure is read from FOCUS exports and not from the throttled API (FR-34, FR-35); Azure's invoice is the money of record and Databricks rows only attribute it (FR-36); one daily warehouse query reads Databricks and its cost is recorded (FR-38); Google Cloud is release 2 and waits for an export the operator enables (FR-41 to FR-43).

## Source 5: Azure and Google Cloud documentation (2026-12-11)

Five pages were captured with Stemma into `evidence/`: the Azure FOCUS cost and usage details schema, two Azure Databricks pages on tagging and serverless usage policies, and two Google Cloud pages on billing export to BigQuery.

- Azure exports cost data in FOCUS format, and the file comes in more than one version. The Azure Databricks pages agree with the AWS pages on the points that matter here: tags are stored with each usage record, policies are not retroactive and do not tag classic compute, and serverless policy tags also reach Azure's billing records.
- Google Cloud's FOCUS export is in Preview. An export must be enabled per billing account and holds data only from enablement unless the dataset is multi-region.
- A search summary also said that, on Azure, the system tables cover Databricks units while the full bill adds virtual machines, disks and network for classic compute, and that serverless units already include the machines. No captured page states this, so it is held as an open question in the PRD and not cited.

## Prior art

Searched 2026-12-10.

- The FinOps Foundation publishes FOCUS, an open cost and usage schema, and [focus_converters](https://github.com/finopsfoundation/focus_converters), a command-line tool that converts AWS, Azure, Google Cloud and Oracle billing files to FOCUS. FOCUS 1.2 extended the schema to SaaS and PaaS billing; [FOCUS 1.3](https://www.linuxfoundation.org/press/finops-foundation-launches-focus-1.3-to-deepen-cloud-and-saas-billing-transparency-announces-expanded-vendor-support-for-focus-1.2) added split-cost-allocation columns, a contract-commitments dataset and data recency and completeness dimensions. The commitment and recency features line up with findings 2 and 8 above.
- [OpenCost](https://opencost.io/blog/focus) is a CNCF project aimed at Kubernetes that has a plugin framework and FOCUS support.
- Commercial FinOps vendors ingest FOCUS data.
- The search did not find an open tool that normalizes Databricks, Anthropic and OpenAI usage to FOCUS. This is a gap, but one search is weak evidence of absence. Record as an assumption to revalidate.

## What this note does not establish

- Whether Anthropic's and OpenAI's admin reports carry enough dimension (per key, per user, per project) to attribute without extra mapping.
- Whether a cheaper way than a daily warehouse query exists for reading Databricks usage. The operator chose the daily query; an export job inside Databricks is parked.
- Which FOCUS release Weir targets. The scaffold says FOCUS without a version. Azure's export offers up to a preview of 1.2 and Google Cloud's FOCUS export is in Preview.
- What the Databricks usage tables actually contain for this estate. They were not queried, because a query wakes a billed warehouse; only the existence of the system schemas was confirmed.
- Whether any Azure cost export already exists, and how much of the Azure Databricks bill is classic compute that can be tied to a workspace.
