"""Command-line entry point: ``weir``."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from weir import __version__
from weir.providers import registry


def _cmd_providers(_args: argparse.Namespace) -> int:
    providers = registry()
    width = max(len(name) for name in providers)
    for name, provider in sorted(providers.items()):
        print(f"{name:<{width}}  {provider.source}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="weir",
        description="Consumption cost management across usage-billed providers.",
    )
    parser.add_argument("--version", action="version", version=f"weir {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    providers = sub.add_parser("providers", help="list the billing sources Weir can read")
    providers.set_defaults(func=_cmd_providers)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
