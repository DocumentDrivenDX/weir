"""Databricks saved usage and list-price query results."""

from __future__ import annotations

import csv
import os
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path

from weir.model import CostRecord
from weir.providers.cost_reports import utc_time
from weir.providers.exports import counter, decimal_amount, reason, relative

ENV_VAR = "WEIR_DATABRICKS_USAGE_DIR"
COLUMNS = (
    "row_type",
    "day",
    "workspace_id",
    "product",
    "usage_unit",
    "currency",
    "list_price",
    "usage_quantity",
    "unpriced_rows",
    "multiple_price_rows",
    "result_rows",
    "first_day",
    "end_day",
    "run_time_utc",
)


@dataclass(frozen=True, slots=True)
class _RunMarkers:
    first_day: date
    end_day: date
    run_time: datetime
    result_rows: int

    @classmethod
    def read(cls, row: dict[str, str | None]) -> _RunMarkers:
        return cls(
            date.fromisoformat(row["first_day"] or ""),
            date.fromisoformat(row["end_day"] or ""),
            utc_time(row["run_time_utc"] or ""),
            counter(row["result_rows"] or "", "result_rows"),
        )


class DatabricksProvider:
    name = "databricks"
    source = f"saved system.billing.usage and list_prices results in {ENV_VAR} (list prices)"

    def __init__(self, export_dir: Path | None = None) -> None:
        self.export_dir = export_dir
        self.notes = ["Databricks amounts are list prices, never billed costs."]

    def fetch(self, start: datetime, end: datetime) -> Iterator[CostRecord]:
        directory = self.export_dir
        if directory is None:
            value = os.environ.get(ENV_VAR)
            if not value:
                raise RuntimeError(f"databricks: set {ENV_VAR} or pass export_dir")
            directory = Path(value)
        self.notes = ["Databricks amounts are list prices, never billed costs."]
        root = Path(directory)
        try:
            return _read_runs(root, _find_runs(root), start, end, self.notes)
        except (OSError, ValueError) as exc:
            raise ValueError(f"databricks: {reason(exc)}") from exc


def _find_runs(root: Path) -> list[Path]:
    def fail(error: OSError) -> None:
        raise error

    runs: list[Path] = []
    for current, subdirs, files in os.walk(root, onerror=fail, followlinks=True):
        subdirs.sort()
        folder = Path(current)
        csv_files = {name for name in files if name.endswith((".csv", ".csv.gz"))}
        if "result.csv" in csv_files:
            if csv_files != {"result.csv"}:
                raise ValueError(f"'{relative(folder, root)}' has extra CSV data beside result.csv")
            runs.append(folder)
        elif csv_files:
            raise ValueError(f"'{relative(folder, root)}' has CSV data without result.csv")
    if not runs:
        raise ValueError("no result.csv run found")
    return runs


def _read_runs(
    root: Path,
    runs: list[Path],
    start: datetime,
    end: datetime,
    notes: list[str],
) -> Iterator[CostRecord]:
    owners: dict[date, str] = {}
    covered: set[date] = set()
    for run in sorted(runs):
        label = relative(run, root)
        try:
            records: list[CostRecord] = []
            markers: _RunMarkers | None = None
            marker_values: tuple[str, str, str, str] | None = None
            keys: set[tuple[date, str, str, str, str, Decimal]] = set()
            zero_marker = False
            rows_seen = 0
            with open(run / "result.csv", encoding="utf-8-sig", newline="") as stream:
                reader = csv.DictReader(stream)
                if reader.fieldnames != list(COLUMNS):
                    raise ValueError("result.csv has unexpected columns")
                for row in reader:
                    rows_seen += 1
                    if None in row or any(row.get(key) is None for key in COLUMNS):
                        raise ValueError("malformed result row")
                    marker_texts = (
                        row["first_day"] or "",
                        row["end_day"] or "",
                        row["run_time_utc"] or "",
                        row["result_rows"] or "",
                    )
                    if markers is None:
                        marker_values = marker_texts
                        markers = _RunMarkers.read(row)
                        if markers.end_day <= markers.first_day:
                            raise ValueError("end_day must follow first_day")
                        cutoff = (markers.run_time - timedelta(hours=12)).date()
                        if markers.end_day > cutoff:
                            raise ValueError("end_day is too recent; choose an earlier UTC day")
                        for day in _days(markers.first_day, markers.end_day):
                            previous = owners.setdefault(day, label)
                            if previous != label:
                                raise ValueError(
                                    f"runs '{previous}' and '{label}' both cover {day}"
                                )
                            covered.add(day)
                    elif marker_texts != marker_values:
                        raise ValueError("run markers differ between rows")
                    kind = row["row_type"]
                    if kind == "MARKER":
                        if (
                            zero_marker
                            or rows_seen != 1
                            or any(row[key] for key in COLUMNS[1:8])
                            or row["unpriced_rows"] != "0"
                            or row["multiple_price_rows"] != "0"
                        ):
                            raise ValueError(
                                "zero-usage marker row must be alone and contain no costs"
                            )
                        zero_marker = True
                        continue
                    if kind != "DATA":
                        raise ValueError(f"unknown row_type {kind!r}")
                    if zero_marker:
                        raise ValueError("zero-usage marker row must be alone")
                    day = date.fromisoformat(row["day"] or "")
                    if not markers.first_day <= day < markers.end_day:
                        raise ValueError(f"row for {day} lies outside run window")
                    if counter(row["unpriced_rows"] or "", "unpriced_rows") or counter(
                        row["multiple_price_rows"] or "", "multiple_price_rows"
                    ):
                        raise ValueError(f"row for {day} has usage with missing or multiple prices")
                    price = _number(row["list_price"] or "", "list_price")
                    quantity = _number(row["usage_quantity"] or "", "usage_quantity")
                    key = (
                        day,
                        row["workspace_id"] or "",
                        row["product"] or "",
                        row["usage_unit"] or "",
                        row["currency"] or "",
                        price,
                    )
                    if key in keys:
                        raise ValueError(f"duplicate result key for {day}")
                    keys.add(key)
                    if start.date() <= day < end.date():
                        with localcontext() as ctx:
                            ctx.prec = 100
                            amount = price * quantity
                        day_start = datetime.combine(day, time(), UTC)
                        records.append(
                            CostRecord(
                                "Databricks",
                                row["product"] or "",
                                day_start,
                                day_start + timedelta(days=1),
                                amount,
                                amount,
                                row["currency"] or "",
                                row["workspace_id"] or None,
                                basis="list",
                            )
                        )
            if markers is None:
                raise ValueError("result.csv is empty; save its zero-usage marker row")
            if rows_seen != markers.result_rows:
                raise ValueError("result_rows does not match saved rows; save every query row")
            yield from records
        except (OSError, ValueError, InvalidOperation, OverflowError, csv.Error) as exc:
            raise ValueError(f"databricks: run '{label}': {reason(exc)}") from exc
    missing = sum(1 for _ in _days(start.date(), end.date()) if _ not in covered)
    if missing:
        notes.append(f"Databricks has no saved run covering {missing} day(s) in the report window.")


def _number(value: str, field: str) -> Decimal:
    if not value or len(value) > 100:
        raise ValueError(f"invalid {field}")
    number = Decimal(value)
    if not number.is_finite():
        raise ValueError(f"{field} must be finite")
    return decimal_amount(number, field) if field == "list_price" else number


def _days(first: date, after: date) -> Iterator[date]:
    while first < after:
        yield first
        first += timedelta(days=1)
