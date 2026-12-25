"""Tests for the Google Cloud connector. All data is invented."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import shutil
import tracemalloc
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from weir.model import CostRecord
from weir.providers.gcp import COLUMNS, GcpProvider

ROOT = Path(__file__).parent.parent
JULY = datetime(2025, 7, 1, tzinfo=UTC)
AUGUST = datetime(2025, 8, 1, tzinfo=UTC)
HEADER = ",".join(COLUMNS)


def _row(
    *,
    day: int = 1,
    project: str = "project-a",
    account: str = "billing-a",
    cost: str = "1.5",
    service: str = "Compute Engine",
) -> str:
    """A row as the export query writes it: all text, NULL as blank."""
    return (
        f"{account},Google Cloud,{service},2025-07-{day:02}T00:00:00.000000Z,"
        f"2025-07-{day:02}T01:00:00.000000Z,{cost},{cost},USD,{project},"
    )


def _fingerprint(values: list[str]) -> int:
    framed = "".join(f"{len(value.encode())}:{value}" for value in values)
    return int(hashlib.sha256(framed.encode()).hexdigest()[:15], 16)


def _checksum(rows: tuple[str, ...]) -> int:
    """The export query's checksum, for rows whose fields need no quoting."""
    return sum(_fingerprint(row.split(",")) for row in rows)


def _csv(path: Path, *rows: str, header: str = HEADER) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = ("\n".join((header, *rows)) + "\n").encode()
    path.write_bytes(gzip.compress(data) if path.name.endswith(".gz") else data)
    return path


def _manifest(folder: Path, *rows: str, **changes: object) -> Path:
    """The manifest of a run whose whole snapshot is ``rows``."""
    folder.mkdir(parents=True, exist_ok=True)
    fields: dict[str, object] = {
        "billing_account_id": "billing-a",
        "first_day": "2025-07-01",
        "end_day": "2025-08-01",
        "row_count": str(len(rows)),
        "checksum": str(_checksum(rows)),
    }
    path = folder / "manifest-000000000000.json"
    path.write_text(json.dumps(fields | changes) + "\n", encoding="utf-8")
    return path


def _run(folder: Path, *parts: list[str], **changes: object) -> Path:
    """A run folder with one data file for each part."""
    for number, rows in enumerate(parts):
        _csv(folder / f"data-{number:012}.csv", *rows)
    _manifest(folder, *[row for part in parts for row in part], **changes)
    return folder


def _part(folder: Path, number: int) -> Path:
    return folder / f"data-{number:012}.csv"


def _two_parts(folder: Path) -> Path:
    return _run(folder, [_row(cost="10")], [_row(day=2, cost="30")])


def _read(root: Path, start: datetime = JULY, end: datetime = AUGUST) -> list[CostRecord]:
    return list(GcpProvider(root).fetch(start, end))


def _total(root: Path) -> Decimal:
    return sum((record.billed_cost for record in _read(root)), Decimal(0))


def _fails(root: Path, message: str) -> None:
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        _read(root)


def test_reads_every_part_exactly_whatever_its_name_or_compression(tmp_path: Path) -> None:
    rows = [_row(cost="0.000000001"), _row(cost="-2.5"), _row(cost="1E+3", project="")]
    _csv(tmp_path / "renamed.csv", rows[0], rows[1])
    _csv(tmp_path / "other.csv.gz", rows[2])
    _csv(tmp_path / "data-000000000007.csv")  # header only
    _manifest(tmp_path, *reversed(rows))  # the order of rows does not matter

    records = _read(tmp_path)

    assert sum((r.billed_cost for r in records), Decimal(0)) == Decimal("997.500000001")
    assert [r.sub_account_id for r in records] == [None, "project-a", "project-a"]
    assert records[0].resource_id is None


def test_checksum_covers_quoted_text_as_it_was_before_quoting(tmp_path: Path) -> None:
    written = _row(service='"Storage, ""cold""\nand more"')
    _csv(tmp_path / "data.csv", written)
    values = _row(service="x").split(",")
    values[2] = 'Storage, "cold"\nand more'
    _manifest(tmp_path, written, checksum=str(_fingerprint(values)))

    assert _read(tmp_path)[0].service_name == values[2]


def test_window_is_by_start_time_and_every_row_is_still_checked(tmp_path: Path) -> None:
    _run(tmp_path, [_row(day=n) for n in range(1, 6)])
    records = _read(tmp_path, datetime(2025, 7, 2, tzinfo=UTC), datetime(2025, 7, 4, tzinfo=UTC))
    assert [r.charge_period_start.day for r in records] == [2, 3]


@pytest.mark.parametrize("header", [HEADER.replace(",SubAccountId", ""), "BillingAccountId"])
def test_the_project_column_is_required(tmp_path: Path, header: str) -> None:
    _csv(tmp_path / "data.csv", header=header)
    _manifest(tmp_path)
    with pytest.raises(ValueError, match="missing required column"):
        _read(tmp_path)


def test_columns_the_checksum_does_not_cover_are_refused(tmp_path: Path) -> None:
    _csv(tmp_path / "data.csv", header=HEADER + ",BilledCost")
    _manifest(tmp_path)
    _fails(
        tmp_path,
        "gcp: cannot read file 'data.csv': "
        "has columns the export query in weir's README does not write",
    )


@pytest.mark.parametrize("lost", [0, 1])
def test_a_lost_part_is_refused(tmp_path: Path, lost: int) -> None:
    _two_parts(tmp_path / "run")
    _part(tmp_path / "run", lost).unlink()
    _fails(
        tmp_path,
        "gcp: run 'run' has 1 rows; its manifest declares 2; download all of its files, each once",
    )


@pytest.mark.parametrize("line_end", [b"\n", b"\r\n"])
def test_a_part_replaced_by_a_copy_of_another_is_refused(tmp_path: Path, line_end: bytes) -> None:
    _two_parts(tmp_path)
    _part(tmp_path, 1).write_bytes(_part(tmp_path, 0).read_bytes().replace(b"\n", line_end))
    _fails(
        tmp_path,
        "gcp: run '.' does not match its manifest's checksum; download its files again",
    )


def test_a_separator_inside_a_field_cannot_move_values_between_fields(tmp_path: Path) -> None:
    """A review's case: joined with a separator, both rows read as the same text."""
    start, end = "2025-07-01T00:00:00.000000Z", "2025-07-01T01:00:00.000000Z"
    cheap = [start, end, "10", "10", "USD", "project-a"]
    dear = [start, end, "30", "30", "USD", "project-a"]
    head = "billing-a,Google Cloud"
    exported = ",".join([head, "\x1f".join(["svc", *dear, "r"]), *cheap, ""])
    changed = ",".join([head, "svc", *dear, "\x1f".join(["r", *cheap, ""])])
    _csv(tmp_path / "data.csv", changed)
    _manifest(tmp_path, exported)

    with pytest.raises(ValueError, match="checksum"):
        _read(tmp_path)


def test_checksum_of_a_fixed_row(tmp_path: Path) -> None:
    """Worked out by hand from the SQL in the README; NOT run in BigQuery.

    Each field is its length in UTF-8 bytes, ``:``, then the field, and a blank
    one is ``0:``. For the row below the SQL hashes these bytes (``é`` is two)::

        9:billing-a12:Google Cloud5:Café27:2025-07-01T00:00:00.000000Z
        27:2025-07-01T01:00:00.000000Z3:1.52:-13:USD9:project-a0:

    (one line, no break). ``sha256sum`` of them starts ``71fff1ba4691004``,
    which as ``CAST('0x...' AS INT64)`` is the number below.
    """
    row = (
        "billing-a,Google Cloud,Café,2025-07-01T00:00:00.000000Z,"
        "2025-07-01T01:00:00.000000Z,1.5,-1,USD,project-a,"
    )
    _csv(tmp_path / "data.csv", row)
    _manifest(tmp_path, row, checksum=str(0x71FFF1BA4691004))

    assert len(_read(tmp_path)) == 1


@pytest.mark.parametrize(
    ("old", "new"),
    [(b",30,30,", b",3,30,"), (b"project-a", b"project-b"), (b"-02T", b"-03T")],
)
def test_a_changed_value_is_refused(tmp_path: Path, old: bytes, new: bytes) -> None:
    _two_parts(tmp_path)
    path = _part(tmp_path, 1)
    path.write_bytes(path.read_bytes().replace(old, new))
    with pytest.raises(ValueError, match="checksum"):
        _read(tmp_path)


def test_a_file_copied_in_twice_is_refused(tmp_path: Path) -> None:
    _two_parts(tmp_path)
    shutil.copy(_part(tmp_path, 0), tmp_path / "data (1).csv")
    with pytest.raises(ValueError, match="has 3 rows; its manifest declares 2"):
        _read(tmp_path)


def test_two_parts_that_look_the_same_are_both_counted(tmp_path: Path) -> None:
    _run(tmp_path, [_row(cost="10")], [_row(cost="10")])
    assert _total(tmp_path) == 20


def test_header_only_files_beside_data_are_accepted(tmp_path: Path) -> None:
    _csv(tmp_path / "data.csv", _row())
    _csv(tmp_path / "data-000000000001.csv")
    _csv(tmp_path / "data-000000000002.csv.gz")
    _manifest(tmp_path, _row())
    assert len(_read(tmp_path)) == 1


@pytest.mark.parametrize("header_file", [True, False])
def test_an_export_with_no_rows_is_accepted(tmp_path: Path, header_file: bool) -> None:
    no_rows: list[str] = []
    if header_file:
        _run(tmp_path / "empty", no_rows)
    else:
        _run(tmp_path / "empty")
    assert _read(tmp_path) == []


def test_overlap_is_by_account_and_days_asked_for_not_by_the_rows(tmp_path: Path) -> None:
    _run(tmp_path / "old", [_row(day=1)])
    _run(tmp_path / "new", [_row(day=30, project="project-b")], first_day="2025-07-30")
    _fails(
        tmp_path,
        "gcp: runs 'old' and 'new' both cover 2025-07-30 for one billing account; "
        "keep only one of them",
    )


def test_a_run_with_no_rows_still_overlaps(tmp_path: Path) -> None:
    _run(tmp_path / "a", [_row()])
    _run(tmp_path / "b")
    with pytest.raises(ValueError, match="both cover 2025-07-01"):
        _read(tmp_path)


def test_adjacent_days_and_other_billing_accounts_add_up(tmp_path: Path) -> None:
    _run(tmp_path / "early", [_row(day=1, project="")], end_day="2025-07-02")
    _run(tmp_path / "late", [_row(day=2, project="")], first_day="2025-07-02")
    other = _row(account="billing-b", project="")
    _run(tmp_path / "other" / "deeper", [other], billing_account_id="billing-b")
    assert len(_read(tmp_path)) == 3


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"billing_account_id": "billing-b"}, "a row is for another billing account than"),
        ({"first_day": "2025-07-02"}, "a row starts on 2025-07-01, outside the manifest's days"),
        ({"end_day": "2025-07-01", "first_day": "2025-06-01"}, "a row starts on 2025-07-01"),
    ],
)
def test_rows_must_be_what_the_manifest_asked_for(
    tmp_path: Path, changes: dict[str, str], why: str
) -> None:
    _run(tmp_path, [_row()], **changes)
    with pytest.raises(ValueError, match=why):
        _read(tmp_path)


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"row_count": 1}, "row_count must be a non-empty string"),
        ({"row_count": "-1"}, "row_count '-1' is not a whole number"),
        ({"checksum": ""}, "checksum must be a non-empty string"),
        ({"billing_account_id": None}, "billing_account_id must be a non-empty string"),
        ({"first_day": "July"}, "Invalid isoformat string: 'July'"),
        ({"end_day": "2025-07-01"}, "end_day must be after first_day"),
    ],
)
def test_a_bad_manifest_is_refused(tmp_path: Path, changes: dict[str, object], why: str) -> None:
    _run(tmp_path, [_row()], **changes)
    _fails(tmp_path, f"gcp: invalid manifest 'manifest-000000000000.json': {why}")


def test_a_reused_folder_is_refused_and_an_empty_extra_manifest_is_not(tmp_path: Path) -> None:
    manifest = _run(tmp_path, [_row()]) / "manifest-000000000000.json"
    extra = tmp_path / "manifest-000000000001.json"
    extra.write_text("", encoding="utf-8")
    assert len(_read(tmp_path)) == 1

    shutil.copy(manifest, extra)
    with pytest.raises(ValueError, match="hold 2 lines, not 1; use one folder for each"):
        _read(tmp_path)


@pytest.mark.parametrize(
    ("row", "why"),
    [
        (_row() + ",extra", "a row does not have as many fields as the header"),
        (_row().removesuffix(","), "a row does not have as many fields as the header"),
        (_row(cost=""), "line 2: BilledCost is not a number"),
        (_row().replace("Google Cloud", ""), "ProviderName is empty"),
        (
            _row().replace(".000000Z", ""),
            "line 2: timestamp '2025-07-01T00:00:00' must carry a UTC offset or 'Z'",
        ),
    ],
)
def test_bad_rows_are_refused_with_their_file(tmp_path: Path, row: str, why: str) -> None:
    _csv(tmp_path / "bad.csv", row)
    _manifest(tmp_path, _row())
    _fails(tmp_path, f"gcp: cannot read file 'bad.csv': {why}")


@pytest.mark.parametrize("name", ["empty.csv", "torn.csv.gz"])
def test_a_damaged_download_is_refused(tmp_path: Path, name: str) -> None:
    path = _csv(tmp_path / name, _row())
    path.write_bytes(b"" if name == "empty.csv" else path.read_bytes()[:-12])
    _manifest(tmp_path, _row())
    with pytest.raises(ValueError, match=f"^gcp: cannot read file '{re.escape(name)}': "):
        _read(tmp_path)


def test_data_without_a_manifest_is_not_left_out(tmp_path: Path) -> None:
    _fails(tmp_path, "gcp: no export run (a folder with a manifest*.json) in the export folder")
    _run(tmp_path / "a", [_row()])
    _csv(tmp_path / "b" / "data.csv", _row())
    _fails(
        tmp_path,
        "gcp: 'b/data.csv' has no manifest*.json beside it; "
        "keep each export run in its own folder with its manifest",
    )


def test_links_and_non_files_are_refused(tmp_path: Path) -> None:
    root = _run(tmp_path / "exports", [_row()])
    link = root / "b.csv"
    link.symlink_to(_part(root, 0))
    _fails(root, "gcp: 'b.csv' is a symbolic link; links are not read")
    link.unlink()
    os.mkfifo(link)
    _fails(root, "gcp: cannot read file 'b.csv': not a regular file")


def test_directory_comes_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("WEIR_GCP_FOCUS_DIR", raising=False)
    with pytest.raises(RuntimeError, match="WEIR_GCP_FOCUS_DIR"):
        GcpProvider().fetch(JULY, AUGUST)
    _run(tmp_path, [_row()])
    monkeypatch.setenv("WEIR_GCP_FOCUS_DIR", str(tmp_path))
    assert len(list(GcpProvider().fetch(JULY, AUGUST))) == 1


def test_memory_does_not_grow_with_the_rows_or_projects(tmp_path: Path) -> None:
    def peak(rows: int) -> int:
        root = _run(tmp_path / str(rows), [_row(project=f"p-{n}") for n in range(rows)])
        tracemalloc.start()
        try:
            assert sum(1 for _ in GcpProvider(root).fetch(JULY, AUGUST)) == rows
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    peak(10)  # first-use imports and caches
    assert peak(20_000) - peak(5_000) < 500_000


def test_the_documented_query_writes_what_the_reader_checks() -> None:
    def query(path: str) -> str:
        return (ROOT / path).read_text(encoding="utf-8").split("```sql\n")[1].split("```")[0]

    sql = query("README.md")
    assert query("docs/helix/03-slices/slice-04-gcp-focus-csv.md") == sql

    table = sql.split("CREATE TEMP TABLE weir_rows AS")[1].split("\nFROM ")[0]
    assert tuple(re.findall(r"AS (\w+),?$", table, re.MULTILINE)) == COLUMNS
    assert "CONCAT(CAST(BYTE_LENGTH(v) AS STRING), ':', v)" in sql
    assert tuple(re.findall(r"weir_field\((\w+)\)", sql.split("SHA256(")[1])) == COLUMNS
    # The start times are checked on the snapshot, not by a second read of the table.
    assert sql.count("FROM `PROJECT.DATASET.") == 1
    assert table.count("IFNULL(") == len(COLUMNS)
    assert table.count("'%Y-%m-%dT%H:%M:%E6SZ'") == 2
    assert table.count("AS STRING)") == 2  # both costs
    assert "overwrite" not in sql
