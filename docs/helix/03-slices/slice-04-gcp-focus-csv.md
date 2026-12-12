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
  Above that the URI needs a `*`, replaced by a 12-digit number from
  `000000000000`. The number of files is not fixed, and no manifest is written.
  A [failed job can leave finished files behind](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/other-statements),
  and users report
  [header-only files](https://discuss.google.dev/t/export-data-intermittently-writes-one-header-only-csv-per-parallel-input/402142).

**Not documented** (needs a real export to confirm): how CSV export writes a
TIMESTAMP, a NULL and a NUMERIC. The reader assumes `2025-07-01 00:00:00 UTC`
(it also takes ISO 8601 with `Z` or an offset), an empty field for NULL, and a
plain or scientific decimal number. A time without a zone is refused.

## The export to run

Without a manifest, names cannot show that the last file of a set is missing.
So every file must say which export it came from and how many rows that export
has. The user's query adds two columns, **last**:

```sql
DECLARE export_id STRING DEFAULT GENERATE_UUID();

CREATE TEMP TABLE weir_rows AS
SELECT
  BillingAccountId, ProviderName, ServiceName, ChargePeriodStart,
  ChargePeriodEnd, BilledCost, EffectiveCost, BillingCurrency, SubAccountId,
  ResourceId
FROM `PROJECT.DATASET.gcp_billing_export_focus_BILLING_ACCOUNT_ID`
WHERE ChargePeriodStart >= TIMESTAMP '2025-07-01'
  AND ChargePeriodStart < TIMESTAMP '2025-08-01';

EXPORT DATA OPTIONS (
  uri = 'gs://BUCKET/weir/2025-07/export-*.csv',
  format = 'CSV',
  header = true
) AS
SELECT *,
  (SELECT COUNT(*) FROM weir_rows) AS x_WeirRowCount,
  export_id AS x_WeirExportId
FROM weir_rows;
```

The temporary table makes the count and the rows one snapshot. Download all the
files into one local folder.

## Behaviour

Files:
- Every `*.csv` and `*.csv.gz` file directly in the folder is read, whatever its
  name. A CSV in a folder below, or a symbolic link anywhere below, is an error.
  A folder with no CSV file is an error.
- Files belong to one export when their rows carry the same `x_WeirExportId`,
  not because of their names.
- A header is required with the columns above (`ResourceId` and `SubAccountId`
  may be left out; `BillingAccountId` may not). `x_WeirRowCount` and
  `x_WeirExportId` must be the last two, so that a file cut off inside its last
  line cannot keep a complete count. A row with more or fewer fields than the
  header is an error.

| Case | Result |
|---|---|
| A file of a set is missing, first, middle or last; or a file is cut short | the export's rows do not add up to `x_WeirRowCount`: error |
| The same data file twice (a second copy, or plain beside gzipped) | identical contents: error |
| A file of the set copied and edited | too many rows for the export: error, unless the same number of rows is also missing |
| Two exports cover the same days for the same billing account and project | error naming both files; keep one |
| Two exports cover different days, projects or billing accounts | added |
| Header-only file beside files with rows that differ only in the 12-digit number | ignored |
| Header-only file with no such sibling | error: its data files may be missing |
| Files without the two columns | error: export again with the query above |

- **Overlap** uses the key Azure uses plus the billing account:
  `(BillingAccountId, ProviderName, SubAccountId, UTC start day)`. Tax and
  adjustment rows have no project; the billing account keeps two accounts'
  rows apart. Rows of one export never conflict with each other.
- A newer export of the same days (late rows, corrections) **replaces** the
  older one; the user removes the old files. Weir does not merge or choose.
- **Not detected:** an export whose files are all missing. Weir cannot know it
  was ever run.
- Amounts are exact `Decimal` and currencies are never added together. Rows are
  bucketed by usage start day, not invoice month, so a total need not equal an
  invoice.
- Files are streams; memory holds overlap keys, one count per export and one
  digest per file, never rows. Each file is read twice (digest, then rows).

Both providers: `report` reads each one that has a flag or environment variable
and adds nothing together across currencies. If a provider name comes out of
both folders (the same files given twice), it fails.

## Files

| File | Change |
|---|---|
| `src/weir/focus.py` | accept a trailing ` UTC`; `read_focus_rows` also gives the raw row |
| `src/weir/providers/exports.py` | new: file handling shared by Azure and Google |
| `src/weir/providers/azure.py` | use it; behaviour unchanged |
| `src/weir/providers/gcp.py` | the connector |
| `src/weir/cli.py` | `--gcp-dir`; report every configured provider |
| `tests/test_gcp.py`, `tests/test_cli.py`, `tests/test_focus.py` | invented data |

## Done when

`make check` passes, the README says how to export and report, and the diff
holds no real identifier.
