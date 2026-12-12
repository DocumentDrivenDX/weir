# Slice 3: overlapping exports and safe re-reads

Goal: `weir report` never silently adds the same exported days twice. Keep
the reader on the standard library and local files; do not add network
access, row-level deduplication, or provider-specific fields to
`CostRecord`.

## Evidence and decision

Azure Cost Management stores exports under
`StorageContainer/StorageDirectory/ExportName/[YYYYMMDD-YYYYMMDD]/[RunID]/`.
The period folder identifies the covered period, and each run folder holds
CSV parts and `manifest.json`. Without overwrite, multiple RunIDs remain in a
period folder; with overwrite, only the latest remains. The manifest
describes the export and each partition. It includes `exportConfig.resourceId`,
`runInfo.submittedTime`, `runId`, `startDate` and `endDate`, `blobCount`,
`dataRowCount`, and each blob's `blobName` and `dataRowCount`. A key that
appears twice in any object of the manifest is an error, and
`runInfo.startDate` and `runInfo.endDate` must be valid ISO 8601 dates or
times.

Recognize layout recursively: search the given directory for `manifest.json`
at any depth (one that is not a regular file is an error); each directory
containing one is a run folder, and its parent
folder's name is the period. CSV or CSV.GZ files directly in the given
directory are loose files. Any CSV/CSV.GZ elsewhere without a containing
run manifest is an error naming the file, since silently skipping it would
omit data. Any symbolic link below the given directory, to a file or a
folder, dangling ones included, is an error naming it: a link can bring the
same data in twice or point at nothing. The given directory itself may be a
link. Process Azure runs and loose files together and compare overlap
between them.

Identify an export by `exportConfig.resourceId`, not its folder name. Group
runs by `(exportConfig.resourceId, period folder name)`, even if same-named
period folders occur at different paths. The newest is the run with the latest
`runInfo.submittedTime`. Parse its seven fractional digits exactly: require
an RFC 3339 UTC timestamp shaped like
`YYYY-MM-DDTHH:MM:SS.fffffffZ`, split the whole seconds from the fraction,
parse the whole seconds with `datetime.fromisoformat` (replace terminal
`Z` with `+00:00`), and parse the seven digits as an integer. Compare the
aware whole-second `datetime` first and the integer fractional tick second;
do not round through `datetime` microseconds or floating point. If a period
has multiple runs and any candidate lacks a valid, readable
`submittedTime`, fail. Equal `submittedTime` values among runs for the same
export and period are ambiguous and fail. Do not break ties by name.

Choose the newest run before validating its parts. If that run is incomplete
or corrupt, fail the report; do not fall back to an older complete snapshot.
That avoids silently reporting stale amounts. With overwrite enabled Azure
replaces prior files with updated files, which can correct previous figures;
with overwrite disabled, prior RunIDs remain and the latest submitted run is
the snapshot to read.

The manifest's `blobName` is a storage-container path, for example
`folder/sample/<run-id>/part0.csv`, not a path relative to the run directory.
Use only its final file name inside the local run folder. Reject empty names,
`.`/`..`, separators, absolute paths, drive letters such as `C:/`, and
duplicate final names. Thus no
manifest value is joined as a path and no blob can reach outside its run
folder. Two listed parts that are the same physical file (a hard link) are
an error.

Sources: [Azure export folder layout and overwrite behavior](https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-improved-exports#how-are-the-exported-files-organized-in-the-blob-storage-folders),
[manifest example and partition contents](https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-improved-exports#manifest-file),
[overwrite and partition defaults](https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-improved-exports#define-the-export-destination).

## Behaviour

- In Azure layout mode, group by `(exportConfig.resourceId, period folder
  name)`. For each group select the unique latest submitted time, then
  read every listed part in manifest order. Never glob or infer part names.
- A source for overlap checks is one selected run together with all of its
  manifest parts, or one loose file. Rows in separate parts of the same run
  are within one source and may share provider, subscription and start day;
  they must not reject each other. Compare keys only between distinct
  sources. Repeated rows within one loose file also remain valid.
- `blobCount` must equal the number of manifest blob entries. Each listed
  file must exist, be readable, and contain exactly its declared
  `dataRowCount` data rows (header excluded). The sum of part row counts
  must equal manifest `dataRowCount`. Missing, malformed, unreadable,
  contradictory, or truncated inputs are errors. A broken latest run is an
  error even when an older run is complete.
- A CSV with malformed quoting, including one that ends inside a quoted
  field of any column, is an error. So is a time whose offset puts it
  outside the calendar in UTC. An error in a loose file names the file.
- Validate all rows, parts, and overlap before applying the requested
  `[start, end)` report date filter. A broken part is an error even if all
  its rows would later be outside the requested days.
- In loose-file mode (CSV and CSV.GZ directly in one directory), retain
  refusal for overlapping data with a clear error naming both files. The
  report buckets charges by their start day, so compare the set of UTC
  calendar days on which rows start, per `(ProviderName, SubAccountId)`;
  do not compare charge-period spans. A monthly charge beginning July 1
  therefore does not conflict with another file's July 2 charge merely
  because its period lasts the month. Two equal rows in one file both count.
  Missing or empty `SubAccountId` is a real shared identity (`None`): such
  rows with the same provider and start day in separate files conflict.
- Apply the same overlap check after Azure runs have been selected, across
  different export resource IDs too. A billing-account export and a
  subscription export can contain the same subscription. They must not both
  contribute the same provider/subscription/start-day data. Loose files have
  no run metadata; compare them using the same identity/day key and refuse
  an ambiguous cross-file overlap.
- CSV files in a selected run folder, or in folders below it that are not
  runs, that its manifest does not list are ignored. A report that succeeds
  says so in one line on stderr:
  `weir: azure: ignored 1 CSV file not listed by a manifest: 'period/run/extra.csv'`.
- Read CSV parts as streams. Check each part's row count when that part ends,
  and check overlaps as records are read. No temporary files or full-export
  buffering are needed; memory for validation holds only overlap keys
  (provider, subscription-or-None, start day, and source) plus row counters.
  `AzureProvider.fetch` can raise late, after yielding earlier records. Its
  docstring must say callers must not use/report figures from an unfinished
  read. `weir report` adds records up as it reads them, keeping none, so its
  memory does not grow with the number of rows; it prints only after the
  stream is exhausted, and if reading raises, it prints no figures.
- Exact diagnostics (paths shown relative to the input directory):
  - `azure: overlapping charge days in 'older.csv' and 'newer.csv' for Microsoft / synthetic-subscription-1 on 2025-07-01`
  - `azure: invalid manifest 'period/run/manifest.json': <reason>`
  - `azure: missing part 'period/run/part0.csv' listed by 'period/run/manifest.json'`
  - `azure: duplicate part name 'part0.csv' in 'period/run/manifest.json'`
  - `azure: part 'period/run/part0.csv' has 2 data rows; manifest declares 3`
  - `azure: manifest 'period/run/manifest.json' declares 2 parts; found 1`
  - `azure: cannot read part 'period/run/part0.csv': <reason>`
  - `azure: cannot read file 'export.csv': <reason>`
  - `azure: run 'period/run' has missing or invalid submittedTime`
  - `azure: runs 'period/run-a' and 'period/run-b' have the same submittedTime`
  - `azure: 'period/run/part0.csv' is a symbolic link; links are not read`
  - `azure: parts 'period/run/part0.csv' and 'period/run/part1.csv' listed by 'period/run/manifest.json' are the same file`

## Files

| File | Change |
|---|---|
| `src/weir/providers/azure.py` | Discover and validate run manifests; select by manifest resource ID, period name, and submitted time; safely map part basenames; stream parts and count rows; detect overlap days across run and loose-file sources. |
| `tests/test_azure.py` | Synthetic manifests, runs, parts, loose files, streaming and overlap cases. |
| `tests/test_cli.py` | Report failures emit no partial figures. |
| `tests/data/azure_manifest_sample.json` | Small hand-written synthetic manifest if a shared fixture helps. |

Do not change `CostRecord`, `report.py`, other providers, or add
dependencies. `focus.py` changes only to refuse damaged input. All fixture paths, IDs, rows and amounts must be synthetic.

## Implementation jobs

Each job changes at most two files. Finish a job's tests before starting the
next; each job can be implemented from this document alone.

### Job 1: manifest and part integrity (`azure.py`, `test_azure.py`)

Add these helpers:

- `_read_manifest(path: Path) -> dict[str, object]`: parse JSON and validate
  required fields/types, including export resource ID, run metadata, counts,
  and blob list.
- `_part_path(run_dir: Path, blob_name: str, manifest_path: Path) -> Path`:
  validate a nonempty storage path and return `run_dir / basename`; reject
  separators in the basename, dot names, absolute paths, and duplicate
  basenames at the manifest validation layer.
- `_iter_part_records(path: Path, expected_rows: int) -> Iterator[CostRecord]`:
  stream the FOCUS reader, track the part's row count, and raise at EOF if
  actual count differs from the declaration.

Tests: valid manifest; malformed JSON; each required field missing/wrong
type; unsafe and duplicate basenames; missing part; unreadable part; part
row count mismatch; blob count mismatch; total row count mismatch. Assert
errors happen before the helper yields any record.

### Job 2: run discovery and selection (`azure.py`, `test_azure.py`)

Add:

- `_find_run_dirs(root: Path) -> tuple[list[Path], list[Path]]`: recursively
  find manifest-containing run directories and CSV/CSV.GZ files outside
  those run directories and outside the root; return runs and invalid loose
  paths. Direct-root CSV/CSV.GZ files remain loose inputs.
- `_parse_submitted_time(value: str) -> tuple[datetime, int]`: enforce UTC
  `...SS.fffffffZ` and return whole seconds plus exact 100 ns fraction.
- `_select_latest_runs(period_dirs: Iterable[Path]) -> list[Path]`: group
  parsed run manifests by `(exportConfig.resourceId, parent period name)`;
  select unique maximum submitted time and reject missing/invalid times
  when a group has multiple runs or duplicate maximum times. Single runs
  also require a valid timestamp for consistent validation.
- `_azure_run_parts(run_dir: Path) -> Iterator[Path]`: yield selected
  manifest parts only, in manifest order, validating manifest counts.

Tests: recursive discovery; direct-root loose files; nested CSV without a
manifest fails with its path; direct-root files and Azure runs are both
included. Exact seven-digit ordering including values differing only in the
last digit; same timestamp error; malformed/missing timestamp error; folder
mtime and RunID lexical order have no effect; separate resource IDs under
same folder label do not compete; same resource ID and same period folder
name at different paths compete; different period names remain independent;
latest incomplete run errors instead of falling back; listed parts included
and unlisted CSV ignored.

### Job 3: stream and overlap validation (`azure.py`, `test_azure.py`)

Add:

- `_record_day_key(record: CostRecord) -> tuple[str, str | None, date]`:
  provider, subscription (including `None`), and UTC date of
  `charge_period_start`.
- `_iter_sources(run_dirs: Iterable[Path], loose_paths: Iterable[Path], start: datetime, end: datetime) -> Iterator[CostRecord]`:
  stream each selected run as one source across all its parts and each loose
  file as its own source; check overlap before applying `[start, end)`
  filtering. Raise on conflicts and row-count mismatches.
- `AzureProvider.fetch(self, start: datetime, end: datetime) -> Iterator[CostRecord]`:
  document that an error can occur late and callers must not use figures
  from an unfinished read.

Tests: same start day in separate sources fails and names both; two parts in
one run sharing a day pass; next-day rows pass even if a charge period spans
multiple days; `None` subscription rows conflict for same provider/day;
different subscription/provider passes; identical rows within one loose file
both count; overlap across two resource IDs fails after run selection;
malformed out-of-window part still fails; generated input is processed as
an iterator without storing `CostRecord`s (only overlap keys are retained).

### Job 4: CLI all-or-nothing reporting tests (`cli.py`, `test_cli.py`)

`_cmd_report(args: argparse.Namespace) -> int` passes
`provider.fetch(...)` straight to `totals`, inside its error handler, and
prints only after `totals` returns.
Tests: a bad later part after a readable first part returns 1 with exact
stderr and empty stdout; overlap errors have empty stdout; valid report keeps
current CSV and table behavior. Run the focused Azure and CLI tests while
working, then `make check` before commit.

## Done when

Azure layout reads only the unique newest run by manifest submission time;
every selected manifest and part is complete and validated; overlap checks
compare only between run/file sources using report start-day identity;
duplicates across parts of one run and within one loose file remain; all
errors yield no figures; `make check` passes; and no real account data or
identifiers are present.
