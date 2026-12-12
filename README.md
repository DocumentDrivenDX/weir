# Weir

Consumption cost management: one view of what you spend on usage-billed
services (cloud, data platforms, AI APIs), and the controls to keep it within
budget.

A weir is a low dam that both measures a stream's flow and holds it back.
Weir does the same for spend: it reads each provider's billing data into one
shape, reports on it, and (later) acts when a flow runs high.

**Status: scaffold.** The record model and CLI exist; no connector is
implemented yet.

## Providers

| CLI name | Reads |
|---|---|
| `azure` | Cost Management exports (FOCUS format) per billing scope |
| `gcp` | Cloud Billing export to BigQuery (FOCUS view) |
| `databricks` | `system.billing.usage` joined to `system.billing.list_prices` |
| `anthropic` | Admin API usage and cost reports |
| `openai` | Organization Usage and Costs APIs |

Each connector is a stub that names its source. `weir providers` prints this
list.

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
