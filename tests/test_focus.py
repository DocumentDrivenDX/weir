"""Tests for the FOCUS CSV reader."""

from __future__ import annotations

from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest

from weir.focus import read_focus_csv
from weir.model import CostRecord

SAMPLE = Path(__file__).parent / "data" / "azure_focus_sample.csv"


def _read(text: str) -> list[CostRecord]:
    return list(read_focus_csv(StringIO(text)))


def test_reads_sample() -> None:
    records = list(read_focus_csv(SAMPLE.open(encoding="utf-8")))

    assert len(records) == 7
    total = sum((record.billed_cost for record in records), Decimal("0"))
    assert total == Decimal("31.00")

    by_service = {record.service_name: record for record in records}
    # A quoted service name containing a comma survives parsing.
    assert by_service["Storage, Locally Redundant"].billed_cost == Decimal("3.25")
    # Tags parse as a dict of strings; empty tags give {}.
    tagged = [record for record in records if record.tags == {"env": "test"}]
    assert len(tagged) == 1
    assert tagged[0].charge_period_start.year == 2025
    assert any(record.tags == {} for record in records)
    # Empty SubAccountId and ResourceId become None.
    bare = by_service["App Service Plans"]
    assert bare.sub_account_id is None
    assert bare.resource_id is None
    assert bare.billing_currency == "EUR"
    # Credits stay negative.
    credits = [record for record in records if record.billed_cost < 0]
    assert len(credits) == 1
    assert credits[0].billed_cost == Decimal("-5.00")
    # Timestamps carry their zone.
    assert all(record.charge_period_start.utcoffset() is not None for record in records)


@pytest.mark.parametrize(
    ("csv_text", "expected"),
    [
        (
            "ProviderName,ServiceName,ChargePeriodStart,ChargePeriodEnd,"
            "EffectiveCost,BillingCurrency\n",
            "BilledCost",
        ),
        (
            "ProviderName,ServiceName,ChargePeriodStart,ChargePeriodEnd,"
            "BilledCost,EffectiveCost,BillingCurrency\n"
            "Microsoft,VMs,2025-07-01T00:00:00,2025-08-01T00:00:00,1.00,1.00,USD\n",
            r"line \d+",
        ),
        (
            "ProviderName,ServiceName,ChargePeriodStart,ChargePeriodEnd,"
            "BilledCost,EffectiveCost,BillingCurrency\n"
            "Microsoft,VMs,2025-07-01T00:00:00Z,2025-08-01T00:00:00Z,oops,1.00,USD\n",
            r"line \d+",
        ),
    ],
)
def test_rejects_bad_input(csv_text: str, expected: str) -> None:
    with pytest.raises(ValueError, match=expected):
        _read(csv_text)


_HEADER = (
    "ProviderName,ServiceName,ChargePeriodStart,ChargePeriodEnd,"
    "BilledCost,EffectiveCost,BillingCurrency\n"
)


def _cost_row(billed: str, effective: str = "1.00") -> str:
    return f"Microsoft,VMs,2025-07-01T00:00:00Z,2025-07-02T00:00:00Z,{billed},{effective},USD\n"


@pytest.mark.parametrize(
    "cost",
    ["1E+200", "1E+20", "100000000000000000000", "-1E+20", "1E-41", "0." + "0" * 40 + "1"],
)
def test_refuses_costs_beyond_the_shared_bound(cost: str) -> None:
    # The bound every reader shares: at most 20 whole digits and 40 places, so
    # sums at precision 100 stay exact.
    with pytest.raises(ValueError, match=r"^line 2: BilledCost is out of range$"):
        _read(_HEADER + _cost_row(cost))
    with pytest.raises(ValueError, match=r"^line 2: EffectiveCost is out of range$"):
        _read(_HEADER + _cost_row("1.00", cost))


@pytest.mark.parametrize(
    ("billed", "effective", "message"),
    [
        ("oops", "1.00", "line 2: BilledCost is not a number"),
        ("1.00", "NaN", "line 2: EffectiveCost is not a finite number"),
        ("9" * 10_000, "1.00", "line 2: BilledCost is out of range"),
    ],
)
def test_cost_errors_name_the_column_not_the_cell(
    billed: str, effective: str, message: str
) -> None:
    with pytest.raises(ValueError) as raised:
        _read(_HEADER + _cost_row(billed, effective))
    assert str(raised.value) == message


@pytest.mark.parametrize("cost", ["99999999999999999999", "-1E+19", "1E-40", "0E-40"])
def test_accepts_costs_at_the_edge_of_the_bound(cost: str) -> None:
    [record] = _read(_HEADER + _cost_row(cost))
    assert record.billed_cost == Decimal(cost)


_NOTED = (
    "ProviderName,ServiceName,ChargePeriodStart,ChargePeriodEnd,"
    "BilledCost,EffectiveCost,BillingCurrency,Note\n"
)
_NOTED_ROW = "Microsoft,VMs,2025-07-01T00:00:00Z,2025-07-02T00:00:00Z,1.00,1.00,USD,"


@pytest.mark.parametrize(
    "csv_text",
    [
        # Cut short inside a column Weir does not use, on the last line.
        _NOTED + _NOTED_ROW + '"cut',
        _NOTED + _NOTED_ROW + '"cut\n',
        # The open quote swallows the row after it.
        _NOTED + _NOTED_ROW + '"cut\n' + _NOTED_ROW + "kept\n",
        'ProviderName,"ServiceName',
    ],
)
def test_rejects_a_file_that_ends_inside_a_quote(csv_text: str) -> None:
    with pytest.raises(ValueError, match=r"^line \d+: unexpected end of data$"):
        _read(csv_text)


def test_quoted_fields_may_span_lines_and_hold_quotes() -> None:
    records = _read(_NOTED + _NOTED_ROW + '"two\nlines, ""quoted"""\n')

    assert len(records) == 1
