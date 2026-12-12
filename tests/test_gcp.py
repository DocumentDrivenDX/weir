"""Tests for the Google Cloud connector. All data is invented."""

from __future__ import annotations

import gzip
import os
import re
import shutil
import tracemalloc
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from weir.model import CostRecord
from weir.providers.gcp import GcpProvider

JULY = datetime(2025, 7, 1, tzinfo=UTC)
AUGUST = datetime(2025, 8, 1, tzinfo=UTC)

HEADER = (
    "BillingAccountId,ProviderName,ServiceName,ChargePeriodStart,ChargePeriodEnd,"
    "BilledCost,EffectiveCost,BillingCurrency,SubAccountId,ResourceId,"
    "x_WeirRowCount,x_WeirExportId"
)


def _row(
    declared: int,
    export: str = "export-a",
    *,
    day: int = 1,
    project: str = "project-a",
    account: str = "billing-a",
    cost: str = "1.5",
) -> str:
    return (
        f"{account},Google Cloud,Compute Engine,2025-07-{day:02} 00:00:00 UTC,"
        f"2025-07-{day:02} 01:00:00 UTC,{cost},{cost},USD,{project},,{declared},{export}"
    )


def _write(path: Path, *rows: str, header: str = HEADER) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join((header, *rows)) + "\n"
    if path.name.endswith(".gz"):
        with gzip.open(path, "wt", encoding="utf-8") as stream:
            stream.write(text)
    else:
        path.write_text(text, encoding="utf-8")
    return path


def _shard(root: Path, number: int) -> Path:
    return root / f"export-{number:012}.csv"


def _three_shards(root: Path) -> None:
    """One export of six rows in three files of two."""
    for number in range(3):
        _write(_shard(root, number), *[_row(6, day=number * 2 + n + 1) for n in range(2)])


def _read(root: Path, start: datetime = JULY, end: datetime = AUGUST) -> list[CostRecord]:
    return list(GcpProvider(root).fetch(start, end))


def _fails(root: Path, message: str) -> None:
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        _read(root)


def test_reads_every_file_of_an_export_exactly(tmp_path: Path) -> None:
    _write(_shard(tmp_path, 0), _row(3, cost="0.000000001"), _row(3, cost="-2.5"))
    _write(tmp_path / "export-000000000001.csv.gz", _row(3, cost="1E+3"))
    _write(_shard(tmp_path, 2))  # header only, beside shards with rows

    records = _read(tmp_path)

    assert sum((r.billed_cost for r in records), Decimal(0)) == Decimal("997.500000001")
    assert records[0].charge_period_start == JULY
    assert records[0].sub_account_id == "project-a"
    assert records[0].resource_id is None


def test_window_is_by_start_time_and_every_row_still_counts_toward_the_export(
    tmp_path: Path,
) -> None:
    _three_shards(tmp_path)
    records = _read(tmp_path, datetime(2025, 7, 2, tzinfo=UTC), datetime(2025, 7, 4, tzinfo=UTC))
    assert [r.charge_period_start.day for r in records] == [2, 3]


@pytest.mark.parametrize("missing", [0, 1, 2])
def test_a_missing_file_of_a_set_is_an_error(tmp_path: Path, missing: int) -> None:
    _three_shards(tmp_path)
    _shard(tmp_path, missing).unlink()
    first = _shard(tmp_path, 1 if missing == 0 else 0).name
    _fails(
        tmp_path,
        f"gcp: the export of '{first}' declares 6 rows; its files hold 4; "
        "download all of its files",
    )


@pytest.mark.parametrize("copy", ["export-000000000000 (1).csv", "copy.csv.gz"])
def test_the_same_file_twice_is_an_error_even_if_the_count_would_match(
    tmp_path: Path, copy: str
) -> None:
    _three_shards(tmp_path)
    if copy.endswith(".gz"):
        with gzip.open(tmp_path / copy, "wb") as stream:
            stream.write(_shard(tmp_path, 0).read_bytes())
    else:
        shutil.copy(_shard(tmp_path, 0), tmp_path / copy)
    _shard(tmp_path, 2).unlink()  # same size, so the row count alone adds up

    with pytest.raises(ValueError, match=r"are the same file; remove one$"):
        _read(tmp_path)


def test_an_edited_copy_gives_too_many_rows(tmp_path: Path) -> None:
    _write(tmp_path / "a.csv", _row(2), _row(2, cost="2"))
    _write(tmp_path / "b.csv", _row(2))
    _fails(
        tmp_path,
        "gcp: the export of 'a.csv' declares 2 rows; its files hold more (is a file there twice?)",
    )


def test_two_exports_of_the_same_days_are_an_error(tmp_path: Path) -> None:
    _write(tmp_path / "old.csv", _row(1, "export-a"))
    _write(tmp_path / "new.csv", _row(2, "export-b"), _row(2, "export-b", day=2))
    _fails(
        tmp_path,
        "gcp: overlapping charge days in 'new.csv' and 'old.csv' for "
        "Google Cloud / project-a on 2025-07-01; keep only one export of those days",
    )


def test_exports_of_other_days_projects_and_billing_accounts_add_up(tmp_path: Path) -> None:
    _write(tmp_path / "a.csv", _row(2, "export-a", project=""), _row(2, "export-a", project=""))
    _write(tmp_path / "b.csv", _row(1, "export-b", day=2, project=""))
    _write(tmp_path / "c.csv", _row(1, "export-c", project="", account="billing-b"))
    _write(tmp_path / "d.csv", _row(1, "export-d"))
    assert len(_read(tmp_path)) == 5


@pytest.mark.parametrize("name", ["alone.csv", "other-000000000007.csv"])
def test_a_header_only_file_without_data_siblings_is_an_error(tmp_path: Path, name: str) -> None:
    _write(_shard(tmp_path, 0), _row(1))
    _write(tmp_path / name)
    _fails(tmp_path, f"gcp: '{name}' holds no rows; download the rest of its export or remove it")


@pytest.mark.parametrize(
    ("header", "row", "why"),
    [
        (
            HEADER.replace(",x_WeirRowCount,x_WeirExportId", ""),
            _row(1).removesuffix(",1,export-a"),
            "the last two columns must be x_WeirRowCount and x_WeirExportId; "
            "export again with the query in weir's README",
        ),
        (
            HEADER.replace("BillingAccountId,", "Other,"),
            _row(1),
            "missing required column 'BillingAccountId'",
        ),
        (
            HEADER.replace("ResourceId", "BilledCost"),
            _row(1),
            "a column name appears twice",
        ),
        (HEADER, _row(1) + ",extra", "a row does not have as many fields as the header"),
        (
            HEADER,
            _row(1).removesuffix(",export-a"),
            "a row does not have as many fields as the header",
        ),
        (HEADER, _row(1, ""), "x_WeirExportId is empty"),
        (HEADER, _row(-1), "x_WeirRowCount '-1' is not a row count"),
        (HEADER, _row(1, cost=""), "line 2: cost '' is not a number"),
        (
            HEADER,
            _row(1).replace(" UTC", ""),
            "line 2: timestamp '2025-07-01 00:00:00' must carry a UTC offset or 'Z'",
        ),
    ],
)
def test_bad_files_are_refused_with_their_name(
    tmp_path: Path, header: str, row: str, why: str
) -> None:
    _write(tmp_path / "bad.csv", row, header=header)
    _fails(tmp_path, f"gcp: cannot read file 'bad.csv': {why}")


def test_rows_of_one_export_must_agree_on_its_size(tmp_path: Path) -> None:
    _write(tmp_path / "a.csv", _row(10), _row(1))
    _fails(
        tmp_path,
        "gcp: 'a.csv' has a row whose x_WeirRowCount differs from the rest of its export; "
        "export again",
    )


@pytest.mark.parametrize("name", ["empty.csv", "torn.csv.gz"])
def test_a_damaged_download_is_refused(tmp_path: Path, name: str) -> None:
    path = _write(tmp_path / name, _row(1))
    path.write_bytes(b"" if name == "empty.csv" else path.read_bytes()[:-12])
    with pytest.raises(ValueError, match=f"^gcp: cannot read file '{re.escape(name)}': "):
        _read(tmp_path)


def test_nothing_in_the_folder_is_silently_left_out(tmp_path: Path) -> None:
    _fails(tmp_path, "gcp: no *.csv or *.csv.gz file in the export folder")
    _write(tmp_path / "a.csv", _row(1))
    _write(tmp_path / "july" / "b.csv", _row(1, "export-b", day=2))
    _fails(
        tmp_path,
        "gcp: 'july/b.csv' is in a folder below; move it beside the other files or remove it",
    )


def test_links_and_non_files_are_refused(tmp_path: Path) -> None:
    root = tmp_path / "exports"
    real = _write(root / "a.csv", _row(1))
    link = root / "b.csv"
    link.symlink_to(real)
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
    _write(tmp_path / "a.csv", _row(1))
    monkeypatch.setenv("WEIR_GCP_FOCUS_DIR", str(tmp_path))
    assert len(list(GcpProvider().fetch(JULY, AUGUST))) == 1


def test_memory_does_not_grow_with_the_rows(tmp_path: Path) -> None:
    def peak(rows: int) -> int:
        root = tmp_path / str(rows)
        _write(root / "a.csv", *[_row(rows)] * rows)
        tracemalloc.start()
        try:
            assert sum(1 for _ in GcpProvider(root).fetch(JULY, AUGUST)) == rows
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    peak(10)  # first-use imports and caches
    assert peak(20_000) - peak(5_000) < 500_000
