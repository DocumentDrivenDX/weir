from collections.abc import Iterable, Iterator
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from weir.model import CostRecord
from weir.report import CostTotal, totals

START = datetime(2026, 7, 1, tzinfo=UTC)
END = datetime(2026, 7, 2, tzinfo=UTC)


def record(**overrides: object) -> CostRecord:
    fields: dict[str, object] = {
        "provider_name": "Anthropic",
        "service_name": "Claude API",
        "charge_period_start": START,
        "charge_period_end": END,
        "billed_cost": Decimal("12.34"),
        "effective_cost": Decimal("12.34"),
        "billing_currency": "USD",
    }
    fields.update(overrides)
    return CostRecord(**fields)  # type: ignore[arg-type]


def test_one_total_per_provider_sub_account_day_and_currency() -> None:
    records = [
        record(sub_account_id="proj-a", billed_cost=Decimal("1"), effective_cost=Decimal("1")),
        record(
            sub_account_id="proj-a",
            service_name="Claude Code",
            billed_cost=Decimal("2"),
            effective_cost=Decimal("2"),
        ),
        record(sub_account_id="proj-b", billed_cost=Decimal("3"), effective_cost=Decimal("3")),
        record(
            provider_name="Google Cloud",
            sub_account_id="proj-a",
            billed_cost=Decimal("4"),
            effective_cost=Decimal("4"),
        ),
    ]
    result = totals(records)
    assert result == [
        CostTotal(
            provider_name="Anthropic",
            sub_account_id="proj-a",
            day=date(2026, 7, 1),
            billing_currency="USD",
            billed_cost=Decimal("3"),
            effective_cost=Decimal("3"),
        ),
        CostTotal(
            provider_name="Anthropic",
            sub_account_id="proj-b",
            day=date(2026, 7, 1),
            billing_currency="USD",
            billed_cost=Decimal("3"),
            effective_cost=Decimal("3"),
        ),
        CostTotal(
            provider_name="Google Cloud",
            sub_account_id="proj-a",
            day=date(2026, 7, 1),
            billing_currency="USD",
            billed_cost=Decimal("4"),
            effective_cost=Decimal("4"),
        ),
    ]


def test_never_adds_two_currencies_together() -> None:
    records = [
        record(billing_currency="USD", billed_cost=Decimal("10")),
        record(billing_currency="EUR", billed_cost=Decimal("8")),
    ]
    result = totals(records)
    assert [(t.billing_currency, t.billed_cost) for t in result] == [
        ("EUR", Decimal("8")),
        ("USD", Decimal("10")),
    ]


def test_day_is_charge_period_start_converted_to_utc() -> None:
    start = datetime(2026, 7, 1, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
    result = totals(
        [record(charge_period_start=start, charge_period_end=start + timedelta(hours=1))]
    )
    assert result[0].day == date(2026, 7, 2)


def test_month_long_charge_counts_in_full_on_its_first_day() -> None:
    start = datetime(2026, 7, 1, tzinfo=UTC)
    result = totals(
        [
            record(
                charge_period_start=start,
                charge_period_end=datetime(2026, 8, 1, tzinfo=UTC),
                billed_cost=Decimal("99"),
                effective_cost=Decimal("99"),
            )
        ]
    )
    assert result == [
        CostTotal(
            provider_name="Anthropic",
            sub_account_id=None,
            day=date(2026, 7, 1),
            billing_currency="USD",
            billed_cost=Decimal("99"),
            effective_cost=Decimal("99"),
        )
    ]


def test_rejects_charge_period_start_without_time_zone() -> None:
    naive = datetime(2026, 7, 1, 12, 0)
    with pytest.raises(ValueError, match="time-zone aware"):
        totals([record(charge_period_start=naive, charge_period_end=naive + timedelta(hours=1))])


def test_sums_are_exact_not_rounded() -> None:
    # Exact sum needs 60 digits: more than the default 28, within Weir's 100.
    big = Decimal("123456789012345678901234567890.123456789")
    small = Decimal("1E-30")
    result = totals(
        [
            record(billed_cost=big, effective_cost=big),
            record(service_name="Other", billed_cost=small, effective_cost=small),
        ]
    )
    # Built from a string, so the expected sum is exact regardless of context.
    expected = Decimal("123456789012345678901234567890.123456789000000000000000000001")
    assert result[0].billed_cost == expected
    assert result[0].effective_cost == expected


def test_negative_credits_add_like_any_other_cost() -> None:
    result = totals(
        [
            record(billed_cost=Decimal("10"), effective_cost=Decimal("10")),
            record(service_name="Credit", billed_cost=Decimal("-4"), effective_cost=Decimal("-4")),
        ]
    )
    assert result[0].billed_cost == Decimal("6")
    assert result[0].effective_cost == Decimal("6")


def test_zero_total_stays_in_the_list() -> None:
    result = totals(
        [
            record(billed_cost=Decimal("5"), effective_cost=Decimal("5")),
            record(service_name="Refund", billed_cost=Decimal("-5"), effective_cost=Decimal("-5")),
        ]
    )
    assert len(result) == 1
    assert result[0].billed_cost == Decimal("0")
    assert result[0].effective_cost == Decimal("0")


def test_sorts_by_day_provider_sub_account_none_first_then_currency() -> None:
    day1 = datetime(2026, 7, 1, tzinfo=UTC)
    day2 = datetime(2026, 7, 2, tzinfo=UTC)
    end = timedelta(hours=1)
    records = [
        record(
            charge_period_start=day2,
            charge_period_end=day2 + end,
            provider_name="Zeta",
            sub_account_id="z",
        ),
        record(
            charge_period_start=day1,
            charge_period_end=day1 + end,
            provider_name="Zeta",
            sub_account_id="a",
        ),
        record(
            charge_period_start=day1,
            charge_period_end=day1 + end,
            provider_name="Zeta",
            sub_account_id=None,
        ),
        record(
            charge_period_start=day1,
            charge_period_end=day1 + end,
            provider_name="Alpha",
            sub_account_id="a",
        ),
        record(
            charge_period_start=day1,
            charge_period_end=day1 + end,
            provider_name="Zeta",
            sub_account_id="a",
            billing_currency="EUR",
        ),
    ]
    result = totals(records)
    assert [(t.day, t.provider_name, t.sub_account_id, t.billing_currency) for t in result] == [
        (date(2026, 7, 1), "Alpha", "a", "USD"),
        (date(2026, 7, 1), "Zeta", None, "USD"),
        (date(2026, 7, 1), "Zeta", "a", "EUR"),
        (date(2026, 7, 1), "Zeta", "a", "USD"),
        (date(2026, 7, 2), "Zeta", "z", "USD"),
    ]


def test_no_records_gives_empty_list() -> None:
    assert totals([]) == []


def test_reads_input_once_so_a_generator_works() -> None:
    seen: list[CostRecord] = []

    def source() -> Iterator[CostRecord]:
        yield record(billed_cost=Decimal("1"))
        yield record(service_name="Other", billed_cost=Decimal("2"))

    def counted(records: Iterable[CostRecord]) -> Iterable[CostRecord]:
        for item in records:
            seen.append(item)
            yield item

    result = totals(counted(source()))
    assert len(seen) == 2
    assert result[0].billed_cost == Decimal("3")
