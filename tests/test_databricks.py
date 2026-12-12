"""Saved Databricks query data uses invented values only."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from weir.providers.databricks import COLUMNS, DatabricksProvider


def run(
    folder: Path,
    rows: list[list[str]],
    bounds: str = "2025-07-01 2025-07-03",
    run_time: str = "2025-07-04T12:00:00.000000Z",
) -> None:
    folder.mkdir(parents=True)
    data = [",".join(COLUMNS)]
    first, end = bounds.split()
    data.extend(",".join([*row[:-4], str(len(rows)), first, end, run_time]) for row in rows)
    # All test values are plain CSV-safe synthetic data.
    (folder / "result.csv").write_text("\n".join(data) + "\n", encoding="utf-8")


def row(day: str, cost: str, currency: str = "USD", **extra: str) -> list[str]:
    values = {
        "day": day,
        "workspace_id": "workspace-test",
        "product": "COMPUTE_TEST",
        "currency": currency,
        "list_cost": cost,
        "usage_quantity": "2.5",
        "usage_rows": "2",
        "unpriced_rows": "0",
        "multiple_price_rows": "0",
        "result_rows": "1",
        "first_day": "2025-07-01",
        "end_day": "2025-07-03",
        "run_time_utc": "2025-07-04T12:00:00.000000Z",
        **extra,
    }
    return [values[key] for key in COLUMNS]


def bounds() -> tuple[datetime, datetime]:
    return datetime(2025, 7, 1, tzinfo=UTC), datetime(2025, 7, 3, tzinfo=UTC)


def test_reads_exact_list_cost_and_two_currencies(tmp_path: Path) -> None:
    run(
        tmp_path / "one",
        [row("2025-07-01", "0.1234567890123456789"), row("2025-07-02", "2.00", "EUR")],
    )
    records = list(DatabricksProvider(tmp_path).fetch(*bounds()))
    assert [record.effective_cost for record in records] == [
        Decimal("0.1234567890123456789"),
        Decimal("2.00"),
    ]
    assert records[0].billed_cost == records[0].effective_cost


@pytest.mark.parametrize("column,value", [("unpriced_rows", "1"), ("multiple_price_rows", "1")])
def test_refuses_missing_or_multiple_price(tmp_path: Path, column: str, value: str) -> None:
    run(tmp_path / "one", [row("2025-07-01", "0", **{column: value})])
    with pytest.raises(ValueError, match="missing or multiple prices"):
        list(DatabricksProvider(tmp_path).fetch(*bounds()))


def test_refuses_incomplete_result_marker(tmp_path: Path) -> None:
    folder = tmp_path / "one"
    run(folder, [row("2025-07-01", "1")])
    lines = (folder / "result.csv").read_text(encoding="utf-8").splitlines()
    cells = lines[1].split(",")
    cells[COLUMNS.index("result_rows")] = "2"
    lines[1] = ",".join(cells)
    (folder / "result.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="does not match saved result"):
        list(DatabricksProvider(tmp_path).fetch(*bounds()))


def test_refuses_day_in_two_runs(tmp_path: Path) -> None:
    run(tmp_path / "one", [row("2025-07-01", "1")])
    run(tmp_path / "two", [row("2025-07-01", "2")])
    with pytest.raises(ValueError, match="both cover 2025-07-01"):
        list(DatabricksProvider(tmp_path).fetch(*bounds()))


def test_half_open_window(tmp_path: Path) -> None:
    run(tmp_path / "one", [row("2025-07-01", "1"), row("2025-07-02", "2")])
    end = datetime(2025, 7, 2, tzinfo=UTC)
    records = list(DatabricksProvider(tmp_path).fetch(bounds()[0], end))
    assert [record.charge_period_start.date().isoformat() for record in records] == ["2025-07-01"]


def test_negative_correction_reduces_daily_total(tmp_path: Path) -> None:
    run(tmp_path / "one", [row("2025-07-01", "5.00"), row("2025-07-01", "-2.00")])
    records = list(DatabricksProvider(tmp_path).fetch(*bounds()))
    assert sum((record.effective_cost for record in records), Decimal(0)) == Decimal("3.00")


def test_adjacent_runs_are_both_included(tmp_path: Path) -> None:
    run(
        tmp_path / "one",
        [row("2025-07-01", "1.00")],
        "2025-07-01 2025-07-02",
        "2025-07-02T12:00:00Z",
    )
    run(
        tmp_path / "two",
        [row("2025-07-02", "2.00")],
        "2025-07-02 2025-07-03",
        "2025-07-04T12:00:00Z",
    )
    assert sum(
        (record.effective_cost for record in DatabricksProvider(tmp_path).fetch(*bounds())),
        Decimal(0),
    ) == Decimal("3.00")


def test_refuses_rows_with_different_run_metadata(tmp_path: Path) -> None:
    folder = tmp_path / "one"
    run(folder, [row("2025-07-01", "1"), row("2025-07-02", "2")])
    content = (folder / "result.csv").read_text(encoding="utf-8")
    lines = content.splitlines()
    lines[2] = lines[2].replace("2025-07-04T12:00:00.000000Z", "2025-07-05T12:00:00Z")
    (folder / "result.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="metadata differs"):
        list(DatabricksProvider(tmp_path).fetch(*bounds()))


def test_refuses_unfinished_day(tmp_path: Path) -> None:
    run(tmp_path / "one", [row("2025-07-02", "1")], run_time="2025-07-02T12:00:00Z")
    with pytest.raises(ValueError, match="unfinished UTC day"):
        list(DatabricksProvider(tmp_path).fetch(*bounds()))


def test_refuses_huge_exponent(tmp_path: Path) -> None:
    run(tmp_path / "one", [row("2025-07-01", "1e999999")])
    with pytest.raises(ValueError, match="out of range"):
        list(DatabricksProvider(tmp_path).fetch(*bounds()))
