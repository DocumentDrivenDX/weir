"""Read FinOps Open Cost and Usage Specification (FOCUS) CSV files.

The reader is deliberately strict: anything it cannot interpret raises
``ValueError`` naming the offending column or CSV line, so a malformed export
fails loudly instead of silently dropping spend. Money is ``Decimal``, never
float.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import TextIO, cast

from weir.model import CostRecord
from weir.providers.exports import decimal_amount

REQUIRED_COLUMNS = (
    "ProviderName",
    "ServiceName",
    "ChargePeriodStart",
    "ChargePeriodEnd",
    "BilledCost",
    "EffectiveCost",
    "BillingCurrency",
)
"""FOCUS columns every record needs; other columns are ignored."""


def read_focus_csv(stream: TextIO) -> Iterator[CostRecord]:
    """Yield one :class:`CostRecord` per data row of a FOCUS CSV file.

    See :func:`read_focus_rows` for what is refused.
    """
    for _, record in read_focus_rows(stream):
        yield record


def read_focus_rows(
    stream: TextIO, check_header: Callable[[Sequence[str]], None] | None = None
) -> Iterator[tuple[dict[str, str | None], CostRecord]]:
    """Yield each data row as written, with the :class:`CostRecord` made from it.

    This is for a connector that checks columns of its own. ``check_header``
    is called with the column names before any row is read. A row shorter than
    the header has ``None`` for what it lacks, and the extra values of a longer
    one are under the key ``None``.

    Raises ``ValueError`` when a required column is missing, a timestamp is
    unparseable or carries no zone, a cost does not parse as finite
    ``Decimal``, the CSV quoting is malformed, or any value fails
    :class:`CostRecord` validation. Error messages name the offending column
    or carry the CSV line number.
    """
    # ``strict`` makes a file that ends inside a quoted field an error; without
    # it the reader returns the cut-off row as if it were whole.
    reader = csv.DictReader(stream, strict=True)
    try:
        header = reader.fieldnames
        if header is None:
            raise ValueError("CSV has no header row")
        for column in REQUIRED_COLUMNS:
            if column not in header:
                raise ValueError(f"missing required column {column!r}")
        if check_header is not None:
            check_header(header)

        for row in reader:
            yield row, _record_from_row(row, reader.line_num)
    except csv.Error as exc:
        # ``reader.line_num`` lags the parser; the underlying reader does not.
        raise ValueError(f"line {reader.reader.line_num}: {exc}") from exc


def _record_from_row(row: dict[str, str | None], line_num: int) -> CostRecord:
    try:
        return CostRecord(
            provider_name=_text(row, "ProviderName"),
            service_name=_text(row, "ServiceName"),
            charge_period_start=_timestamp(_text(row, "ChargePeriodStart")),
            charge_period_end=_timestamp(_text(row, "ChargePeriodEnd")),
            billed_cost=_decimal(_text(row, "BilledCost"), "BilledCost"),
            effective_cost=_decimal(_text(row, "EffectiveCost"), "EffectiveCost"),
            billing_currency=_text(row, "BillingCurrency"),
            sub_account_id=_nullable(_text(row, "SubAccountId")),
            resource_id=_nullable(_text(row, "ResourceId")),
            tags=_tags(row.get("Tags")),
        )
    except ValueError as exc:
        raise ValueError(f"line {line_num}: {exc}") from exc


def _text(row: dict[str, str | None], column: str) -> str:
    value = row.get(column)
    return "" if value is None else value


def _nullable(value: str) -> str | None:
    return value if value else None


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"timestamp {value!r} must carry a UTC offset or 'Z'")
    try:
        parsed.astimezone(UTC)  # everything downstream buckets by the UTC day
    except OverflowError as exc:
        raise ValueError(f"timestamp {value!r} is outside the supported range") from exc
    return parsed


def _decimal(value: str, column: str) -> Decimal:
    """Read a cost; errors name the column, never the cell, which has no length limit."""
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"{column} is not a number") from exc
    if not parsed.is_finite():
        raise ValueError(f"{column} is not a finite number")
    return decimal_amount(parsed, column)


def _tags(value: str | None) -> dict[str, str]:
    if not value:
        return {}
    parsed: object = json.loads(value)
    if not isinstance(parsed, dict):
        raise ValueError(f"tags {value!r} is not a JSON object")
    items = cast("dict[str, object]", parsed)
    return {key: str(item) for key, item in items.items()}
