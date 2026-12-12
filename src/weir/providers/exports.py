"""Handling of local export files that the file-based connectors share."""

from __future__ import annotations

import gzip
import zlib
from datetime import UTC, date
from pathlib import Path
from typing import TextIO

from weir.model import CostRecord

READ_ERRORS = (OSError, ValueError, EOFError, zlib.error)
"""What reading a damaged or unreadable export file can raise."""


def is_export(name: str) -> bool:
    return name.endswith((".csv", ".csv.gz"))


def sorted_exports(directory: Path) -> list[Path]:
    """Every ``*.csv`` and ``*.csv.gz`` file in ``directory``, sorted by name."""
    return sorted(
        (path for path in directory.iterdir() if is_export(path.name)),
        key=lambda path: path.name,
    )


def open_export(path: Path) -> TextIO:
    if path.name.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", newline="")
    return open(path, encoding="utf-8", newline="")


def relative(path: Path, root: Path) -> str:
    """``path`` as diagnostics show it: relative to the input directory."""
    return path.relative_to(root).as_posix()


def reason(exc: Exception) -> str:
    """Why a read failed, without the absolute path ``OSError`` puts in its text."""
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    return str(exc)


def start_day_key(record: CostRecord) -> tuple[str, str | None, date]:
    """What two sources may not both report: provider, sub-account and start day."""
    day = record.charge_period_start.astimezone(UTC).date()
    return record.provider_name, record.sub_account_id, day
