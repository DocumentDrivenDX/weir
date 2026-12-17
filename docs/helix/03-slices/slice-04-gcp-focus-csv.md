# Slice 4: Google Cloud FOCUS CSV exports

Goal: `weir report --gcp-dir FOLDER` (or `WEIR_GCP_FOCUS_DIR`) totals CSV
files exported from Google's FOCUS view of Cloud Billing data in BigQuery,
alone or beside the Azure report. Local files only: no network, no account, no
new dependency.

## What Google documents (checked 2026-12)

- The [FOCUS export](https://docs.cloud.google.com/billing/docs/how-to/export-data-bigquery-tables/focus-export)
  is a **Preview** feature. Its table is
  `gcp_billing_export_focus_<BILLING_ACCOUNT_ID>`. The schema "can change over
  time", and rows are deleted after two years.
- It has `BillingAccountId`, `BillingCurrency`, `ProviderName`, `ServiceName`,
  `SubAccountId` (the project ID) and `ResourceId` (STRING),
  `ChargePeriodStart` and `ChargePeriodEnd` (TIMESTAMP), `BilledCost` and
  `EffectiveCost` (NUMERIC). All are nullable. There is no `Tags` column.
- **No FOCUS version is named.** The page lists unsupported columns and values
  against FOCUS 1.0, 1.1 and 1.2.
- **Credits** are already netted: `BilledCost` and `EffectiveCost` both map to
  `cost` plus `credits.amount`. Credit detail is in `x_Credits`. `Tax` and
  `Adjustment` are charge categories; `ChargeClass` marks a correction to a
  billing period already invoiced.
- `x_Credits`, `x_Labels`, `x_Tags` and the other `x_` records are nested or
  repeated, and [CSV export refuses nested data](https://docs.cloud.google.com/bigquery/docs/exporting-data).
  So the user cannot export the whole view: they export a query that selects
  flat columns.
- **Late rows:** data arrives "at regular intervals" with
  [no delivery or latency guarantee](https://docs.cloud.google.com/billing/docs/how-to/export-data-bigquery-tables),
  and previously exported records are not changed. A later export of the same
  days can therefore hold more rows than an earlier one. A CSV export is a
  snapshot.
- **Files:** one export file holds at most
  [1 GB of table data](https://docs.cloud.google.com/bigquery/docs/exporting-data).
  [`EXPORT DATA`](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/export-statements)
  needs a `*` in the URI even for small results, replaced by a 12-digit number
  from `000000000000`, and writes a header in each file. The number of files is
  not fixed and no manifest is written. A failed job can leave finished files
  behind; without `overwrite` a non-empty destination is refused, and with it
  extra old files can stay. Users report
  [header-only files](https://discuss.google.dev/t/export-data-intermittently-writes-one-header-only-csv-per-parallel-input/402142).

**Not documented** (needs a real export to confirm): the CSV spelling of a
TIMESTAMP, a NULL and a NUMERIC. The query therefore does not rely on it: it
writes every column as text, times as UTC with
[`FORMAT_TIMESTAMP`](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/timestamp_functions),
numbers with
[`CAST(... AS STRING)`](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/conversion_functions)
and NULL as blank.

## The export to run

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

The temporary table is one snapshot for the data and the manifest
([multi-statement queries](https://docs.cloud.google.com/bigquery/docs/multi-statement-queries)).
A row with no start time belongs to no day. The snapshot takes such rows too,
and `ASSERT` on the snapshot stops the script if it holds one, so the check
cannot miss a row that arrives between two reads of the table.

Each run goes into a fresh folder; download it after the job succeeds.

## The manifest

One JSON line in `manifest-*.json`, taken from the same rows as the data:
`billing_account_id`, `first_day`, `end_day` (not included), `row_count` and
`checksum`, all text.

BigQuery SQL cannot report which files `EXPORT DATA` wrote or their checksums;
that would take a second tool after the export. So the checksum is over the
**rows**: each of the ten columns is written as its length in UTF-8 bytes, `:`,
then the value; SHA-256 of the ten in a row, the first 15 hex digits as a
number; the checksum is the sum over all rows. The length keeps any text inside
a value from passing for the next field. Order,
file names, file split, gzip and line endings do not change it. A lost part
changes the count. A part replaced by a copy of another, or an edited value,
changes the checksum.

It cannot catch: a whole run folder that is absent; parts exchanged between two
places that leave the same rows; deliberate edits of data and manifest
together; wrong days or account typed into the manifest that still contain
every row; or an export that is wrong in the same way in data and manifest.

## Behaviour

Folders:
- The given folder is a run folder or holds run folders at any depth. A run
  folder is one with `manifest*.json` in it.
- Its data files are the `*.csv` and `*.csv.gz` files directly in it, under any
  name. A CSV in a folder without a manifest, or any symbolic link, is an
  error. So is finding no run.
- Manifest files must hold exactly one line between them (empty extras are
  allowed). A folder reused for a second run is refused.

A data file has exactly the ten columns above, in any order; `SubAccountId`
must be there even when every value is blank.

| Case | Result |
|---|---|
| A part is missing, or a file is there twice | row count differs: error |
| A part is replaced by another of the same size, or changed | checksum differs: error |
| Two parts that hold the same rows, both real | added |
| Header-only files beside data | accepted |
| An export with no rows (manifest says 0) | accepted |
| Two runs of one billing account with overlapping days | error before any file is read; keep one |
| Runs of adjacent days or of different billing accounts | added |
| A row outside the manifest's days, or of another billing account | error |

- **Overlap** is by billing account and the manifest's days, whatever rows were
  found. A newer run replaces an older one; Weir does not merge or choose.
- Amounts are exact `Decimal` and currencies are never added together. Rows are
  bucketed by usage start day, not invoice month, so a total need not equal an
  invoice.
- Files are streams; the reader holds one count and one checksum per run, never
  rows. The report's totals grow with the number of report lines.
- A reseller's table may hold several billing accounts. Add
  `AND BillingAccountId = account` to the `WHERE` and run once for each.

Both providers: `report` reads each one that has a flag or environment variable
and adds nothing together across currencies. The same folder for both
(compared after resolving links) fails at the start, and so does a provider
name that comes out of both folders.

## Files

| File | Change |
|---|---|
| `src/weir/focus.py` | `read_focus_rows` also gives the raw row |
| `src/weir/providers/exports.py` | new: file handling shared by Azure and Google |
| `src/weir/providers/azure.py` | use it; behaviour unchanged |
| `src/weir/providers/gcp.py` | the connector |
| `src/weir/cli.py` | `--gcp-dir`; report every configured provider |
| `tests/test_gcp.py`, `tests/test_cli.py`, `tests/test_focus.py` | invented data |

## Done when

`make check` passes, the README says how to export and report, and the diff
holds no real identifier.
