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


def test_reads_bigquery_utc_times() -> None:
    records = _read(
        _NOTED + "Google Cloud,svc,2025-07-01 23:00:00 UTC,2025-07-02 00:00:00.5 UTC,1,1,USD,\n"
    )

    assert records[0].charge_period_start.isoformat() == "2025-07-01T23:00:00+00:00"
    assert records[0].charge_period_end.microsecond == 500_000
