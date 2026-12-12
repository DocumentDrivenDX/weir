# Weir PRD

Status: draft. **(assumption)** marks inferred items. No dates or customers.

## Problem

Spend on usage-billed services is spread over five consoles with five shapes
of data, so nobody can answer "what did we spend, where" or enforce a budget.

## Users (assumption)

An operator or FinOps practitioner running the CLI on a schedule.

## Requirements

Priority: P0 = needed for the first useful release, P1 = next, P2 = later.

| ID | Requirement | P |
|---|---|---|
| R1 | Each connector yields `CostRecord` for a half-open period `[start, end)` | P0 |
| R2 | Connectors work offline from recorded or exported files, so they are testable without accounts | P0 |
| R3 | `weir report` totals cost by provider, sub-account and day, per currency | P0 |
| R4 | Live access is read-only; credentials come from the environment | P0 |
| R5 | Money is `Decimal`; no silent currency mixing | P0 |
| R6 | Records are deduplicated when an export is re-read | P1 |
| R7 | Budgets and thresholds with a non-zero exit code when breached | P1 |
| R8 | Anthropic and OpenAI connectors via their admin cost APIs | P1 |
| R9 | Databricks connector via billing system tables | P1 |
| R10 | Reconciliation against erg estimates ([boundary](erg-boundary.md)) | P2 |
| R11 | Acting on a breach (alerts, key limits) | P2 |

## Out of scope

Creating billing exports, identities or budgets in providers; storing
deployment configuration in this repo; a web UI **(assumption)**.

## Open questions for the owner

See "Owner decisions" in the [plan](../02-design/plan.md).
