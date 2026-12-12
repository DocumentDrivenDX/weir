# Weir and erg: boundary proposal

Status: proposal for the owner. Based on erg's public README and tree
(DocumentDrivenDX/erg, read-only); erg internals were not studied.

| | erg | Weir |
|---|---|---|
| Question | What did my coding agents do, and what would it cost at list price? | What did the provider actually bill us? |
| Data origin | Local transcripts and hooks on each machine; token counts priced from a rate catalog | Provider billing data: exports, admin and usage APIs, billing system tables |
| Cost kind | Reference value and estimates; subscription fees kept separate; unknown stays unknown | Billed and effective cost, FOCUS columns |
| Grain | Session, call, project, machine load | Charge line per period, sub-account, resource |
| Runs | On the developer machine; optional Databricks centralization | Wherever an operator schedules it, with read-only provider access |

## Rule

erg owns **attribution and activity** (who or which session used what, on
which machine). Weir owns **billed cost** (what the invoice and billing
tables say). Neither re-derives the other's numbers.

## Named overlaps

- **Anthropic and OpenAI costs.** erg estimates from local tokens; Weir reads
  the organization Admin/Usage/Cost APIs. They will disagree (other users,
  other keys, discounts, timing). Weir is the reconciliation point: erg
  estimate versus Weir billed. Weir must never read erg's ledger to fill a gap.
- **Databricks.** erg can write its own tables to Databricks and run a
  dashboard there. Weir reads `system.billing.usage` and `list_prices` for
  Databricks' own charges. Different tables; the same workspace may hold both.
  Keep them in separate schemas.
- **Project allocation.** erg has human projects and allocation rules. Weir has
  `sub_account_id` and `tags` only. Do not copy erg's project model into Weir.

## Proposed integration (later, owner's decision)

The only contact point is a documented file or table: erg exports its
estimate per day and model; a Weir report joins it to billed cost. No shared
code, no shared dependency. erg is stdlib-only, Python 3.8+; Weir is 3.11+.
