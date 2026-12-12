# Slice 1: FOCUS CSV reader and Azure connector

Goal: `AzureProvider.fetch(start, end)` yields `CostRecord` from FOCUS CSV
files in a local directory. No network, no new dependencies, no account.

## Files

| File | Change |
|---|---|
| `src/weir/focus.py` | new: `read_focus_csv(stream: TextIO) -> Iterator[CostRecord]` |
| `src/weir/providers/azure.py` | `AzureProvider(export_dir: Path \| None = None)`; `fetch` reads files |
| `tests/data/azure_focus_sample.csv` | new, synthetic (see below) |
| `tests/test_focus.py` | new |
| `tests/test_azure.py` | new |

Do not touch the other providers, the CLI or `model.py`. Keep
`registry()` working with `AzureProvider()` and no arguments.

## Behaviour

`read_focus_csv`:
- Header row is required. Required columns: `ProviderName`, `ServiceName`,
  `ChargePeriodStart`, `ChargePeriodEnd`, `BilledCost`, `EffectiveCost`,
  `BillingCurrency`. Optional: `SubAccountId`, `ResourceId`, `Tags`. Other
  columns are ignored.
- A missing required column raises `ValueError` naming the column.
- Timestamps are ISO 8601 and must carry a zone (`Z` or offset); a naive
  timestamp raises `ValueError` with the CSV line number.
- Costs parse with `Decimal`; negative values (credits) are kept. An
  unparseable or non-finite cost raises `ValueError` with the line number.
- `Tags` is a JSON object; values become `str`. Empty or absent gives `{}`.
- Empty `SubAccountId` or `ResourceId` becomes `None`.
- Errors from `CostRecord` validation propagate, prefixed with the line number.

`AzureProvider`:
- `export_dir` falls back to env `WEIR_AZURE_FOCUS_DIR`. If neither is set,
  `fetch` raises `RuntimeError` naming the variable.
- Reads every `*.csv` and `*.csv.gz` file in the directory (not recursive),
  sorted by name.
- Yields a record only when its `ChargePeriodStart` is in `[start, end)`:
  `start <= record.charge_period_start < end`. Adjacent windows therefore
  never count the same charge twice, even when its charge period spans both.

## Sample data

`tests/data/azure_focus_sample.csv`, written by hand, all synthetic: 7 rows,
subscription IDs like `00000000-0000-0000-0000-000000000001`, resource IDs
like `/subscriptions/0000.../resourceGroups/rg-example/...`. Include:
a quoted service name containing a comma, a row with tags
`{"env":"test"}`, a row with empty tags and empty `SubAccountId`, a negative
credit row, and one row dated outside the window the tests use. Costs are
invented round numbers. Do not copy any real export, and do not vendor files
from the FOCUS spec repository without checking its licence.

## Tests (each proves something the others do not)

1. `test_focus.py::test_reads_sample`: row count, one exact `Decimal` total,
   tags parsed, `None` for empty ids, credit is negative.
2. `test_focus.py::test_rejects_bad_input` (parametrized): missing column,
   naive timestamp, bad cost; message names the column or line.
3. `test_azure.py::test_fetch_filters_window_and_reads_gzip`: copy the sample
   to a temp dir once plain and once gzipped under another name; the window
   excludes the out-of-range row; a row starting at `end` is excluded. Also
   test adjacent windows with a charge period spanning their boundary: it
   appears only in the window containing its start.
4. `test_azure.py::test_requires_directory`: no arg, no env raises
   `RuntimeError` mentioning `WEIR_AZURE_FOCUS_DIR`.

Run only `uv run pytest tests/test_focus.py tests/test_azure.py` while
working; `make check` once before the commit. The existing
`test_unimplemented_provider_says_what_it_reads` uses databricks and must
still pass.

## Done when

`make check` passes, README provider table says Azure reads local FOCUS CSV
exports and is implemented, and the diff contains no real identifiers.
