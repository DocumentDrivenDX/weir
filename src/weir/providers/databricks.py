"""Databricks connector (not implemented yet)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

from weir.model import CostRecord


class DatabricksProvider:
    name = "databricks"
    source = "system.billing.usage joined to system.billing.list_prices"

    def fetch(self, start: datetime, end: datetime) -> Iterator[CostRecord]:
        raise NotImplementedError(f"{self.name}: reads {self.source}; not implemented yet")
