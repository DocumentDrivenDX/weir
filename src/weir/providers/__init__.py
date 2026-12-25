"""Provider connectors: each reads one billing source and yields CostRecords."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from typing import Protocol

from weir.model import CostRecord


class Provider(Protocol):
    """A billing source Weir can read.

    ``name`` is the CLI identifier. ``source`` names the upstream data the
    connector reads, so an operator knows what access it needs.
    """

    name: str
    source: str

    def fetch(self, start: datetime, end: datetime) -> Iterator[CostRecord]:
        """Yield every charge whose ``charge_period_start`` falls in ``[start, end)``."""
        ...


def registry() -> dict[str, Provider]:
    """All known providers, keyed by CLI name."""
    from weir.providers import anthropic, azure, databricks, gcp, openai

    providers: list[Provider] = [
        azure.AzureProvider(),
        gcp.GcpProvider(),
        databricks.DatabricksProvider(),
        anthropic.AnthropicProvider(),
        openai.OpenAIProvider(),
    ]
    return {p.name: p for p in providers}
