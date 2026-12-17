"""Google Cloud connector: reads local CSV exports of the BigQuery FOCUS view.

Google writes no manifest, so the export query writes one: each export run is a
folder holding the data files and a manifest taken from the same snapshot. The
query is in the README.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from fnmatch import fnmatchcase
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
)

ENV_VAR = "WEIR_GCP_FOCUS_DIR"
"""Environment variable naming the folder that holds the export runs."""

COLUMNS = (
    "BillingAccountId",
    "ProviderName",
    "ServiceName",
    "ChargePeriodStart",
    "ChargePeriodEnd",
    "BilledCost",
    "EffectiveCost",
    "BillingCurrency",
    "SubAccountId",
    "ResourceId",
)
"""The columns of a data file, in the order the checksum takes them."""

_MANIFEST = "manifest*.json"
_NUMBER = re.compile(r"\d{1,38}", re.ASCII)


@dataclass(frozen=True, slots=True)
class _Run:
    """One export run: what its manifest says and the data files beside it."""

    folder: Path
    name: str
    """The folder as diagnostics show it."""

    account: str
    first_day: date
    end_day: date
    """The first day not exported."""

    rows: int
    checksum: int
    files: list[Path]


class GcpProvider:
    name = "gcp"
    source = f"CSV exports of the Cloud Billing FOCUS view in {ENV_VAR}"

    def __init__(self, export_dir: Path | None = None) -> None:
        self.export_dir = export_dir
        self.notes: list[str] = []
        """What the last ``fetch`` left out without failing; nothing, here."""

    def fetch(self, start: datetime, end: datetime) -> Iterator[CostRecord]:
        """Yield records whose ``charge_period_start`` falls in ``[start, end)``.

        The folder is one export run or holds run folders. Every run is checked
        against its manifest, including rows outside the window. Two runs of
        one billing account whose exported days overlap are an error.

        An error can be raised late, after records have been yielded: that a
        run's rows do not match its manifest is only known after its last file.
        Callers must not use or report figures from a read that has not
        finished.
        """
        directory = self.export_dir
        if directory is None:
            from_env = os.environ.get(ENV_VAR)
            if not from_env:
                raise RuntimeError(f"gcp: set {ENV_VAR} or pass export_dir")
            directory = Path(from_env)
        runs = _find_runs(Path(directory))
        _refuse_overlap(runs)
        return _iter_runs(runs, start, end, Path(directory))


def _find_runs(root: Path) -> list[_Run]:
    """Every run folder at or below ``root``, refusing data that belongs to none."""

    def fail(error: OSError) -> None:
        raise error  # ``os.walk`` would otherwise skip what it cannot list.

    runs: list[_Run] = []
    try:
        for current, subdirs, files in os.walk(root, onerror=fail):
            folder = Path(current)
            subdirs.sort()
            for name in sorted([*subdirs, *files]):
                if (folder / name).is_symlink():
                    raise ValueError(
                        f"gcp: '{relative(folder / name, root)}' is a symbolic link; "
                        "links are not read"
                    )
            names = sorted(files)
            manifests = [folder / name for name in names if fnmatchcase(name, _MANIFEST)]
            data = [folder / name for name in names if is_export(name)]
            if manifests:
                runs.append(_read_run(root, folder, manifests, data))
            elif data:
                raise ValueError(
                    f"gcp: '{relative(data[0], root)}' has no {_MANIFEST} beside it; "
                    "keep each export run in its own folder with its manifest"
                )
    except OSError as exc:
        raise ValueError(f"gcp: cannot read the export folder: {reason(exc)}") from exc
    if not runs:
        raise ValueError(f"gcp: no export run (a folder with a {_MANIFEST}) in the export folder")
    return runs


def _read_run(root: Path, folder: Path, manifests: list[Path], data: list[Path]) -> _Run:
    """A run folder's manifest: one JSON line, whichever of the files holds it."""
    shown = relative(manifests[0], root)
    try:
        lines: list[str] = []
        for path in manifests:
            if not path.is_file():  # a pipe would never end
                raise ValueError("not a regular file")
            text = path.read_text(encoding="utf-8")
            lines += [line for line in text.splitlines() if line.strip()]
        if len(lines) != 1:
            raise ValueError(
                f"the folder's manifest files hold {len(lines)} lines, not 1; "
                "use one folder for each export run"
            )
        parsed: object = json.loads(lines[0])
        if not isinstance(parsed, dict):
            raise ValueError("not a JSON object")
        fields = cast("dict[str, object]", parsed)

        def text_of(key: str) -> str:
            value = fields.get(key)
            if not isinstance(value, str) or not value:
                raise ValueError(f"{key} must be a non-empty string")
            return value

        def number_of(key: str) -> int:
            value = text_of(key)
            if not _NUMBER.fullmatch(value):
                raise ValueError(f"{key} {value!r} is not a whole number")
            return int(value)

        run = _Run(
            folder=folder,
            name=relative(folder, root),
            account=text_of("billing_account_id"),
            first_day=date.fromisoformat(text_of("first_day")),
            end_day=date.fromisoformat(text_of("end_day")),
            rows=number_of("row_count"),
            checksum=number_of("checksum"),
            files=data,
        )
        if run.end_day <= run.first_day:
            raise ValueError("end_day must be after first_day")
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"gcp: invalid manifest '{shown}': {reason(exc)}") from exc
    return run


def _refuse_overlap(runs: list[_Run]) -> None:
    """Refuse two runs that both cover a day of one billing account.

    What each run asked for counts, not which days its rows happen to fall on.
    """
    latest: dict[str, _Run] = {}
    for run in sorted(runs, key=lambda run: (run.account, run.first_day, run.name)):
        other = latest.get(run.account)
        if other is not None and run.first_day < other.end_day:
            raise ValueError(
                f"gcp: runs '{other.name}' and '{run.name}' both cover {run.first_day} "
                "for one billing account; keep only one of them"
            )
        latest[run.account] = run


def _check_header(header: Sequence[str]) -> None:
    for column in COLUMNS:
        if column not in header:
            raise ValueError(f"missing required column {column!r}")
    if len(header) != len(COLUMNS):
        raise ValueError("has columns the export query in weir's README does not write")


def _fingerprint(values: Sequence[str]) -> int:
    """What one row adds to a checksum, as the export query computes it in SQL."""
    # Each value's length in bytes goes before it, so no text inside a value can
    # be read as the start of the next one.
    framed = b"".join(b"%d:%s" % (len(raw), raw) for raw in (value.encode() for value in values))
    return int(hashlib.sha256(framed).hexdigest()[:15], 16)


def _iter_file(path: Path, run: _Run, root: Path) -> Iterator[tuple[CostRecord, int]]:
    """Each row of a data file, with what it adds to the run's checksum."""
    try:
        if not path.is_file():
            raise ValueError("not a regular file")
        with open_export(path) as stream:
            for row, record in read_focus_rows(stream, _check_header):
                if None in cast("dict[object, object]", row) or None in row.values():
                    raise ValueError("a row does not have as many fields as the header")
                if not record.provider_name:
                    raise ValueError("ProviderName is empty")
                if row["BillingAccountId"] != run.account:
                    raise ValueError("a row is for another billing account than the manifest's")
                day = record.charge_period_start.astimezone(UTC).date()
                if not run.first_day <= day < run.end_day:
                    raise ValueError(f"a row starts on {day}, outside the manifest's days")
                yield record, _fingerprint([row[column] or "" for column in COLUMNS])
    except READ_ERRORS as exc:
        raise ValueError(f"gcp: cannot read file '{relative(path, root)}': {reason(exc)}") from exc


def _iter_runs(
    runs: list[_Run], start: datetime, end: datetime, root: Path
) -> Iterator[CostRecord]:
    for run in runs:
        rows = checksum = 0
        for path in run.files:
            for record, fingerprint in _iter_file(path, run, root):
                rows += 1
                checksum += fingerprint
                if start <= record.charge_period_start < end:
                    yield record
        if rows != run.rows:
            raise ValueError(
                f"gcp: run '{run.name}' has {rows} rows; its manifest declares {run.rows}; "
                "download all of its files, each once"
            )
        if checksum != run.checksum:
            raise ValueError(
                f"gcp: run '{run.name}' does not match its manifest's checksum; "
                "download its files again"
            )
