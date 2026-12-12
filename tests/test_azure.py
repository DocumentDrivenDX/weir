"""Tests for the Azure connector."""

# The slice's helpers are private and tested directly.
# pyright: reportPrivateUsage=false

from __future__ import annotations

import gc
import gzip
import json
import os
import re
import shutil
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest

from weir.model import CostRecord
from weir.providers.azure import (
    AzureProvider,
    _azure_run_parts,
    _find_run_dirs,
    _iter_part_records,
    _iter_sources,
    _parse_submitted_time,
    _part_path,
    _read_manifest,
    _select_latest_runs,
)
from weir.providers.exports import start_day_key

SAMPLE = Path(__file__).parent / "data" / "azure_focus_sample.csv"

JULY_START = datetime(2025, 7, 1, tzinfo=UTC)
AUGUST_START = datetime(2025, 8, 1, tzinfo=UTC)
SEPTEMBER_START = datetime(2025, 9, 1, tzinfo=UTC)


HEADER = (
    "ChargePeriodStart,ChargePeriodEnd,BillingCurrency,ProviderName,ServiceName,"
    "SubAccountId,BilledCost,EffectiveCost"
)


def _row(sub: str = "synthetic-subscription-1", day: int = 1, service: str = "svc") -> str:
    return (
        f"2025-07-{day:02}T00:00:00Z,2025-07-{day + 1:02}T00:00:00Z,USD,Microsoft,{service},"
        f"{sub},1.00,1.00"
    )


def _write_csv(path: Path, *rows: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join((HEADER, *rows)) + "\n", encoding="utf-8")
    return path


def _manifest(
    *parts: tuple[str, int],
    resource_id: str = "/synthetic/exports/one",
    submitted: str = "2025-08-02T00:00:00.0000000Z",
) -> dict[str, object]:
    """A synthetic manifest listing ``(file name, data rows)`` parts."""
    return {
        "blobCount": len(parts),
        "dataRowCount": sum(rows for _, rows in parts),
        "exportConfig": {"resourceId": resource_id},
        "runInfo": {
            "submittedTime": submitted,
            "runId": "synthetic-run",
            "startDate": "2025-07-01T00:00:00",
            "endDate": "2025-07-31T00:00:00Z",
        },
        "blobs": [
            {"blobName": f"folder/sample/x/{name}", "dataRowCount": rows} for name, rows in parts
        ],
    }


def _save(run_dir: Path, manifest: object) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def _fails(message: str) -> pytest.RaisesExc[ValueError]:
    """Expect a ``ValueError`` with exactly this message."""
    return pytest.raises(ValueError, match=f"^{re.escape(message)}$")


def _export_dir(tmp_path: Path) -> Path:
    """The sample once plain and once, as another provider, gzipped."""
    export_dir = tmp_path / "exports"
    export_dir.mkdir()
    shutil.copy(SAMPLE, export_dir / "focus-a.csv")
    other = SAMPLE.read_text(encoding="utf-8").replace("Microsoft,", "SyntheticCloud,")
    with gzip.open(export_dir / "focus-b.csv.gz", "wt", encoding="utf-8") as gz:
        gz.write(other)
    return export_dir


def test_fetch_filters_window_and_reads_gzip(tmp_path: Path) -> None:
    provider = AzureProvider(export_dir=_export_dir(tmp_path))

    records = list(provider.fetch(JULY_START, AUGUST_START))

    # Six in-window rows per file; the August row is outside the window,
    # and its start touches ``end`` exactly, so containment excludes it.
    assert len(records) == 12
    assert all(JULY_START <= record.charge_period_start < AUGUST_START for record in records)
    resource_ids = {record.resource_id for record in records}
    assert all(rid is None or "/vm-three" not in rid for rid in resource_ids)
    # Both files were read, gzipped one included.
    bandwidth_total = sum(
        (record.billed_cost for record in records if record.service_name == "Bandwidth"),
        Decimal("0"),
    )
    assert bandwidth_total == Decimal("3.00")


def test_adjacent_windows_count_every_record_once(tmp_path: Path) -> None:
    export_dir = tmp_path / "exports"
    export_dir.mkdir()
    shutil.copy(SAMPLE, export_dir / "focus.csv")
    provider = AzureProvider(export_dir=export_dir)

    # The credit row spans the boundary ([Jul 15, Aug 15)): an overlap rule
    # would yield it in both windows and count the charge twice.
    first = list(provider.fetch(JULY_START, AUGUST_START))
    second = list(provider.fetch(AUGUST_START, SEPTEMBER_START))

    keys = [
        (record.service_name, record.resource_id, record.billed_cost) for record in first + second
    ]
    assert len(keys) == len(set(keys)) == 7


def test_requires_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WEIR_AZURE_FOCUS_DIR", raising=False)

    with pytest.raises(RuntimeError, match="WEIR_AZURE_FOCUS_DIR"):
        list(AzureProvider().fetch(JULY_START, AUGUST_START))


def test_read_manifest_accepts_a_valid_manifest(tmp_path: Path) -> None:
    manifest = _manifest(("part0.csv", 2), ("part1.csv", 1))
    path = _save(tmp_path / "period" / "run", manifest)

    assert _read_manifest(path, root=tmp_path) == manifest


@pytest.mark.parametrize("text", ["{", "[]", ""])
def test_read_manifest_rejects_malformed_json(tmp_path: Path, text: str) -> None:
    path = tmp_path / "manifest.json"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(ValueError, match=r"^azure: invalid manifest 'manifest\.json': "):
        _read_manifest(path, root=tmp_path)


FIELDS: list[tuple[tuple[str | int, ...], object]] = [
    (("exportConfig",), "text"),
    (("exportConfig", "resourceId"), 7),
    (("runInfo",), []),
    (("runInfo", "submittedTime"), 7),
    (("runInfo", "runId"), None),
    (("runInfo", "startDate"), ""),
    (("runInfo", "endDate"), 7),
    (("blobCount",), "1"),
    (("blobCount",), True),
    (("dataRowCount",), -1),
    (("dataRowCount",), 1.0),
    (("blobs",), {}),
    (("blobs", 0), "part0.csv"),
    (("blobs", 0, "blobName"), 7),
    (("blobs", 0, "dataRowCount"), "1"),
]


_ABSENT = object()
"""Passed to ``_edit`` to delete the field instead of replacing it."""


def _edit(manifest: object, keys: tuple[str | int, ...], value: object) -> None:
    """Replace or delete the field found by following ``keys``."""
    for key in keys[:-1]:
        if isinstance(key, str):
            manifest = cast("dict[str, object]", manifest)[key]
        else:
            manifest = cast("list[object]", manifest)[key]
    last = keys[-1]
    if isinstance(last, int):
        cast("list[object]", manifest)[last] = value
    elif value is _ABSENT:
        del cast("dict[str, object]", manifest)[last]
    else:
        cast("dict[str, object]", manifest)[last] = value


@pytest.mark.parametrize(("keys", "wrong"), FIELDS)
def test_read_manifest_rejects_wrong_types(
    tmp_path: Path, keys: tuple[str | int, ...], wrong: object
) -> None:
    manifest = _manifest(("part0.csv", 1))
    _edit(manifest, keys, wrong)
    path = _save(tmp_path / "period" / "run", manifest)

    with pytest.raises(ValueError, match=r"^azure: invalid manifest 'period/run/manifest\.json': "):
        _read_manifest(path, root=tmp_path)


@pytest.mark.parametrize(
    "keys", sorted({keys for keys, _ in FIELDS if isinstance(keys[-1], str)}, key=str)
)
def test_read_manifest_rejects_missing_fields(tmp_path: Path, keys: tuple[str | int, ...]) -> None:
    manifest = _manifest(("part0.csv", 1))
    _edit(manifest, keys, _ABSENT)
    path = _save(tmp_path, manifest)

    with pytest.raises(ValueError, match=rf"missing .*{keys[-1]}$"):
        _read_manifest(path, root=tmp_path)


def test_part_path_uses_only_the_last_component(tmp_path: Path) -> None:
    manifest_path = tmp_path / "manifest.json"
    for blob_name in ("part0.csv", "folder/sample/x/part0.csv", "../../part0.csv"):
        part = _part_path(tmp_path, blob_name, manifest_path, root=tmp_path)
        assert part == tmp_path / "part0.csv"


@pytest.mark.parametrize(
    "blob_name",
    ["", ".", "..", "folder/", "folder/.", "folder/..", "/abs/part0.csv", "a\\part0.csv", "a\\b/c"],
)
def test_unsafe_blob_names_are_rejected(tmp_path: Path, blob_name: str) -> None:
    manifest_path = tmp_path / "manifest.json"

    with pytest.raises(ValueError, match=r"^azure: invalid manifest 'manifest\.json': "):
        _part_path(tmp_path, blob_name, manifest_path, root=tmp_path)


def test_read_manifest_rejects_duplicate_part_names(tmp_path: Path) -> None:
    manifest = _manifest(("a/part0.csv", 1), ("b/part0.csv", 1))
    path = _save(tmp_path / "period" / "run", manifest)

    with _fails("azure: duplicate part name 'part0.csv' in 'period/run/manifest.json'"):
        _read_manifest(path, root=tmp_path)


def test_read_manifest_rejects_blob_count_mismatch(tmp_path: Path) -> None:
    manifest = _manifest(("part0.csv", 1))
    manifest["blobCount"] = 2
    path = _save(tmp_path / "period" / "run", manifest)

    with _fails("azure: manifest 'period/run/manifest.json' declares 2 parts; found 1"):
        _read_manifest(path, root=tmp_path)


def test_read_manifest_rejects_total_row_count_mismatch(tmp_path: Path) -> None:
    manifest = _manifest(("part0.csv", 1), ("part1.csv", 1))
    manifest["dataRowCount"] = 3
    path = _save(tmp_path, manifest)

    with _fails("azure: invalid manifest 'manifest.json': dataRowCount is 3 but parts declare 2"):
        _read_manifest(path, root=tmp_path)


def test_missing_part_is_an_error_before_any_record(tmp_path: Path) -> None:
    records = _iter_part_records(tmp_path / "period/run/part0.csv", 1, root=tmp_path)

    with _fails("azure: missing part 'period/run/part0.csv' listed by 'period/run/manifest.json'"):
        next(records)


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("part0.csv", b"\xff\xfe not text"),
        ("part0.csv", b"ProviderName\nMicrosoft\n"),
        ("part0.csv", b""),
        ("part0.csv.gz", b"not gzip"),
        ("part0.csv.gz", gzip.compress(HEADER.encode())[:-8]),
    ],
)
def test_unreadable_part_is_an_error_before_any_record(
    tmp_path: Path, name: str, content: bytes
) -> None:
    path = tmp_path / name
    path.write_bytes(content)

    with pytest.raises(ValueError, match=rf"^azure: cannot read part '{re.escape(name)}': "):
        next(_iter_part_records(path, 1, root=tmp_path))


def test_part_that_cannot_be_opened_hides_the_absolute_path(tmp_path: Path) -> None:
    (tmp_path / "part0.csv").mkdir()

    with pytest.raises(ValueError, match=r"^azure: cannot read part 'part0\.csv': ") as raised:
        next(_iter_part_records(tmp_path / "part0.csv", 1, root=tmp_path))
    assert str(tmp_path) not in str(raised.value)


@pytest.mark.parametrize("declared", [1, 3])
def test_part_row_count_mismatch_raises_after_the_last_row(tmp_path: Path, declared: int) -> None:
    path = _write_csv(tmp_path / "period/run/part0.csv", _row(), _row())
    records = _iter_part_records(path, declared, root=tmp_path)

    next(records)
    next(records)
    with _fails(
        f"azure: part 'period/run/part0.csv' has 2 data rows; manifest declares {declared}"
    ):
        next(records)


def test_part_with_the_declared_rows_reads_cleanly(tmp_path: Path) -> None:
    path = _write_csv(tmp_path / "part0.csv", _row(), _row())

    assert len(list(_iter_part_records(path, 2, root=tmp_path))) == 2


def test_find_run_dirs_searches_every_depth(tmp_path: Path) -> None:
    runs = [tmp_path / "a/b/c/period/run-1", tmp_path / "period/run-2"]
    for run in runs:
        _save(run, _manifest(("part0.csv", 0)))
        _write_csv(run / "part0.csv")
    _write_csv(tmp_path / "loose.csv")
    _write_csv(tmp_path / "period/run-2/nested/extra.csv")

    assert _find_run_dirs(tmp_path) == (runs, [])


def test_find_run_dirs_names_csvs_outside_any_run(tmp_path: Path) -> None:
    _save(tmp_path / "period/run", _manifest())
    plain = _write_csv(tmp_path / "period/stray.csv")
    zipped = _write_csv(tmp_path / "other/deep/stray.csv.gz")
    (tmp_path / "other/notes.txt").write_text("ignored", encoding="utf-8")

    assert _find_run_dirs(tmp_path) == ([tmp_path / "period/run"], [zipped, plain])


def test_root_that_is_a_run_folder_is_a_run(tmp_path: Path) -> None:
    _save(tmp_path, _manifest(("part0.csv", 0)))
    _write_csv(tmp_path / "part0.csv")

    assert _find_run_dirs(tmp_path) == ([tmp_path], [])
    assert _select_latest_runs([tmp_path], root=tmp_path) == [tmp_path]


@pytest.mark.parametrize(
    ("link", "target"),
    [
        ("period/linked-run", "period/run"),  # a folder
        ("period/run/part1.csv", "period/run/part0.csv"),  # a listed part
        ("loose.csv", "period/run/part0.csv"),  # a loose file
        ("period/notes.txt", "period/run/part0.csv"),  # any file
        ("period/gone", "nowhere"),  # dangling
        ("period/run/gone.csv", "nowhere"),
    ],
)
def test_links_below_the_input_folder_are_refused(tmp_path: Path, link: str, target: str) -> None:
    _run(tmp_path / "period/run", [_row()])
    os.symlink(tmp_path / target, tmp_path / link)

    with _fails(f"azure: '{link}' is a symbolic link; links are not read"):
        _fetch(tmp_path)


def test_the_input_folder_may_be_a_link(tmp_path: Path) -> None:
    _run(tmp_path / "real/period/run", [_row()])
    os.symlink(tmp_path / "real", tmp_path / "exports", target_is_directory=True)

    assert len(_fetch(tmp_path / "exports")) == 1


def test_two_part_names_for_one_file_are_refused(tmp_path: Path) -> None:
    run = _run(tmp_path / "period/run", [_row()], [_row()])
    (run / "part1.csv").unlink()
    os.link(run / "part0.csv", run / "part1.csv")

    with _fails(
        "azure: parts 'period/run/part0.csv' and 'period/run/part1.csv' "
        "listed by 'period/run/manifest.json' are the same file"
    ):
        _fetch(tmp_path)


def test_find_run_dirs_needs_a_directory(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        _find_run_dirs(tmp_path / "nope")


def test_submitted_time_keeps_all_seven_digits() -> None:
    whole = datetime(2025, 8, 2, 3, 4, 5, tzinfo=UTC)

    assert _parse_submitted_time("2025-08-02T03:04:05.1234567Z") == (whole, 1234567)
    assert _parse_submitted_time("2025-08-02T03:04:05.0000001Z") == (whole, 1)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "2025-08-02T03:04:05Z",
        "2025-08-02T03:04:05.123456Z",
        "2025-08-02T03:04:05.12345678Z",
        "2025-08-02T03:04:05.1234567+00:00",
        "2025-08-02T03:04:05.1234567",
        "2025-08-02 03:04:05.1234567Z",
        "2025-13-02T03:04:05.1234567Z",
        "2025-08-02T03:04:05.1234567Z\n",
    ],
)
def test_submitted_time_rejects_other_shapes(value: str) -> None:
    with pytest.raises(ValueError):
        _parse_submitted_time(value)


def test_latest_run_is_chosen_by_the_last_digit_alone(tmp_path: Path) -> None:
    # Name order and modification time both point at the older run.
    newer = tmp_path / "period/a-run"
    older = tmp_path / "period/z-run"
    _save(newer, _manifest(submitted="2025-08-02T00:00:00.0000002Z"))
    _save(older, _manifest(submitted="2025-08-02T00:00:00.0000001Z"))
    os.utime(newer, (0, 0))
    os.utime(newer / "manifest.json", (0, 0))

    assert _select_latest_runs([older, newer], root=tmp_path) == [newer]
    assert _select_latest_runs([newer, older], root=tmp_path) == [newer]


def test_equal_latest_submitted_times_are_ambiguous(tmp_path: Path) -> None:
    runs = [tmp_path / "period/run-b", tmp_path / "period/run-a"]
    for run in runs:
        _save(run, _manifest())

    with _fails("azure: runs 'period/run-a' and 'period/run-b' have the same submittedTime"):
        _select_latest_runs(runs, root=tmp_path)


@pytest.mark.parametrize("submitted", ["yesterday", None])
@pytest.mark.parametrize("others", [0, 1])
def test_missing_or_bad_submitted_time_fails(
    tmp_path: Path, submitted: str | None, others: int
) -> None:
    bad = tmp_path / "period/run"
    manifest = _manifest()
    _edit(manifest, ("runInfo", "submittedTime"), _ABSENT if submitted is None else submitted)
    _save(bad, manifest)
    runs = [bad]
    if others:
        runs.append(tmp_path / "period/other")
        _save(runs[-1], _manifest())

    with _fails("azure: run 'period/run' has missing or invalid submittedTime"):
        _select_latest_runs(runs, root=tmp_path)


def test_runs_compete_only_within_one_export_and_period_name(tmp_path: Path) -> None:
    other_export = tmp_path / "x/202507/run-other"
    older = tmp_path / "x/202507/run-old"
    newer = tmp_path / "y/202507/run-new"  # same period name, another path
    other_period = tmp_path / "x/202506/run"
    _save(other_export, _manifest(resource_id="/synthetic/exports/two"))
    _save(older, _manifest(submitted="2025-08-01T00:00:00.0000000Z"))
    _save(newer, _manifest())
    _save(other_period, _manifest(submitted="2025-07-01T00:00:00.0000000Z"))

    selected = _select_latest_runs([other_export, older, newer, other_period], root=tmp_path)

    assert selected == [other_period, other_export, newer]


def test_older_run_contents_do_not_matter(tmp_path: Path) -> None:
    older = tmp_path / "period/old"
    newer = tmp_path / "period/new"
    broken = _manifest(("part0.csv", 1), submitted="2025-08-01T00:00:00.0000000Z")
    broken["blobCount"] = 5
    _save(older, broken)
    _save(newer, _manifest())

    assert _select_latest_runs([older, newer], root=tmp_path) == [newer]


def test_incomplete_latest_run_does_not_fall_back(tmp_path: Path) -> None:
    older = tmp_path / "period/old"
    newer = tmp_path / "period/new"
    _save(older, _manifest(("part0.csv", 0), submitted="2025-08-01T00:00:00.0000000Z"))
    _write_csv(older / "part0.csv")
    _save(newer, _manifest(("part0.csv", 0)))

    selected = _select_latest_runs([older, newer], root=tmp_path)

    assert selected == [newer]
    with _fails("azure: missing part 'period/new/part0.csv' listed by 'period/new/manifest.json'"):
        next(_azure_run_parts(newer, root=tmp_path))


def test_run_parts_are_the_listed_files_in_manifest_order(tmp_path: Path) -> None:
    run = tmp_path / "period/run"
    _save(run, _manifest(("part1.csv", 0), ("part0.csv", 0)))
    for name in ("part0.csv", "part1.csv", "unlisted.csv"):
        _write_csv(run / name)

    assert list(_azure_run_parts(run, root=tmp_path)) == [run / "part1.csv", run / "part0.csv"]


def test_run_parts_yields_nothing_when_a_later_part_is_missing(tmp_path: Path) -> None:
    run = tmp_path / "period/run"
    _save(run, _manifest(("part0.csv", 0), ("part1.csv", 0)))
    _write_csv(run / "part0.csv")

    with _fails("azure: missing part 'period/run/part1.csv' listed by 'period/run/manifest.json'"):
        next(_azure_run_parts(run, root=tmp_path))


def test_run_parts_validates_the_manifest(tmp_path: Path) -> None:
    manifest = _manifest()
    manifest["blobCount"] = 2
    _save(tmp_path, manifest)

    with _fails("azure: manifest 'manifest.json' declares 2 parts; found 0"):
        next(_azure_run_parts(tmp_path, root=tmp_path))


def _run(run_dir: Path, *parts: list[str], resource_id: str = "/synthetic/exports/one") -> Path:
    """A run folder whose parts hold the given rows."""
    listed = [(f"part{index}.csv", len(rows)) for index, rows in enumerate(parts)]
    for (name, _), rows in zip(listed, parts, strict=True):
        _write_csv(run_dir / name, *rows)
    _save(run_dir, _manifest(*listed, resource_id=resource_id))
    return run_dir


def _fetch(root: Path) -> list[CostRecord]:
    return list(AzureProvider(root).fetch(JULY_START, AUGUST_START))


def _overlap(first: str, second: str, sub: str = "synthetic-subscription-1") -> str:
    return (
        f"azure: overlapping charge days in '{first}' and '{second}' "
        f"for Microsoft / {sub} on 2025-07-01"
    )


def test_record_day_key_uses_the_utc_start_day(tmp_path: Path) -> None:
    row = "2025-07-02T01:00:00+02:00,2025-07-03T00:00:00Z,USD,Microsoft,svc,,1.00,1.00"
    path = _write_csv(tmp_path / "part0.csv", row)

    record = next(_iter_part_records(path, 1, root=tmp_path))

    assert start_day_key(record) == ("Microsoft", None, date(2025, 7, 1))


@pytest.mark.parametrize(("sub", "shown"), [("synthetic-subscription-1", None), ("", "-")])
def test_same_day_in_two_loose_files_fails(tmp_path: Path, sub: str, shown: str | None) -> None:
    _write_csv(tmp_path / "newer.csv", _row(sub))
    _write_csv(tmp_path / "older.csv", _row(sub))

    with _fails(_overlap("newer.csv", "older.csv", shown or sub)):
        _fetch(tmp_path)


@pytest.mark.parametrize(
    "other",
    [
        _row(day=2),
        _row("synthetic-subscription-2"),
        _row().replace("Microsoft", "SyntheticCloud"),
    ],
)
def test_different_day_subscription_or_provider_passes(tmp_path: Path, other: str) -> None:
    # The first row's period lasts the month, but only its start day counts.
    monthly = _row().replace("2025-07-02", "2025-08-01")
    _write_csv(tmp_path / "a.csv", monthly)
    _write_csv(tmp_path / "b.csv", other)

    assert len(_fetch(tmp_path)) == 2


def test_identical_rows_in_one_loose_file_both_count(tmp_path: Path) -> None:
    _write_csv(tmp_path / "a.csv", _row(), _row())

    assert len(_fetch(tmp_path)) == 2


def test_parts_of_one_run_may_share_a_day(tmp_path: Path) -> None:
    _run(tmp_path / "period/run", [_row(), _row()], [_row()])

    assert len(_fetch(tmp_path)) == 3


def test_two_exports_with_the_same_day_fail(tmp_path: Path) -> None:
    _run(tmp_path / "one/period/run", [_row()])
    _run(tmp_path / "two/period/run", [_row()], resource_id="/synthetic/exports/two")

    with _fails(_overlap("one/period/run/part0.csv", "two/period/run/part0.csv")):
        _fetch(tmp_path)


def test_run_and_loose_file_with_the_same_day_fail(tmp_path: Path) -> None:
    _run(tmp_path / "period/run", [_row("synthetic-subscription-2")], [_row()])
    _write_csv(tmp_path / "loose.csv", _row())

    with _fails(_overlap("period/run/part1.csv", "loose.csv")):
        _fetch(tmp_path)


def test_superseded_run_is_not_an_overlap(tmp_path: Path) -> None:
    older = _run(tmp_path / "period/old", [_row()])
    _save(older, _manifest(("part0.csv", 1), submitted="2025-08-01T00:00:00.0000000Z"))
    _run(tmp_path / "period/new", [_row(), _row()])

    assert len(_fetch(tmp_path)) == 2


def test_root_run_folder_is_read_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _run(tmp_path, [_row()])
    monkeypatch.chdir(tmp_path)

    assert len(_fetch(tmp_path)) == 1
    assert len(_fetch(Path("."))) == 1


def test_csv_outside_a_run_is_refused(tmp_path: Path) -> None:
    _run(tmp_path / "period/run", [_row()])
    _write_csv(tmp_path / "period/stray.csv", _row(day=2))

    with _fails("azure: 'period/stray.csv' is not in a run folder (no manifest.json)"):
        _fetch(tmp_path)


def test_broken_part_outside_the_window_still_fails(tmp_path: Path) -> None:
    run = _run(tmp_path / "period/run", [_row()], [_row(day=2)])
    _save(run, _manifest(("part0.csv", 1), ("part1.csv", 3)))

    with _fails("azure: part 'period/run/part1.csv' has 1 data rows; manifest declares 3"):
        list(AzureProvider(tmp_path).fetch(AUGUST_START, SEPTEMBER_START))


def test_overlap_outside_the_window_still_fails(tmp_path: Path) -> None:
    _write_csv(tmp_path / "a.csv", _row())
    _write_csv(tmp_path / "b.csv", _row())

    with _fails(_overlap("a.csv", "b.csv")):
        list(AzureProvider(tmp_path).fetch(AUGUST_START, SEPTEMBER_START))


def test_bad_manifest_of_a_later_run_fails_before_any_record(tmp_path: Path) -> None:
    good = _run(tmp_path / "a/run", [_row()])
    bad = _run(tmp_path / "b/run", [_row(day=2)])
    manifest = _manifest(("part0.csv", 1))
    manifest["dataRowCount"] = 2
    _save(bad, manifest)

    records = _iter_sources([good, bad], [], JULY_START, AUGUST_START, root=tmp_path)

    with pytest.raises(ValueError, match=r"invalid manifest 'b/run/manifest\.json'"):
        next(records)


def test_truncated_gzip_loose_file_is_a_value_error(tmp_path: Path) -> None:
    (tmp_path / "a.csv.gz").write_bytes(gzip.compress(HEADER.encode())[:-8])

    with pytest.raises(ValueError, match=r"^azure: cannot read file 'a\.csv\.gz': "):
        _fetch(tmp_path)


def test_records_are_streamed_not_stored(tmp_path: Path) -> None:
    _run(tmp_path / "period/run", [_row()] * 500, [_row()] * 500)

    def live() -> int:
        gc.collect()
        return sum(isinstance(item, CostRecord) for item in gc.get_objects())

    before = live()
    records = AzureProvider(tmp_path).fetch(JULY_START, AUGUST_START)
    for _ in range(750):
        next(records)

    assert live() - before <= 3
    assert sum(1 for _ in records) == 250


@pytest.mark.parametrize("make", [Path.mkdir, os.mkfifo])
def test_manifest_that_is_not_a_regular_file_is_an_error(
    tmp_path: Path, make: Callable[[Path], None]
) -> None:
    _write_csv(tmp_path / "part0.csv", _row())
    make(tmp_path / "manifest.json")

    with _fails("azure: invalid manifest 'manifest.json': not a regular file"):
        _fetch(tmp_path)


@pytest.mark.parametrize(
    ("find", "replace", "key"),
    [
        ('"blobCount": 1', '"blobCount": 2, "blobCount": 1', "blobCount"),
        ('"runId":', '"runId": "other", "runId":', "runId"),
    ],
)
def test_repeated_manifest_key_is_refused(
    tmp_path: Path, find: str, replace: str, key: str
) -> None:
    run = _run(tmp_path / "period/run", [_row()])
    path = run / "manifest.json"
    path.write_text(path.read_text(encoding="utf-8").replace(find, replace), encoding="utf-8")

    with _fails(f"azure: invalid manifest 'period/run/manifest.json': repeated key '{key}'"):
        _fetch(tmp_path)


@pytest.mark.parametrize("field", ["startDate", "endDate"])
@pytest.mark.parametrize("value", ["nonsense", "2025-02-30T00:00:00", "2025-07-01T25:00:00Z"])
def test_manifest_period_dates_must_be_real(tmp_path: Path, field: str, value: str) -> None:
    manifest = _manifest()
    _edit(manifest, ("runInfo", field), value)
    path = _save(tmp_path, manifest)

    with _fails(f"azure: invalid manifest 'manifest.json': runInfo.{field} is not a valid date"):
        _read_manifest(path, root=tmp_path)


@pytest.mark.parametrize(
    "blob_name", ["C:/synthetic/part0.csv", "c:part0.csv", "folder/D:part0.csv"]
)
def test_blob_names_with_a_drive_letter_are_refused(tmp_path: Path, blob_name: str) -> None:
    with pytest.raises(ValueError, match="unsafe blobName"):
        _part_path(tmp_path, blob_name, tmp_path / "manifest.json", root=tmp_path)
