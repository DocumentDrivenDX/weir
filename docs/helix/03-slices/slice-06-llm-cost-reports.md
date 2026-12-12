# Slice 6: Anthropic and OpenAI cost reports

Goal: `weir report` shows Anthropic and OpenAI costs beside Azure and Google
Cloud (plan steps 6 and 7, R8), from responses the operator saved to local
folders: `--anthropic-dir` or `WEIR_ANTHROPIC_COST_DIR`, `--openai-dir` or
`WEIR_OPENAI_COST_DIR`. Weir makes no network call and takes no key.

## What the vendors document (checked 2026-12)

Anthropic, `GET /v1/organizations/cost_report`
([reference](https://platform.claude.com/docs/en/api/beta/organization/cost_report/retrieve),
[guide](https://platform.claude.com/docs/en/manage-claude/usage-cost-api)):

- Marked **legacy**, supported for Console organizations. The docs point new
  integrations to `/v1/organizations/analytics/cost`, which has another shape
  and is not read here.
- A page is `data` (buckets, oldest first), `has_more` and `next_page` (null
  when `has_more` is false). A bucket is `starting_at` (inclusive),
  `ending_at` (exclusive) and `results`, one bucket per day "including
  intervals with no costs (their `results` list is empty)".
- `amount` is a decimal **string in cents**: `"123.45"` in `USD` is $1.2345.
  `currency` is "currently always `USD`".
- Buckets are daily (`1d` only), snapped to the start of the day in UTC.
  `limit` counts buckets: default 7, at most 31.
- `workspace_id` is null "if not grouping by workspace or for the default
  workspace".
- "Each UTC day appears only after it ends, and the most recent day can be
  incomplete."
- Priority Tier costs are not in this report.

OpenAI, `GET /v1/organization/costs`
([reference](https://developers.openai.com/api/reference/resources/admin/subresources/organization/subresources/usage/methods/costs/index.md),
[SDK type](https://github.com/openai/openai-python/blob/main/src/openai/types/admin/organization/usage_costs_response.py)):

- A page is `object: "page"`, `data`, `has_more`, `next_page`. A bucket is
  `object: "bucket"`, `start_time`, `end_time` (Unix seconds) and `results`,
  each `object: "organization.costs.result"` with `amount.value` (a JSON
  **number**), `amount.currency` (lowercase ISO 4217) and `project_id`.
- `amount` is "the monetary value in its associated currency" (SDK type). Weir
  reads `0.06` `usd` as six cents, not six hundredths of a cent.
- Query `start_time` is inclusive and `end_time` exclusive. Buckets are `1d`
  only; `limit` is 1 to 180, default 7.
- `project_id` is filled when grouping by `project_id`.

**Not documented**, and what Weir does instead:

| Open point | Weir |
|---|---|
| OpenAI: the reference page gives no unit for `value`; only the SDK type does | reads it as the currency's own unit, as above |
| OpenAI: time zone and alignment of buckets | a bucket that is not exactly one UTC day is refused |
| OpenAI: whether days without cost are returned, and in what order | buckets must be consecutive days, oldest first; a gap is refused |
| OpenAI: the current day, late or revised figures | a bucket not over when fetched is refused |
| Anthropic: how long a finished day stays incomplete, whether it is revised | fetch again later and replace the run |
| Anthropic: whether `ending_at` includes the bucket ending at it | coverage is the buckets returned, not the query |
| Both: whether one day can be split across two pages | a day that appears twice is refused |
| Both: a response does not say which request, organization or moment it came from | the operator records it, below |

## What the operator saves

A response cannot show that the first page is missing or that its last day was
still running, so a **run folder** holds one whole report:

- `fetched-at.txt`: one RFC 3339 UTC time, written before the first request.
- `page-1.json`, `page-2.json`, ...: each response body as received, numbered
  in the order requested.

Group by `workspace_id` or `project_id`, or the report has no sub-accounts.
The README gives a script for each vendor.

## Behaviour

Folders:
- The given folder is a run folder or holds run folders at any depth. A run
  folder is one with `fetched-at.txt` or a `*.json` file.
- Refused: no run; a run without `fetched-at.txt` or without pages; any other
  `*.json` name; page numbers that do not run 1, 2, 3 with none missing or
  repeated; the same folder for two providers. Files of other kinds are
  ignored.
- Symbolic links are followed; a run reached twice is refused like any
  repeated day.

Pages:
- Every page but the last has `has_more` true and a non-empty `next_page`; the
  last has `has_more` false and `next_page` null. So a missing first, middle or
  last page is refused. That holds only while the files keep their names:
  renaming `page-2` and `page-3` to `page-1` and `page-2` silently drops the
  first days.
- Buckets follow each other day by day within and across pages. Each is exactly
  one UTC day and ends no later than `fetched-at.txt`.
- A bucket with empty `results` adds nothing but is a covered day. A sole page
  with empty `data` covers nothing.
- A JSON object with a repeated key is refused. Fields Weir does not use are
  ignored.

Amounts:
- Parsed to `Decimal` from the text, never through a float. Anthropic: a string
  such as `"123.789"`, divided by 100 exactly; only `USD`. OpenAI: a number;
  the currency is uppercased.
- A negative amount is kept. Missing, null, non-finite or absurdly long or
  large values are refused.

Records: `ProviderName` `Anthropic` or `OpenAI`; `ServiceName` `Claude API` or
`OpenAI API`; `SubAccountId` the workspace or project (the key must be there;
null shows as `-`); `BilledCost` and `EffectiveCost` both the reported amount.

Nothing counts twice: two run folders of one provider that cover a common UTC
day are an error, empty days included. Responses name no organization, so this
holds even when the runs are for different organizations or filters. To refresh
days, remove the old run.

As in the other connectors, everything is checked, including days outside the
requested window, and any error means no figures.

## Files

| File | Change |
|---|---|
| `src/weir/providers/cost_reports.py` | new: run folders, pages, days, overlap |
| `src/weir/providers/anthropic.py`, `openai.py` | one result line of each vendor |
| `src/weir/providers/exports.py`, `azure.py` | share the repeated-key check |
| `src/weir/cli.py` | `--anthropic-dir`, `--openai-dir` |
| `tests/test_cost_reports.py`, `tests/test_cli.py` | invented data |

## Done when

`make check` passes, the README says how to save and report, and the diff holds
no real identifier.
