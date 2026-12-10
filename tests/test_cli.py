import pytest

from weir.cli import main
from weir.providers import registry


def test_providers_lists_every_registered_source(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["providers"]) == 0
    out = capsys.readouterr().out
    for name in ("azure", "gcp", "databricks", "anthropic", "openai"):
        assert name in out


def test_registry_keys_match_provider_names() -> None:
    for key, provider in registry().items():
        assert key == provider.name


def test_unimplemented_provider_says_what_it_reads() -> None:
    from datetime import UTC, datetime

    provider = registry()["databricks"]
    start = datetime(2026, 12, 1, tzinfo=UTC)
    with pytest.raises(NotImplementedError, match=r"system\.billing\.usage"):
        list(provider.fetch(start, start))
