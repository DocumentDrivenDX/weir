"""Saved responses of a vendor's cost report endpoint, which Anthropic and OpenAI share.

A response does not say which request or moment it came from, so the operator
keeps each report in a run folder: ``fetched-at.txt`` and the pages
``page-1.json``, ``page-2.json``, ... as received. The scripts are in the
README.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import cast

from weir.model import CostRecord
from weir.providers.exports import reason, relative, unique_keys

_FETCHED_AT = "fetched-at.txt"
_PAGE = re.compile(r"page-(\d{1,9})\.json", re.ASCII)
_DAY = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class Format:
    """What differs between two vendors' pages."""

    day: Callable[[dict[str, object]], tuple[datetime, datetime]]
    """A bucket's start and end, both zone-aware."""

    record: Callable[[dict[str, object], datetime, datetime], CostRecord]
    """One entry of a bucket's ``results``, given the bucket's start and end."""

    page_object: str | None = None
    """What a page's ``object`` must be, if the vendor writes one."""


@dataclass(frozen=True, slots=True)
class _Run:
    folder: Path
    name: str
    """The folder as diagnostics show it."""

    fetched_at: datetime
    pages: list[Path]


class CostReportProvider:
    """Reads the run folders under ``export_dir``; a subclass says in which format."""

    name: str
    env_var: str
    format: Format

    def __init__(self, export_dir: Path | None = None) -> None:
        self.export_dir = export_dir
        self.notes: list[str] = []
        """What the last ``fetch`` left out without failing; nothing, here."""

    def fetch(self, start: datetime, end: datetime) -> Iterator[CostRecord]:
        """Yield records whose ``charge_period_start`` falls in ``[start, end)``.

        The folder is one run folder or holds run folders. Every page of every
        run is checked, including days outside the window, and two runs that
        cover one day are an error.

        An error can be raised late, after records have been yielded. Callers
        must not use or report figures from a read that has not finished.
        """
        directory = self.export_dir
        if directory is None:
            from_env = os.environ.get(self.env_var)
            if not from_env:
                raise RuntimeError(f"{self.name}: set {self.env_var} or pass export_dir")
            directory = Path(from_env)
        root = Path(directory)
        try:
            runs = _find_runs(root)
        except (OSError, ValueError) as exc:
            raise ValueError(f"{self.name}: {reason(exc)}") from exc
        return self._iter_runs(runs, start, end, root)

    def _iter_runs(
        self, runs: list[_Run], start: datetime, end: datetime, root: Path
    ) -> Iterator[CostRecord]:
        owners: dict[date, str] = {}
        """The run that covers each day."""
        for run in runs:
            previous_end: datetime | None = None
            for number, path in enumerate(run.pages, start=1):
                shown = relative(path, root)
                try:
                    buckets = _read_page(path, self.format, last=number == len(run.pages))
                    if not buckets and len(run.pages) > 1:
                        raise ValueError("a page of a longer report has no buckets")
                    records: list[CostRecord] = []
                    for bucket in buckets:
                        first, after = self.format.day(bucket)
                        _check_day(first, after, previous_end, run.fetched_at)
                        previous_end = after
                        day = first.astimezone(UTC).date()
                        other = owners.setdefault(day, run.name)
                        if other != run.name:
                            raise ValueError(
                                f"runs '{other}' and '{run.name}' both cover {day}; "
                                "keep only one of them"
                            )
                        for result in _objects(bucket, "results"):
                            record = self.format.record(result, first, after)
                            if start <= record.charge_period_start < end:
                                records.append(record)
                except (OSError, ValueError, OverflowError, RecursionError) as exc:
                    raise ValueError(
                        f"{self.name}: cannot read file '{shown}': {reason(exc)}"
                    ) from exc
                yield from records


def text(source: dict[str, object], key: str) -> str:
    value = source.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{key} must be a non-empty string")
    return value


def optional_text(source: dict[str, object], key: str) -> str | None:
    """A string or null, under a key that must be there."""
    if key not in source:
        raise ValueError(f"missing {key}")
    return None if source[key] is None else text(source, key)


def check_object(source: dict[str, object], expected: str) -> None:
    if source.get("object") != expected:
        raise ValueError(f"object must be {expected!r}")


def _objects(source: dict[str, object], key: str) -> list[dict[str, object]]:
    value = source.get(key)
    if not isinstance(value, list):
        raise ValueError(f"{key} must be a list")
    items = cast("list[object]", value)
    if not all(isinstance(item, dict) for item in items):
        raise ValueError(f"{key} must hold objects")
    return cast("list[dict[str, object]]", items)


def _not_a_number(value: str) -> object:
    raise ValueError(f"{value} is not a number")


def _read_page(path: Path, form: Format, *, last: bool) -> list[dict[str, object]]:
    """A page's buckets, once it says what its place among the pages says."""
    if not path.is_file():  # a pipe would never end
        raise ValueError("not a regular file")
    parsed: object = json.loads(
        path.read_text(encoding="utf-8"),
        parse_float=Decimal,  # money never passes through a float
        parse_constant=_not_a_number,
        object_pairs_hook=unique_keys,
    )
    if not isinstance(parsed, dict):
        raise ValueError("not a JSON object")
    page = cast("dict[str, object]", parsed)
    if form.page_object is not None:
        check_object(page, form.page_object)
    buckets = _objects(page, "data")
    has_more = page.get("has_more")
    if not isinstance(has_more, bool):
        raise ValueError("has_more must be true or false")
    next_page = optional_text(page, "next_page")
    if has_more != (next_page is not None):
        raise ValueError("has_more and next_page disagree")
    if last and has_more:
        raise ValueError("more pages follow this one; save the whole report")
    if not last and not has_more:
        raise ValueError("this page ends a report, but more page files follow it")
    return buckets


def _check_day(
    first: datetime, after: datetime, previous_end: datetime | None, fetched_at: datetime
) -> None:
    """Refuse a bucket that is not the next whole, finished UTC day."""
    utc = first.astimezone(UTC)
    if utc != utc.replace(hour=0, minute=0, second=0, microsecond=0) or after - first != _DAY:
        raise ValueError(f"the bucket starting {utc.isoformat()} is not one UTC day")
    if previous_end is not None and first != previous_end:
        raise ValueError(
            f"the bucket for {utc.date()} does not follow the one before it; "
            "a day or a page is missing or repeated"
        )
    if after > fetched_at:
        raise ValueError(f"{utc.date()} was not over when the report was fetched")


def utc_time(value: str) -> datetime:
    """An RFC 3339 time, which must be UTC."""
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() != timedelta(0):
        raise ValueError(f"time {value!r} is not in UTC")
    return parsed


def _find_runs(root: Path) -> list[_Run]:
    """Every run folder at or below ``root``."""

    def fail(error: OSError) -> None:
        raise error  # ``os.walk`` would otherwise skip what it cannot list.

    runs: list[_Run] = []
    for current, subdirs, files in os.walk(root, onerror=fail):
        folder = Path(current)
        subdirs.sort()
        for name in sorted([*subdirs, *files]):
            if (folder / name).is_symlink():
                raise ValueError(
                    f"'{relative(folder / name, root)}' is a symbolic link; links are not read"
                )
        if _FETCHED_AT in files or any(name.endswith(".json") for name in files):
            runs.append(_read_run(root, folder, sorted(files)))
    if not runs:
        raise ValueError(f"no run folder (with {_FETCHED_AT} and page-1.json) in the folder")
    return runs


def _read_run(root: Path, folder: Path, files: list[str]) -> _Run:
    name = relative(folder, root)
    numbered: list[tuple[int, str]] = []
    for file in files:
        if not file.endswith(".json"):
            continue
        match = _PAGE.fullmatch(file)
        if match is None:
            raise ValueError(f"'{relative(folder / file, root)}' is not named page-<number>.json")
        numbered.append((int(match[1]), file))
    numbered.sort()
    if not numbered or [number for number, _ in numbered] != list(range(1, len(numbered) + 1)):
        raise ValueError(
            f"run '{name}' must hold page-1.json, page-2.json, ... with none missing or repeated"
        )
    stamp = folder / _FETCHED_AT
    if not stamp.is_file():
        raise ValueError(f"run '{name}' has no {_FETCHED_AT}")
    try:
        fetched_at = utc_time(stamp.read_text(encoding="utf-8").strip())
    except (OSError, ValueError) as exc:
        raise ValueError(f"invalid '{relative(stamp, root)}': {reason(exc)}") from exc
    return _Run(folder, name, fetched_at, [folder / file for _, file in numbered])
