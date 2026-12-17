"""Saved responses of a vendor's cost report endpoint, which Anthropic and OpenAI share.

A response does not say which request or moment it came from, so the operator
keeps each report in a run folder: the pages ``page-1.json``, ``page-2.json``,
... as received, and a text file saying what the pages cannot. The scripts are
in the README.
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
from typing import Protocol, cast

from weir.model import CostRecord
from weir.providers.exports import reason, relative, unique_keys

_FETCHED_AT = "fetched-at.txt"
RANGE = "range.txt"
_PAGE = re.compile(r"page-(\d{1,9})\.json", re.ASCII)
_DAY = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class Run:
    """One saved report: a run folder."""

    folder: Path
    name: str
    """The folder as diagnostics show it."""

    pages: list[Path]

    def note(self, file: str) -> str:
        """The text of a file the operator wrote beside the pages."""
        path = self.folder / file
        if not path.is_file():
            raise ValueError(f"run '{self.name}' has no {file}")
        return path.read_text(encoding="utf-8").strip()


class Report(Protocol):
    """Reads the pages of one run, in order."""

    def read(
        self, page: dict[str, object], items: list[dict[str, object]]
    ) -> tuple[list[date], list[CostRecord]]:
        """The days a page shows the run to cover, and its records.

        ``items`` is the page's ``data``. A day may be given again by a later
        page of the same run.
        """
        ...


class Buckets:
    """A report whose ``data`` is one bucket for each day, with its ``results``."""

    def __init__(
        self,
        run: Run,
        day: Callable[[dict[str, object]], tuple[datetime, datetime]],
        record: Callable[[dict[str, object], datetime, datetime], CostRecord],
    ) -> None:
        self._day = day
        self._record = record
        self._previous_end: datetime | None = None
        try:
            self._fetched_at = utc_time(run.note(_FETCHED_AT))
        except ValueError as exc:
            raise ValueError(f"run '{run.name}', {_FETCHED_AT}: {exc}") from exc

    def read(
        self, page: dict[str, object], items: list[dict[str, object]]
    ) -> tuple[list[date], list[CostRecord]]:
        days: list[date] = []
        records: list[CostRecord] = []
        for bucket in items:
            first, after = self._day(bucket)
            check_day(first, after)
            day = first.astimezone(UTC).date()
            if self._previous_end is not None and first != self._previous_end:
                raise ValueError(
                    f"the bucket for {day} does not follow the one before it; "
                    "a day or a page is missing or repeated"
                )
            self._previous_end = after
            if after > self._fetched_at:
                raise ValueError(f"{day} was not over when the report was fetched")
            days.append(day)
            records += [self._record(result, first, after) for result in objects(bucket, "results")]
        return days, records


class CostReportProvider:
    """Reads the run folders under ``export_dir``; a subclass reads their pages."""

    name: str
    env_var: str
    page_object: str | None = None
    """What a page's ``object`` must be, if the vendor writes one."""

    def __init__(self, export_dir: Path | None = None) -> None:
        self.export_dir = export_dir
        self.notes: list[str] = []
        """What the last ``fetch`` left out without failing; nothing, here."""

    def open_report(self, run: Run, first_page: dict[str, object]) -> Report:
        """What reads a run, told by the content of its first page."""
        raise NotImplementedError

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
        self, runs: list[Run], start: datetime, end: datetime, root: Path
    ) -> Iterator[CostRecord]:
        owners: dict[date, str] = {}
        """The run that covers each day."""
        for run in runs:
            report: Report | None = None
            for number, path in enumerate(run.pages, start=1):
                unreadable = f"{self.name}: cannot read file '{relative(path, root)}'"
                try:
                    page, items = _read_page(path, self.page_object, last=number == len(run.pages))
                    if not items and len(run.pages) > 1:
                        raise ValueError("a page of a longer report has no data")
                except (OSError, ValueError, RecursionError) as exc:
                    raise ValueError(f"{unreadable}: {reason(exc)}") from exc
                if report is None:
                    try:
                        report = self.open_report(run, page)
                    except (OSError, ValueError) as exc:
                        raise ValueError(f"{self.name}: {reason(exc)}") from exc
                try:
                    days, records = report.read(page, items)
                    for day in days:
                        other = owners.setdefault(day, run.name)
                        if other != run.name:
                            raise ValueError(
                                f"runs '{other}' and '{run.name}' both cover {day}; "
                                "keep only one of them"
                            )
                except (ValueError, OverflowError, RecursionError) as exc:
                    raise ValueError(f"{unreadable}: {exc}") from exc
                yield from (r for r in records if start <= r.charge_period_start < end)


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


def objects(source: dict[str, object], key: str) -> list[dict[str, object]]:
    value = source.get(key)
    if not isinstance(value, list):
        raise ValueError(f"{key} must be a list")
    items = cast("list[object]", value)
    if not all(isinstance(item, dict) for item in items):
        raise ValueError(f"{key} must hold objects")
    return cast("list[dict[str, object]]", items)


def _not_a_number(value: str) -> object:
    raise ValueError(f"{value} is not a number")


def _read_page(
    path: Path, page_object: str | None, *, last: bool
) -> tuple[dict[str, object], list[dict[str, object]]]:
    """A page and its ``data``, once it says what its place among the pages says."""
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
    if page_object is not None:
        check_object(page, page_object)
    items = objects(page, "data")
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
    return page, items


def check_day(first: datetime, after: datetime) -> None:
    """Refuse a period that is not one whole UTC day."""
    utc = first.astimezone(UTC)
    if utc != utc.replace(hour=0, minute=0, second=0, microsecond=0) or after - first != _DAY:
        raise ValueError(f"the period starting {utc.isoformat()} is not one UTC day")


def utc_time(value: str) -> datetime:
    """An RFC 3339 time, which must be UTC."""
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() != timedelta(0):
        raise ValueError(f"time {value!r} is not in UTC")
    return parsed


def _find_runs(root: Path) -> list[Run]:
    """Every run folder at or below ``root``."""

    def fail(error: OSError) -> None:
        raise error  # ``os.walk`` would otherwise skip what it cannot list.

    runs: list[Run] = []
    # Links are followed, or a run that is only linked would be left out unsaid.
    for current, subdirs, files in os.walk(root, onerror=fail, followlinks=True):
        folder = Path(current)
        subdirs.sort()
        if {_FETCHED_AT, RANGE} & set(files) or any(name.endswith(".json") for name in files):
            runs.append(_read_run(root, folder, sorted(files)))
    if not runs:
        raise ValueError("no run folder (with page-1.json) in the folder")
    return runs


def _read_run(root: Path, folder: Path, files: list[str]) -> Run:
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
    return Run(folder, name, [folder / file for _, file in numbered])
