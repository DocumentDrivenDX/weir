# Weir product vision

Status: draft. Items marked **(assumption)** are inferred from the README and
code, not confirmed by the owner.

## Vision

One trustworthy view of what usage-billed services cost, in one shape, with
the controls to keep spend inside a budget. Weir reads *billed* data from each
provider (cloud, data platform, AI API), normalizes it to FOCUS, reports on it,
and later acts when a flow runs high.

## Who it is for (assumption)

An operator who runs several usage-billed accounts and wants one place to see
and cap them. No named customers exist; none are claimed here.

## What it is not

- Not a billing-export setup tool. Exports, read-only identities and budgets
  are created in the operator's own infrastructure repo (README, Design).
- Not a local usage ledger for coding agents. That is erg (see
  [boundary](../01-frame/erg-boundary.md)).
- Not a hosted service. Weir is a library and CLI. **(assumption)**

## Principles

1. Billed data is the source of truth; estimates are labelled as such.
2. FOCUS columns, `Decimal` money, half-open timezone-aware periods.
3. Read-only access, credentials from the environment at run time.
4. The repo is public: synthetic fixtures only, no deployment configuration.

## Success looks like (assumption, no targets set)

- A report of cost by provider, sub-account and day that sums across all five
  sources without per-provider special cases.
- A new connector can be built and tested from recorded sample data alone.
