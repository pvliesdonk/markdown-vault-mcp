"""The typed settings of the embedding and summary backends (#3198).

The library's factories take ``EmbeddingProviderSettings`` and
``SummarizerSettings``; the server fills them from its configuration. What a
factory builds from them is in ``test_providers.py`` and
``test_summarize.py``.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any
from unittest.mock import create_autospec

import pytest

from markdown_vault_core import providers, summarizer
from markdown_vault_core.providers import EmbeddingProvider, EmbeddingProviderSettings
from markdown_vault_core.summarizer import Summarizer, SummarizerSettings
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections._assembly import to_vault_instances
from tests.fixtures.paths import ABSENT_DIR

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.small


@pytest.fixture
def given(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The settings the server hands each factory, by the factory's name."""
    seen: dict[str, Any] = {}

    def recorder(name: str, built: object) -> Callable[[object], object]:
        def factory(settings: object) -> object:
            seen[name] = settings
            return built

        return factory

    for module, name, kind in (
        (providers, "get_embedding_provider", EmbeddingProvider),
        (summarizer, "get_summarizer", Summarizer),
    ):
        built = create_autospec(kind, instance=True)
        monkeypatch.setattr(module, name, recorder(name, built))
    return seen


def _assemble(**overrides: Any) -> None:
    to_vault_instances(
        ProjectConfig(
            source_dir=ABSENT_DIR,
            version_control="none",
            embeddings_path=ABSENT_DIR / "vectors",
            **overrides,
        )
    )


def test_the_server_passes_every_embedding_setting(given: dict[str, Any]) -> None:
    _assemble(
        embedding_provider="voyage",
        ollama_host="http://ollama:1",
        ollama_model="om",
        ollama_cpu_only=True,
        openai_api_key="ok",
        openai_base_url="http://openai:2/v1",
        openai_embedding_model="oem",
        voyage_api_key="vk",
        voyage_model="vm",
        fastembed_model="fm",
        fastembed_cache_dir="/cache",
        embed_timeout_s=7.0,
    )
    settings = given["get_embedding_provider"]
    assert settings == EmbeddingProviderSettings(
        provider="voyage",
        ollama_host="http://ollama:1",
        ollama_model="om",
        ollama_cpu_only=True,
        openai_api_key="ok",
        openai_base_url="http://openai:2/v1",
        openai_model="oem",
        voyage_api_key="vk",
        voyage_model="vm",
        fastembed_model="fm",
        fastembed_cache_dir="/cache",
        timeout=7.0,
    )
    _assert_no_default_left(settings)


def test_the_server_passes_every_summarizer_setting(given: dict[str, Any]) -> None:
    _assemble(
        summarize_provider="openai",
        summarize_openai_api_key="sk",
        summarize_openai_base_url="http://chat:3/v1",
        summarize_openai_model="sm",
        summarize_max_tokens=9,
        summarize_timeout=8.0,
    )
    settings = given["get_summarizer"]
    assert settings == SummarizerSettings(
        provider="openai",
        openai_api_key="sk",
        openai_base_url="http://chat:3/v1",
        openai_model="sm",
        max_tokens=9,
        timeout=8.0,
    )
    _assert_no_default_left(settings)


def _assert_no_default_left(settings: Any) -> None:
    """Fail when a field was added and the test above does not set it."""
    defaults = type(settings)()
    unset = [
        field.name
        for field in dataclasses.fields(settings)
        if getattr(settings, field.name) == getattr(defaults, field.name)
    ]
    assert not unset


def test_the_server_and_the_library_share_their_defaults(
    given: dict[str, Any],
) -> None:
    _assemble(summarize_openai_api_key="sk")
    assert given == {
        "get_embedding_provider": EmbeddingProviderSettings(),
        "get_summarizer": SummarizerSettings(openai_api_key="sk"),
    }


@pytest.mark.parametrize(
    "settings",
    [
        EmbeddingProviderSettings(openai_api_key="hush", voyage_api_key="hush"),
        SummarizerSettings(openai_api_key="hush"),
    ],
    ids=["embedding", "summarizer"],
)
def test_the_repr_leaves_the_keys_out(settings: object) -> None:
    assert "hush" not in repr(settings)
