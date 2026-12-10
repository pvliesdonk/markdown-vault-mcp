"""The shared embedding-provider fake keeps the provider contract (#2783)."""

from __future__ import annotations

import pytest

from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.embedding_provider_contract import EmbeddingProviderContract


class TestMockEmbeddingProviderConformance(EmbeddingProviderContract):
    @pytest.fixture
    def provider(self) -> MockEmbeddingProvider:
        return MockEmbeddingProvider(dim=8)


def test_two_instances_give_a_text_the_same_vector() -> None:
    one, two = MockEmbeddingProvider(dim=8), MockEmbeddingProvider(dim=8)
    assert one.embed(["tides"]) == two.embed(["tides"])


def test_different_texts_get_different_vectors() -> None:
    first, second = MockEmbeddingProvider(dim=8).embed(["tides", "boats"])
    assert first != second


def test_the_model_name_names_the_dimension_unless_one_is_given() -> None:
    assert MockEmbeddingProvider(dim=8).model_name == "mock-dim-8"
    assert MockEmbeddingProvider(dim=8, model="m").model_name == "m"


def test_the_context_length_is_the_one_given() -> None:
    assert MockEmbeddingProvider().context_length is None
    assert MockEmbeddingProvider(context_length=512).context_length == 512
