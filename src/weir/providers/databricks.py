"""Databricks saved usage and list-price query results."""

from __future__ import annotations

import csv
import os
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from weir.model import CostRecord
from weir.providers.exports import reason, relative, sorted_exports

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
)


class DatabricksProvider:
    name = "databricks"
    source = f"saved system.billing.usage and list_prices results in {ENV_VAR} (list prices)"

    def __init__(self, export_dir: Path | None = None) -> None:
        self.export_dir = export_dir
        self.notes = [
            "Databricks figures are effective list-price estimates, not invoice or billed costs."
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
            runs = [p for p in root.iterdir() if p.is_dir() and (p / "range.txt").is_file()]
            if not runs and (root / "range.txt").is_file():
                runs = [root]
            if not runs:
                raise ValueError("no run folder with range.txt")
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
            bounds = (run / "range.txt").read_text(encoding="utf-8").split()
            if len(bounds) != 2:
                raise ValueError("range.txt must contain first and exclusive end dates")
            first, after = (date.fromisoformat(x) for x in bounds)
            if after <= first:
                raise ValueError("range end must follow its start")
            for day in _days(first, after):
                previous = owned.setdefault(day, label)
                if previous != label:
                    raise ValueError(f"runs '{previous}' and '{label}' both cover {day}")
            files = sorted_exports(run)
            if len(files) != 1:
                raise ValueError("run must contain exactly one result CSV")
            rows = 0
            pending: list[CostRecord] = []
            with open(files[0], encoding="utf-8", newline="") as stream:
                reader = csv.DictReader(stream)
                if reader.fieldnames != list(COLUMNS):
                    raise ValueError("result CSV has unexpected columns")
                for row in reader:
                    rows += 1
                    if None in row or any(row.get(key) is None for key in COLUMNS):
                        raise ValueError("malformed result row")
                    day = date.fromisoformat(row["day"] or "")
                    if not first <= day < after:
                        raise ValueError(f"row for {day} lies outside run range")
                    if int(row["unpriced_rows"] or "0") or int(row["multiple_price_rows"] or "0"):
                        raise ValueError(f"row for {day} has usage with missing or multiple prices")
                    if start.date() <= day < end.date():
                        amount = _decimal(row["list_cost"] or "")
                        day_start = datetime.combine(day, time(), UTC)
                        pending.append(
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
            if rows == 0:
                raise ValueError("result CSV is empty; completeness cannot be established")
            with open(files[0], encoding="utf-8", newline="") as stream:
                check = csv.DictReader(stream)
                for row in check:
                    if int(row["result_rows"] or "0") != rows:
                        raise ValueError(
                            "query result completeness marker does not match CSV row count"
                        )
            yield from pending
        except (OSError, ValueError, InvalidOperation, OverflowError) as exc:
            raise ValueError(f"databricks: run '{label}': {reason(exc)}") from exc


def _decimal(value: str) -> Decimal:
    if not value or len(value) > 100:
        raise ValueError("invalid list_cost")
    result = Decimal(value)
    if not result.is_finite():
        raise ValueError("list_cost must be finite")
    return result


def _days(first: date, after: date) -> Iterator[date]:
    day = first
    while day < after:
        yield day
        day += timedelta(days=1)
