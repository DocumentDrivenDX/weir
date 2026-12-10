# Contributing

```sh
uv sync --locked
make check   # same as CI: ruff format/check, pyright strict, pytest
make fmt     # fix formatting and autofixable lint
```

- Every connector yields `weir.model.CostRecord`. Add FOCUS columns by their
  FOCUS name when a report needs them; do not add provider-specific fields.
- Money is `Decimal`, never `float`. Charge periods are half-open and
  timezone-aware.
- Connectors read credentials from the environment at run time.
- **This repository is public.** Test fixtures are synthetic. Never commit a
  credential, a `.env` file, a real billing export, or real account,
  subscription, project, workspace or tenant identifiers, not even in a test
  or an example.

Contributions are accepted under the same dual MIT OR Apache-2.0 license as
the project.
