# Weir

Consumption cost management: one view of what you spend on usage-billed
services (cloud, data platforms, AI APIs), and the controls to keep it within
budget.

A weir is a low dam that both measures a stream's flow and holds it back.
Weir does the same for spend: it reads each provider's billing data into one
shape, reports on it, and (later) acts when a flow runs high.

**Status: early implementation.** The record model, CLI, and the Azure and
Google Cloud local CSV readers are implemented; the other connectors remain
stubs.

## Providers

| CLI name | Reads |
|---|---|
| `azure` | Local Cost Management FOCUS exports. Reads loose `*.csv` and `*.csv.gz` files at the input root and manifest-listed parts from the latest submitted run per export resource ID and period folder name. Validates selected part counts and rejects overlapping UTC charge start days for the same provider and sub-account across runs and loose files. |
| `gcp` | Local CSV exports of the Cloud Billing FOCUS view in BigQuery, made with the [query below](#google-cloud-exports). Checks each export run against its manifest and rejects runs of one billing account whose exported days overlap. |
| `databricks` | `system.billing.usage` joined to `system.billing.list_prices` |
| `anthropic` | Admin API usage and cost reports |
| `openai` | Organization Usage and Costs APIs |

`weir providers` prints this list. Azure reads local exports from
`WEIR_AZURE_FOCUS_DIR` and Google Cloud from `WEIR_GCP_FOCUS_DIR`; the other
connectors are stubs that name their source.

## Report

`weir report` totals cost records by day, provider, sub-account and billing
currency over a half-open date window (`--to` is not included):

```sh
uv run weir report --from 2025-07-01 --to 2025-08-01 --azure-dir tests/data
```

`--azure-dir` and `--gcp-dir` (or their environment variables) can be given
together; the report then holds both providers. Each currency's total covers
every provider.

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

## Google Cloud exports

Google writes no manifest, so the export query writes one. Set the billing
account, the days and the table, replace `RUN` with a name not used before, and
run the whole script in BigQuery:

```sql
DECLARE account STRING DEFAULT 'BILLING_ACCOUNT_ID';
DECLARE first_day DATE DEFAULT DATE '2025-07-01';
DECLARE end_day DATE DEFAULT DATE '2025-08-01';  -- not exported

CREATE TEMP FUNCTION weir_field(v STRING) AS (
  CONCAT(CAST(BYTE_LENGTH(v) AS STRING), ':', v)  -- length first: unambiguous
);

CREATE TEMP TABLE weir_rows AS
SELECT
  IFNULL(BillingAccountId, '') AS BillingAccountId,
  IFNULL(ProviderName, '') AS ProviderName,
  IFNULL(ServiceName, '') AS ServiceName,
  IFNULL(FORMAT_TIMESTAMP('%Y-%m-%dT%H:%M:%E6SZ', ChargePeriodStart, 'UTC'), '')
    AS ChargePeriodStart,
  IFNULL(FORMAT_TIMESTAMP('%Y-%m-%dT%H:%M:%E6SZ', ChargePeriodEnd, 'UTC'), '')
    AS ChargePeriodEnd,
  IFNULL(CAST(BilledCost AS STRING), '') AS BilledCost,
  IFNULL(CAST(EffectiveCost AS STRING), '') AS EffectiveCost,
  IFNULL(BillingCurrency, '') AS BillingCurrency,
  IFNULL(SubAccountId, '') AS SubAccountId,
  IFNULL(ResourceId, '') AS ResourceId
FROM `PROJECT.DATASET.gcp_billing_export_focus_BILLING_ACCOUNT_ID`
WHERE (ChargePeriodStart >= TIMESTAMP(first_day)
    AND ChargePeriodStart < TIMESTAMP(end_day))
  OR ChargePeriodStart IS NULL;

ASSERT NOT EXISTS (SELECT 1 FROM weir_rows WHERE ChargePeriodStart = '')
  AS 'rows without ChargePeriodStart belong to no day';

EXPORT DATA OPTIONS (
  uri = 'gs://BUCKET/weir/RUN/data-*.csv',
  format = 'CSV',
  header = true
) AS
SELECT * FROM weir_rows;

EXPORT DATA OPTIONS (
  uri = 'gs://BUCKET/weir/RUN/manifest-*.json',
  format = 'JSON'
) AS
SELECT
  account AS billing_account_id,
  CAST(first_day AS STRING) AS first_day,
  CAST(end_day AS STRING) AS end_day,
  CAST(COUNT(*) AS STRING) AS row_count,
  CAST(IFNULL(SUM(CAST(CAST(CONCAT('0x', SUBSTR(TO_HEX(SHA256(CONCAT(
    weir_field(BillingAccountId), weir_field(ProviderName),
    weir_field(ServiceName), weir_field(ChargePeriodStart),
    weir_field(ChargePeriodEnd), weir_field(BilledCost),
    weir_field(EffectiveCost), weir_field(BillingCurrency),
    weir_field(SubAccountId), weir_field(ResourceId)
  ))), 1, 15)) AS INT64) AS NUMERIC)), 0) AS STRING) AS checksum
FROM weir_rows;
```

1. Use a **fresh folder** (`RUN`) for every run; never export into one twice.
2. **Wait for the job to succeed** before downloading. A failed job can leave
   files behind.
3. Download the whole run folder, data files and `manifest-*.json` together,
   and keep it as its own folder. Give `--gcp-dir` that folder, or one holding
   several run folders.
4. To replace a month (late rows, corrections), run again into a new folder and
   remove the old one. Weir refuses two runs of one billing account whose days
   overlap.

Weir checks each run's row count and a checksum of its rows against the
manifest. This has not yet been tried against a real export. Details are in
[slice 4](docs/helix/03-slices/slice-04-gcp-focus-csv.md).

### Limits

- A run whose whole folder is missing is not noticed, nor are days that no run
  covers.
- The checksum catches accidents, not deliberate changes: whoever can edit the
  files can edit the manifest. It does not cover the manifest's own days.
- How `EXPORT DATA` writes these files, and what Google puts in each column, is
  unconfirmed. Weir refuses a row with no provider, currency, time or cost.
- One run is one billing account. A reseller table holding several needs
  `AND BillingAccountId = account` in the `WHERE`, and one run for each.
- The export table is a Preview feature and keeps two years.
- Figures are by usage start day, not invoice month. The `ACCOUNT` column is the
  project; two billing accounts with charges for one project share its line.
- Memory does not grow with rows, but does with the number of report lines.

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
