"""The shared embedding-provider fake keeps the provider contract (#2783)."""

from __future__ import annotations

import pytest

from tests.fixtures.embedding_provider import (
    CountingProvider,
    MockEmbeddingProvider,
    UnreachableProvider,
)
from tests.fixtures.embedding_provider_contract import EmbeddingProviderContract


@pytest.mark.small
class TestMockEmbeddingProviderConformance(EmbeddingProviderContract):
    @pytest.fixture
    def provider(self) -> MockEmbeddingProvider:
        return MockEmbeddingProvider(dim=8)


@pytest.mark.small
class TestCountingProviderConformance(EmbeddingProviderContract):
    @pytest.fixture
    def provider(self) -> CountingProvider:
        return CountingProvider(dim=8)


@pytest.mark.small
def test_the_counting_provider_records_requests_and_fails_while_down() -> None:
    provider = CountingProvider(dim=8)
    vectors = provider.embed(["tides", "boats"])
    assert vectors == MockEmbeddingProvider(dim=8).embed(["tides", "boats"])
    provider.down = True
    with pytest.raises(RuntimeError, match="provider down"):
        provider.embed(["lost"])
    provider.down = False
    provider.embed(["ferries"])
    assert (provider.calls, provider.texts) == (3, ["tides", "boats", "ferries"])
    assert provider.requests == [["tides", "boats"], ["lost"], ["ferries"]]


@pytest.mark.small
def test_the_counting_provider_rejects_only_a_request_with_the_marked_text() -> None:
    provider = CountingProvider(dim=8)
    provider.rejects = "bad"
    with pytest.raises(RuntimeError, match="rejected"):
        provider.embed(["fine", "a bad one"])
    provider.embed(["fine"])
    assert provider.texts == ["fine"]


@pytest.mark.small
def test_the_counting_provider_can_return_vectors_wider_than_it_claims() -> None:
    provider = CountingProvider(dim=8)
    provider.wide = True
    assert [len(v) for v in provider.embed(["tides"])] == [provider.dimension + 1]


@pytest.mark.small
def test_the_unreachable_provider_answers_nothing() -> None:
    provider = UnreachableProvider()
    for ask in (
        lambda: provider.dimension,
        lambda: provider.embed(["tides"]),
        lambda: provider.embed_query(["tides"]),
    ):
        with pytest.raises(ConnectionError):
            ask()


@pytest.mark.small
def test_two_instances_give_a_text_the_same_vector() -> None:
    one, two = MockEmbeddingProvider(dim=8), MockEmbeddingProvider(dim=8)
    assert one.embed(["tides"]) == two.embed(["tides"])


@pytest.mark.small
def test_different_texts_get_different_vectors() -> None:
    first, second = MockEmbeddingProvider(dim=8).embed(["tides", "boats"])
    assert first != second


@pytest.mark.small
def test_the_model_name_names_the_dimension_unless_one_is_given() -> None:
    assert MockEmbeddingProvider(dim=8).model_name == "mock-dim-8"
    assert MockEmbeddingProvider(dim=8, model="m").model_name == "m"


@pytest.mark.small
def test_the_context_length_is_the_one_given() -> None:
    assert MockEmbeddingProvider().context_length is None
    assert MockEmbeddingProvider(context_length=512).context_length == 512
