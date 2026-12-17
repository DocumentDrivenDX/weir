"""Handling of local export files that the file-based connectors share."""

from __future__ import annotations

import gzip
import re
import zlib
from decimal import Decimal
from pathlib import Path
from typing import TextIO

READ_ERRORS = (OSError, ValueError, EOFError, zlib.error)
"""What reading a damaged or unreadable export file can raise."""
_WHOLE_DIGITS, _PLACES = 20, 40
_COUNTER = re.compile(r"[0-9]+", re.ASCII)


def decimal_amount(value: Decimal, field: str) -> Decimal:
    """Refuse amounts too large or precise for exact report summation."""
    exponent = value.as_tuple().exponent
    if (
        not value.is_finite()
        or not isinstance(exponent, int)
        or exponent < -_PLACES
        or value.adjusted() >= _WHOLE_DIGITS
    ):
        raise ValueError(f"{field} is out of range")
    return value


def counter(value: str, field: str) -> int:
    """Read a non-negative integer with no sign, exponent or separators."""
    if _COUNTER.fullmatch(value) is None:
        raise ValueError(f"{field} must be plain digits")
    return int(value)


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


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """A JSON object from its pairs, refusing a key that appears twice."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:  # ``json`` would silently keep the last one.
            raise ValueError(f"repeated key {key!r}")
        result[key] = value
    return result
