# Slice 6: Anthropic and OpenAI cost reports

Goal: `weir report` shows Anthropic and OpenAI costs beside Azure and Google
Cloud (plan steps 6 and 7, R8), from responses the operator saved to local
folders: `--anthropic-dir` or `WEIR_ANTHROPIC_COST_DIR`, `--openai-dir` or
`WEIR_OPENAI_COST_DIR`. Weir makes no network call and takes no key.

## What the vendors document (checked 2026-12)

Anthropic has two cost reports, and Weir reads both. The current one is
[below](#anthropics-analytics-cost-report). The older one, **legacy**,
`GET /v1/organizations/cost_report`
([reference](https://platform.claude.com/docs/en/api/beta/organization/cost_report/retrieve),
[guide](https://platform.claude.com/docs/en/manage-claude/usage-cost-api)):

- Supported for Console organizations only. It is the only source for days
  before 2026.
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

## Anthropic's analytics cost report

`GET /v1/organizations/analytics/cost`, in beta
([guide](https://platform.claude.com/docs/en/manage-claude/usage-cost-analytics-api),
[reference](https://platform.claude.com/docs/en/api/beta/organization/analytics/cost/list)):

- A page is `data` (rows), `has_more`, `next_page` and `data_refreshed_at`.
- A row is `starting_at`, `ending_at` (exclusive), `group` (every dimension,
  null unless grouped by) and `cost`, whose `amount` is a decimal **string in
  cents** (`"41280.000000"` is $412.80 USD) after discounts and before
  credits, with `currency` "always `USD`".
- With `time_bucket_width=1d` a row is one UTC day of one group. "Buckets with
  no usage or cost produce no rows."
- Rows are ranked by spend unless `order_by=time`, and are newest first unless
  `order=asc`. `limit` counts rows (1 to 1,000, default 20), so a day can
  continue on the next page.
- `starting_at` is no earlier than 2026-01-01, and not too long ago: the guide
  says "within the last 365 days", the reference 456. A request spans at most
  31 days, and `ending_at` is required with a bucket width.
- Data beyond `data_refreshed_at` is incomplete, "and earlier usage might be
  too"; it is null, with no rows, when nothing is exported yet. The reference
  says values change until about 7 days after the month ends, the guide that
  "there's no fixed date".
- Requests under a Priority Tier commitment add no token cost, and the
  commitment fee is not in the data.
- Rows grouped by `rbac_group_id` overlap, so they "can exceed the org total".
- The default workspace has its own ID here, not null (Claude Enterprise's
  only workspace is null).

A page with `data_refreshed_at` is read as this report, one without as the
legacy one.

No response says which range was asked for, and a day without cost has no row.
So the run folder holds `range.txt` in place of `fetched-at.txt`: one line with
the `starting_at` and `ending_at` of the request. The run covers every day in
that range. Request `time_bucket_width=1d`, `order_by=time`, `order=asc` and
`group_by[]=workspace_id`.

Refused:
- No `range.txt`; times that are not UTC midnight; a range that is empty,
  longer than 31 days or starts before 2026.
- A range that ends after `data_refreshed_at`, a null one, or pages of one run
  that differ in it.
- A row that is not one day within the range, or an earlier day than the row
  before it.
- The same `group` twice in one day, which a page saved twice gives. So is a
  grouping by `actor` that returns two identities as null, which the reference
  allows.
- A row with an `rbac_group_id`, or without a `workspace_id` key.

Here a renumbered run whose pages were lost, at the start or in the middle,
cannot be told from days without cost. A filtered report looks like a whole
one. A day can still change after it is read; fetch again and replace the run.

## What the operator saves

A response cannot show that the first page is missing or that its last day was
still running, so a **run folder** holds one whole report (for Anthropic's
analytics report, `range.txt` stands where `fetched-at.txt` does here):

- `fetched-at.txt`: one RFC 3339 UTC time, written before the first request.
- `page-1.json`, `page-2.json`, ...: each response body as received, numbered
  in the order requested.

Group by `workspace_id` or `project_id`, or the report has no sub-accounts.
The README gives a script for each vendor.

## Behaviour

Folders:
- The given folder is a run folder or holds run folders at any depth. A run
  folder is one with `fetched-at.txt`, `range.txt` or a `*.json` file.
- Refused: no run; a run without its text file or without pages; any other
  `*.json` name; page numbers that do not run 1, 2, 3 with none missing or
  repeated; the same folder for two providers. Files of other kinds are
  ignored.
- Symbolic links are followed; a run reached twice is refused like any
  repeated day.

Pages (the last two points and the next section's buckets are for reports with
buckets; rows have the rules above):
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

These amount rules hold for both Anthropic reports.

Records: `ProviderName` `Anthropic` or `OpenAI`; `ServiceName` `Claude API` or
`OpenAI API`; `SubAccountId` the workspace or project (the key must be there;
null shows as `-`); `BilledCost` and `EffectiveCost` both the reported amount.

Nothing counts twice: two run folders of one provider that cover a common UTC
day are an error, empty days included, whichever of Anthropic's two reports
each holds. Responses name no organization, so this holds even when the runs are for different organizations or filters. To refresh
days, remove the old run.

As in the other connectors, everything is checked, including days outside the
requested window, and any error means no figures.

## Files

| File | Change |
|---|---|
| `src/weir/providers/cost_reports.py` | new: run folders, pages, buckets, overlap |
| `src/weir/providers/anthropic.py`, `openai.py` | each vendor's lines; the analytics rows |
| `src/weir/providers/exports.py`, `azure.py` | share the repeated-key check |
| `src/weir/cli.py` | `--anthropic-dir`, `--openai-dir` |
| `tests/test_cost_reports.py`, `tests/test_cli.py` | invented data |

## Done when

`make check` passes, the README says how to save and report, and the diff holds
no real identifier.
