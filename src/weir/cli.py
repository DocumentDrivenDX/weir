"""Command-line entry point: ``weir``."""

from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from pathlib import Path

from weir import __version__
from weir.model import CostRecord
from weir.providers import anthropic, azure, databricks, gcp, openai, registry
from weir.providers.cost_reports import CostReportProvider
from weir.report import CostTotal, totals
from weir.store.connect import StoreError, connect
from weir.store.migrate import migrate


def _cmd_providers(_args: argparse.Namespace) -> int:
    providers = registry()
    width = max(len(name) for name in providers)
    for name, provider in sorted(providers.items()):
        print(f"{name:<{width}}  {provider.source}")
    return 0


def _cmd_db_migrate(_args: argparse.Namespace) -> int:
    try:
        with connect() as conn:
            applied = migrate(conn)
    except StoreError as exc:
        print(f"weir: {exc}", file=sys.stderr)
        return 1
    for migration in applied:
        print(f"applied {migration.label}")
    if not applied:
        print("the store is up to date")
    return 0


def _utc_day(text: str) -> datetime:
    """Parse a ``YYYY-MM-DD`` date as midnight UTC."""
    try:
        day = datetime.strptime(text, "%Y-%m-%d")
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid date {text!r}, expected YYYY-MM-DD") from exc
    return day.replace(tzinfo=UTC)


def _money(amount: Decimal) -> str:
    """An amount exactly as written: never rounded, never a float."""
    return format(amount, "f")


_BUDGET_PATTERN = re.compile(r"[A-Z]{3}=[0-9]+(\.[0-9]+)?", re.ASCII)


def _budget(text: str) -> tuple[str, Decimal]:
    """Parse ``CURRENCY=AMOUNT``, for example ``USD=1000`` or ``EUR=12.50``."""
    if not _BUDGET_PATTERN.fullmatch(text):
        raise argparse.ArgumentTypeError(
            f"invalid budget {text!r}, expected CURRENCY=AMOUNT such as USD=1000 "
            "or EUR=12.50; the currency is three capital letters and the amount "
            "is digits with an optional decimal part"
        )
    currency, amount = text.split("=")
    return currency, Decimal(amount)


def _currency_totals(result: list[CostTotal]) -> dict[tuple[str, str], tuple[Decimal, Decimal]]:
    """Totals per currency and basis, summed exactly."""
    currency_totals: dict[tuple[str, str], tuple[Decimal, Decimal]] = {}
    with localcontext() as ctx:
        ctx.prec = 100
        for total in result:
            key = total.billing_currency, total.basis
            billed, effective = currency_totals.get(key, (Decimal(0), Decimal(0)))
            currency_totals[key] = (
                billed + total.billed_cost,
                effective + total.effective_cost,
            )
    return currency_totals


def _check_budgets(budgets: dict[str, Decimal], result: list[CostTotal]) -> int:
    """Compare the billed and list totals of a currency with the same limit.

    Prints to stderr and returns 3 when any total is strictly over its budget;
    a budget whose currency has no costs is reported as not tested and does not
    change the exit code.
    """
    if not budgets:
        return 0
    amounts = _currency_totals(result)
    exceeded = False
    for currency in sorted(budgets):
        limit = budgets[currency]
        matching = [
            (basis, values[0]) for (code, basis), values in amounts.items() if code == currency
        ]
        if not matching:
            print(
                f"weir: no {currency} costs in this report; the {currency} budget was not tested",
                file=sys.stderr,
            )
            continue
        for basis, actual in matching:
            if actual > limit:
                exceeded = True
                label = "list prices" if basis == "list" else "billed"
                print(
                    f"weir: {currency} {label} {_money(actual)} is over the budget of "
                    f"{_money(limit)}",
                    file=sys.stderr,
                )
    return 3 if exceeded else 0


def _print_table(result: list[CostTotal]) -> None:
    headers = ["DAY", "PROVIDER", "ACCOUNT", "CURRENCY", "BILLED", "EFFECTIVE", "BASIS"]
    rows = [
        [
            total.day.isoformat(),
            total.provider_name,
            total.sub_account_id or "-",
            total.billing_currency,
            _money(total.billed_cost),
            _money(total.effective_cost),
            total.basis,
        ]
        for total in result
    ]
    money_columns = {4, 5}
    widths = [
        max(len(headers[index]), *(len(row[index]) for row in rows))
        for index in range(len(headers))
    ]

    def line(cells: list[str]) -> str:
        parts = [
            cell.rjust(widths[index])
            if index in money_columns
            else cell
            if index == len(cells) - 1
            else cell.ljust(widths[index])
            for index, cell in enumerate(cells)
        ]
        return "  ".join(parts)

    print(line(headers))
    for row in rows:
        print(line(row))

    print()
    currency_totals = _currency_totals(result)
    for currency in sorted(currency_totals):
        (code, basis) = currency
        billed, effective = currency_totals[currency]
        prefix = "TOTAL LIST" if basis == "list" else "TOTAL"
        print(f"{prefix} {code}  {_money(billed)}  {_money(effective)}")


def _print_csv(result: list[CostTotal]) -> None:
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["day", "provider", "account", "currency", "billed", "effective", "basis"])
    for total in result:
        writer.writerow(
            [
                total.day.isoformat(),
                total.provider_name,
                total.sub_account_id or "",
                total.billing_currency,
                _money(total.billed_cost),
                _money(total.effective_cost),
                total.basis,
            ]
        )


_Source = azure.AzureProvider | gcp.GcpProvider | databricks.DatabricksProvider | CostReportProvider


def _sources(args: argparse.Namespace) -> list[_Source]:
    """The connectors that have a folder, from a flag or the environment."""
    known = (
        ("Azure", "--azure-dir", azure.ENV_VAR, args.azure_dir, azure.AzureProvider),
        ("Google Cloud", "--gcp-dir", gcp.ENV_VAR, args.gcp_dir, gcp.GcpProvider),
        (
            "Databricks",
            "--databricks-dir",
            databricks.ENV_VAR,
            args.databricks_dir,
            databricks.DatabricksProvider,
        ),
        (
            "Anthropic",
            "--anthropic-dir",
            anthropic.ENV_VAR,
            args.anthropic_dir,
            anthropic.AnthropicProvider,
        ),
        ("OpenAI", "--openai-dir", openai.ENV_VAR, args.openai_dir, openai.OpenAIProvider),
    )
    sources: list[_Source] = []
    folders: dict[Path, str] = {}
    for label, _, env_var, flag, provider in known:
        directory: str | None = flag or os.environ.get(env_var)
        if not directory:
            continue
        other = folders.setdefault(Path(directory).resolve(), label)
        if other != label:
            raise RuntimeError(f"the {other} and {label} folders are the same; give each its own")
        sources.append(provider(Path(directory)))
    if not sources:
        variables = ", ".join(env_var for _, _, env_var, _, _ in known)
        flags = ", ".join(flag for _, flag, _, _, _ in known)
        raise RuntimeError(f"set one of {variables}, or pass one of {flags}")
    return sources


def _fetch_all(sources: list[_Source], start: datetime, end: datetime) -> Iterator[CostRecord]:
    """The records of every source, refusing a provider that two of them report.

    One provider's charges in two folders would be counted twice, as when one
    folder holds a copy of the other's files.
    """
    owners: dict[str, str] = {}
    has_databricks = has_azure_databricks = False
    for source in sources:
        for record in source.fetch(start, end):
            has_databricks |= record.provider_name == "Databricks" and record.basis == "list"
            has_azure_databricks |= record.service_name == "Azure Databricks"
            owner = owners.setdefault(record.provider_name, source.name)
            if owner != source.name:
                raise ValueError(
                    f"{record.provider_name} charges are in both the {owner} and the "
                    f"{source.name} folder; keep each provider's files in its own folder"
                )
            yield record
    if has_databricks and has_azure_databricks:
        for source in sources:
            if isinstance(source, databricks.DatabricksProvider):
                source.notes.append("Azure's bill may already hold these Azure Databricks costs.")


def _cmd_report(args: argparse.Namespace) -> int:
    start: datetime = args.start
    end: datetime = args.end
    if end <= start:
        args.parser.error("--to must be after --from")

    budgets: dict[str, Decimal] = {}
    for currency, amount in args.budget:
        if currency in budgets:
            args.parser.error(f"--budget given twice for {currency}; give each currency once")
        budgets[currency] = amount

    try:
        # ``totals`` adds each record up as it is read, keeping none of them,
        # and returns only after the last one was read and checked. Nothing is
        # printed before that, so a failed read reports no figures.
        sources = _sources(args)
        result = totals(_fetch_all(sources, start, end))
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"weir: {exc}", file=sys.stderr)
        return 1
    for source in sources:
        for note in source.notes:
            print(f"weir: {note}", file=sys.stderr)

    if not result:
        print(f"No costs found from {start:%Y-%m-%d} to {end:%Y-%m-%d}.", file=sys.stderr)
        if args.format == "csv":
            _print_csv([])
        return _check_budgets(budgets, [])

    if args.format == "csv":
        _print_csv(result)
    else:
        _print_table(result)
    return _check_budgets(budgets, result)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="weir",
        description="Consumption cost management across usage-billed providers.",
    )
    parser.add_argument("--version", action="version", version=f"weir {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    providers = sub.add_parser("providers", help="list the billing sources Weir can read")
    providers.set_defaults(func=_cmd_providers)

    report = sub.add_parser("report", help="total costs by provider, sub-account, day and currency")
    report.add_argument(
        "--from",
        dest="start",
        required=True,
        type=_utc_day,
        metavar="YYYY-MM-DD",
        help="first day included, as midnight UTC",
    )
    report.add_argument(
        "--to",
        dest="end",
        required=True,
        type=_utc_day,
        metavar="YYYY-MM-DD",
        help="first day NOT included, as midnight UTC",
    )
    report.add_argument(
        "--azure-dir",
        default=None,
        metavar="DIR",
        help="directory of Azure FOCUS CSV exports; defaults to WEIR_AZURE_FOCUS_DIR",
    )
    report.add_argument(
        "--gcp-dir",
        default=None,
        metavar="DIR",
        help="directory of Google Cloud FOCUS CSV exports; defaults to WEIR_GCP_FOCUS_DIR",
    )
    report.add_argument(
        "--databricks-dir",
        default=None,
        metavar="DIR",
        help=(
            "directory of saved Databricks usage query runs; defaults to WEIR_DATABRICKS_USAGE_DIR"
        ),
    )
    report.add_argument(
        "--anthropic-dir",
        default=None,
        metavar="DIR",
        help="directory of saved Anthropic cost reports; defaults to WEIR_ANTHROPIC_COST_DIR",
    )
    report.add_argument(
        "--openai-dir",
        default=None,
        metavar="DIR",
        help="directory of saved OpenAI cost reports; defaults to WEIR_OPENAI_COST_DIR",
    )
    report.add_argument(
        "--format",
        choices=("table", "csv"),
        default="table",
        help="output format (default: table)",
    )
    report.add_argument(
        "--budget",
        action="append",
        type=_budget,
        default=[],
        metavar="CURRENCY=AMOUNT",
        help=(
            "exit with code 3 when a billed-cost or list-price total in this "
            "currency is over this amount; repeat for other currencies"
        ),
    )
    report.set_defaults(func=_cmd_report, parser=report)

    db = sub.add_parser("db", help="manage the store named by WEIR_DATABASE_URL")
    db_sub = db.add_subparsers(dest="db_command", required=True)
    db_migrate = db_sub.add_parser("migrate", help="apply the store's pending schema migrations")
    db_migrate.set_defaults(func=_cmd_db_migrate)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
