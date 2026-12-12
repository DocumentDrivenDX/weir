"""Azure connector: reads local FOCUS CSV exports from a Cost Management export directory."""

from __future__ import annotations

import csv
import gzip
import json
import os
import zlib
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import TextIO, cast

from weir.focus import read_focus_csv
from weir.model import CostRecord

ENV_VAR = "WEIR_AZURE_FOCUS_DIR"
"""Environment variable naming the directory that holds FOCUS CSV exports."""

_MANIFEST = "manifest.json"

# The last two are not called until run discovery and overlap checks land.
__all__ = ["ENV_VAR", "AzureProvider", "_iter_part_records", "_read_manifest"]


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


def _load_manifest(path: Path, root: Path) -> dict[str, object]:
    """Parse a manifest as a JSON object, without checking its fields."""
    try:
        parsed: object = json.loads(path.read_text(encoding="utf-8-sig"))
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
    for key in ("submittedTime", "runId", "startDate", "endDate"):
        _text_field(run, f"runInfo.{key}", path, root)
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
        or Path(name).name != name  # a drive letter, where those exist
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
    except (OSError, ValueError, EOFError, csv.Error, zlib.error) as exc:
        raise ValueError(
            f"azure: cannot read part '{_relative(path, root)}': {_reason(exc)}"
        ) from exc
    if rows != expected_rows:
        raise ValueError(
            f"azure: part '{_relative(path, root)}' has {rows} data rows; "
            f"manifest declares {expected_rows}"
        )
