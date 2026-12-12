"""The normalized cost record every provider connector produces.

Columns follow the FinOps Open Cost and Usage Specification (FOCUS), so
records from different providers can be summed and compared directly. Only
the subset Weir needs today is modelled; add FOCUS columns by their FOCUS
name as reports need them rather than inventing provider-specific ones.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Literal


@dataclass(frozen=True, slots=True)
class CostRecord:
    """One charge line, as FOCUS defines it, for one provider.

    Money is ``Decimal`` in ``billing_currency``; never convert to float.
    Charge periods are half-open: ``[charge_period_start, charge_period_end)``.
    """

    provider_name: str
    """FOCUS ProviderName, e.g. ``"Microsoft"``, ``"Google Cloud"``, ``"Anthropic"``."""

    service_name: str
    """FOCUS ServiceName, e.g. ``"Azure Databricks"``, ``"Claude API"``."""

    charge_period_start: datetime
    charge_period_end: datetime

    billed_cost: Decimal
    """FOCUS BilledCost when ``basis='billed'``; source amount for list basis."""

    effective_cost: Decimal
    """FOCUS EffectiveCost when billed; same source amount for list basis."""

    billing_currency: str
    """ISO 4217 code, e.g. ``"USD"``."""

    sub_account_id: str | None = None
    """FOCUS SubAccountId: subscription, project, workspace or API project."""

    resource_id: str | None = None
    tags: dict[str, str] = field(default_factory=lambda: {})
    basis: Literal["billed", "list"] = "billed"
    """Whether the amounts are invoice billed cost or an effective list price."""

    def __post_init__(self) -> None:
        if self.basis not in ("billed", "list"):
            raise ValueError(f"basis must be 'billed' or 'list', got {self.basis!r}")
        if self.charge_period_end <= self.charge_period_start:
            raise ValueError("charge_period_end must be after charge_period_start")
        if len(self.billing_currency) != 3 or not self.billing_currency.isupper():
            raise ValueError(
                f"billing_currency must be an ISO 4217 code, got {self.billing_currency!r}"
            )
