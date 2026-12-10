# weir — Claude Code Instructions

See README.md for what Weir is and CONTRIBUTING.md for the rules every change
follows.

## Commands

- `uv sync` installs; `uv run weir ...` runs the CLI.
- `make check` must pass before every commit: `ruff format --check`,
  `ruff check`, `pyright` in strict mode, `pytest`. `make fmt` fixes formatting.
- Add dependencies with `uv add` (or `uv add --group dev`) and commit
  `uv.lock`. CI runs `uv sync --locked`.

## Public repository

This repo is public (github.com/DocumentDrivenDX/weir). Before every commit,
check the diff for anything that identifies a real organization's accounts or
spend: tenant, subscription, project, workspace or account IDs, org names,
email addresses, real cost figures, billing exports. Use obviously synthetic
values in tests and examples. If real data is needed to develop a connector,
keep it outside the repo and outside the conversation's committed output.

Deployment-specific configuration (which accounts to read, budgets, where
credentials come from) belongs in the operator's own infrastructure repo,
never here.

## Conventions

- Every connector yields `weir.model.CostRecord`; columns follow FOCUS.
- Money is `Decimal`, never `float`.
- Work on a branch and open a PR against `main`.
