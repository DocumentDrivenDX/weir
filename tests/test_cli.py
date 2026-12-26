import csv
import hashlib
import json
import subprocess
import sys
import tracemalloc
from importlib import metadata
from pathlib import Path

import pytest

from weir.cli import main
from weir.providers import registry
from weir.providers.databricks import COLUMNS as DATABRICKS_COLUMNS
from weir.providers.gcp import COLUMNS

SAMPLE_DIR = Path(__file__).parent / "data"

# Hand-computed from tests/data/azure_focus_sample.csv for the window
# [2025-07-01, 2025-08-01): the 2025-08-01 row is excluded (--to not included).
# Group Microsoft/sub ...0001/2025-07-01/USD sums billed 12.50+3.25+7.75+1.50
# = 25.00 and effective 10.00+3.00+6.50+1.50 = 21.00; the EUR App Service row
# has no sub-account; the 2025-07-15 credit is -5.00/-5.00. Currency totals:
# EUR 2.00/2.00 and USD (25.00-5.00)/(21.00-5.00) = 20.00/16.00.
EXPECTED_SAMPLE_TABLE = (
    "DAY         PROVIDER   ACCOUNT                               CURRENCY  BILLED  EFFECTIVE  "
    "BASIS\n"
    "2025-07-01  Microsoft  -                                     EUR         2.00       2.00  "
    "billed\n"
    "2025-07-01  Microsoft  00000000-0000-0000-0000-000000000001  USD        25.00      21.00  "
    "billed\n"
    "2025-07-15  Microsoft  00000000-0000-0000-0000-000000000002  USD        -5.00      -5.00  "
    "billed\n"
    "\n"
    "TOTAL EUR  2.00  2.00\n"
    "TOTAL USD  20.00  16.00\n"
)

EXPECTED_SAMPLE_CSV = (
    "day,provider,account,currency,billed,effective,basis\n"
    "2025-07-01,Microsoft,,EUR,2.00,2.00,billed\n"
    "2025-07-01,Microsoft,00000000-0000-0000-0000-000000000001,USD,25.00,21.00,billed\n"
    "2025-07-15,Microsoft,00000000-0000-0000-0000-000000000002,USD,-5.00,-5.00,billed\n"
)


@pytest.fixture(autouse=True)
def _no_folders_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WEIR_AZURE_FOCUS_DIR", raising=False)
    monkeypatch.delenv("WEIR_GCP_FOCUS_DIR", raising=False)
    monkeypatch.delenv("WEIR_DATABRICKS_USAGE_DIR", raising=False)
    monkeypatch.delenv("WEIR_ANTHROPIC_COST_DIR", raising=False)
    monkeypatch.delenv("WEIR_OPENAI_COST_DIR", raising=False)


def write_export(directory: Path, name: str, *rows: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(
        "ChargePeriodStart,ChargePeriodEnd,BillingCurrency,ProviderName,ServiceName,"
        "SubAccountId,BilledCost,EffectiveCost\n" + "\n".join(rows) + "\n",
        encoding="utf-8",
    )
    return directory


def july_row(sub: str, billed: str, effective: str, currency: str = "USD") -> str:
    return (
        f"2025-07-01T00:00:00Z,2025-07-02T00:00:00Z,{currency},Microsoft,svc,{sub},"
        f"{billed},{effective}"
    )


def test_providers_lists_every_registered_source(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["providers"]) == 0
    out = capsys.readouterr().out
    for name in ("azure", "gcp", "databricks", "anthropic", "openai"):
        assert name in out


def test_version_prints_the_installed_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == f"weir {metadata.version('novirhiza-weir')}\n"


def in_process(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    """Exit code, stdout and stderr of ``main(argv)``, as a process would show them."""
    try:
        code = main(argv)
    except SystemExit as exit_info:
        code = exit_info.code if isinstance(exit_info.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


SAMPLE_REPORT = (
    "report",
    "--from",
    "2025-07-01",
    "--to",
    "2025-08-01",
    "--azure-dir",
    str(SAMPLE_DIR),
)


@pytest.mark.parametrize(
    "argv",
    [
        ["providers"],
        [*SAMPLE_REPORT],
        # Over budget: exit 3.
        [*SAMPLE_REPORT, "--budget", "USD=15"],
        # Unknown command: exit 2 and a usage message.
        ["no-such-command"],
    ],
)
def test_python_dash_m_weir_runs_the_same_cli(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "weir", *argv], capture_output=True, text=True, check=False
    )
    assert (result.returncode, result.stdout, result.stderr) == in_process(argv, capsys)


def test_registry_keys_match_provider_names() -> None:
    for key, provider in registry().items():
        assert key == provider.name


def test_databricks_provider_names_its_source() -> None:
    provider = registry()["databricks"]
    assert "system.billing.usage" in provider.source


def write_databricks_run(directory: Path) -> Path:
    run = directory / "run"
    run.mkdir(parents=True)
    row = {
        "row_type": "DATA",
        "day": "2025-07-01",
        "workspace_id": "workspace-test",
        "product": "COMPUTE_TEST",
        "currency": "USD",
        "usage_unit": "DBU",
        "list_price": "0.50",
        "usage_quantity": "2",
        "unpriced_rows": "0",
        "multiple_price_rows": "0",
        "result_rows": "1",
        "first_day": "2025-07-01",
        "end_day": "2025-07-02",
        "run_time_utc": "2025-07-03T12:00:00.000000Z",
    }
    with (run / "result.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(DATABRICKS_COLUMNS)
        writer.writerow([row[column] for column in DATABRICKS_COLUMNS])
    return directory


@pytest.mark.parametrize("output", ["table", "csv"])
def test_databricks_report_warns_list_price_and_budget_basis(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, output: str
) -> None:
    directory = write_databricks_run(tmp_path)
    assert (
        main(
            [
                "report",
                "--from",
                "2025-07-01",
                "--to",
                "2025-07-02",
                "--databricks-dir",
                str(directory),
                "--format",
                output,
                "--budget",
                "USD=0.50",
            ]
        )
        == 3
    )
    captured = capsys.readouterr()
    if output == "table":
        assert (
            "2025-07-01  Databricks  workspace-test  USD         1.00       1.00  list"
            in captured.out
        )
        assert "TOTAL LIST USD  1.00  1.00" in captured.out
    else:
        assert "2025-07-01,Databricks,workspace-test,USD,1.00,1.00,list" in captured.out
    assert captured.err == (
        "weir: Databricks amounts are list prices, never billed costs.\n"
        "weir: USD list prices 1.00 is over the budget of 0.50\n"
    )


def test_billed_and_list_totals_stay_separate_and_note_azure_overlap(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    azure_dir = write_export(
        tmp_path / "azure",
        "usage.csv",
        "2025-07-01T00:00:00Z,2025-07-02T00:00:00Z,USD,Microsoft,Azure Databricks,"
        "workspace-test,5.00,4.00",
    )
    databricks_dir = write_databricks_run(tmp_path / "databricks")
    assert (
        main(
            [
                "report",
                "--from",
                "2025-07-01",
                "--to",
                "2025-07-02",
                "--azure-dir",
                str(azure_dir),
                "--databricks-dir",
                str(databricks_dir),
                "--budget",
                "USD=0.50",
            ]
        )
        == 3
    )
    captured = capsys.readouterr()
    assert "TOTAL USD  5.00  4.00" in captured.out
    assert "TOTAL LIST USD  1.00  1.00" in captured.out
    assert "Azure's bill may already hold these Azure Databricks costs." in captured.err
    assert "weir: USD billed 5.00 is over the budget of 0.50" in captured.err
    assert "weir: USD list prices 1.00 is over the budget of 0.50" in captured.err


def test_report_table_defaults_to_hand_computed_sample_totals(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        main(
            ["report", "--from", "2025-07-01", "--to", "2025-08-01", "--azure-dir", str(SAMPLE_DIR)]
        )
        == 0
    )
    assert capsys.readouterr().out == EXPECTED_SAMPLE_TABLE


def test_report_to_date_is_not_included(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    write_export(
        tmp_path,
        "export.csv",
        july_row("sub-a", "1.00", "1.00"),
        "2025-08-01T00:00:00Z,2025-08-02T00:00:00Z,USD,Microsoft,svc,sub-a,99.00,99.00",
    )
    assert (
        main(["report", "--from", "2025-07-01", "--to", "2025-08-01", "--azure-dir", str(tmp_path)])
        == 0
    )
    out = capsys.readouterr().out
    assert "1.00" in out
    assert "99.00" not in out


def test_report_rejects_missing_or_bad_dates() -> None:
    with pytest.raises(SystemExit) as exited:
        main(["report", "--from", "2025-07-01"])
    assert exited.value.code == 2

    with pytest.raises(SystemExit) as exited:
        main(["report", "--to", "2025-08-01"])
    assert exited.value.code == 2

    with pytest.raises(SystemExit) as exited:
        main(["report", "--from", "01/07/2025", "--to", "2025-08-01"])
    assert exited.value.code == 2


def test_report_rejects_to_not_after_from() -> None:
    with pytest.raises(SystemExit) as equal:
        main(["report", "--from", "2025-08-01", "--to", "2025-08-01"])
    assert equal.value.code == 2

    with pytest.raises(SystemExit) as reversed_window:
        main(["report", "--from", "2025-08-01", "--to", "2025-07-01"])
    assert reversed_window.value.code == 2


def test_report_reads_azure_focus_dir_env_without_flag(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_export(tmp_path, "export.csv", july_row("sub-a", "2.50", "2.00"))
    monkeypatch.setenv("WEIR_AZURE_FOCUS_DIR", str(tmp_path))
    assert main(["report", "--from", "2025-07-01", "--to", "2025-08-01"]) == 0
    out = capsys.readouterr().out
    assert "2.50" in out and "2.00" in out


def test_report_csv_format_has_header_empty_account_and_no_totals(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        main(
            [
                "report",
                "--from",
                "2025-07-01",
                "--to",
                "2025-08-01",
                "--azure-dir",
                str(SAMPLE_DIR),
                "--format",
                "csv",
            ]
        )
        == 0
    )
    assert capsys.readouterr().out == EXPECTED_SAMPLE_CSV


def test_report_prints_amounts_exactly_at_precision_100(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    # The exact sum needs 60 digits, the most two bounded amounts can need:
    # beyond the default decimal precision of 28, inside Weir's 100. A float or
    # a rounded sum would lose the tail.
    write_export(
        tmp_path,
        "export.csv",
        july_row("sub-a", "12345678901234567890.123456789", "0"),
        july_row("sub-a", "1E-40", "0"),
    )
    assert (
        main(["report", "--from", "2025-07-01", "--to", "2025-08-01", "--azure-dir", str(tmp_path)])
        == 0
    )
    out = capsys.readouterr().out
    assert "12345678901234567890.1234567890000000000000000000000000000001" in out
    assert "E-" not in out  # never scientific notation


def test_report_no_records_reports_on_stderr_and_returns_zero(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert (
        main(["report", "--from", "2025-07-01", "--to", "2025-08-01", "--azure-dir", str(tmp_path)])
        == 0
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "No costs found from 2025-07-01 to 2025-08-01.\n"

    assert (
        main(
            [
                "report",
                "--from",
                "2025-07-01",
                "--to",
                "2025-08-01",
                "--azure-dir",
                str(tmp_path),
                "--format",
                "csv",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.out == "day,provider,account,currency,billed,effective,basis\n"
    assert captured.err == "No costs found from 2025-07-01 to 2025-08-01.\n"


def test_report_read_errors_are_one_stderr_line_with_no_stdout(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # RuntimeError: no directory flag and no environment variable.
    monkeypatch.delenv("WEIR_AZURE_FOCUS_DIR", raising=False)
    monkeypatch.delenv("WEIR_GCP_FOCUS_DIR", raising=False)
    assert main(["report", "--from", "2025-07-01", "--to", "2025-08-01"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "weir: set one of WEIR_AZURE_FOCUS_DIR, WEIR_GCP_FOCUS_DIR, WEIR_DATABRICKS_USAGE_DIR, "
        "WEIR_ANTHROPIC_COST_DIR, WEIR_OPENAI_COST_DIR, or pass one of --azure-dir, --gcp-dir, "
        "--databricks-dir, --anthropic-dir, --openai-dir\n"
    )

    # ValueError: a malformed export, collected before anything is printed.
    write_export(tmp_path, "a-good.csv", july_row("sub-a", "1.00", "1.00"))
    bad = tmp_path / "z-bad.csv"
    bad.write_text("ChargePeriodStart,BillingCurrency\n", encoding="utf-8")
    assert (
        main(["report", "--from", "2025-07-01", "--to", "2025-08-01", "--azure-dir", str(tmp_path)])
        == 1
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "weir: azure: cannot read file 'z-bad.csv': missing required column 'ProviderName'\n"
    )

    # OSError: the directory does not exist.
    assert (
        main(
            [
                "report",
                "--from",
                "2025-07-01",
                "--to",
                "2025-08-01",
                "--azure-dir",
                str(tmp_path / "nope"),
            ]
        )
        == 1
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("weir: ")
    assert captured.err.count("\n") == 1


def write_run(run_dir: Path, *parts: tuple[str, ...]) -> None:
    """A synthetic Azure run folder; each part holds the given rows."""
    for index, rows in enumerate(parts):
        write_export(run_dir, f"part{index}.csv", *rows)
    manifest = {
        "blobCount": len(parts),
        "dataRowCount": sum(len(rows) for rows in parts),
        "exportConfig": {"resourceId": "/synthetic/exports/one"},
        "runInfo": {
            "submittedTime": "2025-08-02T00:00:00.0000000Z",
            "runId": "synthetic-run",
            "startDate": "2025-07-01T00:00:00",
            "endDate": "2025-07-31T00:00:00Z",
        },
        "blobs": [
            {"blobName": f"folder/sample/part{index}.csv", "dataRowCount": len(rows)}
            for index, rows in enumerate(parts)
        ],
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def report(directory: Path, output: str) -> int:
    return main(
        [
            "report",
            "--from",
            "2025-07-01",
            "--to",
            "2025-08-01",
            "--azure-dir",
            str(directory),
            "--format",
            output,
        ]
    )


@pytest.mark.parametrize("output", ["table", "csv"])
def test_report_bad_later_part_prints_no_figures(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, output: str
) -> None:
    run = tmp_path / "period" / "run"
    row = july_row("sub-a", "1.00", "1.00")
    write_run(run, (row,), (row,))
    # The second part loses its only row after the manifest was written.
    write_export(run, "part1.csv")

    assert report(tmp_path, output) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "weir: azure: part 'period/run/part1.csv' has 0 data rows; manifest declares 1\n"
    )


@pytest.mark.parametrize("output", ["table", "csv"])
def test_report_overlap_prints_no_figures(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, output: str
) -> None:
    write_export(tmp_path, "a.csv", july_row("sub-a", "1.00", "1.00"))
    write_export(tmp_path, "b.csv", july_row("sub-a", "1.00", "1.00"))

    assert report(tmp_path, output) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "weir: azure: overlapping charge days in 'a.csv' and 'b.csv' "
        "for Microsoft / sub-a on 2025-07-01\n"
    )


def test_report_totals_every_part_of_a_run(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    row = july_row("sub-a", "1.25", "1.00")
    write_run(tmp_path / "period" / "run", (row,), (row,))

    assert report(tmp_path, "csv") == 0
    assert capsys.readouterr().out == (
        "day,provider,account,currency,billed,effective,basis\n2025-07-01,Microsoft,sub-a,USD,2.50,2.00,billed\n"
    )
    assert report(tmp_path, "table") == 0
    assert capsys.readouterr().out.endswith("\nTOTAL USD  2.50  2.00\n")


@pytest.mark.parametrize(
    ("start", "end", "reason"),
    [
        (
            "0001-01-01T00:00:00+01:00",
            "0001-01-02T00:00:00Z",
            "timestamp '0001-01-01T00:00:00+01:00' is outside the supported range",
        ),
        (
            "9999-12-31T00:00:00Z",
            "9999-12-31T23:00:00-01:00",
            "timestamp '9999-12-31T23:00:00-01:00' is outside the supported range",
        ),
        ("2025-07-99T00:00:00Z", "2025-07-02T00:00:00Z", "day is out of range for month"),
    ],
)
def test_report_bad_time_in_a_loose_file_names_the_file(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, start: str, end: str, reason: str
) -> None:
    write_export(tmp_path, "odd.csv", f"{start},{end},USD,Microsoft,svc,sub-a,1.00,1.00")

    assert report(tmp_path, "csv") == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"weir: azure: cannot read file 'odd.csv': line 2: {reason}\n"


def test_report_memory_does_not_grow_with_the_rows(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def peak(rows: int) -> int:
        directory = write_export(
            tmp_path / str(rows), "export.csv", *[july_row("sub-a", "1.00", "1.00")] * rows
        )
        tracemalloc.start()
        try:
            assert report(directory, "csv") == 0
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    peak(10)  # first-use imports and caches
    small, large = peak(1_000), peak(20_000)

    capsys.readouterr()
    assert large - small < 500_000


def test_report_says_when_a_run_holds_unlisted_csvs(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    run = tmp_path / "period" / "run"
    row = july_row("sub-a", "1.00", "1.00")
    write_run(run, (row,))

    assert report(tmp_path, "csv") == 0
    clean = capsys.readouterr()
    assert clean.err == ""

    write_export(run, "extra.csv", row)
    assert report(tmp_path, "csv") == 0
    captured = capsys.readouterr()
    assert captured.out == clean.out
    assert captured.err == (
        "weir: azure: ignored 1 CSV file not listed by a manifest: 'period/run/extra.csv'\n"
    )

    write_export(run / "nested", "export.csv.gz")
    assert report(tmp_path, "table") == 0
    assert capsys.readouterr().err == (
        "weir: azure: ignored 2 CSV files not listed by a manifest, "
        "the first 'period/run/extra.csv'\n"
    )


def test_report_that_fails_gives_only_the_error(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    run = tmp_path / "period" / "run"
    write_run(run, (july_row("sub-a", "1.00", "1.00"),))
    write_export(run, "extra.csv")
    write_export(run, "part0.csv")

    assert report(tmp_path, "csv") == 1
    assert capsys.readouterr().err.count("\n") == 1


def write_gcp_export(directory: Path, provider: str = "Google Cloud") -> Path:
    """A synthetic Google run folder with one row."""
    values = (
        "billing-a",
        provider,
        "svc",
        "2025-07-01T00:00:00.000000Z",
        "2025-07-01T01:00:00.000000Z",
        "0.000000001",
        "0.000000001",
        "USD",
        "project-a",
        "",
    )
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "data-000000000000.csv").write_text(
        ",".join(COLUMNS) + "\n" + ",".join(values) + "\n", encoding="utf-8"
    )
    framed = "".join(f"{len(value.encode())}:{value}" for value in values)
    checksum = int(hashlib.sha256(framed.encode()).hexdigest()[:15], 16)
    manifest = {
        "billing_account_id": "billing-a",
        "first_day": "2025-07-01",
        "end_day": "2025-08-01",
        "row_count": "1",
        "checksum": str(checksum),
    }
    (directory / "manifest-000000000000.json").write_text(
        json.dumps(manifest) + "\n", encoding="utf-8"
    )
    return directory


def report_both(azure_dir: Path, gcp_dir: Path) -> int:
    return main(
        [
            "report",
            "--from",
            "2025-07-01",
            "--to",
            "2025-08-01",
            "--azure-dir",
            str(azure_dir),
            "--gcp-dir",
            str(gcp_dir),
        ]
    )


def test_report_shows_azure_and_gcp_together(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    azure_dir = write_export(tmp_path / "a", "export.csv", july_row("sub-a", "1.00", "1.00"))
    gcp_dir = write_gcp_export(tmp_path / "g")

    assert report_both(azure_dir, gcp_dir) == 0
    out = capsys.readouterr().out
    assert "Google Cloud" in out and "Microsoft" in out
    assert out.endswith("\nTOTAL USD  1.000000001  1.000000001\n")


def test_report_reads_gcp_alone_from_the_environment(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WEIR_GCP_FOCUS_DIR", str(write_gcp_export(tmp_path)))
    assert main(["report", "--from", "2025-07-01", "--to", "2025-08-01"]) == 0
    assert "Google Cloud" in capsys.readouterr().out


@pytest.mark.parametrize("window", [("2025-07-01", "2025-08-01"), ("2024-01-01", "2024-02-01")])
def test_report_refuses_one_folder_for_both_providers_at_the_start(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, window: tuple[str, str]
) -> None:
    directory = write_gcp_export(tmp_path / "exports")
    (tmp_path / "alias").symlink_to(directory)
    args = ["report", "--from", window[0], "--to", window[1]]

    assert main([*args, "--azure-dir", str(directory), "--gcp-dir", str(tmp_path / "alias")]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "weir: the Azure and Google Cloud folders are the same; give each its own\n"
    )


def test_report_one_provider_in_both_folders_counts_nothing(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    azure_dir = write_gcp_export(tmp_path / "a")
    (azure_dir / "manifest-000000000000.json").unlink()
    gcp_dir = write_gcp_export(tmp_path / "g")

    assert report_both(azure_dir, gcp_dir) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "weir: Google Cloud charges are in both the azure and the gcp folder; "
        "keep each provider's files in its own folder\n"
    )


def test_report_gcp_failure_hides_the_azure_figures(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    azure_dir = write_export(tmp_path / "a", "export.csv", july_row("sub-a", "1.00", "1.00"))
    empty = tmp_path / "g"
    empty.mkdir()

    assert report_both(azure_dir, empty) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        captured.err
        == "weir: gcp: no export run (a folder with a manifest*.json) in the export folder\n"
    )


def budget_report(directory: Path, *budgets: str, output: str = "table") -> int:
    flags: list[str] = []
    for budget in budgets:
        flags += ["--budget", budget]
    return main(
        [
            "report",
            "--from",
            "2025-07-01",
            "--to",
            "2025-08-01",
            "--azure-dir",
            str(directory),
            "--format",
            output,
            *flags,
        ]
    )


def test_budget_under_the_limit_exits_zero(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    write_export(tmp_path, "export.csv", july_row("sub-a", "1.00", "1.00"))
    assert budget_report(tmp_path, "USD=1.01") == 0
    assert "over the budget" not in capsys.readouterr().err


def test_budget_exactly_equal_exits_zero(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    write_export(tmp_path, "export.csv", july_row("sub-a", "1.00", "1.00"))
    assert budget_report(tmp_path, "USD=1.00") == 0
    assert "over the budget" not in capsys.readouterr().err


def test_budget_over_exits_three_and_leaves_stdout_unchanged(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    write_export(tmp_path, "export.csv", july_row("sub-a", "1.00", "1.00"))
    argv = ["report", "--from", "2025-07-01", "--to", "2025-08-01", "--azure-dir", str(tmp_path)]
    assert main(argv) == 0
    plain = capsys.readouterr()

    assert main([*argv, "--budget", "USD=0.50"]) == 3
    over = capsys.readouterr()
    assert over.out == plain.out
    assert over.err == "weir: USD billed 1.00 is over the budget of 0.50\n"


def test_budget_two_currencies_reports_only_the_one_over(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    write_export(
        tmp_path,
        "export.csv",
        july_row("sub-a", "1.00", "1.00"),
        july_row("sub-b", "2.00", "2.00", currency="EUR"),
    )
    assert budget_report(tmp_path, "USD=0.50", "EUR=10") == 3
    captured = capsys.readouterr()
    assert captured.err == "weir: USD billed 1.00 is over the budget of 0.50\n"


def test_budget_currency_absent_from_the_report_is_not_tested(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    write_export(tmp_path, "export.csv", july_row("sub-a", "1.00", "1.00"))
    assert budget_report(tmp_path, "EUR=10") == 0
    captured = capsys.readouterr()
    assert captured.err == ("weir: no EUR costs in this report; the EUR budget was not tested\n")


def test_budget_on_an_empty_report_is_not_tested(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert budget_report(tmp_path, "USD=1000") == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "No costs found from 2025-07-01 to 2025-08-01.\n"
        "weir: no USD costs in this report; the USD budget was not tested\n"
    )


@pytest.mark.parametrize(
    "value",
    ["USD", "usd=1", "USD=-1", "USD=1e3", "USD=NaN", "USD= 1"],
)
def test_budget_bad_values_are_a_usage_error(value: str) -> None:
    with pytest.raises(SystemExit) as exited:
        budget_report(Path("."), value)
    assert exited.value.code == 2


def test_budget_same_currency_twice_is_a_usage_error(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exited:
        budget_report(tmp_path, "USD=1", "USD=2")
    assert exited.value.code == 2


def test_budget_with_a_failed_read_stays_one(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    # No directory holds any export: the read fails before any budget is tested.
    assert budget_report(tmp_path / "nope", "USD=1000") == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("weir: ")
    assert captured.err.count("\n") == 1
