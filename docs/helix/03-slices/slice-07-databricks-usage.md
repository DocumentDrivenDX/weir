# Slice 7: Databricks saved usage query results

Goal: `weir report --databricks-dir FOLDER` (or
`WEIR_DATABRICKS_USAGE_DIR`) reads local query results. Weir makes no network
call and takes no key.

## What Databricks documents (checked 2026-12)

[`system.billing.usage`](https://docs.databricks.com/gcp/en/admin/system-tables/billing)
includes `record_id`, `account_id`, `workspace_id`, `sku_name`, `cloud`,
`usage_start_time` and `usage_end_time` (timestamp), `usage_date` (date),
`usage_quantity` (decimal), `record_type`, `billing_origin_product` and
`ingestion_date` (date), plus tags and metadata. `ORIGINAL` is usual; a
`RETRACTION` repeats the original with negative quantity, and `RESTATEMENT`
contains corrected fields/quantity. A correction can be only a retraction.
Original rows are typically available within 12 hours, but this promise does
not cover corrections or new workspaces.

The documentation does not say whether a retraction reuses its original
`record_id`. The query assigns each input row a synthetic `row_id` and counts
price matches by that value, so it handles either record ID behavior.

[`system.billing.list_prices`](https://docs.databricks.com/gcp/en/admin/system-tables/pricing)
has timestamp `price_start_time` and `price_end_time`, `account_id`, `sku_name`,
`cloud`, `currency_code`, `usage_unit`, and struct `pricing`. Its
`effective_list.default` is the effective list price (including promotional
prices), while `default` is the published list price. Databricks' sample usage
join matches SKU and time; another official example also matches cloud.
Both tables document `usage_unit`, so Weir also matches it to avoid joining
prices for another monetized unit. The documentation does not state which
price should be selected if more than one matches.

The price is a list price, not what is invoiced. It excludes negotiated
discounts and invoice-level charges/credits. The separate cost system table is
Beta and includes additional cost concepts; it is outside this connector.

**Not documented:** a delivery guarantee for corrections; whether every usage
row always has one price; whether price periods overlap; treatment of usage
records spanning a price change; CSV serialization details. Weir treats each
usage row's `usage_start_time` as its price instant and requires exactly one
matching price, using half-open price intervals. It refuses zero or multiple
matches. Original, retraction and restatement quantities are summed as
documented. Late corrections require a fresh query run replacing older days.

Databricks supports `DECLARE VARIABLE name type DEFAULT expression` and the
`SET TIME ZONE` statement ([variable syntax](https://docs.databricks.com/aws/en/sql/language-manual/sql-ref-syntax-ddl-declare-variable),
[SQL scripting](https://docs.databricks.com/aws/en/sql/language-manual/sql-ref-scripting),
[timezone syntax](https://docs.databricks.com/aws/en/sql/language-manual/sql-ref-syntax-aux-conf-mgmt-set-timezone)).
The query below uses those statements followed by a `WITH ... SELECT` query;
run the statements in order in one SQL session. It uses `date_format` for
timestamps and `CAST(... AS STRING)` for every output field, so CSV formatting
does not depend on the client ([date_format](https://docs.databricks.com/aws/en/sql/language-manual/functions/date_format),
[CAST](https://docs.databricks.com/aws/en/sql/language-manual/functions/cast)).

## The query to run

Set `first_day` and exclusive `end_day`, then run the statements in order in
one Databricks SQL session. Save the final result as `result.csv` in a fresh
folder. The query returns one row per UTC day, workspace, product, usage unit,
currency and effective list price;
`result_rows`, `first_day`, `end_day` and the query's UTC run time are repeated
on every row. Do not filter out rows with a nonzero refusal count.

```sql
SET TIME ZONE 'UTC';
DECLARE OR REPLACE VARIABLE first_day DATE DEFAULT DATE '2025-07-01';
DECLARE OR REPLACE VARIABLE end_day DATE DEFAULT DATE '2025-08-01'; -- exclusive

WITH matches AS (
  SELECT
    u.record_id, u.workspace_id, u.billing_origin_product, u.record_type,
    to_date(u.usage_start_time) AS usage_date,
    lp.usage_unit, lp.currency_code, lp.pricing.effective_list.default AS list_price,
    u.usage_quantity,
    COUNT(lp.pricing.effective_list.default) OVER (
      PARTITION BY u.row_id
    ) AS price_matches
  FROM (
    SELECT monotonically_increasing_id() AS row_id, *
    FROM system.billing.usage
  ) u
  LEFT JOIN system.billing.list_prices lp
    ON u.account_id = lp.account_id
    AND u.cloud = lp.cloud
    AND u.sku_name = lp.sku_name
    AND u.usage_unit = lp.usage_unit
    AND u.usage_start_time >= lp.price_start_time
    AND (lp.price_end_time IS NULL OR u.usage_start_time < lp.price_end_time)
  WHERE u.usage_start_time >= CAST(first_day AS TIMESTAMP)
    AND u.usage_start_time < CAST(end_day AS TIMESTAMP)
), priced AS (
  SELECT record_id, workspace_id, billing_origin_product, record_type,
         usage_date, usage_unit, currency_code, list_price,
         MAX(price_matches) AS price_matches, SUM(usage_quantity) AS usage_quantity
  FROM matches
  GROUP BY record_id, workspace_id, billing_origin_product, record_type,
           usage_date, usage_unit, currency_code, list_price
), grouped AS (
  SELECT
    usage_date,
    workspace_id,
    billing_origin_product AS product,
    usage_unit,
    currency_code AS currency,
    list_price,
    SUM(usage_quantity) AS usage_quantity,
    SUM(CASE WHEN price_matches = 0 THEN 1 ELSE 0 END) AS unpriced_rows,
    SUM(CASE WHEN price_matches > 1 THEN 1 ELSE 0 END) AS multiple_price_rows
  FROM priced
  GROUP BY usage_date, workspace_id, billing_origin_product, usage_unit,
           currency_code, list_price
), output_rows AS (
  SELECT 'DATA' AS row_type, usage_date AS day, workspace_id, product,
         usage_unit, currency, list_price, usage_quantity, unpriced_rows,
         multiple_price_rows
  FROM grouped
  UNION ALL
  SELECT 'MARKER', NULL, NULL, NULL, NULL, NULL, NULL, NULL, 0, 0
  WHERE NOT EXISTS (SELECT 1 FROM grouped)
)
SELECT
  CAST(r.row_type AS STRING) AS row_type,
  COALESCE(date_format(r.day, 'yyyy-MM-dd'), '') AS day,
  COALESCE(CAST(r.workspace_id AS STRING), '') AS workspace_id,
  COALESCE(CAST(r.product AS STRING), '') AS product,
  COALESCE(CAST(r.usage_unit AS STRING), '') AS usage_unit,
  COALESCE(CAST(r.currency AS STRING), '') AS currency,
  COALESCE(CAST(r.list_price AS STRING), '') AS list_price,
  COALESCE(CAST(r.usage_quantity AS STRING), '') AS usage_quantity,
  CAST(r.unpriced_rows AS STRING) AS unpriced_rows,
  CAST(r.multiple_price_rows AS STRING) AS multiple_price_rows,
  CAST(COUNT(*) OVER () AS STRING) AS result_rows,
  date_format(first_day, 'yyyy-MM-dd') AS first_day,
  date_format(end_day, 'yyyy-MM-dd') AS end_day,
  date_format(current_timestamp(), "yyyy-MM-dd'T'HH:mm:ss.SSSSSS'Z'") AS run_time_utc
FROM output_rows r
ORDER BY day, workspace_id, product, usage_unit, currency, list_price;
```

## Saved files and behavior

One run is a folder with exactly one `result.csv`; a directory may hold
multiple run folders. CSV columns, in order, are `row_type, day, workspace_id,
product, usage_unit, currency, list_price, usage_quantity, unpriced_rows,
multiple_price_rows, result_rows, first_day, end_day, run_time_utc`. Price and
quantity are text, read as `Decimal` and multiplied in Python without float;
corrections are already combined by summing their signed quantities. Markers
must match on every row and `result_rows` must match the saved row count. A
zero-usage window has one `MARKER` row and reports zero. A run is refused unless
`end_day <= (run_time_utc - 12 hours).date()`, using the documented [typical
12-hour availability](https://docs.databricks.com/gcp/en/admin/system-tables/billing#record-availability)
for original usage as a minimum delay. Databricks does not promise corrections
arrive within that time; rerun older days to capture later corrections.
Runs with overlapping declared dates are refused. Report window is half-open.

The result columns are aggregates, not FOCUS invoice costs. The model has no
list-cost field, so the connector puts `list_price × usage_quantity` in its
cost fields with `basis=list`; report aggregation keeps those totals separate
from billed records. The report prints a list-price warning and shows list
totals separately. A
single report must not combine folders from two Databricks accounts; the saved
query result does not identify its account, so Weir cannot enforce this.
The result selector must have **Limit 1000** deselected so the saved CSV holds
every row; the row marker detects a truncated result. Operator query execution
and complete downloads still need confirmation against a real run.
