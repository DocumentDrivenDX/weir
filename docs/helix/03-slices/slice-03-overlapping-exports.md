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
`dataRowCount`, and each blob's `blobName` and `dataRowCount`.

Identify an export by `exportConfig.resourceId`, not its folder name. Group
runs by export resource ID and period. The newest is the run with the latest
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
`.`/`..`, separators, absolute paths, and duplicate final names. Thus no
manifest value is joined as a path and no blob can reach outside its run
folder.

Sources: [Azure export folder layout and overwrite behavior](https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-improved-exports#how-are-the-exported-files-organized-in-the-blob-storage-folders),
[manifest example and partition contents](https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-improved-exports#manifest-file),
[overwrite and partition defaults](https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-improved-exports#define-the-export-destination).

## Behaviour

- In Azure layout mode, group by `(exportConfig.resourceId, period
  directory)`. For each group select the unique latest submitted time, then
  read every listed part in manifest order. Never glob or infer part names.
- `blobCount` must equal the number of manifest blob entries. Each listed
  file must exist, be readable, and contain exactly its declared
  `dataRowCount` data rows (header excluded). The sum of part row counts
  must equal manifest `dataRowCount`. Missing, malformed, unreadable,
  contradictory, or truncated inputs are errors. A broken latest run is an
  error even when an older run is complete.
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
- All parsing and validation must finish successfully before any totals are
  printed. Since CSV reading is streaming, do not retain all `CostRecord`s
  or a whole export in memory. Keep only the overlap keys (provider,
  subscription-or-None, start day, and source path) plus per-part row
  counters; spool validated records to standard-library temporary files,
  then stream the spool into `totals` only after every check passes. Close
  and remove spools on success or error.
- Exact diagnostics (paths shown relative to the input directory):
  - `azure: overlapping charge days in 'older.csv' and 'newer.csv' for Microsoft / synthetic-subscription-1 on 2025-07-01`
  - `azure: invalid manifest 'period/run/manifest.json': <reason>`
  - `azure: missing part 'period/run/part0.csv' listed by 'period/run/manifest.json'`
  - `azure: duplicate part name 'part0.csv' in 'period/run/manifest.json'`
  - `azure: part 'period/run/part0.csv' has 2 data rows; manifest declares 3`
  - `azure: manifest 'period/run/manifest.json' declares 2 parts; found 1`
  - `azure: cannot read part 'period/run/part0.csv': <reason>`
  - `azure: run 'period/run' has missing or invalid submittedTime`
  - `azure: runs 'period/run-a' and 'period/run-b' have the same submittedTime`

## Files

| File | Change |
|---|---|
| `src/weir/providers/azure.py` | Discover and validate run manifests; select by manifest resource ID, period, and submitted time; safely map part basenames; stream parts and count rows; detect overlap days across selected and loose exports; spool validated rows. |
| `src/weir/cli.py` | Read all validated spools before printing totals; clean up on all exits; render one-line errors with exit 1 and no stdout figures. |
| `tests/test_azure.py` | Synthetic manifests, runs, parts, loose files, streaming and overlap cases. |
| `tests/test_cli.py` | Report failures emit no partial figures and clean temporary spools. |
| `tests/data/azure_manifest_sample.json` | Small hand-written synthetic manifest if a shared fixture helps. |

Do not change `CostRecord`, `focus.py`, `report.py`, other providers, or add
dependencies. All fixture paths, IDs, rows and amounts must be synthetic.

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
- `_iter_part_records(path: Path) -> Iterator[CostRecord]`: stream the
  existing FOCUS reader and count rows, raising if actual count differs from
  the part declaration.

Tests: valid manifest; malformed JSON; each required field missing/wrong
type; unsafe and duplicate basenames; missing part; unreadable part; part
row count mismatch; blob count mismatch; total row count mismatch. Assert
errors happen before the helper yields any record.

### Job 2: run selection (`azure.py`, `test_azure.py`)

Add:

- `_parse_submitted_time(value: str) -> tuple[datetime, int]`: enforce UTC
  `...SS.fffffffZ` and return whole seconds plus exact 100 ns fraction.
- `_select_latest_runs(period_dirs: Iterable[Path]) -> list[Path]`: group
  parsed run manifests by `(exportConfig.resourceId, period directory)`;
  select unique maximum submitted time and reject missing/invalid times
  when a group has multiple runs or duplicate maximum times. Single runs
  also require a valid timestamp for consistent validation.
- `_azure_run_parts(run_dir: Path) -> Iterator[Path]`: yield selected
  manifest parts only, in manifest order, validating manifest counts.

Tests: exact seven-digit ordering including values differing only in the
last digit; same timestamp error; malformed/missing timestamp error; folder
mtime and RunID lexical order have no effect; separate resource IDs under
same folder label do not compete; same resource ID under different folder
labels does compete; separate periods remain independent; latest incomplete
run errors instead of falling back; listed parts included and unlisted CSV
ignored.

### Job 3: stream and overlap validation (`azure.py`, `test_azure.py`)

Add:

- `_record_day_key(record: CostRecord) -> tuple[str, str | None, date]`:
  provider, subscription (including `None`), and UTC date of
  `charge_period_start`.
- `_validate_no_overlaps(sources: Iterable[tuple[Path, Iterable[CostRecord]]]) -> None`:
  compare keys across distinct source files, including different selected
  Azure exports; allow repeated rows within one source; report both source
  paths and the first conflicting key deterministically.
- `_spool_validated_records(sources: Iterable[tuple[Path, Iterable[CostRecord]]]) -> Iterator[CostRecord]`:
  stream rows to standard-library temporary files while counting manifest
  rows and recording overlap keys; yield records from the spool only after
  all sources pass. Always clean up temporary files.

Tests: same start day in separate files fails and names both; next-day rows
pass even if a charge period spans multiple days; `None` subscription rows
conflict for same provider/day; different subscription/provider passes;
identical rows within one file both count; overlap across two resource IDs
fails after run selection; large generated input is processed without
retaining all records (instrument the stream/spool boundary).

### Job 4: CLI all-or-nothing reporting (`cli.py`, `test_cli.py`)

Update:

- `_cmd_report(args: argparse.Namespace) -> int`: consume the validated
  provider stream fully before calling `totals` or writing stdout; catch
  input errors, print one diagnostic to stderr, and return 1.
- `_print_report(records: Iterable[CostRecord], format: str) -> None`:
  calculate and print the selected format only after validation completed.

Tests: a bad later part after a readable first part returns 1 with exact
stderr and empty stdout; overlap errors have empty stdout; valid report keeps
current CSV and table behavior; temporary spools are removed on success and
failure. Run the focused Azure and CLI tests while working, then `make check`
before commit.

## Done when

Azure layout reads only the unique newest run by manifest submission time;
every selected manifest and part is complete and validated; loose and
cross-export overlap checks use report start-day identity; duplicates within
one file remain; all errors yield no figures; `make check` passes; and no
real account data or identifiers are present.
