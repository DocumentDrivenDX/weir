# Weir

Consumption cost management: one view of what you spend on usage-billed
services (cloud, data platforms, AI APIs), and the controls to keep it within
budget.

A weir is a low dam that both measures a stream's flow and holds it back.
Weir does the same for spend: it reads each provider's billing data into one
shape, reports on it, and (later) acts when a flow runs high.

**Status: early implementation.** The record model, CLI, and Azure local FOCUS
CSV reader are implemented; the other connectors remain stubs.

## Providers

| CLI name | Reads |
|---|---|
| `azure` | Local Cost Management FOCUS exports. Reads loose `*.csv` and `*.csv.gz` files at the input root and manifest-listed parts from the latest submitted run per export resource ID and period folder name. Validates selected part counts and rejects overlapping UTC charge start days for the same provider and sub-account across runs and loose files. |
| `gcp` | Cloud Billing export to BigQuery (FOCUS view) |
| `databricks` | `system.billing.usage` joined to `system.billing.list_prices` |
| `anthropic` | Admin API usage and cost reports |
| `openai` | Organization Usage and Costs APIs |

`weir providers` prints this list. Azure reads local exports from
`WEIR_AZURE_FOCUS_DIR` (or an explicitly supplied directory); the other
connectors are stubs that name their source.

## Report

`weir report` totals cost records by day, provider, sub-account and billing
currency over a half-open date window (`--to` is not included):

```sh
uv run weir report --from 2025-07-01 --to 2025-08-01 --azure-dir tests/data
```

```
DAY         PROVIDER   ACCOUNT                               CURRENCY  BILLED  EFFECTIVE
2025-07-01  Microsoft  -                                     EUR         2.00       2.00
2025-07-01  Microsoft  00000000-0000-0000-0000-000000000001  USD        25.00      21.00
2025-07-15  Microsoft  00000000-0000-0000-0000-000000000002  USD        -5.00      -5.00

TOTAL EUR  2.00  2.00
TOTAL USD  20.00  16.00
```

Amounts are printed exactly as summed, never rounded and never as float.
`--format csv` writes the same rows as CSV with a `day,provider,account,currency,billed,effective`
header and no total lines.

## Design

Every connector yields `weir.model.CostRecord`, whose columns follow the
[FinOps Open Cost and Usage Specification (FOCUS)](https://focus.finops.org/).
Azure and Google Cloud already export FOCUS natively, so most of the
normalization work is in the Databricks and AI-provider connectors. Money is
`Decimal` in the record's billing currency, never `float`.

Weir reads billing data; it does not create it. Setting up billing exports,
read-only identities and budgets in each provider is the operator's job, and
belongs in their own infrastructure code.

## Install

The distribution is `novirhiza-weir`; the Python import and the CLI are
`weir`. It is not on PyPI yet.

## Development

Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run weir providers
make check   # ruff, pyright (strict), pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Product direction and plan are in
[docs/helix](docs/helix/00-discover/product-vision.md).

## License

Dual licensed under [MIT](LICENSE-MIT) or [Apache-2.0](LICENSE-APACHE), at
your option.
