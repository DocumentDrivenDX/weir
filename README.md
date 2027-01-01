# Weir

Consumption cost management: one view of what you spend on usage-billed
services (cloud, data platforms, AI APIs), and the controls to keep it within
budget.

A weir is a low dam that both measures a stream's flow and holds it back.
Weir does the same for spend: it reads each provider's billing data into one
shape, reports on it, and (later) acts when a flow runs high.

**Status: early implementation.** The record model, CLI, the Azure, Google
Cloud and Databricks local readers, and the Anthropic and OpenAI saved-response
readers are implemented.

## Providers

| CLI name | Reads |
|---|---|
| `azure` | Local Cost Management FOCUS exports. Reads loose `*.csv` and `*.csv.gz` files at the input root and manifest-listed parts from the latest submitted run per export resource ID and period folder name. Validates selected part counts and rejects overlapping UTC charge start days for the same provider and sub-account across runs and loose files. |
| `gcp` | Local CSV exports of the Cloud Billing FOCUS view in BigQuery, made with the [query below](#google-cloud-exports). Checks each export run against its manifest and rejects runs of one billing account whose exported days overlap. |
| `databricks` | Saved CSV results from `system.billing.usage` joined to `system.billing.list_prices`; list-price estimates, not invoice costs. |
| `anthropic` | Saved responses of the analytics [cost report](#anthropic-and-openai-cost-reports), and of the legacy one for older dates. Refuses missing pages, unfinished days and two reports covering one day. |
| `openai` | Saved responses of the organization [Costs API](#anthropic-and-openai-cost-reports), with the same checks. |

`weir providers` prints this list, `weir --version` prints the installed
version, and `python -m weir` runs the same command line as `weir`. Each
reader takes a local folder: `WEIR_AZURE_FOCUS_DIR`, `WEIR_GCP_FOCUS_DIR`, `WEIR_ANTHROPIC_COST_DIR` and
`WEIR_OPENAI_COST_DIR`, and `WEIR_DATABRICKS_USAGE_DIR`. The readers make no
network call and take no key.

## Store

Weir is gaining a PostgreSQL store for its cost history
([ADR-001](docs/helix/02-design/adr/ADR-001-postgresql-store.md)). It reads
the connection string from `WEIR_DATABASE_URL` each time a command runs and
never prints it. Weir owns the schema `weir` in that database and changes it
only when told to:

```sh
WEIR_DATABASE_URL=postgresql://... uv run weir db migrate
```

`weir db migrate` applies the pending migrations in one transaction, prints
each one it applied, or `the store is up to date`, and exits 0. It exits 1
when the URL is missing, the database cannot be reached, a migration already
applied has changed, or the database is newer than this Weir. Loading costs
into the store and reporting from it come in later slices.

## Report

`weir report` totals cost records by day, provider, sub-account and billing
currency over a half-open date window (`--to` is not included):

```sh
uv run weir report --from 2025-07-01 --to 2025-08-01 --azure-dir tests/data
```

`--azure-dir`, `--gcp-dir`, `--databricks-dir`, `--anthropic-dir` and `--openai-dir` (or their
environment variables) can be given together; the report then holds each of
those providers. Billed totals combine billed costs only; list-price totals are
kept separate by currency and basis.

```
DAY         PROVIDER   ACCOUNT                               CURRENCY  BILLED  EFFECTIVE  BASIS
2025-07-01  Microsoft  -                                     EUR         2.00       2.00  billed
2025-07-01  Microsoft  00000000-0000-0000-0000-000000000001  USD        25.00      21.00  billed
2025-07-15  Microsoft  00000000-0000-0000-0000-000000000002  USD        -5.00      -5.00  billed

TOTAL EUR  2.00  2.00
TOTAL USD  20.00  16.00
```

Amounts are printed exactly as summed, never rounded and never as float.
`--format csv` writes the same rows as CSV with a
`day,provider,account,currency,billed,effective,basis` header and no total
lines. Databricks list prices appear with `basis=list` and have a separate
`TOTAL LIST <currency>` line in table output. When Azure Databricks usage and
Databricks list prices both appear, Azure's invoice may already include that
usage.

`--budget CURRENCY=AMOUNT` sets a spending limit for one currency over the
window. Billed-cost and list-price totals are each compared with that limit;
repeat it for other currencies, for example:

```sh
uv run weir report --from 2025-07-01 --to 2025-08-01 --azure-dir tests/data --budget USD=15
```

Each budget is compared after the report is printed; a currency with no costs
in the report says so on stderr and is not tested. Exit codes: 0 success,
budget met or none given; 1 the data could not be read; 2 a bad argument; 3 a
billed-cost or list-price total is strictly over its budget.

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

## Databricks saved usage results

Run the query and save its complete CSV as described in
[slice 7](docs/helix/03-slices/slice-07-databricks-usage.md). Use a fresh run
directory for each query; Weir refuses any days covered by two runs. The
report treats Databricks values as list prices, separate from billed costs.
The query refuses missing or multiple price matches through its diagnostic
columns and writes a marker row when there is no usage.

`--budget` compares Databricks list prices separately, so it is a budget on
list prices.

The result is grouped by UTC usage date, workspace, product, unit, currency
and unit price. A window with no usage is covered by its marker row. Weir notes
days in the report window that have no saved run.

## Anthropic and OpenAI cost reports

Save each report into a new folder, using your own admin key. Both scripts need
bash, `curl` and `jq`. They follow the pages, name them `page-1.json`,
`page-2.json`, ... and write down what a response does not say: the days asked
for (`range.txt`) or the time of asking (`fetched-at.txt`).

```sh
# Anthropic: all of September 2026, by workspace. Times are UTC.
set -euo pipefail
mkdir -p anthropic && run=anthropic/2026-09 && mkdir "$run"
from=2026-09-01T00:00:00Z to=2026-10-01T00:00:00Z  # at most 31 days
echo "$from $to" > "$run/range.txt"
page= n=1
while :; do
  curl -sS --fail-with-body -G https://api.anthropic.com/v1/organizations/analytics/cost \
    -H 'anthropic-version: 2026-10-21' \
    -H 'anthropic-beta: analytics-usage-cost-2026-08-24' \
    -H "x-api-key: $ANTHROPIC_ADMIN_KEY" \
    --data-urlencode "starting_at=$from" --data-urlencode "ending_at=$to" \
    --data-urlencode 'time_bucket_width=1d' \
    --data-urlencode 'order_by=time' --data-urlencode 'order=asc' \
    --data-urlencode 'group_by[]=workspace_id' --data-urlencode 'limit=1000' \
    ${page:+--data-urlencode "page=$page"} -o "$run/page-$n.json"
  page=$(jq -r '.next_page // empty' "$run/page-$n.json")
  [ -n "$page" ] || break
  n=$((n + 1))
done
```

For days that report does not serve (before 2026, or too long ago), save the
legacy `/v1/organizations/cost_report` the same way, with `fetched-at.txt` (the
UTC time you began, as below) instead of `range.txt`, no `anthropic-beta`,
`time_bucket_width` or ordering, and `limit=31`.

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

Weir refuses a report with a missing page, days that are not whole UTC days,
days not yet complete when asked for, or anything it cannot read as money.
Details and sources are in
[slice 6](docs/helix/03-slices/slice-06-llm-cost-reports.md). Neither reader
has been tried against a real response.

### Limits

- One folder per vendor is one organization. Responses name none, so two
  organizations, or two filtered reports, of the same days are refused.
- A recent day can still be incomplete, and figures can change later. For
  Anthropic, one page says they settle about 7 days after the month ends,
  another that no date is fixed. Fetch again later.
- What an Anthropic Priority Tier commitment covers, and its fee, are not in
  either report.
- The analytics report leaves out days without cost, so Weir trusts
  `range.txt` for which days it covers. There, lost pages that were renumbered
  go unnoticed.
- OpenAI amounts are read as dollars (for `usd`), not cents. Its SDK says the
  value is in its currency; the reference page gives no unit.
- Without the grouping `ACCOUNT` is `-`. So is Anthropic's default workspace in
  the legacy report; the analytics report gives it its ID.
- A report of costs is not an invoice; billed and effective show the same
  amount.
- A wrong `fetched-at.txt` or `range.txt`, a filtered request, or pages of two different requests put in one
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

The store tests need a PostgreSQL server they may create and drop databases
on. Set `WEIR_TEST_DATABASE_URL` to it, for example a local server:
`WEIR_TEST_DATABASE_URL=postgresql://postgres@localhost:5432/postgres make check`.
Without it the store tests are skipped locally; in CI they fail instead.

See [CONTRIBUTING.md](CONTRIBUTING.md). Product direction and plan are in
[docs/helix](docs/helix/00-discover/product-vision.md).

## License

Dual licensed under [MIT](LICENSE-MIT) or [Apache-2.0](LICENSE-APACHE), at
your option.
