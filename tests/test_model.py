from datetime import UTC, datetime
from decimal import Decimal

import pytest

from weir.model import CostRecord

START = datetime(2026, 12, 1, tzinfo=UTC)
END = datetime(2026, 12, 2, tzinfo=UTC)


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


def test_valid_record() -> None:
    assert record().billed_cost == Decimal("12.34")


def test_rejects_empty_or_inverted_period() -> None:
    with pytest.raises(ValueError, match="charge_period_end"):
        record(charge_period_end=START)


@pytest.mark.parametrize("currency", ["usd", "US", "DOLLARS"])
def test_rejects_non_iso_currency(currency: str) -> None:
    with pytest.raises(ValueError, match="ISO 4217"):
        record(billing_currency=currency)
