"""OpenAI connector: reads saved responses of the organization costs endpoint.

The endpoint is ``GET /v1/organization/costs``; its format and the sources for
it are in docs/helix/03-slices/slice-06-llm-cost-reports.md.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import cast

from weir.model import CostRecord
from weir.providers.cost_reports import (
    Buckets,
    CostReportProvider,
    Report,
    Run,
    check_object,
    optional_text,
    text,
)

ENV_VAR = "WEIR_OPENAI_COST_DIR"
"""Environment variable naming the folder that holds the saved reports."""

_CURRENCY = re.compile(r"[a-z]{3}")
_WHOLE_DIGITS, _PLACES = 20, 40
"""The most digits of an amount before and after the point: 60 together, as
the report sums with."""


def _time(bucket: dict[str, object], key: str) -> datetime:
    value = bucket.get(key)
    # ``bool`` is a subclass of ``int``, and ``true`` is not a time.
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{key} must be a whole number of seconds")
    return datetime.fromtimestamp(value, UTC)


def _day(bucket: dict[str, object]) -> tuple[datetime, datetime]:
    check_object(bucket, "bucket")
    return _time(bucket, "start_time"), _time(bucket, "end_time")


def _value(value: object) -> Decimal:
    if not isinstance(value, int | Decimal) or isinstance(value, bool):
        raise ValueError("amount.value must be a number")
    amount = Decimal(value)
    exponent = amount.as_tuple().exponent
    # A tiny text such as 1e999999999 would print as a huge one.
    if not isinstance(exponent, int) or exponent < -_PLACES or amount.adjusted() >= _WHOLE_DIGITS:
        raise ValueError("amount.value is out of range")
    return amount


def _record(result: dict[str, object], start: datetime, end: datetime) -> CostRecord:
    check_object(result, "organization.costs.result")
    value = result.get("amount")
    if not isinstance(value, dict):
        raise ValueError("amount must be an object")
    money = cast("dict[str, object]", value)
    currency = text(money, "currency")
    if not _CURRENCY.fullmatch(currency):
        raise ValueError(f"currency {currency!r} is not a lowercase ISO 4217 code")
    amount = _value(money.get("value"))
    return CostRecord(
        provider_name="OpenAI",
        service_name="OpenAI API",
        charge_period_start=start,
        charge_period_end=end,
        billed_cost=amount,
        effective_cost=amount,
        billing_currency=currency.upper(),
        sub_account_id=optional_text(result, "project_id"),
    )


class OpenAIProvider(CostReportProvider):
    name = "openai"
    source = f"saved organization Costs API responses in {ENV_VAR}"
    env_var = ENV_VAR
    page_object = "page"

    def open_report(self, run: Run, first_page: dict[str, object]) -> Report:
        return Buckets(run, _day, _record)
