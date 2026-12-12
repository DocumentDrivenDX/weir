"""Anthropic connector: reads saved responses of its two organization cost reports.

``GET /v1/organizations/analytics/cost`` is the current one, a list of rows;
``GET /v1/organizations/cost_report`` is the legacy one, a list of daily
buckets and the only source for days before 2026. Their formats and the sources
for them are in docs/helix/03-slices/slice-06-llm-cost-reports.md.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import cast

from weir.model import CostRecord
from weir.providers.cost_reports import (
    RANGE,
    Buckets,
    CostReportProvider,
    Report,
    Run,
    check_day,
    optional_text,
    text,
    utc_time,
)

ENV_VAR = "WEIR_ANTHROPIC_COST_DIR"
"""Environment variable naming the folder that holds the saved reports."""

_AMOUNT = re.compile(r"-?\d{1,20}(\.\d{1,20})?", re.ASCII)
_FIRST_DAY = datetime(2026, 1, 1, tzinfo=UTC)
"""The analytics report has nothing earlier."""

_LONGEST = timedelta(days=31)
"""The most one analytics request spans."""


def _day(bucket: dict[str, object]) -> tuple[datetime, datetime]:
    return utc_time(text(bucket, "starting_at")), utc_time(text(bucket, "ending_at"))


def _dollars(cents: str) -> Decimal:
    if not _AMOUNT.fullmatch(cents):
        raise ValueError(f"amount {cents!r} is not a decimal number of cents")
    sign, digits, exponent = Decimal(cents).as_tuple()
    assert isinstance(exponent, int)  # the pattern admits finite numbers only
    # Built from its parts: exact, whatever the context's precision.
    return Decimal((sign, digits, exponent - 2))


def _charge(
    cost: dict[str, object], workspace: str | None, start: datetime, end: datetime
) -> CostRecord:
    """The record of ``cost``'s amount and currency, as both reports write them."""
    currency = text(cost, "currency")
    if currency != "USD":
        raise ValueError(f"currency {currency!r} is not USD, the only one documented")
    amount = _dollars(text(cost, "amount"))
    return CostRecord(
        provider_name="Anthropic",
        service_name="Claude API",
        charge_period_start=start,
        charge_period_end=end,
        billed_cost=amount,
        effective_cost=amount,
        billing_currency=currency,
        sub_account_id=workspace,
    )


def _record(result: dict[str, object], start: datetime, end: datetime) -> CostRecord:
    return _charge(result, optional_text(result, "workspace_id"), start, end)


def _object(source: dict[str, object], key: str) -> dict[str, object]:
    value = source.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"{key} must be an object")
    return cast("dict[str, object]", value)


def _range(run: Run) -> tuple[datetime, datetime]:
    """The ``starting_at`` and ``ending_at`` the report was requested with."""
    try:
        times = run.note(RANGE).split()
        if len(times) != 2:
            raise ValueError("must hold the request's starting_at and ending_at")
        first, end = utc_time(times[0]), utc_time(times[1])
        for time in (first, end):
            if time != time.replace(hour=0, minute=0, second=0, microsecond=0):
                raise ValueError("both times must be midnight")
        if not timedelta() < end - first <= _LONGEST:
            raise ValueError("a report spans 1 to 31 days")
        if first < _FIRST_DAY:
            raise ValueError("this report has nothing before 2026-01-01")
    except ValueError as exc:
        raise ValueError(f"run '{run.name}', {RANGE}: {exc}") from exc
    return first, end


class _Rows:
    """An analytics report: a row for each day and group that had a cost."""

    def __init__(self, run: Run) -> None:
        self._first, self._end = _range(run)
        self._refreshed: str | None = None
        self._day: datetime | None = None
        self._groups: set[str] = set()
        """The groups seen for ``_day``; with rows in day order, no more is kept."""

    def read(
        self, page: dict[str, object], items: list[dict[str, object]]
    ) -> tuple[list[date], list[CostRecord]]:
        refreshed = text(page, "data_refreshed_at")  # null: nothing is exported yet
        if self._refreshed not in (None, refreshed):
            raise ValueError("data_refreshed_at differs between pages; fetch the report again")
        self._refreshed = refreshed
        if self._end > utc_time(refreshed):
            raise ValueError(f"data is only complete up to {refreshed}, before {RANGE} ends")
        records = [self._row(row) for row in items]
        days = [
            (self._first + timedelta(days=n)).date() for n in range((self._end - self._first).days)
        ]
        return days, records

    def _row(self, row: dict[str, object]) -> CostRecord:
        start, end = _day(row)
        check_day(start, end)
        if not self._first <= start < self._end:
            raise ValueError(f"a row for {start.date()} is outside the days in {RANGE}")
        if self._day is not None and start < self._day:
            raise ValueError("rows are not oldest first; request order_by=time and order=asc")
        if start != self._day:
            self._day = start
            self._groups.clear()
        group = _object(row, "group")
        key = json.dumps(group, sort_keys=True, default=str)
        if key in self._groups:
            raise ValueError(f"two rows for {start.date()} have the same group")
        self._groups.add(key)
        if group.get("rbac_group_id") is not None:
            raise ValueError("rows by rbac_group_id overlap and cannot be added up")
        return _charge(_object(row, "cost"), optional_text(group, "workspace_id"), start, end)


class AnthropicProvider(CostReportProvider):
    name = "anthropic"
    source = f"saved Admin API cost report responses in {ENV_VAR}"
    env_var = ENV_VAR

    def open_report(self, run: Run, first_page: dict[str, object]) -> Report:
        # Only the analytics report says how fresh its data is.
        if "data_refreshed_at" in first_page:
            return _Rows(run)
        return Buckets(run, _day, _record)
