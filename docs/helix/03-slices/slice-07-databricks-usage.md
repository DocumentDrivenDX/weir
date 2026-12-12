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
folder. The query returns one row per UTC day, workspace, product and currency;
`result_rows`, `first_day`, `end_day` and the query's UTC run time are repeated
on every row. Do not filter out rows with a nonzero refusal count.

```sql
SET TIME ZONE 'UTC';
DECLARE VARIABLE first_day DATE DEFAULT DATE '2025-07-01';
DECLARE VARIABLE end_day DATE DEFAULT DATE '2025-08-01'; -- exclusive

WITH usage AS (
  SELECT
    u.record_id, u.workspace_id, u.billing_origin_product,
    to_date(u.usage_start_time) AS usage_date,
    u.usage_quantity,
    COUNT(lp.sku_name) AS price_matches,
    MAX(lp.currency_code) AS matched_currency,
    SUM(u.usage_quantity * CAST(lp.pricing.effective_list.default AS DECIMAL(38, 12)))
      AS row_list_cost
  FROM system.billing.usage u
  LEFT JOIN system.billing.list_prices lp
    ON u.account_id = lp.account_id
    AND u.cloud = lp.cloud
    AND u.sku_name = lp.sku_name
    AND u.usage_unit = lp.usage_unit
    AND u.usage_start_time >= lp.price_start_time
    AND (lp.price_end_time IS NULL OR u.usage_start_time < lp.price_end_time)
  WHERE u.usage_start_time >= CAST(first_day AS TIMESTAMP)
    AND u.usage_start_time < CAST(end_day AS TIMESTAMP)
  GROUP BY u.record_id, u.workspace_id, u.billing_origin_product,
           to_date(u.usage_start_time), u.usage_quantity
), grouped AS (
  SELECT
    usage_date,
    workspace_id,
    billing_origin_product AS product,
    matched_currency AS currency,
    SUM(row_list_cost) AS list_cost,
    SUM(usage_quantity) AS usage_quantity,
    COUNT(*) AS usage_rows,
    SUM(CASE WHEN price_matches = 0 THEN 1 ELSE 0 END) AS unpriced_rows,
    SUM(CASE WHEN price_matches > 1 THEN 1 ELSE 0 END) AS multiple_price_rows
  FROM usage
  GROUP BY usage_date, workspace_id, billing_origin_product, matched_currency
), run_meta AS (
  SELECT first_day, end_day, current_timestamp() AS run_time_utc
)
SELECT
  COALESCE(date_format(g.usage_date, 'yyyy-MM-dd'), '') AS day,
  COALESCE(CAST(g.workspace_id AS STRING), '') AS workspace_id,
  COALESCE(CAST(g.product AS STRING), '') AS product,
  COALESCE(CAST(g.currency AS STRING), '') AS currency,
  COALESCE(CAST(g.list_cost AS STRING), '') AS list_cost,
  COALESCE(CAST(g.usage_quantity AS STRING), '') AS usage_quantity,
  CAST(g.usage_rows AS STRING) AS usage_rows,
  CAST(g.unpriced_rows AS STRING) AS unpriced_rows,
  CAST(g.multiple_price_rows AS STRING) AS multiple_price_rows,
  CAST(COUNT(*) OVER () AS STRING) AS result_rows,
  date_format(m.first_day, 'yyyy-MM-dd') AS first_day,
  date_format(m.end_day, 'yyyy-MM-dd') AS end_day,
  date_format(m.run_time_utc, "yyyy-MM-dd'T'HH:mm:ss.SSSSSS'Z'") AS run_time_utc
FROM grouped g CROSS JOIN run_meta m
ORDER BY day, workspace_id, product, currency;
```

## Saved files and behavior

One run is a folder with exactly one `result.csv`; a directory may hold
multiple run folders. CSV columns, in order, are `day, workspace_id, product,
currency, list_cost, usage_quantity, usage_rows, unpriced_rows,
multiple_price_rows, result_rows, first_day, end_day, run_time_utc`. Decimal
values are read from CSV text and never converted through float. Markers must
be equal on every row, `result_rows` must match the saved row count, and a run
whose exclusive `end_day` is later than the UTC date of `run_time_utc` is
refused. Empty query results are refused: choose a non-empty date window with
usage, then save every returned row. Runs with overlapping declared dates are
refused. Report window is half-open.

The result columns are aggregates, not FOCUS invoice costs. Weir maps
`list_cost` to both `BilledCost` and `EffectiveCost` because the model has no
list-cost field; the report prints a warning that the figures and any budget
are list prices, not billed amounts. The marker detects a truncated saved
result when at least one row remains, but cannot identify a wholly missing
result or an omitted empty day. Operator query execution and saving every
result row remain assumptions until checked against a real run.
