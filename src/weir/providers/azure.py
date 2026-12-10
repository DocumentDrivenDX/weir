"""Azure connector (not implemented yet)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

from weir.model import CostRecord


class AzureProvider:
    name = "azure"
    source = "Cost Management exports (FOCUS format) per billing scope"

    def fetch(self, start: datetime, end: datetime) -> Iterator[CostRecord]:
        raise NotImplementedError(f"{self.name}: reads {self.source}; not implemented yet")
