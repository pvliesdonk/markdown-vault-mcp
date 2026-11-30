"""Tests for embedding providers in markdown_vault_mcp.providers."""

from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.providers import (
    FastEmbedProvider,
    OllamaProvider,
    OpenAIProvider,
    VoyageProvider,
    get_embedding_provider,
)


def _make_httpx_mock(
    status_code: int = 200,
    json_body: dict | None = None,
    text: str = "",
) -> tuple[MagicMock, MagicMock]:
    """Return (mock_client, mock_response) with context-manager wiring."""
    mock_response = MagicMock()
    mock_response.status_code = status_code
    mock_response.text = text
    mock_response.json.return_value = json_body or {}

    mock_client = MagicMock()
    mock_client.__enter__ = lambda _: mock_client
    mock_client.__exit__ = MagicMock(return_value=False)
    mock_client.post.return_value = mock_response
    mock_client.get.return_value = mock_response

    return mock_client, mock_response


def _install_fake_openai(
    monkeypatch: pytest.MonkeyPatch,
    *,
    vectors: list[list[float]] | None = None,
    indexed: list[tuple[int | None, list[float]]] | None = None,
    raise_error: bool = False,
) -> dict[str, Any]:
    """Inject a minimal fake ``openai`` module; return a capture dict.

    The capture dict records the constructor's ``api_key`` / ``base_url``
    and a ``create_calls`` list with the kwargs of every
    ``embeddings.create`` invocation. ``indexed`` supplies (index, vector)
    pairs in response order for the input-order-restoration tests; an index
    of ``None`` stands for an item whose ``index`` the endpoint omitted.
    """
    captured: dict[str, Any] = {"create_calls": []}

    class OpenAIError(Exception):
        pass

    class _Item:
        def __init__(self, index: int | None, embedding: list[float]) -> None:
            self.index = index
            self.embedding = embedding

    class _Response:
        def __init__(self, data: list[_Item]) -> None:
            self.data = data

    class _Embeddings:
        def create(self, **kwargs: Any) -> _Response:
            captured["create_calls"].append(kwargs)
            if raise_error:
                raise OpenAIError("upstream boom")
            if indexed is not None:
                return _Response([_Item(i, v) for i, v in indexed])
            vecs = vectors if vectors is not None else [[0.1, 0.2, 0.3]]
            return _Response([_Item(i, v) for i, v in enumerate(vecs)])

    class OpenAI:
        def __init__(
            self,
            api_key: str | None = None,
            base_url: str | None = None,
            timeout: float | None = None,
        ) -> None:
            captured["api_key"] = api_key
            captured["base_url"] = base_url
            captured["timeout"] = timeout
            self.embeddings = _Embeddings()

    mod = types.ModuleType("openai")
    mod.OpenAI = OpenAI  # type: ignore[attr-defined]
    mod.OpenAIError = OpenAIError  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openai", mod)
    return captured


def _config(**embedding_overrides: Any) -> ProjectConfig:
    """Build a minimal ProjectConfig with optional flat embedding overrides.

    Accepts the embeddings-section attribute names; ``provider`` maps to the
    flat ``embedding_provider`` field, the rest keep their names.
    """
    if "provider" in embedding_overrides:
        embedding_overrides["embedding_provider"] = embedding_overrides.pop("provider")
    return ProjectConfig(source_dir=Path("/tmp/vault"), **embedding_overrides)


class TestOllamaProvider:
    def test_embed_uses_openai_compat_endpoint(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1, 0.2, 0.3]])
        provider = OllamaProvider(
            host="http://localhost:11434", model="nomic-embed-text"
        )
        result = provider.embed(["hello"])

        assert captured["base_url"] == "http://localhost:11434/v1"
        assert captured["api_key"] == "ollama"  # placeholder; Ollama ignores it
        (kwargs,) = captured["create_calls"]
        assert kwargs["model"] == "nomic-embed-text"
        assert kwargs["input"] == ["hello"]
        assert result == [[0.1, 0.2, 0.3]]
        assert provider.provider_name == "ollama"
        assert provider.model_name == "nomic-embed-text"

    def test_embed_cpu_only_uses_native_api_with_num_gpu_zero(self) -> None:
        # options.num_gpu has no OpenAI-API equivalent; cpu_only stays on
        # the native /api/embed path.
        mock_client, _ = _make_httpx_mock(json_body={"embeddings": [[1.0, 2.0]]})
        with patch("httpx.Client", return_value=mock_client):
            provider = OllamaProvider(
                host="http://localhost:11434",
                model="nomic-embed-text",
                cpu_only=True,
            )
            provider.embed(["test"])

        call_args = mock_client.post.call_args
        url = call_args[0][0] if call_args[0] else call_args[1]["url"]
        assert url == "http://localhost:11434/api/embed"
        assert call_args[1]["json"].get("options") == {"num_gpu": 0}

    def test_cpu_only_native_error_raises(self) -> None:
        mock_client, _ = _make_httpx_mock(status_code=503, text="Service Unavailable")
        with patch("httpx.Client", return_value=mock_client):
            provider = OllamaProvider(
                host="http://localhost:11434", model="nomic-embed-text", cpu_only=True
            )
            with pytest.raises(RuntimeError, match="503"):
                provider.embed(["hello"])

    def test_compat_api_error_becomes_runtime_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch, raise_error=True)
        provider = OllamaProvider(
            host="http://localhost:11434", model="nomic-embed-text"
        )
        with pytest.raises(RuntimeError, match="embeddings request failed"):
            provider.embed(["hello"])

    def test_dimension_triggers_embed_on_first_access(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch, vectors=[[0.1, 0.2, 0.3, 0.4]])
        provider = OllamaProvider(
            host="http://localhost:11434", model="nomic-embed-text"
        )
        assert provider.dimension == 4

    def test_dimension_cached_after_first_embed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1, 0.2, 0.3]])
        provider = OllamaProvider(
            host="http://localhost:11434", model="nomic-embed-text"
        )
        provider.embed(["prime"])
        _ = provider.dimension
        _ = provider.dimension

        assert len(captured["create_calls"]) == 1

    def test_host_trailing_slash_stripped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch)
        provider = OllamaProvider(host="http://myhost:9999/", model="nomic-embed-text")
        provider.embed(["y"])

        assert captured["base_url"] == "http://myhost:9999/v1"

    def test_custom_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured = _install_fake_openai(monkeypatch, vectors=[[0.3, 0.4]])
        provider = OllamaProvider(
            host="http://localhost:11434", model="my-custom-model"
        )
        provider.embed(["test"])

        (kwargs,) = captured["create_calls"]
        assert kwargs["model"] == "my-custom-model"
        assert provider.model_name == "my-custom-model"

    def test_missing_httpx_raises_import_error(self) -> None:
        import builtins

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "httpx":
                raise ImportError("No module named 'httpx'")
            return real_import(name, *args, **kwargs)

        with (
            patch("builtins.__import__", side_effect=fake_import),
            pytest.raises(ImportError, match="httpx"),
        ):
            OllamaProvider(host="http://localhost:11434", model="nomic-embed-text")

    def test_missing_openai_sdk_raises_import_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "openai", None)  # force ImportError
        with pytest.raises(ImportError, match="markdown-vault-mcp\\[embeddings-api\\]"):
            OllamaProvider(host="http://localhost:11434", model="nomic-embed-text")

    def test_cpu_only_does_not_need_openai_sdk(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The native path is self-sufficient: no compat client is built.
        monkeypatch.setitem(sys.modules, "openai", None)  # force ImportError
        provider = OllamaProvider(
            host="http://localhost:11434", model="nomic-embed-text", cpu_only=True
        )
        assert provider.provider_name == "ollama"


class TestOpenAIProvider:
    def test_init_raises_without_api_key(self) -> None:
        with pytest.raises(RuntimeError, match="non-empty api_key"):
            OpenAIProvider(api_key="")

    def test_embed_passes_key_and_defaults(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1, 0.2]])
        provider = OpenAIProvider(api_key="sk-test-key-123")
        provider.embed(["hello"])

        assert captured["api_key"] == "sk-test-key-123"
        assert captured["base_url"] == "https://api.openai.com/v1"
        (kwargs,) = captured["create_calls"]
        assert kwargs["model"] == "text-embedding-3-small"
        assert kwargs["input"] == ["hello"]
        assert provider.provider_name == "openai"
        assert provider.model_name == "text-embedding-3-small"

    def test_embed_sorts_by_index(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_fake_openai(monkeypatch, indexed=[(1, [9.0, 8.0]), (0, [1.0, 2.0])])
        provider = OpenAIProvider(api_key="sk-test")
        result = provider.embed(["first", "second"])
        assert result == [[1.0, 2.0], [9.0, 8.0]]

    def test_embed_treats_missing_first_index_as_zero(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Gemini's compatibility endpoint omits ``index`` on input 0; the
        # shuffled response checks that the item still sorts first (#2050).
        _install_fake_openai(
            monkeypatch,
            indexed=[(2, [3.0]), (None, [1.0]), (1, [2.0])],
        )
        provider = OpenAIProvider(api_key="sk-test")
        result = provider.embed(["a", "b", "c"])
        assert result == [[1.0], [2.0], [3.0]]

    def test_embed_keeps_response_order_when_no_index(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(
            monkeypatch,
            indexed=[(None, [1.0]), (None, [2.0]), (None, [3.0])],
        )
        provider = OpenAIProvider(api_key="sk-test")
        result = provider.embed(["a", "b", "c"])
        assert result == [[1.0], [2.0], [3.0]]

    @pytest.mark.parametrize(
        "indexed",
        [
            [(None, [1.0]), (1, [2.0]), (None, [3.0])],
            [(1, [2.0]), (None, [1.0]), (0, [9.0])],
            [(0, [1.0]), (1, [2.0]), (1, [3.0])],
        ],
        ids=["two-missing", "missing-and-zero", "duplicate"],
    )
    def test_embed_refuses_ambiguous_indexes(
        self,
        monkeypatch: pytest.MonkeyPatch,
        indexed: list[tuple[int | None, list[float]]],
    ) -> None:
        # Sorting would pair a vector with the wrong input; refuse instead.
        _install_fake_openai(monkeypatch, indexed=indexed)
        provider = OpenAIProvider(api_key="sk-test")
        with pytest.raises(RuntimeError, match="repeats an index"):
            provider.embed(["a", "b", "c"])

    def test_embed_maps_sdk_error_to_runtime_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch, raise_error=True)
        provider = OpenAIProvider(api_key="sk-test")
        with pytest.raises(RuntimeError, match="embeddings request failed"):
            provider.embed(["secret"])

    def test_dimension_caches_after_first_embed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1, 0.2, 0.3]])
        provider = OpenAIProvider(api_key="sk-test")
        provider.embed(["probe"])
        dim1 = provider.dimension
        dim2 = provider.dimension

        assert dim1 == 3
        assert dim2 == 3
        assert len(captured["create_calls"]) == 1

    def test_dimension_triggers_embed_when_uncached(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, vectors=[[0.5, 0.6, 0.7, 0.8]])
        provider = OpenAIProvider(api_key="sk-test")
        dim = provider.dimension

        assert dim == 4
        assert len(captured["create_calls"]) == 1

    def test_custom_base_url_and_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1]])
        provider = OpenAIProvider(
            api_key="sk-test",
            base_url="https://api.siliconflow.cn/v1/",
            model="BAAI/bge-m3",
        )
        provider.embed(["hello"])

        # Trailing slash is stripped before the SDK client is built.
        assert captured["base_url"] == "https://api.siliconflow.cn/v1"
        (kwargs,) = captured["create_calls"]
        assert kwargs["model"] == "BAAI/bge-m3"
        assert provider.model_name == "BAAI/bge-m3"

    def test_missing_openai_sdk_raises_import_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "openai", None)  # force ImportError
        with pytest.raises(ImportError, match="markdown-vault-mcp\\[embeddings-api\\]"):
            OpenAIProvider(api_key="sk-test")


class TestEmbedTimeout:
    """The configurable timeout threads through every provider HTTP call."""

    def test_openai_provider_threads_timeout_to_sdk_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1, 0.2, 0.3]])
        OpenAIProvider(api_key="sk-test", timeout=120.0)
        assert captured["timeout"] == 120.0

    def test_openai_provider_default_timeout_is_30(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1, 0.2, 0.3]])
        OpenAIProvider(api_key="sk-test")
        assert captured["timeout"] == 30.0

    def test_voyage_provider_threads_timeout_to_sdk_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1, 0.2, 0.3]])
        VoyageProvider(api_key="pa-test", timeout=120.0)
        assert captured["timeout"] == 120.0

    def test_ollama_compat_threads_timeout_to_sdk_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1, 0.2, 0.3]])
        OllamaProvider(host="http://localhost:11434", model="nomic", timeout=90.0)
        assert captured["timeout"] == 90.0

    def test_ollama_cpu_only_native_post_uses_timeout(self) -> None:
        mock_client, _ = _make_httpx_mock(json_body={"embeddings": [[1.0, 2.0]]})
        with patch("httpx.Client", return_value=mock_client):
            provider = OllamaProvider(
                host="http://localhost:11434",
                model="nomic-embed-text",
                cpu_only=True,
                timeout=45.0,
            )
            provider.embed(["test"])
        assert mock_client.post.call_args[1]["timeout"] == 45.0

    def test_get_embedding_provider_threads_config_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1, 0.2, 0.3]])
        cfg = _config(provider="ollama", embed_timeout_s=77.0)
        get_embedding_provider(cfg)
        assert captured["timeout"] == 77.0


class TestVoyageProvider:
    def test_init_raises_without_api_key(self) -> None:
        with pytest.raises(RuntimeError, match="VOYAGE_API_KEY"):
            VoyageProvider(api_key="")

    def test_embed_pins_voyage_base_url_and_default_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1, 0.2]])
        provider = VoyageProvider(api_key="pa-test-key-123")
        result = provider.embed(["hello"])

        assert captured["api_key"] == "pa-test-key-123"
        assert captured["base_url"] == "https://api.voyageai.com/v1"
        (kwargs,) = captured["create_calls"]
        assert kwargs["model"] == "voyage-4"
        assert kwargs["input"] == ["hello"]
        assert result == [[0.1, 0.2]]
        assert provider.provider_name == "voyage"
        assert provider.model_name == "voyage-4"

    def test_embed_sends_no_params_voyage_rejects(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Only ``model``, ``input`` and ``input_type`` reach Voyage.

        Voyage answers ``dimensions`` and ``user`` with HTTP 400 and rejects
        ``encoding_format="float"`` outright, so the request must carry neither
        — ``encoding_format`` is left to the SDK, whose base64 default Voyage
        accepts. ``input_type`` travels as the SDK's ``extra_body`` kwarg,
        which the client merges into the JSON body, so pinning the kwarg set
        here pins the request body.
        """
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1]])
        VoyageProvider(api_key="pa-test").embed(["hello"])

        (kwargs,) = captured["create_calls"]
        assert set(kwargs) == {"model", "input", "extra_body"}
        assert set(kwargs["extra_body"]) == {"input_type"}

    def test_embed_sends_document_input_type(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The indexing door sends ``input_type: document``."""
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1]])
        VoyageProvider(api_key="pa-test").embed(["a note"])

        (kwargs,) = captured["create_calls"]
        assert kwargs["extra_body"] == {"input_type": "document"}

    def test_embed_query_sends_query_input_type(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The search door sends ``input_type: query``."""
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1]])
        result = VoyageProvider(api_key="pa-test").embed_query(["a question"])

        (kwargs,) = captured["create_calls"]
        assert kwargs["input"] == ["a question"]
        assert kwargs["extra_body"] == {"input_type": "query"}
        assert result == [[0.1]]

    def test_embed_query_maps_sdk_error_to_runtime_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The query door maps transport failures exactly as ``embed`` does."""
        _install_fake_openai(monkeypatch, raise_error=True)
        provider = VoyageProvider(api_key="pa-test")
        with pytest.raises(RuntimeError, match="VoyageProvider embeddings request"):
            provider.embed_query(["hello"])

    def test_embed_query_fills_the_shared_dimension_cache(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A query-first provider caches the dimension, sparing a paid probe."""
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1] * 1024])
        provider = VoyageProvider(api_key="pa-test")

        provider.embed_query(["hello"])
        assert provider.dimension == 1024
        assert len(captured["create_calls"]) == 1

    def test_provider_variant_marks_the_typed_embedding_space(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Voyage reports a variant, so pre-#1135 untyped sidecars re-embed."""
        _install_fake_openai(monkeypatch)
        assert VoyageProvider(api_key="pa-test").provider_variant == "input_type"

    def test_custom_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1]])
        provider = VoyageProvider(api_key="pa-test", model="voyage-4-large")
        provider.embed(["hello"])

        (kwargs,) = captured["create_calls"]
        assert kwargs["model"] == "voyage-4-large"
        assert provider.model_name == "voyage-4-large"

    def test_blank_model_falls_back_to_default(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch)
        assert VoyageProvider(api_key="pa-test", model="").model_name == "voyage-4"

    def test_embed_maps_sdk_error_to_runtime_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch, raise_error=True)
        provider = VoyageProvider(api_key="pa-test")
        with pytest.raises(RuntimeError, match="VoyageProvider embeddings request"):
            provider.embed(["hello"])

    def test_dimension_triggers_embed_then_caches(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1] * 1024])
        provider = VoyageProvider(api_key="pa-test")

        assert provider.dimension == 1024
        assert provider.dimension == 1024
        assert len(captured["create_calls"]) == 1

    def test_dimension_raises_on_empty_embeddings(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch, indexed=[])
        provider = VoyageProvider(api_key="pa-test")
        with pytest.raises(RuntimeError, match="cannot determine dimension"):
            _ = provider.dimension

    def test_missing_openai_sdk_raises_import_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "openai", None)  # force ImportError
        with pytest.raises(ImportError, match="markdown-vault-mcp\\[embeddings-api\\]"):
            VoyageProvider(api_key="pa-test")


class TestFastEmbedProvider:
    def test_embed_uses_fastembed_model_and_cache(self) -> None:
        vec = MagicMock()
        vec.tolist.return_value = [0.1, 0.2, 0.3]
        model_instance = MagicMock()
        model_instance.embed.return_value = [vec]
        module = MagicMock()
        module.TextEmbedding.return_value = model_instance

        with patch.dict("sys.modules", {"fastembed": module}):
            provider = FastEmbedProvider(
                model_name="nomic-ai/nomic-embed-text-v1.5",
                cache_dir="/tmp/fastembed-cache",
            )
            result = provider.embed(["hello"])

        module.TextEmbedding.assert_called_once_with(
            model_name="nomic-ai/nomic-embed-text-v1.5",
            cache_dir="/tmp/fastembed-cache",
        )
        model_instance.embed.assert_called_once_with(["hello"], batch_size=32)
        assert result == [[0.1, 0.2, 0.3]]
        assert provider.dimension == 3
        assert provider.provider_name == "fastembed"
        assert provider.model_name == "nomic-ai/nomic-embed-text-v1.5"

    def test_missing_fastembed_raises(self) -> None:
        import builtins

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "fastembed":
                raise ImportError("No module named 'fastembed'")
            return real_import(name, *args, **kwargs)

        with (
            patch("builtins.__import__", side_effect=fake_import),
            pytest.raises(ImportError, match="FastEmbedProvider requires") as error,
        ):
            FastEmbedProvider()
        assert "pip install 'markdown-vault-mcp[embeddings]'" in str(error.value)
        assert (
            "FastEmbed requires onnxruntime, which has no Python 3.15 build yet; "
            "on Python 3.15, use a Python 3.14 environment." in str(error.value)
        )

    def test_dimension_raises_on_empty_embeddings(self) -> None:
        model_instance = MagicMock()
        model_instance.embed.return_value = []
        module = MagicMock()
        module.TextEmbedding.return_value = model_instance

        with patch.dict("sys.modules", {"fastembed": module}):
            provider = FastEmbedProvider()
            with pytest.raises(RuntimeError, match="cannot determine dimension"):
                _ = provider.dimension


class TestGetEmbeddingProvider:
    def _ollama_mock_client(self, reachable: bool = True) -> MagicMock:
        mock_client = MagicMock()
        mock_client.__enter__ = lambda _: mock_client
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_response = MagicMock()
        mock_response.status_code = 200 if reachable else 503
        mock_client.get.return_value = mock_response
        return mock_client

    def test_explicit_openai_returns_openai_provider(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch)
        cfg = _config(
            provider="openai",
            openai_api_key="sk-test",
            openai_base_url="https://api.siliconflow.cn/v1",
            openai_embedding_model="BAAI/bge-m3",
        )
        provider = get_embedding_provider(cfg)
        assert isinstance(provider, OpenAIProvider)
        assert provider.model_name == "BAAI/bge-m3"

    def test_explicit_voyage_returns_voyage_provider(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch)
        cfg = _config(
            provider="voyage",
            voyage_api_key="pa-test",
            voyage_model="voyage-4-lite",
        )
        provider = get_embedding_provider(cfg)
        assert isinstance(provider, VoyageProvider)
        assert provider.model_name == "voyage-4-lite"

    def test_explicit_voyage_without_key_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A missing VOYAGE_API_KEY fails fast instead of embedding anonymously."""
        _install_fake_openai(monkeypatch)
        with pytest.raises(RuntimeError, match="VOYAGE_API_KEY"):
            get_embedding_provider(_config(provider="voyage"))

    def test_voyage_key_alone_does_not_autodetect(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Voyage is opt-in: a stray VOYAGE_API_KEY never takes over the index."""
        _install_fake_openai(monkeypatch)
        cfg = _config(voyage_api_key="pa-test")
        probe_client = self._ollama_mock_client(reachable=True)
        with patch("httpx.Client", return_value=probe_client):
            provider = get_embedding_provider(cfg)
        assert isinstance(provider, OllamaProvider)

    def test_explicit_ollama_returns_ollama_provider(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch)
        cfg = _config(provider="ollama")
        provider = get_embedding_provider(cfg)
        assert isinstance(provider, OllamaProvider)

    def test_explicit_fastembed_returns_fastembed_provider(self) -> None:
        cfg = _config(provider="fastembed")
        module = MagicMock()
        module.TextEmbedding.return_value = MagicMock(embed=lambda *_: [])
        with patch.dict("sys.modules", {"fastembed": module}):
            provider = get_embedding_provider(cfg)
        assert isinstance(provider, FastEmbedProvider)

    def test_explicit_unknown_raises_configuration_error(self) -> None:
        from markdown_vault_mcp.exceptions import ConfigurationError

        cfg = _config(provider="unknown_value")
        with pytest.raises(
            ConfigurationError,
            match="Valid values: 'openai', 'voyage', 'ollama', 'fastembed'",
        ):
            get_embedding_provider(cfg)

    def test_autodetect_openai_key_present(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch)
        cfg = _config(openai_api_key="sk-autodetect")
        provider = get_embedding_provider(cfg)
        assert isinstance(provider, OpenAIProvider)

    def test_autodetect_ollama_reachable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_fake_openai(monkeypatch)
        cfg = _config()
        probe_client = self._ollama_mock_client(reachable=True)
        with patch("httpx.Client", return_value=probe_client):
            provider = get_embedding_provider(cfg)
        assert isinstance(provider, OllamaProvider)

    def test_autodetect_fastembed_fallback(self) -> None:
        cfg = _config()

        probe_client = MagicMock()
        probe_client.__enter__ = lambda _: probe_client
        probe_client.__exit__ = MagicMock(return_value=False)
        probe_client.get.side_effect = ConnectionError("refused")

        module = MagicMock()
        module.TextEmbedding.return_value = MagicMock(embed=lambda *_: [])

        with (
            patch("httpx.Client", return_value=probe_client),
            patch.dict("sys.modules", {"fastembed": module}),
        ):
            provider = get_embedding_provider(cfg)
        assert isinstance(provider, FastEmbedProvider)

    def test_autodetect_no_providers_raises_runtime_error(self) -> None:
        cfg = _config()

        probe_client = MagicMock()
        probe_client.__enter__ = lambda _: probe_client
        probe_client.__exit__ = MagicMock(return_value=False)
        probe_client.get.side_effect = ConnectionError("refused")

        import builtins

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "fastembed":
                raise ImportError("No module named 'fastembed'")
            return real_import(name, *args, **kwargs)

        with (
            patch("httpx.Client", return_value=probe_client),
            patch("builtins.__import__", side_effect=fake_import),
            pytest.raises(RuntimeError, match="No embedding provider") as error,
        ):
            get_embedding_provider(cfg)
        message = str(error.value)
        assert "embeddings-api" in message
        assert "Ollama, OpenAI or Voyage" in message
        assert (
            "FastEmbed requires onnxruntime, which has no Python 3.15 build yet; "
            "on Python 3.15, use a Python 3.14 environment." in message
        )
        assert "pip install 'markdown-vault-mcp[embeddings]'" in message


def test_embedding_provider_requires_context_length():
    from markdown_vault_mcp.providers import EmbeddingProvider

    assert "context_length" in EmbeddingProvider.__abstractmethods__


class TestAsymmetricEmbeddingSurface:
    """The two embedding doors and the identity token that guards them (#1135)."""

    def test_subclass_implementing_only_embed_stays_instantiable(self) -> None:
        """``embed_query``/``provider_variant`` are concrete, so the abstract set is unchanged.

        This is the compatibility claim for downstream subclasses: adding the
        query door must not make an existing implementation abstract.
        """
        from markdown_vault_mcp.providers import EmbeddingProvider

        assert "embed_query" not in EmbeddingProvider.__abstractmethods__
        assert "provider_variant" not in EmbeddingProvider.__abstractmethods__

    def test_default_embed_query_delegates_to_embed(self) -> None:
        """A provider with no query/document distinction embeds both sides alike."""
        from markdown_vault_mcp.providers import EmbeddingProvider

        class _Symmetric(EmbeddingProvider):
            def __init__(self) -> None:
                self.calls: list[list[str]] = []

            def embed(self, texts: list[str]) -> list[list[float]]:
                self.calls.append(texts)
                return [[1.0] for _ in texts]

            @property
            def dimension(self) -> int:
                return 1

            @property
            def provider_name(self) -> str:
                return "symmetric"

            @property
            def model_name(self) -> str:
                return "m"

            @property
            def context_length(self) -> int | None:
                return None

        provider = _Symmetric()
        assert provider.embed_query(["q"]) == [[1.0]]
        assert provider.calls == [["q"]]
        assert provider.provider_variant == ""

    @pytest.mark.parametrize("door", ["embed", "embed_query"])
    def test_openai_sends_no_input_type_on_either_door(
        self, monkeypatch: pytest.MonkeyPatch, door: str
    ) -> None:
        """OpenAI answers unknown request fields with HTTP 400, so neither door may add one."""
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1]])
        provider = OpenAIProvider(api_key="sk-test")
        getattr(provider, door)(["hello"])

        (kwargs,) = captured["create_calls"]
        assert set(kwargs) == {"model", "input"}
        assert provider.provider_variant == ""

    @pytest.mark.parametrize("door", ["embed", "embed_query"])
    def test_ollama_sends_no_input_type_on_either_door(
        self, monkeypatch: pytest.MonkeyPatch, door: str
    ) -> None:
        """Ollama's OpenAI-compatible endpoint is equally strict about unknown fields."""
        captured = _install_fake_openai(monkeypatch, vectors=[[0.1]])
        provider = OllamaProvider(host="http://localhost:11434", model="bge-m3:latest")
        getattr(provider, door)(["hello"])

        (kwargs,) = captured["create_calls"]
        assert set(kwargs) == {"model", "input"}
        assert provider.provider_variant == ""


def test_ollama_context_length_parses_api_show(monkeypatch):
    from markdown_vault_mcp.providers import OllamaProvider

    class _Resp:
        status_code = 200

        def json(self):
            return {"model_info": {"bert.context_length": 8192}}

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, json, timeout):  # noqa: ARG002
            return _Resp()

    _install_fake_openai(monkeypatch)
    p = OllamaProvider(host="http://x:11434", model="bge-m3:latest")
    monkeypatch.setattr(p._httpx, "Client", lambda *a, **k: _Client())  # noqa: ARG005
    assert p.context_length == 8192
    monkeypatch.setattr(
        p._httpx,
        "Client",
        lambda *a, **k: (_ for _ in ()).throw(  # noqa: ARG005
            AssertionError("re-queried")
        ),
    )
    assert p.context_length == 8192  # cached, no re-query


@pytest.mark.parametrize("err_kind", ["connect", "timeout"])
def test_ollama_context_length_none_on_network_error(monkeypatch, err_kind):
    """An unreachable/slow Ollama (httpx errors, NOT OSError) returns None."""
    import httpx

    from markdown_vault_mcp.providers import OllamaProvider

    exc = (
        httpx.ConnectError("down")
        if err_kind == "connect"
        else httpx.TimeoutException("slow")
    )

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):  # noqa: ARG002
            raise exc

    _install_fake_openai(monkeypatch)
    p = OllamaProvider(host="http://x:11434", model="bge-m3:latest")
    monkeypatch.setattr(p._httpx, "Client", lambda *a, **k: _Client())  # noqa: ARG005
    assert p.context_length is None


def test_ollama_context_length_none_on_malformed_body(monkeypatch):
    """A 200 with a non-JSON body (JSONDecodeError = ValueError) returns None."""
    from markdown_vault_mcp.providers import OllamaProvider

    class _Resp:
        status_code = 200

        def json(self):
            raise ValueError("not json")

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):  # noqa: ARG002
            return _Resp()

    _install_fake_openai(monkeypatch)
    p = OllamaProvider(host="http://x:11434", model="bge-m3:latest")
    monkeypatch.setattr(p._httpx, "Client", lambda *a, **k: _Client())  # noqa: ARG005
    assert p.context_length is None


def test_ollama_context_length_none_on_non_200(monkeypatch):
    """A non-200 /api/show (e.g. model not pulled) returns None."""
    from markdown_vault_mcp.providers import OllamaProvider

    class _Resp:
        status_code = 404

        def json(self):
            return {}

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):  # noqa: ARG002
            return _Resp()

    _install_fake_openai(monkeypatch)
    p = OllamaProvider(host="http://x:11434", model="bge-m3:latest")
    monkeypatch.setattr(p._httpx, "Client", lambda *a, **k: _Client())  # noqa: ARG005
    assert p.context_length is None


def test_ollama_context_length_none_when_field_absent(monkeypatch):
    """A 200 whose model_info carries no *.context_length key returns None."""
    from markdown_vault_mcp.providers import OllamaProvider

    class _Resp:
        status_code = 200

        def json(self):
            return {"model_info": {"general.architecture": "bert"}}

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):  # noqa: ARG002
            return _Resp()

    _install_fake_openai(monkeypatch)
    p = OllamaProvider(host="http://x:11434", model="bge-m3:latest")
    monkeypatch.setattr(p._httpx, "Client", lambda *a, **k: _Client())  # noqa: ARG005
    assert p.context_length is None


@pytest.mark.parametrize(
    "body",
    [
        ["not", "a", "dict"],  # top-level body is a list
        "a string body",  # top-level body is a string
        {"model_info": ["not", "a", "dict"]},  # model_info is a non-dict
        {"model_info": "a string"},  # model_info is a string
    ],
)
def test_ollama_context_length_none_on_non_dict_body(monkeypatch, body):
    """A non-object body OR a non-object model_info returns None, not an
    uncaught AttributeError from .get()/.items()."""
    from markdown_vault_mcp.providers import OllamaProvider

    class _Resp:
        status_code = 200

        def json(self):
            return body

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):  # noqa: ARG002
            return _Resp()

    _install_fake_openai(monkeypatch)
    p = OllamaProvider(host="http://x:11434", model="bge-m3:latest")
    monkeypatch.setattr(p._httpx, "Client", lambda *a, **k: _Client())  # noqa: ARG005
    assert p.context_length is None


def test_fastembed_context_length_table():
    from markdown_vault_mcp.providers import FastEmbedProvider

    p = FastEmbedProvider.__new__(FastEmbedProvider)
    p._model_name = "nomic-ai/nomic-embed-text-v1.5"
    assert p.context_length == 8192
    p._model_name = "BAAI/bge-small-en-v1.5"
    assert p.context_length == 512
    p._model_name = "some/unknown-model"
    assert p.context_length is None


def test_openai_context_length_table():
    from markdown_vault_mcp.providers import OpenAIProvider

    p = OpenAIProvider.__new__(OpenAIProvider)
    p._model = "text-embedding-3-small"
    assert p.context_length == 8191
    p._model = "unknown-embedding-model"
    assert p.context_length is None


def test_voyage_context_length_table():
    from markdown_vault_mcp.providers import VoyageProvider

    p = VoyageProvider.__new__(VoyageProvider)
    p._model = "voyage-4"
    assert p.context_length == 32000
    p._model = "voyage-law-2"  # the one 16k model in the family
    assert p.context_length == 16000
    p._model = "voyage-99-unreleased"
    assert p.context_length is None
