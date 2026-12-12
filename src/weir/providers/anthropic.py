"""Anthropic connector: reads saved responses of the organization cost report.

The endpoint is ``GET /v1/organizations/cost_report``; its format and the
sources for it are in docs/helix/03-slices/slice-06-llm-cost-reports.md.
"""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal

from weir.model import CostRecord
from weir.providers.cost_reports import (
    CostReportProvider,
    Format,
    optional_text,
    text,
    utc_time,
)

ENV_VAR = "WEIR_ANTHROPIC_COST_DIR"
"""Environment variable naming the folder that holds the saved reports."""

_AMOUNT = re.compile(r"-?\d{1,20}(\.\d{1,20})?", re.ASCII)


def _day(bucket: dict[str, object]) -> tuple[datetime, datetime]:
    return utc_time(text(bucket, "starting_at")), utc_time(text(bucket, "ending_at"))


def _dollars(cents: str) -> Decimal:
    if not _AMOUNT.fullmatch(cents):
        raise ValueError(f"amount {cents!r} is not a decimal number of cents")
    sign, digits, exponent = Decimal(cents).as_tuple()
    assert isinstance(exponent, int)  # the pattern admits finite numbers only
    # Built from its parts: exact, whatever the context's precision.
    return Decimal((sign, digits, exponent - 2))


def _record(result: dict[str, object], start: datetime, end: datetime) -> CostRecord:
    currency = text(result, "currency")
    if currency != "USD":
        raise ValueError(f"currency {currency!r} is not USD, the only one documented")
    amount = _dollars(text(result, "amount"))
    return CostRecord(
        provider_name="Anthropic",
        service_name="Claude API",
        charge_period_start=start,
        charge_period_end=end,
        billed_cost=amount,
        effective_cost=amount,
        billing_currency=currency,
        sub_account_id=optional_text(result, "workspace_id"),
    )


class AnthropicProvider(CostReportProvider):
    name = "anthropic"
    source = f"saved Admin API cost report responses in {ENV_VAR}"
    env_var = ENV_VAR
    format = Format(day=_day, record=_record)
