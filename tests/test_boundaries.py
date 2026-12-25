"""Import boundaries: connectors depend on the model and shared readers only."""

import ast
from pathlib import Path

PROVIDERS = Path(__file__).parent.parent / "src" / "weir" / "providers"
CONNECTORS = ["anthropic", "azure", "databricks", "gcp", "openai"]
HELPERS = ["cost_reports", "exports"]
ALLOWED = {"weir.model", "weir.focus", *(f"weir.providers.{h}" for h in HELPERS)}


def weir_imports(path: Path) -> set[str]:
    """Every weir module a file imports, with `from weir.providers import x` as x."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names if a.name.startswith("weir")}
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("weir"):
            assert node.module
            if node.module == "weir.providers":
                found |= {f"weir.providers.{a.name}" for a in node.names}
            else:
                found.add(node.module)
    return found


def test_connector_list_matches_the_registry() -> None:
    from weir.providers import registry

    modules = {type(p).__module__.rsplit(".", 1)[1] for p in registry().values()}
    assert modules == set(CONNECTORS)


def test_connectors_import_only_the_model_and_shared_readers() -> None:
    for name in CONNECTORS:
        assert weir_imports(PROVIDERS / f"{name}.py") <= ALLOWED, name


def test_no_connector_imports_another() -> None:
    connectors = {f"weir.providers.{c}" for c in CONNECTORS}
    for name in CONNECTORS:
        assert not weir_imports(PROVIDERS / f"{name}.py") & connectors, name


def test_shared_readers_import_no_connector() -> None:
    connectors = {f"weir.providers.{c}" for c in CONNECTORS}
    paths = [PROVIDERS / f"{h}.py" for h in HELPERS]
    paths.append(PROVIDERS.parent / "focus.py")
    for path in paths:
        assert not weir_imports(path) & connectors, path.name
