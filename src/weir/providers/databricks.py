"""Databricks saved usage and list-price query results."""

from __future__ import annotations

import csv
import os
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from weir.model import CostRecord
from weir.providers.exports import counter, decimal_amount, reason, relative, sorted_exports

ENV_VAR = "WEIR_DATABRICKS_USAGE_DIR"
COLUMNS = (
    "day",
    "workspace_id",
    "product",
    "currency",
    "list_cost",
    "usage_quantity",
    "usage_rows",
    "unpriced_rows",
    "multiple_price_rows",
    "result_rows",
    "first_day",
    "end_day",
    "run_time_utc",
)


class DatabricksProvider:
    name = "databricks"
    source = f"saved system.billing.usage and list_prices results in {ENV_VAR} (list prices)"

    def __init__(self, export_dir: Path | None = None) -> None:
        self.export_dir = export_dir
        self.notes = [
            "Databricks reports list prices, not billed costs; any budget is on list prices."
        ]

    def fetch(self, start: datetime, end: datetime) -> Iterator[CostRecord]:
        directory = self.export_dir
        if directory is None:
            value = os.environ.get(ENV_VAR)
            if not value:
                raise RuntimeError(f"databricks: set {ENV_VAR} or pass export_dir")
            directory = Path(value)
        root = Path(directory)
        try:
            runs = [p for p in root.iterdir() if p.is_dir() and (p / "result.csv").is_file()]
            if not runs and (root / "result.csv").is_file():
                runs = [root]
            if not runs:
                raise ValueError("no run folder with result.csv")
            return _read_runs(root, runs, start, end)
        except (OSError, ValueError) as exc:
            raise ValueError(f"databricks: {reason(exc)}") from exc


def _read_runs(
    root: Path, runs: list[Path], start: datetime, end: datetime
) -> Iterator[CostRecord]:
    owned: dict[date, str] = {}
    for run in sorted(runs):
        label = relative(run, root)
        try:
            files = sorted_exports(run)
            if len(files) != 1 or files[0].name != "result.csv":
                raise ValueError("run must contain exactly one result.csv")
            records: list[CostRecord] = []
            markers: tuple[str, str, str, str] | None = None
            result_rows: int | None = None
            first: date | None = None
            after: date | None = None
            rows_seen = 0
            with open(files[0], encoding="utf-8", newline="") as stream:
                reader = csv.DictReader(stream)
                if reader.fieldnames != list(COLUMNS):
                    raise ValueError("result CSV has unexpected columns")
                for row in reader:
                    rows_seen += 1
                    if None in row or any(row.get(key) is None for key in COLUMNS):
                        raise ValueError("malformed result row")
                    first_text, end_text, time_text = (
                        row["first_day"] or "",
                        row["end_day"] or "",
                        row["run_time_utc"] or "",
                    )
                    marker = (first_text, end_text, time_text, row["result_rows"] or "")
                    if markers is None:
                        markers = marker
                        first, after = date.fromisoformat(first_text), date.fromisoformat(end_text)
                        run_time = _utc_time(time_text)
                        if after <= first:
                            raise ValueError("end_day must follow first_day")
                        if after > run_time.date():
                            raise ValueError(
                                "run includes an unfinished UTC day; choose an earlier end_day"
                            )
                        for covered in _days(first, after):
                            previous = owned.setdefault(covered, label)
                            if previous != label:
                                raise ValueError(
                                    f"runs '{previous}' and '{label}' both cover {covered}"
                                )
                        result_rows = counter(marker[3], "result_rows")
                    elif marker != markers:
                        raise ValueError("run metadata differs between result rows")
                    if result_rows is None or first is None or after is None:
                        raise ValueError("query result markers are missing")
                    day = date.fromisoformat(row["day"] or "")
                    if not first <= day < after:
                        raise ValueError(f"row for {day} lies outside run window")
                    if counter(row["unpriced_rows"] or "", "unpriced_rows") or counter(
                        row["multiple_price_rows"] or "", "multiple_price_rows"
                    ):
                        raise ValueError(f"row for {day} has usage with missing or multiple prices")
                    counter(row["usage_rows"] or "", "usage_rows")
                    day_start = datetime.combine(day, time(), UTC)
                    if start.date() <= day < end.date():
                        amount = _amount(row["list_cost"] or "")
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
                            )
                        )
            if markers is None or result_rows is None or first is None or after is None:
                raise ValueError("result CSV is empty; run the query for a non-empty window")
            if rows_seen != result_rows:
                raise ValueError("result_rows does not match saved result; save every query row")
            yield from records
        except (OSError, ValueError, InvalidOperation, OverflowError) as exc:
            raise ValueError(f"databricks: run '{label}': {reason(exc)}") from exc


def _amount(value: str) -> Decimal:
    if not value or len(value) > 100:
        raise ValueError("invalid list_cost")
    return decimal_amount(Decimal(value), "list_cost")


def _utc_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() != timedelta(0):
        raise ValueError("run_time_utc must be UTC")
    return parsed.astimezone(UTC)


def _days(first: date, after: date) -> Iterator[date]:
    day = first
    while day < after:
        yield day
        day += timedelta(days=1)
