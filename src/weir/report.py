"""Totals rolled up from cost records for ``weir report``.

Records are grouped by provider, sub-account, day and billing currency.
Currencies are never added together, money stays ``Decimal``, and sums are
computed with enough precision that nothing rounds away.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date
from decimal import Decimal, localcontext

from weir.model import CostRecord

_PRECISION = 100
"""Digits kept while summing, so large bills add up exactly instead of rounding."""


@dataclass(frozen=True, slots=True)
class CostTotal:
    """What one group of cost records adds up to.

    One total exists for each combination of ``provider_name``,
    ``sub_account_id``, ``day``, ``billing_currency`` and ``basis``.
    """

    provider_name: str
    sub_account_id: str | None
    day: date
    """The UTC date of ``charge_period_start``. A charge lasting a month
    counts in full on its first day."""

    billing_currency: str
    billed_cost: Decimal
    """Sum of ``CostRecord.billed_cost`` for the group."""

    effective_cost: Decimal
    """Sum of ``CostRecord.effective_cost`` for the group."""

    basis: str = "billed"


def totals(records: Iterable[CostRecord]) -> list[CostTotal]:
    """Group records by provider, sub-account, day, currency and cost basis.

    The input is read once, so a generator works. Sums use 100 digits of
    precision so large amounts stay exact. Records sorted by day, then
    provider name, sub-account id with ``None`` first, then currency and basis.
    """
    groups: dict[tuple[str, str | None, date, str, str], tuple[Decimal, Decimal]] = {}
    with localcontext() as ctx:
        ctx.prec = _PRECISION
        for record in records:
            start = record.charge_period_start
            if start.tzinfo is None or start.utcoffset() is None:
                raise ValueError(
                    f"charge_period_start must be time-zone aware, got {start.isoformat()!r}"
                )
            key = (
                record.provider_name,
                record.sub_account_id,
                start.astimezone(UTC).date(),
                record.billing_currency,
                record.basis,
            )
            billed, effective = groups.get(key, (Decimal(0), Decimal(0)))
            groups[key] = (billed + record.billed_cost, effective + record.effective_cost)

    result = [
        CostTotal(
            provider_name=provider_name,
            sub_account_id=sub_account_id,
            day=day,
            billing_currency=currency,
            basis=basis,
            billed_cost=billed,
            effective_cost=effective,
        )
        for (provider_name, sub_account_id, day, currency, basis), (
            billed,
            effective,
        ) in groups.items()
    ]
    result.sort(
        key=lambda total: (
            total.day,
            total.provider_name,
            0 if total.sub_account_id is None else 1,
            total.sub_account_id or "",
            total.billing_currency,
            total.basis,
        )
    )
    return result
