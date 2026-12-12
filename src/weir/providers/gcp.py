"""Google Cloud connector: reads local CSV exports of the BigQuery FOCUS view.

Google writes no manifest, so each exported row says which export it belongs
to and how many rows that export has. The query that adds the two columns is in
``docs/helix/03-slices/slice-04-gcp-focus-csv.md``.
"""

from __future__ import annotations

import gzip
import hashlib
import os
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import cast

from weir.focus import read_focus_rows
from weir.model import CostRecord
from weir.providers.exports import (
    READ_ERRORS,
    is_export,
    open_export,
    reason,
    relative,
    sorted_exports,
    start_day_key,
)

ENV_VAR = "WEIR_GCP_FOCUS_DIR"
"""Environment variable naming the folder that holds the exported CSV files."""

ROW_COUNT = "x_WeirRowCount"
EXPORT_ID = "x_WeirExportId"
_BILLING_ACCOUNT = "BillingAccountId"
_SHARD_NUMBER = re.compile(r"\d{12}(?=\.csv(\.gz)?$)", re.ASCII)
_COUNT = re.compile(r"\d{1,18}", re.ASCII)


@dataclass(slots=True)
class _Export:
    """The rows seen so far of one export."""

    declared: int
    first_file: Path
    rows: int = 0


class GcpProvider:
    name = "gcp"
    source = f"CSV exports of the Cloud Billing FOCUS view in {ENV_VAR}"

    def __init__(self, export_dir: Path | None = None) -> None:
        self.export_dir = export_dir
        self.notes: list[str] = []
        """What the last ``fetch`` left out without failing; nothing, here."""

    def fetch(self, start: datetime, end: datetime) -> Iterator[CostRecord]:
        """Yield records whose ``charge_period_start`` falls in ``[start, end)``.

        Every CSV file directly in the folder is read and checked, including
        rows outside the window. Two exports with charges starting on the same
        day for the same billing account and project are an error.

        An error can be raised late, after records have been yielded: that an
        export is missing rows is only known after the last file. Callers must
        not use or report figures from a read that has not finished.
        """
        directory = self.export_dir
        if directory is None:
            from_env = os.environ.get(ENV_VAR)
            if not from_env:
                raise RuntimeError(f"gcp: set {ENV_VAR} or pass export_dir")
            directory = Path(from_env)
        root = Path(directory)
        paths = _export_files(root)
        _refuse_identical(paths, root)
        return _iter_exports(paths, start, end, root)


def _export_files(root: Path) -> list[Path]:
    """The CSV files directly in ``root``, refusing anything that could be missed."""

    def fail(error: OSError) -> None:
        raise error  # ``os.walk`` would otherwise skip what it cannot list.

    try:
        for current, subdirs, files in os.walk(root, onerror=fail):
            directory = Path(current)
            subdirs.sort()
            for name in sorted([*subdirs, *files]):
                path = directory / name
                if path.is_symlink():
                    raise ValueError(
                        f"gcp: '{relative(path, root)}' is a symbolic link; links are not read"
                    )
                if directory != root and name in files and is_export(name):
                    raise ValueError(
                        f"gcp: '{relative(path, root)}' is in a folder below; "
                        "move it beside the other files or remove it"
                    )
        paths = sorted_exports(root)
    except OSError as exc:
        raise ValueError(f"gcp: cannot read the export folder: {reason(exc)}") from exc
    if not paths:
        raise ValueError("gcp: no *.csv or *.csv.gz file in the export folder")
    return paths


def _cannot_read(path: Path, root: Path, why: str) -> ValueError:
    return ValueError(f"gcp: cannot read file '{relative(path, root)}': {why}")


def _digest(path: Path) -> bytes:
    """A digest of a file's contents, uncompressed."""
    opener = gzip.open if path.name.endswith(".gz") else open
    with opener(path, "rb") as stream:
        digest = hashlib.sha256()
        while block := stream.read(1 << 20):
            digest.update(block)
    return digest.digest()


def _has_rows(path: Path) -> bool:
    with open_export(path) as stream:
        stream.readline()
        return stream.readline() != ""


def _refuse_identical(paths: list[Path], root: Path) -> None:
    """Refuse two files with the same rows.

    A row count alone would not catch one file copied while another of the same
    size is missing. Header-only files are often identical and add nothing.
    """
    seen: dict[bytes, Path] = {}
    for path in paths:
        if not path.is_file():  # a folder, or a pipe that would never end
            raise _cannot_read(path, root, "not a regular file")
        try:
            if not _has_rows(path):
                continue
            digest = _digest(path)
        except READ_ERRORS as exc:
            raise _cannot_read(path, root, reason(exc)) from exc
        other = seen.setdefault(digest, path)
        if other != path:
            raise ValueError(
                f"gcp: '{relative(other, root)}' and '{relative(path, root)}' are the same file; "
                "remove one"
            )


def _check_header(header: Sequence[str]) -> None:
    if list(header[-2:]) != [ROW_COUNT, EXPORT_ID]:
        raise ValueError(
            f"the last two columns must be {ROW_COUNT} and {EXPORT_ID}; "
            "export again with the query in weir's README"
        )
    if _BILLING_ACCOUNT not in header:
        raise ValueError(f"missing required column {_BILLING_ACCOUNT!r}")
    if len(set(header)) != len(header):
        raise ValueError("a column name appears twice")


def _iter_rows(path: Path, root: Path) -> Iterator[tuple[CostRecord, str, str, int]]:
    """Each row of a file: its record, billing account, export and export row count."""
    try:
        with open_export(path) as stream:
            for row, record in read_focus_rows(stream, _check_header):
                if None in cast("dict[object, object]", row) or None in row.values():
                    raise ValueError("a row does not have as many fields as the header")
                export_id = row[EXPORT_ID]
                declared = row[ROW_COUNT] or ""
                if not export_id:
                    raise ValueError(f"{EXPORT_ID} is empty")
                if not _COUNT.fullmatch(declared):
                    raise ValueError(f"{ROW_COUNT} {declared!r} is not a row count")
                yield record, row[_BILLING_ACCOUNT] or "", export_id, int(declared)
    except READ_ERRORS as exc:
        raise _cannot_read(path, root, reason(exc)) from exc


def _iter_exports(
    paths: list[Path], start: datetime, end: datetime, root: Path
) -> Iterator[CostRecord]:
    exports: dict[str, _Export] = {}
    owners: dict[tuple[str, str, str | None, date], tuple[str, Path]] = {}
    empty: list[Path] = []
    sets_with_rows: set[str] = set()
    for path in paths:
        has_rows = False
        for record, account, export_id, declared in _iter_rows(path, root):
            has_rows = True
            export = exports.setdefault(export_id, _Export(declared, path))
            if export.declared != declared:
                raise ValueError(
                    f"gcp: '{relative(path, root)}' has a row whose {ROW_COUNT} differs from "
                    "the rest of its export; export again"
                )
            export.rows += 1
            if export.rows > declared:
                raise ValueError(
                    f"gcp: the export of '{relative(export.first_file, root)}' declares "
                    f"{declared} rows; its files hold more (is a file there twice?)"
                )
            provider, sub_account, day = start_day_key(record)
            owner, first_path = owners.setdefault(
                (account, provider, sub_account, day), (export_id, path)
            )
            if owner != export_id:
                raise ValueError(
                    f"gcp: overlapping charge days in '{relative(first_path, root)}' and "
                    f"'{relative(path, root)}' for {provider} / {sub_account or '-'} on {day}; "
                    "keep only one export of those days"
                )
            if start <= record.charge_period_start < end:
                yield record
        if has_rows:
            sets_with_rows.add(_SHARD_NUMBER.sub("", path.name))
        else:
            empty.append(path)

    for export in exports.values():
        if export.rows != export.declared:
            raise ValueError(
                f"gcp: the export of '{relative(export.first_file, root)}' declares "
                f"{export.declared} rows; its files hold {export.rows}; "
                "download all of its files"
            )
    for path in empty:
        if _SHARD_NUMBER.sub("", path.name) not in sets_with_rows:
            raise ValueError(
                f"gcp: '{relative(path, root)}' holds no rows; "
                "download the rest of its export or remove it"
            )
