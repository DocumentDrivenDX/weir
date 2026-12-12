"""Azure connector: reads local FOCUS CSV exports from a Cost Management export directory."""

from __future__ import annotations

import gzip
import json
import os
import re
import zlib
from collections.abc import Iterable, Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TextIO, cast

from weir.focus import read_focus_csv
from weir.model import CostRecord

ENV_VAR = "WEIR_AZURE_FOCUS_DIR"
"""Environment variable naming the directory that holds FOCUS CSV exports."""

_MANIFEST = "manifest.json"

_SUBMITTED_TIME = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})\.(\d{7})Z", re.ASCII)
_DRIVE = re.compile(r"[A-Za-z]:")


class AzureProvider:
    name = "azure"
    source = f"local FOCUS CSV exports in {ENV_VAR}"

    def __init__(self, export_dir: Path | None = None) -> None:
        self.export_dir = export_dir
        self.notes: list[str] = []
        """What the last ``fetch`` left out without failing, one line each."""

    def fetch(self, start: datetime, end: datetime) -> Iterator[CostRecord]:
        """Yield records whose ``charge_period_start`` falls in ``[start, end)``.

        Containment rather than overlap keeps adjacent windows disjoint: a
        charge starting exactly at ``end`` belongs to the next window only,
        so reading ``[a, b)`` then ``[b, c)`` counts every charge once.

        The directory may hold loose FOCUS CSV files and Cost Management run
        folders at any depth; only the newest run of each export and period is
        read. Two of those sources with charges starting on the same day for
        the same provider and sub-account are an error.

        An error can be raised late, after earlier records have been yielded:
        a part's row count and an overlap are only known once the rows have
        been read. Callers must not use or report figures from a read that has
        not finished.
        """
        directory = self.export_dir
        if directory is None:
            from_env = os.environ.get(ENV_VAR)
            if from_env is None:
                raise RuntimeError(f"azure: set {ENV_VAR} or pass export_dir")
            directory = Path(from_env)
        root = Path(directory)
        run_dirs, strays = _find_run_dirs(root)
        if strays:
            raise ValueError(
                f"azure: '{_relative(strays[0], root)}' is not in a run folder (no {_MANIFEST})"
            )
        # If ``root`` is itself a run, the files in it are parts, not loose exports.
        loose_paths = [] if root in run_dirs else _sorted_exports(root)
        selected = _select_latest_runs(run_dirs, root=root)
        self.notes = []
        return _iter_sources(selected, loose_paths, start, end, root=root, notes=self.notes)


def _is_export(name: str) -> bool:
    return name.endswith((".csv", ".csv.gz"))


def _sorted_exports(directory: Path) -> list[Path]:
    """Every ``*.csv`` and ``*.csv.gz`` file in ``directory``, sorted by name."""
    return sorted(
        (path for path in directory.iterdir() if _is_export(path.name)),
        key=lambda path: path.name,
    )


def _open(path: Path) -> TextIO:
    if path.name.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", newline="")
    return open(path, encoding="utf-8", newline="")


def _relative(path: Path, root: Path) -> str:
    """``path`` as diagnostics show it: relative to the input directory."""
    return path.relative_to(root).as_posix()


def _reason(exc: Exception) -> str:
    """Why a read failed, without the absolute path ``OSError`` puts in its text."""
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    return str(exc)


def _invalid(manifest_path: Path, root: Path, reason: str) -> ValueError:
    return ValueError(f"azure: invalid manifest '{_relative(manifest_path, root)}': {reason}")


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """A JSON object from its pairs, refusing a key that appears twice."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:  # ``json`` would silently keep the last one.
            raise ValueError(f"repeated key {key!r}")
        result[key] = value
    return result


def _load_manifest(path: Path, root: Path) -> dict[str, object]:
    """Parse a manifest as a JSON object, without checking its fields."""
    try:
        text = path.read_text(encoding="utf-8-sig")
        parsed: object = json.loads(text, object_pairs_hook=_unique_keys)
    except (OSError, ValueError, RecursionError) as exc:
        raise _invalid(path, root, _reason(exc)) from exc
    if not isinstance(parsed, dict):
        raise _invalid(path, root, "not a JSON object")
    return cast("dict[str, object]", parsed)


def _field(source: dict[str, object], name: str, path: Path, root: Path) -> object:
    """The value of dotted field ``name``, whose last part is a key of ``source``."""
    key = name.rsplit(".", 1)[-1]
    if key not in source:
        raise _invalid(path, root, f"missing {name}")
    return source[key]


def _object_field(
    source: dict[str, object], name: str, path: Path, root: Path
) -> dict[str, object]:
    value = _field(source, name, path, root)
    if not isinstance(value, dict):
        raise _invalid(path, root, f"{name} must be an object")
    return cast("dict[str, object]", value)


def _text_field(source: dict[str, object], name: str, path: Path, root: Path) -> str:
    value = _field(source, name, path, root)
    if not isinstance(value, str) or not value:
        raise _invalid(path, root, f"{name} must be a non-empty string")
    return value


def _count_field(source: dict[str, object], name: str, path: Path, root: Path) -> int:
    value = _field(source, name, path, root)
    # ``bool`` is a subclass of ``int``, and ``true`` is not a count.
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise _invalid(path, root, f"{name} must be a non-negative integer")
    return value


def _blobs(manifest: dict[str, object], path: Path, root: Path) -> list[tuple[str, int]]:
    """Each listed blob's name and data row count, in manifest order."""
    value = _field(manifest, "blobs", path, root)
    if not isinstance(value, list):
        raise _invalid(path, root, "blobs must be a list")
    blobs: list[tuple[str, int]] = []
    for index, item in enumerate(cast("list[object]", value)):
        if not isinstance(item, dict):
            raise _invalid(path, root, f"blobs[{index}] must be an object")
        blob = cast("dict[str, object]", item)
        blobs.append(
            (
                _text_field(blob, f"blobs[{index}].blobName", path, root),
                _count_field(blob, f"blobs[{index}].dataRowCount", path, root),
            )
        )
    return blobs


def _read_manifest(path: Path, *, root: Path) -> dict[str, object]:
    """Parse the manifest at ``path`` and check everything it declares.

    ``root`` is the input directory, which diagnostics show paths relative to.
    The listed parts themselves are not opened here.
    """
    manifest = _load_manifest(path, root)
    export = _object_field(manifest, "exportConfig", path, root)
    _text_field(export, "exportConfig.resourceId", path, root)
    run = _object_field(manifest, "runInfo", path, root)
    for key in ("submittedTime", "runId"):
        _text_field(run, f"runInfo.{key}", path, root)
    for key in ("startDate", "endDate"):
        value = _text_field(run, f"runInfo.{key}", path, root)
        try:
            datetime.fromisoformat(value)
        except ValueError as exc:
            raise _invalid(path, root, f"runInfo.{key} is not a valid date") from exc
    blob_count = _count_field(manifest, "blobCount", path, root)
    row_count = _count_field(manifest, "dataRowCount", path, root)
    blobs = _blobs(manifest, path, root)
    if blob_count != len(blobs):
        raise ValueError(
            f"azure: manifest '{_relative(path, root)}' declares {blob_count} parts; "
            f"found {len(blobs)}"
        )
    names: set[str] = set()
    for blob_name, _ in blobs:
        name = _part_path(path.parent, blob_name, path, root=root).name
        if name in names:
            raise ValueError(f"azure: duplicate part name '{name}' in '{_relative(path, root)}'")
        names.add(name)
    listed_rows = sum(rows for _, rows in blobs)
    if row_count != listed_rows:
        raise _invalid(path, root, f"dataRowCount is {row_count} but parts declare {listed_rows}")
    return manifest


def _part_path(run_dir: Path, blob_name: str, manifest_path: Path, *, root: Path) -> Path:
    """The local file for ``blob_name``: its last component, inside ``run_dir``.

    ``blob_name`` is a path in the storage container, so its folders mean
    nothing locally. No manifest value is ever joined as a path.
    """
    name = blob_name.rsplit("/", 1)[-1]
    if (
        blob_name.startswith("/")
        or "\\" in blob_name
        or "\0" in blob_name
        or name in ("", ".", "..")
        or _DRIVE.match(blob_name)
        or _DRIVE.match(name)
    ):
        raise _invalid(manifest_path, root, f"unsafe blobName {blob_name!r}")
    return run_dir / name


def _missing_part(path: Path, root: Path) -> ValueError:
    return ValueError(
        f"azure: missing part '{_relative(path, root)}' "
        f"listed by '{_relative(path.parent / _MANIFEST, root)}'"
    )


def _iter_part_records(path: Path, expected_rows: int, *, root: Path) -> Iterator[CostRecord]:
    """Stream the records of one part of a run.

    The part's row count is only known at its end, so a count that differs
    from ``expected_rows`` raises after the last record has been yielded.
    """
    rows = 0
    try:
        with _open(path) as stream:
            for record in read_focus_csv(stream):
                rows += 1
                yield record
    except FileNotFoundError as exc:
        raise _missing_part(path, root) from exc
    except (OSError, ValueError, EOFError, zlib.error) as exc:
        raise ValueError(
            f"azure: cannot read part '{_relative(path, root)}': {_reason(exc)}"
        ) from exc
    if rows != expected_rows:
        raise ValueError(
            f"azure: part '{_relative(path, root)}' has {rows} data rows; "
            f"manifest declares {expected_rows}"
        )


def _find_run_dirs(root: Path) -> tuple[list[Path], list[Path]]:
    """Find every run folder under ``root``, and every CSV that belongs to none.

    A run folder is any directory holding a manifest. The second list is the
    CSV and CSV.GZ files below ``root`` that no run folder contains; files
    directly in ``root`` are loose exports and are in neither list.

    Any symbolic link below ``root`` is an error: a link can bring in the same
    data twice, or point at nothing. ``root`` itself may be a link.
    """

    def fail(error: OSError) -> None:
        raise error  # ``os.walk`` would otherwise skip what it cannot list.

    runs: list[Path] = []
    strays: list[Path] = []
    inside_run: set[Path] = set()
    for current, subdirs, files in os.walk(root, onerror=fail):
        directory = Path(current)
        subdirs.sort()  # walk, and so report, in a stable order
        for name in sorted([*subdirs, *files]):
            if (directory / name).is_symlink():
                raise ValueError(
                    f"azure: '{_relative(directory / name, root)}' is a symbolic link; "
                    "links are not read"
                )
        manifest = directory / _MANIFEST
        if _MANIFEST in subdirs or (_MANIFEST in files and not manifest.is_file()):
            raise _invalid(manifest, root, "not a regular file")
        if _MANIFEST in files:
            runs.append(directory)
        if _MANIFEST in files or (directory != root and directory.parent in inside_run):
            inside_run.add(directory)
        elif directory != root:
            strays.extend(directory / name for name in sorted(files) if _is_export(name))
    return runs, strays


def _parse_submitted_time(value: str) -> tuple[datetime, int]:
    """Split ``YYYY-MM-DDTHH:MM:SS.fffffffZ`` into whole seconds and 100 ns ticks.

    ``datetime`` holds only microseconds, so the seventh digit would be lost.
    """
    match = _SUBMITTED_TIME.fullmatch(value)
    if match is None:
        raise ValueError(f"{value!r} is not a UTC time with seven fractional digits")
    return datetime.fromisoformat(f"{match[1]}+00:00"), int(match[2])


def _submitted_time(manifest: dict[str, object], run_dir: Path, root: Path) -> tuple[datetime, int]:
    run = manifest.get("runInfo")
    if isinstance(run, dict):
        value = cast("dict[str, object]", run).get("submittedTime")
        if isinstance(value, str):
            try:
                return _parse_submitted_time(value)
            except ValueError:
                pass
    raise ValueError(
        f"azure: run '{_relative(run_dir, root)}' has missing or invalid submittedTime"
    )


def _select_latest_runs(run_dirs: Iterable[Path], *, root: Path) -> list[Path]:
    """The most recently submitted run of each export and period.

    Runs compete when their manifests name the same export resource ID and
    their parent folders have the same name. Only the fields needed to choose
    are read here: an older run's other contents do not matter, and a broken
    newest run is not replaced by an older one.
    """
    groups: dict[tuple[str, str], list[tuple[tuple[datetime, int], Path]]] = {}
    for run_dir in run_dirs:
        path = run_dir / _MANIFEST
        manifest = _load_manifest(path, root)
        export = _object_field(manifest, "exportConfig", path, root)
        resource_id = _text_field(export, "exportConfig.resourceId", path, root)
        # Absolute, so the period has a name even when ``root`` is the run.
        period = Path(os.path.abspath(run_dir)).parent.name
        submitted = _submitted_time(manifest, run_dir, root)
        groups.setdefault((resource_id, period), []).append((submitted, run_dir))

    selected: list[Path] = []
    for runs in groups.values():
        latest = max(submitted for submitted, _ in runs)
        newest = sorted(run_dir for submitted, run_dir in runs if submitted == latest)
        if len(newest) > 1:
            raise ValueError(
                f"azure: runs '{_relative(newest[0], root)}' and "
                f"'{_relative(newest[1], root)}' have the same submittedTime"
            )
        selected.append(newest[0])
    return sorted(selected)


def _azure_run_parts(
    run_dir: Path, *, root: Path, manifest: dict[str, object] | None = None
) -> Iterator[Path]:
    """Yield the parts a run's manifest lists, in manifest order.

    Nothing is yielded unless the manifest is valid and every part it lists
    exists and is a different file from the others. ``manifest`` is the
    already validated manifest, if the caller has read it.
    """
    path = run_dir / _MANIFEST
    if manifest is None:
        manifest = _read_manifest(path, root=root)
    parts = [
        _part_path(run_dir, blob_name, path, root=root)
        for blob_name, _ in _blobs(manifest, path, root)
    ]
    files: dict[tuple[int, int], Path] = {}
    for part in parts:
        try:
            status = part.stat()
        except FileNotFoundError as exc:
            raise _missing_part(part, root) from exc
        other = files.setdefault((status.st_dev, status.st_ino), part)
        if other != part:  # hard links, or names the filesystem treats as one
            raise ValueError(
                f"azure: parts '{_relative(other, root)}' and '{_relative(part, root)}' "
                f"listed by '{_relative(path, root)}' are the same file"
            )
    yield from parts


def _unlisted_exports(run_dir: Path, listed: Iterable[Path]) -> list[Path]:
    """The CSV files a run folder holds that are not among its ``listed`` parts.

    Folders below it are searched too, except runs of their own.
    """
    known = set(listed)
    found: list[Path] = []
    for current, subdirs, files in os.walk(run_dir):
        directory = Path(current)
        subdirs[:] = sorted(name for name in subdirs if not (directory / name / _MANIFEST).exists())
        found.extend(
            directory / name
            for name in sorted(files)
            if _is_export(name) and directory / name not in known
        )
    return found


def _unlisted_note(paths: list[Path], root: Path) -> str:
    first = f"'{_relative(paths[0], root)}'"
    if len(paths) == 1:
        return f"azure: ignored 1 CSV file not listed by a manifest: {first}"
    return f"azure: ignored {len(paths)} CSV files not listed by a manifest, the first {first}"


def _record_day_key(record: CostRecord) -> tuple[str, str | None, date]:
    """What two sources may not both report: provider, sub-account and start day."""
    day = record.charge_period_start.astimezone(UTC).date()
    return record.provider_name, record.sub_account_id, day


def _iter_run_records(
    parts: list[tuple[Path, int]], root: Path
) -> Iterator[tuple[Path, CostRecord]]:
    for path, expected_rows in parts:
        for record in _iter_part_records(path, expected_rows, root=root):
            yield path, record


def _iter_loose_records(path: Path, root: Path) -> Iterator[tuple[Path, CostRecord]]:
    try:
        with _open(path) as stream:
            for record in read_focus_csv(stream):
                yield path, record
    except (OSError, ValueError, EOFError, zlib.error) as exc:
        raise ValueError(
            f"azure: cannot read file '{_relative(path, root)}': {_reason(exc)}"
        ) from exc


def _iter_sources(
    run_dirs: Iterable[Path],
    loose_paths: Iterable[Path],
    start: datetime,
    end: datetime,
    *,
    root: Path,
    notes: list[str] | None = None,
) -> Iterator[CostRecord]:
    """Stream every run and loose file, refusing days reported by two of them.

    A run with all its parts is one source, and so is each loose file. Every
    record is checked, including those outside ``[start, end)``. Only the
    overlap keys are kept in memory, not the records. A line about CSV files
    in a run folder that its manifest does not list is added to ``notes``.
    """
    runs: list[list[tuple[Path, int]]] = []
    unlisted: list[Path] = []
    # Every manifest is checked before the first record is yielded.
    for run_dir in run_dirs:
        path = run_dir / _MANIFEST
        manifest = _read_manifest(path, root=root)
        parts = list(_azure_run_parts(run_dir, root=root, manifest=manifest))
        unlisted += _unlisted_exports(run_dir, parts)
        rows = [count for _, count in _blobs(manifest, path, root)]
        runs.append(list(zip(parts, rows, strict=True)))
    if unlisted and notes is not None:
        notes.append(_unlisted_note(unlisted, root))

    sources = [_iter_run_records(parts, root) for parts in runs]
    sources += [_iter_loose_records(path, root) for path in loose_paths]
    # For each key, the source that first had it and the file it was in.
    owners: dict[tuple[str, str | None, date], tuple[int, Path]] = {}
    for source, records in enumerate(sources):
        for path, record in records:
            key = _record_day_key(record)
            owner, first_path = owners.setdefault(key, (source, path))
            if owner != source:
                provider, sub_account, day = key
                raise ValueError(
                    f"azure: overlapping charge days in '{_relative(first_path, root)}' and "
                    f"'{_relative(path, root)}' for {provider} / {sub_account or '-'} on {day}"
                )
            if start <= record.charge_period_start < end:
                yield record
