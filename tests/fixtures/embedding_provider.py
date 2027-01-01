"""The shared embedding-provider fake (#2783).

:class:`MockEmbeddingProvider` stands in for a real provider in every test
that needs embeddings: it runs in-process, with no network and no model
download. ``tests/test_embedding_provider_fake.py`` runs it through
:class:`~tests.fixtures.embedding_provider_contract.EmbeddingProviderContract`,
the behaviour every provider promises. ``tests/conftest.py`` re-exports it, so
``from tests.conftest import MockEmbeddingProvider`` keeps working.
"""

from __future__ import annotations

import hashlib

import numpy as np

from markdown_vault_core.providers import EmbeddingProvider


class MockEmbeddingProvider(EmbeddingProvider):
    """Deterministic provider for testing. Returns hash-based vectors.

    A text always gets the same vector, in any batch and from any instance
    of the same dimension, because the vector is seeded from the text's hash.
    """

    def __init__(
        self,
        dim: int = 32,
        model: str | None = None,
        *,
        context_length: int | None = None,
    ) -> None:
        """Initialise with a fixed vector dimension.

        Args:
            dim: Embedding dimension. Defaults to 32.
            model: The model name; ``None`` names it after the dimension.
            context_length: The token limit the provider reports; ``None``
                reports none, as a provider that cannot tell does.
        """
        self._dim = dim
        self._model = model
        self._context_length = context_length

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return deterministic hash-based vectors for each text.

        Args:
            texts: List of strings to embed.

        Returns:
            List of embedding vectors, one per input text.
        """
        vectors = []
        for text in texts:
            digest = hashlib.md5(text.encode(), usedforsecurity=False).hexdigest()
            seed = int(digest, 16) % 2**31
            rng = np.random.RandomState(seed)
            vec = rng.randn(self._dim).tolist()
            vectors.append(vec)
        return vectors

    @property
    def dimension(self) -> int:
        """Embedding dimension size.

        Returns:
            Integer dimension of each embedding vector.
        """
        return self._dim

    @property
    def provider_name(self) -> str:
        """Stable provider identifier: always ``"mock"``."""
        return "mock"

    @property
    def context_length(self) -> int | None:
        """The token limit given at construction, or ``None``."""
        return self._context_length

    @property
    def model_name(self) -> str:
        """The model name given, or ``mock-dim-<dimension>``."""
        return self._model or f"mock-dim-{self._dim}"


class CountingProvider(MockEmbeddingProvider):
    """A :class:`MockEmbeddingProvider` that records its work and can fail.

    Attributes:
        calls: How many requests it got, failed ones included.
        texts: Every text it embedded, in order.
        requests: The texts of every request, failed ones included.
        down: While true, each request raises ``RuntimeError``.
        rejects: A request holding a text with this in it raises
            ``RuntimeError``; ``None`` rejects nothing.
        wide: While true, each vector is one value longer than
            :attr:`dimension` says.
    """

    def __init__(self, dim: int = 32, model: str | None = None) -> None:
        """Initialise with nothing recorded.

        Args:
            dim: Embedding dimension. Defaults to 32.
            model: The model name; ``None`` names it after the dimension.
        """
        super().__init__(dim, model)
        self.calls = 0
        self.texts: list[str] = []
        self.requests: list[list[str]] = []
        self.down = False
        self.rejects: str | None = None
        self.wide = False

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Record the request and return the vectors of the plain fake.

        Raises:
            RuntimeError: While :attr:`down` is true, or when a text holds
                :attr:`rejects`.
        """
        self.calls += 1
        self.requests.append(list(texts))
        if self.down:
            raise RuntimeError("provider down")
        if self.rejects is not None and any(self.rejects in t for t in texts):
            raise RuntimeError("provider rejected the request")
        self.texts.extend(texts)
        vectors = super().embed(texts)
        return [[*v, 0.5] for v in vectors] if self.wide else vectors


class UnreachableProvider(MockEmbeddingProvider):
    """A provider whose server never answers, not even for its dimension."""

    @property
    def dimension(self) -> int:
        """Raise ``ConnectionError``: the size is asked of the server."""
        raise ConnectionError("provider is down")

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Raise ``ConnectionError`` for any *texts*."""
        raise ConnectionError(f"provider is down: {len(texts)} texts not embedded")
