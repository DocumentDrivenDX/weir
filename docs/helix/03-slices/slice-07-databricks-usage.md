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
join matches SKU and time; another official example also matches cloud. It does
not state which price should be selected if more than one matches.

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

## The query to run

Set `first_day` and exclusive `end_day`, then run the whole query. Save the
result as `result.csv` in a fresh folder, and write those two dates on separate
space-delimited lines in `range.txt` (one line: `YYYY-MM-DD YYYY-MM-DD`). The
query returns one row per UTC day, workspace, product and currency, including
zero-cost groups; `result_rows` is a per-group integrity marker. Do not filter
out rows with a nonzero refusal count.

```sql
DECLARE first_day DATE DEFAULT DATE '2025-07-01';
DECLARE end_day DATE DEFAULT DATE '2025-08-01'; -- exclusive

WITH usage AS (
  SELECT
    u.record_id, u.workspace_id, u.billing_origin_product, u.usage_date,
    u.usage_quantity,
    COUNT(lp.sku_name) AS price_matches,
    MAX(lp.currency_code) AS matched_currency,
    SUM(u.usage_quantity * CAST(lp.pricing.effective_list.default AS DECIMAL(38, 12)))
      AS row_list_cost
  FROM system.billing.usage u
  LEFT JOIN system.billing.list_prices lp
    ON u.cloud = lp.cloud
    AND u.sku_name = lp.sku_name
    AND u.usage_start_time >= lp.price_start_time
    AND (lp.price_end_time IS NULL OR u.usage_start_time < lp.price_end_time)
  WHERE u.usage_date >= first_day AND u.usage_date < end_day
  GROUP BY u.record_id, u.workspace_id, u.billing_origin_product,
           u.usage_date, u.usage_quantity
), grouped AS (
  SELECT
    CAST(usage_date AS STRING) AS day,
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
)
SELECT *, COUNT(*) OVER () AS result_rows
FROM grouped
ORDER BY day, workspace_id, product, currency;
```

## Saved files and behavior

One run is a folder with `range.txt` and exactly one `result.csv`; a directory
may hold multiple run folders. CSV columns, in order, are `day, workspace_id,
product, currency, list_cost, usage_quantity, usage_rows, unpriced_rows,
multiple_price_rows, result_rows`. Decimal values are read from CSV text and
never converted through float. Runs covering the same day are refused,
including days outside the requested report window. Report window is half-open.

The result columns are aggregates, not FOCUS invoice costs. Weir maps
`list_cost` to both `BilledCost` and `EffectiveCost` because the model has no
list-cost field; the report prints a warning that the figures are list-price
estimates, not billed amounts. The SQL query result must be saved completely:
the window and marker detect malformed/truncated groups only when rows remain,
not a whole missing result or omitted empty day. Operator query execution and
saved-result completeness remain assumptions until checked against a real run.
