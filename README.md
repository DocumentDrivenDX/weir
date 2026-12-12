# Weir

Consumption cost management: one view of what you spend on usage-billed
services (cloud, data platforms, AI APIs), and the controls to keep it within
budget.

A weir is a low dam that both measures a stream's flow and holds it back.
Weir does the same for spend: it reads each provider's billing data into one
shape, reports on it, and (later) acts when a flow runs high.

**Status: early implementation.** The record model, CLI, the Azure and Google
Cloud local CSV readers and the Anthropic and OpenAI saved-response readers are
implemented; Databricks remains a stub.

## Providers

| CLI name | Reads |
|---|---|
| `azure` | Local Cost Management FOCUS exports. Reads loose `*.csv` and `*.csv.gz` files at the input root and manifest-listed parts from the latest submitted run per export resource ID and period folder name. Validates selected part counts and rejects overlapping UTC charge start days for the same provider and sub-account across runs and loose files. |
| `gcp` | Local CSV exports of the Cloud Billing FOCUS view in BigQuery, made with the [query below](#google-cloud-exports). Checks each export run against its manifest and rejects runs of one billing account whose exported days overlap. |
| `databricks` | `system.billing.usage` joined to `system.billing.list_prices` |
| `anthropic` | Saved responses of the Admin API [cost report](#anthropic-and-openai-cost-reports). Refuses missing pages, unfinished days and two reports covering one day. |
| `openai` | Saved responses of the organization [Costs API](#anthropic-and-openai-cost-reports), with the same checks. |

`weir providers` prints this list. Each reader takes a local folder:
`WEIR_AZURE_FOCUS_DIR`, `WEIR_GCP_FOCUS_DIR`, `WEIR_ANTHROPIC_COST_DIR` and
`WEIR_OPENAI_COST_DIR`. Weir makes no network call and takes no key.

## Report

`weir report` totals cost records by day, provider, sub-account and billing
currency over a half-open date window (`--to` is not included):

```sh
uv run weir report --from 2025-07-01 --to 2025-08-01 --azure-dir tests/data
```

`--azure-dir`, `--gcp-dir`, `--anthropic-dir` and `--openai-dir` (or their
environment variables) can be given together; the report then holds each of
those providers. Each currency's total covers every provider.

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

## Anthropic and OpenAI cost reports

Save each report into a new folder, with the time you asked for it, using your
own admin key. Both scripts need bash, `curl` and `jq`. They follow the pages
and name them `page-1.json`, `page-2.json`, ... as Weir expects.

```sh
# Anthropic: all of July 2025, by workspace. Times are UTC.
set -euo pipefail
mkdir -p anthropic && run=anthropic/2025-07 && mkdir "$run"
date -u +%Y-%m-%dT%H:%M:%SZ > "$run/fetched-at.txt"
page= n=1
while :; do
  curl -sS --fail-with-body -G https://api.anthropic.com/v1/organizations/cost_report \
    -H 'anthropic-version: 2026-10-21' -H "x-api-key: $ANTHROPIC_ADMIN_KEY" \
    --data-urlencode 'starting_at=2025-07-01T00:00:00Z' \
    --data-urlencode 'ending_at=2025-08-01T00:00:00Z' \
    --data-urlencode 'group_by[]=workspace_id' --data-urlencode 'limit=31' \
    ${page:+--data-urlencode "page=$page"} -o "$run/page-$n.json"
  page=$(jq -r '.next_page // empty' "$run/page-$n.json")
  [ -n "$page" ] || break
  n=$((n + 1))
done
```

```sh
# OpenAI: the same month, by project, as Unix seconds.
set -euo pipefail
mkdir -p openai && run=openai/2025-07 && mkdir "$run"
date -u +%Y-%m-%dT%H:%M:%SZ > "$run/fetched-at.txt"
page= n=1
while :; do
  curl -sS --fail-with-body -G https://api.openai.com/v1/organization/costs \
    -H "Authorization: Bearer $OPENAI_ADMIN_KEY" \
    --data-urlencode 'start_time=1751328000' \
    --data-urlencode 'end_time=1754006400' \
    --data-urlencode 'group_by=project_id' --data-urlencode 'limit=180' \
    ${page:+--data-urlencode "page=$page"} -o "$run/page-$n.json"
  page=$(jq -r '.next_page // empty' "$run/page-$n.json")
  [ -n "$page" ] || break
  n=$((n + 1))
done
```

Give `--anthropic-dir` or `--openai-dir` a run folder, or a folder holding
several. To refresh days, fetch a new run and remove the old one: Weir refuses
two runs of one vendor that cover the same day.

Weir refuses a report with a missing page, a day that was not over at
`fetched-at.txt`, days that are not consecutive whole UTC days, or anything it
cannot read as money. Details and sources are in
[slice 6](docs/helix/03-slices/slice-06-llm-cost-reports.md). Neither reader
has been tried against a real response.

### Limits

- One folder per vendor is one organization. Responses name none, so two
  organizations, or two filtered reports, of the same days are refused.
- A day that ended shortly before the fetch can still be incomplete, and
  Anthropic does not say when it is final. Fetch again later.
- Anthropic leaves Priority Tier costs out of the report. Its cost report is a
  legacy endpoint; responses of the newer analytics endpoint are not read.
- OpenAI amounts are read as dollars (for `usd`), not cents. Its SDK says the
  value is in its currency; the reference page gives no unit.
- Without the grouping, or for Anthropic's default workspace, `ACCOUNT` is `-`.
- A report of costs is not an invoice; billed and effective show the same
  amount.
- A wrong `fetched-at.txt`, or pages of two different requests put in one
  folder under the right numbers, can go unnoticed.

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
