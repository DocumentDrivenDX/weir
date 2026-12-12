"""Tests for the Azure connector."""

from __future__ import annotations

import gzip
import shutil
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from weir.providers.azure import AzureProvider

SAMPLE = Path(__file__).parent / "data" / "azure_focus_sample.csv"

JULY_START = datetime(2025, 7, 1, tzinfo=UTC)
AUGUST_START = datetime(2025, 8, 1, tzinfo=UTC)
SEPTEMBER_START = datetime(2025, 9, 1, tzinfo=UTC)


def _export_dir(tmp_path: Path) -> Path:
    """The sample once plain and once gzipped under another name."""
    export_dir = tmp_path / "exports"
    export_dir.mkdir()
    shutil.copy(SAMPLE, export_dir / "focus-a.csv")
    with SAMPLE.open("rb") as plain, gzip.open(export_dir / "focus-b.csv.gz", "wb") as gz:
        shutil.copyfileobj(plain, gz)
    return export_dir


def test_fetch_filters_window_and_reads_gzip(tmp_path: Path) -> None:
    provider = AzureProvider(export_dir=_export_dir(tmp_path))

    records = list(provider.fetch(JULY_START, AUGUST_START))

    # Six in-window rows per file; the August row is outside the window,
    # and its start touches ``end`` exactly, so containment excludes it.
    assert len(records) == 12
    assert all(JULY_START <= record.charge_period_start < AUGUST_START for record in records)
    resource_ids = {record.resource_id for record in records}
    assert all(rid is None or "/vm-three" not in rid for rid in resource_ids)
    # Both files were read, gzipped one included.
    bandwidth_total = sum(
        (record.billed_cost for record in records if record.service_name == "Bandwidth"),
        Decimal("0"),
    )
    assert bandwidth_total == Decimal("3.00")


def test_adjacent_windows_count_every_record_once(tmp_path: Path) -> None:
    export_dir = tmp_path / "exports"
    export_dir.mkdir()
    shutil.copy(SAMPLE, export_dir / "focus.csv")
    provider = AzureProvider(export_dir=export_dir)

    # The credit row spans the boundary ([Jul 15, Aug 15)): an overlap rule
    # would yield it in both windows and count the charge twice.
    first = list(provider.fetch(JULY_START, AUGUST_START))
    second = list(provider.fetch(AUGUST_START, SEPTEMBER_START))

    keys = [
        (record.service_name, record.resource_id, record.billed_cost) for record in first + second
    ]
    assert len(keys) == len(set(keys)) == 7


def test_requires_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WEIR_AZURE_FOCUS_DIR", raising=False)

    with pytest.raises(RuntimeError, match="WEIR_AZURE_FOCUS_DIR"):
        list(AzureProvider().fetch(JULY_START, AUGUST_START))
