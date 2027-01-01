"""What ``EmbeddingProvider`` promises its callers, as a conformance suite (#2783).

Subclass :class:`EmbeddingProviderContract` in a provider's test module and
provide ``provider``: a ready :class:`EmbeddingProvider`. The cases pin one
vector per text, in order, each of ``dimension`` finite floats, on both the
document and the query side; a text embeds to the same vector alone and in a
batch; and the identity the vector stores record is stable. Vectors are
compared approximately, so a provider whose service rounds differently
between calls can pass.

Only the shared fake runs it today: every real provider needs a network
service or a model download, so none runs offline.
"""

from __future__ import annotations

import math

import pytest

from markdown_vault_core.providers import EmbeddingProvider

TEXTS = ["Apples and pears.", "Boats and harbours.", "Quinces."]


class EmbeddingProviderContract:
    """The behaviour behind ``EmbeddingProvider``; ``isinstance`` alone proves nothing."""

    def test_is_an_embedding_provider(self, provider: EmbeddingProvider) -> None:
        assert isinstance(provider, EmbeddingProvider)

    def test_one_vector_per_text_of_the_dimension(
        self, provider: EmbeddingProvider
    ) -> None:
        vectors = provider.embed(TEXTS)
        assert len(vectors) == len(TEXTS)
        assert {len(v) for v in vectors} == {provider.dimension}
        assert all(math.isfinite(x) for v in vectors for x in v)

    def test_queries_get_one_vector_per_text_of_the_dimension(
        self, provider: EmbeddingProvider
    ) -> None:
        vectors = provider.embed_query(TEXTS)
        assert len(vectors) == len(TEXTS)
        assert {len(v) for v in vectors} == {provider.dimension}

    def test_a_text_embeds_alike_alone_and_in_a_batch(
        self, provider: EmbeddingProvider
    ) -> None:
        batch = provider.embed(TEXTS)
        for text, in_batch in zip(TEXTS, batch, strict=True):
            (alone,) = provider.embed([text])
            assert alone == pytest.approx(in_batch, rel=1e-5, abs=1e-6)

    def test_the_identity_is_stable_text(self, provider: EmbeddingProvider) -> None:
        identity = (
            provider.provider_name,
            provider.model_name,
            provider.provider_variant,
        )
        assert all(isinstance(part, str) for part in identity)
        assert provider.provider_name and provider.model_name
        provider.embed(TEXTS[:1])
        after = (provider.provider_name, provider.model_name, provider.provider_variant)
        assert after == identity

    def test_the_context_length_is_unknown_or_positive(
        self, provider: EmbeddingProvider
    ) -> None:
        length = provider.context_length
        assert length is None or (isinstance(length, int) and length > 0)
