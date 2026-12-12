# Slice 3: overlapping exports and safe re-reads

Goal: `weir report` never silently adds the same exported days twice. Keep
the reader on the standard library and local files; do not add a dependency,
network access, row-level deduplication, or a provider-specific field to
`CostRecord`.

## Evidence and decision

Azure Cost Management stores exports under
`StorageContainer/StorageDirectory/ExportName/[YYYYMMDD-YYYYMMDD]/[RunID]/`.
The period folder identifies the covered period, and each run folder holds
its CSV parts and `manifest.json`. Microsoft's documentation says a period
has multiple RunIDs when overwrite is disabled, and only the latest RunID
when overwrite is enabled. The manifest summarizes the dataset and lists
each part's `blobName`, byte count and row count; all listed parts are needed
to ingest the export. Use the run folder's modification time to choose the
newest complete run for a period: Azure's documentation describes RunIDs but
does not define their ordering or expose a timestamp in the documented
manifest. Never sort RunID strings as if they were timestamps.

With overwrite enabled, Azure replaces the previous period's files with an
updated file/run; updated cost data may correct earlier figures. With
overwrite disabled, prior RunIDs remain, so the newest run is the snapshot
to read. Parts from one manifest are a single run and all must be read.

Sources: [Azure export folder layout and RunIDs](https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-improved-exports#how-are-the-exported-files-organized-in-the-blob-storage-folders),
[manifest and partition contents](https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-improved-exports#manifest-file),
[overwrite and partition defaults](https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-improved-exports#define-the-export-destination).

## Behaviour

- In Azure layout mode, identify an export by its path through
  `ExportName`; periods under different export names never compete. For each
  period, read only the newest complete run folder. Discover parts only from
  that run's manifest, in manifest order; never glob or infer part names.
- A manifest must be valid JSON with a `blobs` list of safe relative part
  paths. Every listed part must exist under that run folder and be readable.
  A missing, malformed or invalid manifest, or any missing/unreadable part,
  is an error. `weir report` prints no figures if any input fails.
- In the existing loose-file mode (CSV and CSV.GZ files directly in one
  directory), reject any pair of files with overlapping charge dates for
  the same export identity. For the current Azure CSV reader, identity is
  `(ProviderName, SubAccountId)`; different subscriptions therefore remain
  independent. Compare the half-open charge periods, not row equality.
  Equal rows within one file both count. If different files overlap, fail
  before printing any totals and name both files in the error. This is
  deliberately conservative: without run metadata, choosing which changed
  row supersedes the other cannot be justified.
- Exact diagnostics (paths shown relative to the input directory):
  - `azure: overlapping charge periods in 'older.csv' and 'newer.csv' for Microsoft / synthetic-subscription-1`
  - `azure: invalid manifest 'period/run/manifest.json': <reason>`
  - `azure: missing part 'period/run/part0.csv' listed by 'period/run/manifest.json'`
  - Other part read errors use
    `azure: cannot read part 'period/run/part0.csv': <reason>`.

## Files

| File | Change |
|---|---|
| `src/weir/providers/azure.py` | Discover Azure export/period/run folders and loose files; choose newest run by directory modification time; validate manifest and resolve listed parts; preserve duplicate rows within a file; detect loose-file overlap by export identity and charge period. |
| `src/weir/cli.py` | Ensure all discovery/parsing/overlap failures are reported on stderr with exit 1 and no stdout figures. |
| `tests/test_azure.py` | Synthetic folder trees and loose-file overlap cases. |
| `tests/test_cli.py` | Assert report errors do not emit partial figures. |
| `tests/data/azure_manifest_sample.json` | Small hand-written synthetic manifest, if a shared fixture is useful. |

Do not change `CostRecord`, `focus.py`, `report.py`, other providers, or add
dependencies. All fixture names, IDs, data and amounts must be synthetic.

## Steps

1. Add manifest parsing and path validation as a private helper in
   `azure.py`. Test valid manifest order, malformed JSON, missing `blobs`,
   absolute/traversal paths, and a listed missing part. Each invalid case
   must raise before yielding records.
2. Add Azure-layout discovery for `ExportName/period/RunID/manifest.json`.
   Use filesystem modification time for run recency, with deterministic
   path-name tie breaking. Test two periods, two runs of one period, and
   two export names with different values; newest wins only within the same
   export and period. Include multiple listed parts and prove both are read
   while an unlisted CSV is ignored.
3. Add loose-file overlap validation before report output. Use synthetic
   files to prove: identical rows twice in one file both count; two files
   overlapping under the same provider and sub-account fail and name both;
   disjoint date windows are accepted; and an overlap for another
   sub-account is accepted. Compare periods, never row equality.
4. Add CLI coverage proving an input error exits 1, writes the exact error
   to stderr, and writes no totals to stdout, even if an earlier file was
   readable. Confirm the existing CSV output and date filtering still work.

## Tests (each proves something the others do not)

1. `test_azure.py::test_manifest_validation_and_missing_parts`: manifest
   structure, safe paths and fail-closed missing-part handling.
2. `test_azure.py::test_reads_newest_complete_run_per_period_and_export`: the
   grouping key is export plus period, mtime selects latest, and only parts
   named in the manifest are included.
3. `test_azure.py::test_loose_files_reject_overlapping_periods_by_identity`:
   overlapping source files fail with both filenames, while separate
   subscriptions are independent.
4. `test_azure.py::test_duplicate_rows_in_one_file_are_preserved`: honest
   identical charges inside a single export are not deduplicated.
5. `test_cli.py::test_report_input_error_has_no_partial_figures`: CLI reports
   an error and emits no figures when an input is broken.

Run the focused Azure and CLI tests while working, then `make check` before
the commit.

## Done when

Azure layout reads only each period's newest complete manifest run; loose
files reject ambiguous overlaps with a named error; duplicates within one
file remain; missing/broken manifests or parts yield no report figures;
`make check` passes; and no real account data or identifiers are present.
