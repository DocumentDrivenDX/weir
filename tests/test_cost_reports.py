"""Tests for the Anthropic and OpenAI cost report connectors. All data is invented."""

from __future__ import annotations

import json
import tracemalloc
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from weir.cli import main
from weir.model import CostRecord
from weir.providers.anthropic import AnthropicProvider
from weir.providers.openai import OpenAIProvider

JULY = datetime(2025, 7, 1, tzinfo=UTC)
AUGUST = datetime(2025, 8, 1, tzinfo=UTC)
FETCHED = "2025-08-02T00:00:00Z"


@pytest.fixture(autouse=True)
def _no_folders_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("AZURE_FOCUS", "GCP_FOCUS", "ANTHROPIC_COST", "OPENAI_COST"):
        monkeypatch.delenv(f"WEIR_{name}_DIR", raising=False)


def _claude(amount: object = "150", workspace: str | None = "workspace-a") -> dict[str, object]:
    return {"amount": amount, "currency": "USD", "workspace_id": workspace, "model": None}


def _gpt(value: object = 1.5, project: str | None = "project-a") -> dict[str, object]:
    return {
        "object": "organization.costs.result",
        "amount": {"value": value, "currency": "usd"},
        "project_id": project,
    }


def _claude_bucket(day: int, *results: dict[str, object]) -> dict[str, object]:
    start = JULY + timedelta(days=day - 1)
    return {
        "starting_at": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ending_at": (start + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "results": list(results),
    }


def _gpt_bucket(day: int, *results: dict[str, object]) -> dict[str, object]:
    start = int(JULY.timestamp()) + (day - 1) * 86400
    return {
        "object": "bucket",
        "start_time": start,
        "end_time": start + 86400,
        "results": list(results),
    }


def _page(buckets: list[dict[str, object]], *, more: bool = False) -> dict[str, object]:
    return {
        "object": "page",
        "data": buckets,
        "has_more": more,
        "next_page": "page_next" if more else None,
    }


def _run(folder: Path, *pages: list[dict[str, object]], fetched: str = FETCHED) -> Path:
    """A run folder whose pages hold the given buckets."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "fetched-at.txt").write_text(fetched + "\n", encoding="utf-8")
    for number, buckets in enumerate(pages, start=1):
        page = _page(buckets, more=number < len(pages))
        (folder / f"page-{number}.json").write_text(json.dumps(page), encoding="utf-8")
    return folder


def _three_pages(folder: Path) -> Path:
    return _run(
        folder,
        [_claude_bucket(1, _claude())],
        [_claude_bucket(2)],
        [_claude_bucket(3, _claude())],
    )


def _read(root: Path, start: datetime = JULY, end: datetime = AUGUST) -> list[CostRecord]:
    return list(AnthropicProvider(root).fetch(start, end))


def test_anthropic_amounts_are_cents(tmp_path: Path) -> None:
    long = "12345678901234567890.12345678901234567890"
    _run(tmp_path, [_claude_bucket(1, _claude("123.45"), _claude(long, None))])

    first, second = _read(tmp_path)

    assert (first.billed_cost, first.effective_cost) == (Decimal("1.2345"), Decimal("1.2345"))
    assert str(second.billed_cost) == "123456789012345678.9012345678901234567890"
    assert (first.provider_name, first.sub_account_id, second.sub_account_id) == (
        "Anthropic",
        "workspace-a",
        None,
    )
    assert first.charge_period_start == JULY
    assert first.charge_period_end == JULY + timedelta(days=1)


def test_openai_amounts_are_the_currency_unit_and_never_floats(tmp_path: Path) -> None:
    run = _run(tmp_path, [_gpt_bucket(1, _gpt(2), _gpt(-0.25, None))])
    page = run / "page-1.json"
    # A number a float cannot hold.
    page.write_text(page.read_text().replace("-0.25", "0.10000000000000000000001"))

    first, second = list(OpenAIProvider(tmp_path).fetch(JULY, AUGUST))

    assert first.billed_cost == Decimal(2)
    assert second.billed_cost == Decimal("0.10000000000000000000001")
    assert (first.provider_name, first.sub_account_id, first.billing_currency) == (
        "OpenAI",
        "project-a",
        "USD",
    )


def test_pages_add_up_and_the_window_is_half_open(tmp_path: Path) -> None:
    _three_pages(tmp_path / "run")

    assert len(_read(tmp_path)) == 2
    assert [r.charge_period_start.day for r in _read(tmp_path, JULY, JULY.replace(day=3))] == [1]


@pytest.mark.parametrize(
    ("gone", "message"),
    [
        (1, "none missing"),
        (2, "none missing"),
        (3, "more pages follow this one"),
    ],
)
def test_a_missing_page_is_refused(tmp_path: Path, gone: int, message: str) -> None:
    _three_pages(tmp_path)
    (tmp_path / f"page-{gone}.json").unlink()

    with pytest.raises(ValueError, match=message):
        _read(tmp_path)


def test_a_missing_page_is_refused_after_renumbering(tmp_path: Path) -> None:
    _three_pages(tmp_path)
    (tmp_path / "page-3.json").rename(tmp_path / "page-2.json")

    with pytest.raises(ValueError, match="does not follow"):
        _read(tmp_path)


def test_a_page_saved_twice_is_refused(tmp_path: Path) -> None:
    _three_pages(tmp_path)
    (tmp_path / "page-2.json").write_bytes((tmp_path / "page-1.json").read_bytes())

    with pytest.raises(ValueError, match="does not follow"):
        _read(tmp_path)


def test_a_page_after_the_last_is_refused(tmp_path: Path) -> None:
    _run(tmp_path, [_claude_bucket(1)])
    (tmp_path / "page-2.json").write_text(json.dumps(_page([_claude_bucket(2)])))

    with pytest.raises(ValueError, match="ends a report"):
        _read(tmp_path)


def test_one_day_in_two_runs_is_refused_even_when_empty(tmp_path: Path) -> None:
    _run(tmp_path / "a", [_claude_bucket(1), _claude_bucket(2)])
    _run(tmp_path / "b", [_claude_bucket(2, _claude())])

    with pytest.raises(ValueError, match="runs 'a' and 'b' both cover 2025-07-02"):
        _read(tmp_path, AUGUST, AUGUST.replace(month=9))


def test_adjacent_runs_are_added_and_an_empty_report_is_nothing(tmp_path: Path) -> None:
    _run(tmp_path / "a", [_claude_bucket(1, _claude())])
    _run(tmp_path / "b", [_claude_bucket(2, _claude())])
    _run(tmp_path / "c", [])

    assert len(_read(tmp_path)) == 2


def test_a_day_unfinished_when_fetched_is_refused(tmp_path: Path) -> None:
    _run(tmp_path, [_claude_bucket(1)], fetched="2025-07-01T23:59:59Z")

    with pytest.raises(ValueError, match="2025-07-01 was not over"):
        _read(tmp_path)

    (tmp_path / "fetched-at.txt").write_text("2025-07-02T00:00:00Z")
    assert _read(tmp_path) == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"starting_at": "2025-07-01T01:00:00Z"}, "not one UTC day"),
        ({"ending_at": "2025-07-01T12:00:00Z"}, "not one UTC day"),
        ({"starting_at": "2025-07-01T00:00:00"}, "not in UTC"),
        ({"starting_at": "2025-07-01T02:00:00+02:00"}, "not in UTC"),
        ({"results": None}, "results must be a list"),
        ({"results": [_claude(150)]}, "amount must be a non-empty string"),
        ({"results": [_claude("1e3")]}, "not a decimal number of cents"),
        ({"results": [_claude("NaN")]}, "not a decimal number of cents"),
        ({"results": [_claude() | {"currency": "EUR"}]}, "not USD"),
        ({"results": [{"amount": "1", "currency": "USD"}]}, "missing workspace_id"),
    ],
)
def test_anthropic_refuses(tmp_path: Path, change: dict[str, object], message: str) -> None:
    _run(tmp_path, [_claude_bucket(1) | change])

    with pytest.raises(ValueError, match=f"anthropic: cannot read file 'page-1.json': .*{message}"):
        _read(tmp_path)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('"value": 1.5', '"value": "1.5"', "must be a number"),
        ('"value": 1.5', '"value": true', "must be a number"),
        ('"value": 1.5', '"value": NaN', "NaN is not a number"),
        ('"value": 1.5', '"value": 1e999999999', "out of range"),
        ('"value": 1.5', '"value": 1e-999999999', "out of range"),
        ('"value": 1.5', '"value": 1.5, "value": 2', "repeated key"),
        ('"usd"', '"USD"', "not a lowercase"),
        ('"organization.costs.result"', '"organization.usage.result"', "object must be"),
        ('"object": "page"', '"object": "list"', "object must be"),
        ('"start_time": 1751328000', '"start_time": "1751328000"', "whole number"),
        ('"start_time": 1751328000', '"start_time": 1751331600', "not one UTC day"),
        ('"start_time": 1751328000', '"start_time": 1e30', "whole number"),
        ('"next_page": null', '"next_page": "page_next"', "disagree"),
        ('"has_more": false', '"has_more": 0', "true or false"),
    ],
)
def test_openai_refuses(tmp_path: Path, old: str, new: str, message: str) -> None:
    page = _run(tmp_path, [_gpt_bucket(1, _gpt())]) / "page-1.json"
    before = page.read_text()
    assert old in before
    page.write_text(before.replace(old, new))

    with pytest.raises(ValueError, match=f"openai: cannot read file 'page-1.json': .*{message}"):
        list(OpenAIProvider(tmp_path).fetch(JULY, AUGUST))


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("fetched-at.txt", None, "has no fetched-at.txt"),
        ("fetched-at.txt", "yesterday", "run '.', fetched-at.txt: "),
        ("page-1.json", None, "none missing"),
        ("page-01.json", "{}", "none missing or repeated"),
        ("response.json", "{}", "not named page-<number>.json"),
        ("page-1.json", "[]", "not a JSON object"),
        ("page-1.json", '{"error": {"type": "not_found"}}', "data must be a list"),
    ],
)
def test_bad_run_folders_are_refused(
    tmp_path: Path, name: str, content: str | None, message: str
) -> None:
    _run(tmp_path, [_claude_bucket(1)])
    if content is None:
        (tmp_path / name).unlink()
    else:
        (tmp_path / name).write_text(content)

    with pytest.raises(ValueError, match=message):
        _read(tmp_path)


def test_linked_runs_are_read_and_still_count_once(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    with pytest.raises(ValueError, match="no run folder"):
        _read(root)

    _run(tmp_path / "elsewhere", [_claude_bucket(1, _claude())])
    (root / "a").symlink_to(tmp_path / "elsewhere")
    assert len(_read(root)) == 1

    (root / "b").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(ValueError, match="runs 'a' and 'b' both cover 2025-07-01"):
        _read(root)


def test_requires_a_folder() -> None:
    with pytest.raises(RuntimeError, match="WEIR_OPENAI_COST_DIR"):
        OpenAIProvider().fetch(JULY, AUGUST)


def _report(*args: str) -> int:
    return main(["report", "--from", "2025-07-01", "--to", "2025-08-01", "--format", "csv", *args])


def test_report_shows_both_beside_each_other(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude = _run(tmp_path / "a", [_claude_bucket(1, _claude(), _claude("50"))])
    gpt = _run(tmp_path / "o", [_gpt_bucket(1, _gpt(0.25))])
    monkeypatch.setenv("WEIR_OPENAI_COST_DIR", str(gpt))

    assert _report("--anthropic-dir", str(claude)) == 0
    assert capsys.readouterr().out == (
        "day,provider,account,currency,billed,effective,basis\n"
        "2025-07-01,Anthropic,workspace-a,USD,2.00,2.00,billed\n"
        "2025-07-01,OpenAI,project-a,USD,0.25,0.25,billed\n"
    )


def test_report_refuses_one_folder_for_both(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert _report("--anthropic-dir", str(tmp_path), "--openai-dir", str(tmp_path)) == 1
    assert capsys.readouterr().err == (
        "weir: the Anthropic and OpenAI folders are the same; give each its own\n"
    )


def test_report_failure_on_a_later_page_prints_no_figures(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    _three_pages(tmp_path)
    (tmp_path / "page-3.json").write_text("{")

    assert _report("--anthropic-dir", str(tmp_path)) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("weir: anthropic: cannot read file 'page-3.json': ")
    assert captured.err.count("\n") == 1


SEPTEMBER = datetime(2026, 9, 1, tzinfo=UTC)
REFRESHED = "2026-10-08T00:00:00Z"
RANGE_TEXT = "2026-09-01T00:00:00Z 2026-10-01T00:00:00Z"


def _row(
    day: int, amount: str = "150.000000", workspace: str | None = "workspace-a"
) -> dict[str, object]:
    start = SEPTEMBER + timedelta(days=day - 1)
    return {
        "starting_at": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ending_at": (start + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "group": {"workspace_id": workspace, "model": None, "rbac_group_id": None},
        "cost": {"amount": amount, "currency": "USD", "list_amount": "999.000000"},
    }


def _rows(folder: Path, *pages: list[dict[str, object]], days: str | None = RANGE_TEXT) -> Path:
    """A run folder of the analytics report."""
    folder.mkdir(parents=True, exist_ok=True)
    if days is not None:
        (folder / "range.txt").write_text(days + "\n", encoding="utf-8")
    for number, rows in enumerate(pages, start=1):
        page = _page(rows, more=number < len(pages)) | {"data_refreshed_at": REFRESHED}
        del page["object"]
        (folder / f"page-{number}.json").write_text(json.dumps(page), encoding="utf-8")
    return folder


def _read_rows(root: Path) -> list[CostRecord]:
    return _read(root, SEPTEMBER, SEPTEMBER.replace(month=10))


def test_analytics_rows_are_cents_and_a_day_may_cross_pages(tmp_path: Path) -> None:
    _rows(
        tmp_path,
        [_row(1, "41280.000000"), _row(3)],
        [_row(3, "0.000001", "workspace-b"), _row(5, workspace=None)],
    )

    records = _read_rows(tmp_path)

    assert [r.billed_cost for r in records] == [
        Decimal("412.80"),
        Decimal("1.5"),
        Decimal("0.00000001"),
        Decimal("1.5"),
    ]
    assert [r.charge_period_start.day for r in records] == [1, 3, 3, 5]
    assert [r.sub_account_id for r in records][2:] == ["workspace-b", None]


@pytest.mark.parametrize(
    "pages",
    [
        # Page 1 saved again as page 2: of one day, and of several.
        ([_row(1)], [_row(1)]),
        ([_row(1), _row(2)], [_row(1), _row(2)]),
    ],
)
def test_analytics_page_saved_twice_is_refused(
    tmp_path: Path, pages: tuple[list[dict[str, object]], ...]
) -> None:
    _rows(tmp_path, *pages)

    with pytest.raises(ValueError, match=r"same group|not oldest first"):
        _read_rows(tmp_path)


def test_analytics_missing_pages_are_refused(tmp_path: Path) -> None:
    _rows(tmp_path, [_row(1)], [_row(2)])
    (tmp_path / "page-2.json").unlink()

    with pytest.raises(ValueError, match="more pages follow"):
        _read_rows(tmp_path)


@pytest.mark.parametrize(
    ("days", "message"),
    [
        (None, "has no range.txt"),
        ("2026-09-01T00:00:00Z", "starting_at and ending_at"),
        ("2026-09-01T00:00:00Z 2026-09-01T00:00:00Z", "1 to 31 days"),
        ("2026-09-01T00:00:00Z 2026-10-03T00:00:00Z", "1 to 31 days"),
        ("2026-09-01T06:00:00Z 2026-09-02T00:00:00Z", "midnight"),
        ("2025-12-31T00:00:00Z 2026-01-02T00:00:00Z", "nothing before 2026-01-01"),
        ("2026-10-01T00:00:00Z 2026-10-09T00:00:00Z", "only complete up to"),
        ("2026-09-02T00:00:00Z 2026-10-01T00:00:00Z", "outside the days"),
    ],
)
def test_analytics_range_is_checked(tmp_path: Path, days: str | None, message: str) -> None:
    _rows(tmp_path, [_row(1)], days=days)

    with pytest.raises(ValueError, match=message):
        _read_rows(tmp_path)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (f'"{REFRESHED}"', "null", "data_refreshed_at must be"),
        ('"2026-09-02T00:00:00Z"', '"2026-09-01T01:00:00Z"', "not one UTC day"),
        ('"rbac_group_id": null', '"rbac_group_id": "group-a"', "overlap"),
        ('"workspace_id": "workspace-a", ', "", "missing workspace_id"),
        ('"amount": "150.000000"', '"amount": 150', "amount must be"),
        ('"currency": "USD"', '"currency": "EUR"', "not USD"),
        ('"cost":', '"usage":', "cost must be an object"),
    ],
)
def test_analytics_refuses(tmp_path: Path, old: str, new: str, message: str) -> None:
    page = _rows(tmp_path, [_row(1)]) / "page-1.json"
    before = page.read_text()
    assert old in before
    page.write_text(before.replace(old, new))

    with pytest.raises(ValueError, match=message):
        _read_rows(tmp_path)


def test_analytics_pages_of_two_exports_are_refused(tmp_path: Path) -> None:
    _rows(tmp_path, [_row(1)], [_row(2)])
    page = tmp_path / "page-2.json"
    page.write_text(page.read_text().replace(REFRESHED, "2026-10-09T00:00:00Z"))

    with pytest.raises(ValueError, match="differs between pages"):
        _read_rows(tmp_path)


def test_a_day_in_both_anthropic_reports_is_refused(tmp_path: Path) -> None:
    # No row for any day, yet the analytics run covers all of its range.
    _rows(tmp_path / "new", [], days="2026-09-01T00:00:00Z 2026-09-03T00:00:00Z")
    old = _claude_bucket(1, _claude()) | {
        "starting_at": "2026-09-02T00:00:00Z",
        "ending_at": "2026-09-03T00:00:00Z",
    }
    _run(tmp_path / "old", [old], fetched=REFRESHED)

    with pytest.raises(ValueError, match="runs 'new' and 'old' both cover 2026-09-02"):
        _read_rows(tmp_path)


def test_both_anthropic_reports_add_up_on_different_days(tmp_path: Path) -> None:
    _rows(tmp_path / "new", [_row(2)], days="2026-09-02T00:00:00Z 2026-09-03T00:00:00Z")
    old = _claude_bucket(1, _claude()) | {
        "starting_at": "2026-09-01T00:00:00Z",
        "ending_at": "2026-09-02T00:00:00Z",
    }
    _run(tmp_path / "old", [old], fetched=REFRESHED)

    assert sum(r.billed_cost for r in _read_rows(tmp_path)) == Decimal(3)


def test_memory_does_not_grow_with_the_pages(tmp_path: Path) -> None:
    def peak(pages: int) -> int:
        folder = _run(
            tmp_path / str(pages),
            *[[_claude_bucket(day, *[_claude()] * 100)] for day in range(1, pages + 1)],
            fetched="2030-01-01T00:00:00Z",
        )
        tracemalloc.start()
        try:
            for _ in AnthropicProvider(folder).fetch(JULY, datetime(2029, 1, 1, tzinfo=UTC)):
                pass
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    peak(2)
    small, large = peak(10), peak(200)

    # Kept records would be many megabytes. Less than that can be the
    # interpreter growing its table of path names, whenever it happens to.
    assert large - small < 2_000_000
