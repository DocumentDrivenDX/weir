"""Azure connector: reads local FOCUS CSV exports from a Cost Management export directory."""

from __future__ import annotations

import gzip
import os
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import TextIO

from weir.focus import read_focus_csv
from weir.model import CostRecord

ENV_VAR = "WEIR_AZURE_FOCUS_DIR"
"""Environment variable naming the directory that holds FOCUS CSV exports."""


class AzureProvider:
    name = "azure"
    source = f"local FOCUS CSV exports in {ENV_VAR}"

    def __init__(self, export_dir: Path | None = None) -> None:
        self.export_dir = export_dir

    def fetch(self, start: datetime, end: datetime) -> Iterator[CostRecord]:
        """Yield records whose ``charge_period_start`` falls in ``[start, end)``.

        Containment rather than overlap keeps adjacent windows disjoint: a
        charge starting exactly at ``end`` belongs to the next window only,
        so reading ``[a, b)`` then ``[b, c)`` counts every charge once.
        """
        directory = self.export_dir
        if directory is None:
            from_env = os.environ.get(ENV_VAR)
            if from_env is None:
                raise RuntimeError(f"azure: set {ENV_VAR} or pass export_dir")
            directory = Path(from_env)
        paths = _sorted_exports(Path(directory))
        return self._iter_records(paths, start, end)

    @staticmethod
    def _iter_records(paths: list[Path], start: datetime, end: datetime) -> Iterator[CostRecord]:
        for path in paths:
            with _open(path) as stream:
                for record in read_focus_csv(stream):
                    if start <= record.charge_period_start < end:
                        yield record


def _sorted_exports(directory: Path) -> list[Path]:
    """Every ``*.csv`` and ``*.csv.gz`` file in ``directory``, sorted by name."""
    return sorted(
        (path for path in directory.iterdir() if path.name.endswith((".csv", ".csv.gz"))),
        key=lambda path: path.name,
    )


def _open(path: Path) -> TextIO:
    if path.name.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", newline="")
    return open(path, encoding="utf-8", newline="")  # noqa: SIM115
