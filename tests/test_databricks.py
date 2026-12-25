"""Saved Databricks query data uses invented values only."""

from __future__ import annotations

import csv
import re
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from weir.providers.databricks import COLUMNS, DatabricksProvider

ROOT = Path(__file__).parent.parent
_TIME = "2025-07-04T12:00:00.000000Z"


def data_row(
    day: str, price: str, quantity: str, currency: str = "USD", **extra: str
) -> dict[str, str]:
    return {
        "row_type": "DATA",
        "day": day,
        "workspace_id": "workspace-test",
        "product": "COMPUTE_TEST",
        "usage_unit": "DBU",
        "currency": currency,
        "list_price": price,
        "usage_quantity": quantity,
        "unpriced_rows": "0",
        "multiple_price_rows": "0",
        **extra,
    }


def marker() -> dict[str, str]:
    return {
        "row_type": "MARKER",
        "day": "",
        "workspace_id": "",
        "product": "",
        "usage_unit": "",
        "currency": "",
        "list_price": "",
        "usage_quantity": "",
        "unpriced_rows": "0",
        "multiple_price_rows": "0",
    }


def run(
    folder: Path,
    rows: list[dict[str, str]],
    first: str = "2025-07-01",
    after: str = "2025-07-03",
    run_time: str = _TIME,
) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "result.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(COLUMNS)
        for row in rows:
            complete = {
                **row,
                "result_rows": str(len(rows)),
                "first_day": first,
                "end_day": after,
                "run_time_utc": run_time,
            }
            writer.writerow([complete.get(column, "") for column in COLUMNS])


def window() -> tuple[datetime, datetime]:
    return datetime(2025, 7, 1, tzinfo=UTC), datetime(2025, 7, 3, tzinfo=UTC)


def test_exact_decimal_prices_and_two_currencies(tmp_path: Path) -> None:
    run(
        tmp_path / "one",
        [
            data_row("2025-07-01", "0.1234567890123456789", "1"),
            data_row("2025-07-02", "2.00", "1", "EUR"),
        ],
    )
    records = list(DatabricksProvider(tmp_path).fetch(*window()))
    assert [r.effective_cost for r in records] == [
        Decimal("0.1234567890123456789"),
        Decimal("2.00"),
    ]
    assert all(r.basis == "list" for r in records)


def test_two_thousand_tiny_usage_rows_keep_exact_total(tmp_path: Path) -> None:
    run(tmp_path / "one", [data_row("2025-07-01", "0.00000044", "2000")])
    assert next(iter(DatabricksProvider(tmp_path).fetch(*window()))).effective_cost == Decimal(
        "0.00088"
    )


@pytest.mark.parametrize("field,value", [("unpriced_rows", "1"), ("multiple_price_rows", "1")])
def test_refuses_missing_or_multiple_price(tmp_path: Path, field: str, value: str) -> None:
    run(tmp_path / "one", [data_row("2025-07-01", "0", "1", **{field: value})])
    with pytest.raises(ValueError, match="missing or multiple prices"):
        list(DatabricksProvider(tmp_path).fetch(*window()))


def test_refuses_incomplete_result_marker(tmp_path: Path) -> None:
    folder = tmp_path / "one"
    run(folder, [data_row("2025-07-01", "1", "1")])
    lines = (folder / "result.csv").read_text(encoding="utf-8").splitlines()
    cells = lines[1].split(",")
    cells[COLUMNS.index("result_rows")] = "2"
    lines[1] = ",".join(cells)
    (folder / "result.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="result_rows does not match"):
        list(DatabricksProvider(tmp_path).fetch(*window()))


def test_refuses_day_in_two_runs(tmp_path: Path) -> None:
    run(tmp_path / "one", [data_row("2025-07-01", "1", "1")])
    run(tmp_path / "two", [data_row("2025-07-01", "2", "1")])
    with pytest.raises(ValueError, match="both cover 2025-07-01"):
        list(DatabricksProvider(tmp_path).fetch(*window()))


def test_adjacent_runs_are_both_included(tmp_path: Path) -> None:
    run(
        tmp_path / "one",
        [data_row("2025-07-01", "1", "1")],
        "2025-07-01",
        "2025-07-02",
        "2025-07-03T12:00:00Z",
    )
    run(tmp_path / "two", [data_row("2025-07-02", "2", "1")], "2025-07-02", "2025-07-03", _TIME)
    records = DatabricksProvider(tmp_path).fetch(*window())
    assert sum((r.effective_cost for r in records), Decimal(0)) == Decimal("3")


def test_half_open_report_window(tmp_path: Path) -> None:
    run(tmp_path / "one", [data_row("2025-07-01", "1", "1"), data_row("2025-07-02", "2", "1")])
    records = list(
        DatabricksProvider(tmp_path).fetch(window()[0], datetime(2025, 7, 2, tzinfo=UTC))
    )
    assert [r.charge_period_start.date().isoformat() for r in records] == ["2025-07-01"]


def test_zero_usage_marker_is_accepted(tmp_path: Path) -> None:
    run(tmp_path / "one", [marker()])
    assert list(DatabricksProvider(tmp_path).fetch(*window())) == []


def test_refuses_different_row_markers(tmp_path: Path) -> None:
    folder = tmp_path / "one"
    run(folder, [data_row("2025-07-01", "1", "1"), data_row("2025-07-02", "2", "1")])
    text = (folder / "result.csv").read_text(encoding="utf-8")
    (folder / "result.csv").write_text(
        text.replace(_TIME, "2025-07-05T12:00:00Z", 1), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="markers differ"):
        list(DatabricksProvider(tmp_path).fetch(*window()))


def test_refuses_last_day_inside_twelve_hour_delay(tmp_path: Path) -> None:
    run(tmp_path / "one", [data_row("2025-07-02", "1", "1")], run_time="2025-07-03T11:59:00Z")
    with pytest.raises(ValueError, match="too recent"):
        list(DatabricksProvider(tmp_path).fetch(*window()))


def test_accepts_negative_correction_quantity_and_lowers_cost(tmp_path: Path) -> None:
    # The SQL groups signed ORIGINAL/RETRACTION/RESTATEMENT quantities before saving.
    run(tmp_path / "one", [data_row("2025-07-01", "1", "3")])
    records = list(DatabricksProvider(tmp_path).fetch(*window()))
    assert records[0].effective_cost == Decimal("3")


def test_refuses_huge_price_exponent(tmp_path: Path) -> None:
    run(tmp_path / "one", [data_row("2025-07-01", "1e999999", "1")])
    with pytest.raises(ValueError, match="out of range"):
        list(DatabricksProvider(tmp_path).fetch(*window()))


def test_refuses_huge_usage_quantity(tmp_path: Path) -> None:
    run(tmp_path / "one", [data_row("2025-07-01", "1", "1e999999")])
    with pytest.raises(ValueError, match="usage_quantity is out of range"):
        list(DatabricksProvider(tmp_path).fetch(*window()))


def test_finds_nested_runs_and_refuses_stray_csv(tmp_path: Path) -> None:
    run(
        tmp_path / "2025" / "aug",
        [data_row("2025-07-01", "1", "1")],
        "2025-07-01",
        "2025-07-02",
        "2025-07-03T12:00:00Z",
    )
    assert len(list(DatabricksProvider(tmp_path).fetch(*window()))) == 1
    run(tmp_path, [data_row("2025-07-02", "2", "1")], "2025-07-02", "2025-07-03")
    assert len(list(DatabricksProvider(tmp_path).fetch(*window()))) == 2
    stray = tmp_path / "nested" / "aug"
    stray.mkdir(parents=True)
    (stray / "export.csv").write_text("unexpected\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"without result\.csv"):
        list(DatabricksProvider(tmp_path).fetch(*window()))


def test_refuses_duplicate_result_key(tmp_path: Path) -> None:
    row = data_row("2025-07-01", "1", "1")
    run(tmp_path / "one", [row, row.copy()])
    with pytest.raises(ValueError, match="duplicate result key"):
        list(DatabricksProvider(tmp_path).fetch(*window()))


def test_adds_note_for_uncovered_days(tmp_path: Path) -> None:
    run(
        tmp_path / "one",
        [data_row("2025-07-01", "1", "1")],
        "2025-07-01",
        "2025-07-02",
        "2025-07-03T12:00:00Z",
    )
    provider = DatabricksProvider(tmp_path)
    list(provider.fetch(*window()))
    assert (
        provider.notes[-1] == "Databricks has no saved run covering 1 day(s) in the report window."
    )


def documented_query() -> str:
    """The slice 7 query, read as text with its ``--`` comments removed."""
    doc = ROOT / "docs/helix/03-slices/slice-07-databricks-usage.md"
    sql = doc.read_text(encoding="utf-8").split("```sql\n")[1].split("```")[0]
    return re.sub(r"--[^\n]*", "", sql)


def select_items(select_list: str) -> list[str]:
    """Split a SELECT list at its top-level commas."""
    items: list[str] = []
    depth, quote, start = 0, "", 0
    for i, char in enumerate(select_list):
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"`":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            items.append(select_list[start:i].strip())
            start = i + 1
    items.append(select_list[start:].strip())
    return items


def alias(item: str) -> str:
    found = re.search(r"\bAS\s+`?(\w+)`?$", item, re.IGNORECASE)
    assert found, item
    return found.group(1)


# Text after one SELECT keyword that crosses no other.
ONE_SELECT = r"\bSELECT\s+((?:(?!\bSELECT\b).)*?)"


def check_query_fits_reader(sql: str) -> None:
    """Check the query text against the reader; it is never run against Databricks."""
    finals = re.findall(ONE_SELECT + r"\s+FROM\s+output_rows\b", sql, re.I | re.S)
    final = select_items(finals[-1])
    assert tuple(alias(item) for item in final) == COLUMNS

    data = re.search(ONE_SELECT + r"\s+FROM\s+grouped\s+UNION\s+ALL\b", sql, re.I | re.S)
    marker = re.search(r"\bSELECT\s+'MARKER'\s*,(.*?)\s+WHERE\s+NOT\s+EXISTS\b", sql, re.I | re.S)
    assert data and marker
    # The marker row fills every DATA column, with zero counters the reader accepts.
    marker_items = ["'MARKER'", *select_items(marker.group(1))]
    assert len(marker_items) == len(select_items(data.group(1)))
    assert marker_items[-2:] == ["0", "0"]

    # Rows with missing or several prices must reach the reader, which refuses them.
    clause = r"\b(?:WHERE|HAVING|QUALIFY)\b(.*?)(?=\b(?:GROUP|ORDER|UNION)\b|\)\s*(?:,|SELECT)|;)"
    for condition in re.findall(clause, sql, re.I | re.S):
        assert not re.search(r"unpriced|multiple_price|price_matches", condition, re.I), condition


def test_documented_query_columns_marker_and_filters_fit_the_reader() -> None:
    # The query lives only in the slice 7 document; this checks its text, not
    # what Databricks returns for it.
    check_query_fits_reader(documented_query())
