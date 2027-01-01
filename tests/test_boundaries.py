"""Import boundaries: connectors depend on the model and shared readers only."""

import ast
from pathlib import Path

SRC = Path(__file__).parent.parent / "src" / "weir"
CONNECTORS = ["anthropic", "azure", "databricks", "gcp", "openai"]
# The model and the shared readers: every module a connector may import.
SHARED = {
    "weir.model": SRC / "model.py",
    "weir.focus": SRC / "focus.py",
    "weir.providers.cost_reports": SRC / "providers" / "cost_reports.py",
    "weir.providers.exports": SRC / "providers" / "exports.py",
}
DYNAMIC = {"__import__", "import_module"}


def weir_imports(path: Path) -> set[str]:
    """Every weir module a file imports, with `from weir.providers import x` as x.

    Relative and dynamic imports fail outright, so the static set is complete.
    """
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names if a.name.split(".")[0] == "weir"}
            assert "importlib" not in {a.name for a in node.names}, path.name
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"{path.name}: use absolute weir imports"
            names = {a.name for a in node.names}
            assert node.module != "importlib" or "import_module" not in names, path.name
            if node.module == "weir" or node.module == "weir.providers":
                found |= {f"{node.module}.{a.name}" for a in node.names}
            elif node.module and node.module.split(".")[0] == "weir":
                found.add(node.module)
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            assert name not in DYNAMIC, f"{path.name}: dynamic import"
    return found


def test_connector_list_matches_the_registry() -> None:
    from weir.providers import registry

    modules = {type(p).__module__.rsplit(".", 1)[1] for p in registry().values()}
    assert modules == set(CONNECTORS)


def test_connectors_import_only_the_model_and_shared_readers() -> None:
    # The allow-list holds no connector, so no connector imports another.
    for name in CONNECTORS:
        assert weir_imports(SRC / "providers" / f"{name}.py") <= set(SHARED), name


def test_shared_readers_import_only_each_other() -> None:
    # Not weir.cli nor the registry, either of which reaches every connector.
    for module, path in SHARED.items():
        assert weir_imports(path) <= set(SHARED) - {module}, module


def top_level_imports(path: Path) -> set[str]:
    """The first part of every module name a file imports."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module.split(".")[0])
    return found


def test_readers_and_the_model_never_reach_the_store() -> None:
    # ADR-001: connectors and the shared readers never import the store or its driver.
    for path in [*(SRC / "providers").glob("*.py"), *SHARED.values(), SRC / "report.py"]:
        assert "psycopg" not in top_level_imports(path), path.name
        assert not any(m.startswith("weir.store") for m in weir_imports(path)), path.name


def test_the_store_imports_only_the_model_and_itself() -> None:
    for path in (SRC / "store").glob("*.py"):
        for module in weir_imports(path):
            assert module == "weir.model" or module.startswith("weir.store"), (path.name, module)
