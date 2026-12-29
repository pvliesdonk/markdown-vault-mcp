"""The summarize settings, the backends, and how the vault wires them.

The model backend is a stub or a fake ``openai`` module, so no network and no
SDK is needed. What a summary covers and what it asks the model is in
``test_managers_summarize.py``.
"""

from __future__ import annotations

import sys
import types
from contextlib import closing
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock, create_autospec

import pytest
from fastmcp import Client

from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections import SummarizeConfig
from markdown_vault_mcp.config_sections._assembly import (
    to_vault_instances,
    to_vault_settings,
)
from markdown_vault_mcp.exceptions import ConfigurationError, IndexUnavailableError
from markdown_vault_mcp.facets.summarize import SummarizeFacet
from markdown_vault_mcp.managers.summarize import SummarizeManager
from markdown_vault_mcp.summarizer import OpenAISummarizer, get_summarizer
from markdown_vault_mcp.types import SummarySkip, SummarySource
from markdown_vault_mcp.vault import Vault, VaultSettings
from tests.conftest import wait_for_mcp_writer_drain
from tests.fixtures.paths import ABSENT_DIR
from tests.fixtures.summarizer import stub_summarizer
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

# ---------------------------------------------------------------------------
# SummarizeConfig
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestSummarizeConfig:
    def test_from_env_reads_bare_key_and_prefixed_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SUMMARIZE_OPENAI_MODEL", "gpt-5")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SUMMARIZE_MAX_NOTES", "7")
        cfg = ProjectConfig.from_env().summarize
        assert cfg.has_provider() is True
        assert cfg.openai_api_key == "sk-test"
        assert cfg.openai_model == "gpt-5"
        assert cfg.max_notes == 7

    def test_defaults_no_key(self) -> None:
        cfg = ProjectConfig.from_env().summarize
        assert cfg.has_provider() is False
        assert cfg.openai_model == "gpt-5-mini"
        assert cfg.openai_base_url is None
        assert cfg.provider is None
        # Sized for reasoning models, whose budget covers internal
        # reasoning tokens as well as the visible summary (#919).
        assert cfg.max_tokens == 8192

    def test_blank_key_is_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "   ")
        cfg = ProjectConfig.from_env().summarize
        assert cfg.openai_api_key is None
        assert cfg.has_provider() is False

    def test_prefixed_key_wins_over_bare(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "sk-bare")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SUMMARIZE_OPENAI_API_KEY", "sk-prefixed")
        cfg = ProjectConfig.from_env().summarize
        assert cfg.openai_api_key == "sk-prefixed"

    def test_prefixed_base_url_alone_enables_keyless(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_SUMMARIZE_OPENAI_BASE_URL",
            "http://localhost:11434/v1/",
        )
        cfg = ProjectConfig.from_env().summarize
        assert cfg.openai_api_key is None
        # __post_init__ strips the trailing slash.
        assert cfg.openai_base_url == "http://localhost:11434/v1"
        assert cfg.has_provider() is True

    def test_bare_base_url_alone_does_not_enable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A bare OPENAI_BASE_URL set purely for embeddings must not
        # surprise-enable the summarize tool.
        monkeypatch.setenv("OPENAI_BASE_URL", "http://proxy.example/v1")
        cfg = ProjectConfig.from_env().summarize
        assert cfg.openai_base_url is None
        assert cfg.has_provider() is False

    def test_bare_base_url_routes_when_key_present(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        monkeypatch.setenv("OPENAI_BASE_URL", "http://proxy.example/v1")
        cfg = ProjectConfig.from_env().summarize
        assert cfg.openai_base_url == "http://proxy.example/v1"

    def test_prefixed_base_url_wins_over_bare(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        monkeypatch.setenv("OPENAI_BASE_URL", "http://bare.example/v1")
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_SUMMARIZE_OPENAI_BASE_URL",
            "http://prefixed.example/v1",
        )
        cfg = ProjectConfig.from_env().summarize
        assert cfg.openai_base_url == "http://prefixed.example/v1"

    def test_blank_base_url_is_unset(self) -> None:
        cfg = SummarizeConfig(openai_base_url="   ")
        assert cfg.openai_base_url is None
        assert cfg.has_provider() is False

    @pytest.mark.parametrize(
        ("field", "bound"),
        [
            ("max_tokens", ">= 1"),
            ("max_notes", ">= 1"),
            ("max_input_chars", ">= 1"),
            ("timeout", "> 0"),
        ],
    )
    def test_validation_rejects_zero(self, field: str, bound: str) -> None:
        with pytest.raises(ValueError, match=f"^{field} must be {bound}, got 0$"):
            SummarizeConfig(**{field: 0})  # type: ignore[arg-type]

    def test_timeout_defaults(self) -> None:
        cfg = SummarizeConfig()
        assert cfg.timeout == 120.0

    def test_from_env_reads_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SUMMARIZE_TIMEOUT", "200")
        cfg = ProjectConfig.from_env().summarize
        assert cfg.timeout == 200.0


# ---------------------------------------------------------------------------
# get_summarizer factory
# ---------------------------------------------------------------------------


def _config_with(summarize: SummarizeConfig) -> ProjectConfig:
    """Build a ProjectConfig whose flat summarize_* fields mirror *summarize*."""
    return ProjectConfig(
        source_dir=ABSENT_DIR,
        version_control="none",
        summarize_provider=summarize.provider,
        summarize_openai_api_key=summarize.openai_api_key,
        summarize_openai_base_url=summarize.openai_base_url,
        summarize_openai_model=summarize.openai_model,
        summarize_max_tokens=summarize.max_tokens,
        summarize_max_notes=summarize.max_notes,
        summarize_max_input_chars=summarize.max_input_chars,
        summarize_timeout=summarize.timeout,
    )


@pytest.mark.small
class TestGetSummarizer:
    def test_no_backend_raises_runtime_error(self) -> None:
        cfg = _config_with(SummarizeConfig())
        with pytest.raises(RuntimeError, match="No summarization backend"):
            get_summarizer(cfg)

    def test_unknown_provider_raises_configuration_error(self) -> None:
        cfg = _config_with(SummarizeConfig(provider="bogus", openai_api_key="k"))
        with pytest.raises(ConfigurationError, match="Unrecognised summarize"):
            get_summarizer(cfg)

    def test_removed_anthropic_provider_raises_migration_error(self) -> None:
        cfg = _config_with(SummarizeConfig(provider="anthropic", openai_api_key="k"))
        with pytest.raises(ConfigurationError, match="was removed"):
            get_summarizer(cfg)

    def test_explicit_openai_without_backend_raises_eagerly(self) -> None:
        # Explicit provider with no key and no base URL must fail at config
        # time, not at request time with a placeholder key.
        cfg = _config_with(SummarizeConfig(provider="openai"))
        with pytest.raises(RuntimeError, match="no backend is configured"):
            get_summarizer(cfg)

    def test_missing_sdk_raises_import_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Force `import openai` to fail regardless of install state.
        monkeypatch.setitem(sys.modules, "openai", None)
        cfg = _config_with(SummarizeConfig(openai_api_key="k"))
        with pytest.raises(ImportError, match="markdown-vault-mcp\\[summarize\\]"):
            get_summarizer(cfg)


# ---------------------------------------------------------------------------
# OpenAISummarizer (against a fake `openai` module)
# ---------------------------------------------------------------------------


def _install_fake_openai(
    monkeypatch: pytest.MonkeyPatch,
    *,
    content: str | None = "SUMMARY",
    refusal: str | None = None,
    finish_reason: str | None = "stop",
    no_choices: bool = False,
    raise_error: str | None = None,
    reject_max_completion_tokens: bool = False,
    reject_reasoning_effort: bool = False,
) -> dict[str, Any]:
    """Inject a minimal fake ``openai`` module; return a capture dict.

    The capture dict records the constructor's ``api_key`` / ``base_url`` and
    a ``calls`` list with the kwargs of every ``chat.completions.create``
    invocation (a list, so the token-parameter retry can assert both calls).
    """
    captured: dict[str, Any] = {"calls": []}

    class OpenAIError(Exception):
        pass

    class BadRequestError(OpenAIError):
        pass

    class APITimeoutError(OpenAIError):
        pass

    class _Message:
        def __init__(self) -> None:
            self.content = content
            self.refusal = refusal

    class _Choice:
        def __init__(self) -> None:
            self.message = _Message()
            self.finish_reason = finish_reason

    class _Response:
        def __init__(self) -> None:
            self.choices = [] if no_choices else [_Choice()]

    class _Completions:
        def create(self, **kwargs: Any) -> _Response:
            captured["calls"].append(kwargs)
            if raise_error == "api":
                raise OpenAIError("upstream boom")
            if raise_error == "timeout":
                raise APITimeoutError("request timed out")
            if raise_error == "bad_request":
                raise BadRequestError("model not found")
            if reject_reasoning_effort and "reasoning_effort" in kwargs:
                raise BadRequestError("Unsupported parameter: 'reasoning_effort'")
            if reject_max_completion_tokens and "max_completion_tokens" in kwargs:
                raise BadRequestError("Unsupported parameter: 'max_completion_tokens'")
            return _Response()

    class _Chat:
        def __init__(self) -> None:
            self.completions = _Completions()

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
            self.chat = _Chat()

    mod = types.ModuleType("openai")
    mod.OpenAI = OpenAI  # type: ignore[attr-defined]
    mod.OpenAIError = OpenAIError  # type: ignore[attr-defined]
    mod.BadRequestError = BadRequestError  # type: ignore[attr-defined]
    mod.APITimeoutError = APITimeoutError  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openai", mod)
    return captured


@pytest.mark.small
class TestOpenAISummarizer:
    def test_summarize_sends_expected_request(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, content="the answer")
        summ = OpenAISummarizer("sk-k", "gpt-5-mini", max_tokens=99)
        out = summ.summarize("SYS", "USR")
        assert out == "the answer"
        assert captured["api_key"] == "sk-k"
        assert captured["base_url"] is None
        (kwargs,) = captured["calls"]
        assert kwargs["model"] == "gpt-5-mini"
        assert kwargs["max_completion_tokens"] == 99
        assert kwargs["reasoning_effort"] == "low"
        assert "temperature" not in kwargs
        assert kwargs["messages"] == [
            {"role": "system", "content": "SYS"},
            {"role": "user", "content": "USR"},
        ]
        assert summ.provider_name == "openai"

    def test_keyless_uses_placeholder_and_threads_base_url(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch)
        summ = OpenAISummarizer(
            None, "llama3.2", base_url="http://localhost:11434/v1", max_tokens=10
        )
        summ.summarize("s", "u")
        assert captured["api_key"] == "ollama"
        assert captured["base_url"] == "http://localhost:11434/v1"

    def test_token_param_fallback_retries_with_max_tokens(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, reject_max_completion_tokens=True)
        summ = OpenAISummarizer("k", "old-model", max_tokens=42)
        assert summ.summarize("s", "u") == "SUMMARY"
        first, second = captured["calls"]
        assert first["max_completion_tokens"] == 42
        assert "max_completion_tokens" not in second
        assert second["max_tokens"] == 42
        # The unrelated adaptive parameter survives the token-param retry.
        assert second["reasoning_effort"] == "low"

    def test_reasoning_effort_fallback_drops_parameter(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, reject_reasoning_effort=True)
        summ = OpenAISummarizer("k", "strict-model", max_tokens=42)
        assert summ.summarize("s", "u") == "SUMMARY"
        first, second = captured["calls"]
        assert first["reasoning_effort"] == "low"
        assert "reasoning_effort" not in second
        assert second["max_completion_tokens"] == 42

    def test_both_adaptive_parameters_fall_back_sequentially(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(
            monkeypatch,
            reject_reasoning_effort=True,
            reject_max_completion_tokens=True,
        )
        summ = OpenAISummarizer("k", "very-strict-model", max_tokens=42)
        assert summ.summarize("s", "u") == "SUMMARY"
        assert len(captured["calls"]) == 3
        final = captured["calls"][-1]
        assert "reasoning_effort" not in final
        assert "max_completion_tokens" not in final
        assert final["max_tokens"] == 42

    def test_unrelated_bad_request_is_not_retried(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, raise_error="bad_request")
        summ = OpenAISummarizer("k", "m", max_tokens=10)
        with pytest.raises(
            RuntimeError, match="OpenAI-compatible summarization failed"
        ):
            summ.summarize("s", "u")
        assert len(captured["calls"]) == 1

    def test_api_error_becomes_runtime_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch, raise_error="api")
        summ = OpenAISummarizer("k", "m", max_tokens=10)
        with pytest.raises(
            RuntimeError, match="OpenAI-compatible summarization failed"
        ):
            summ.summarize("s", "u")

    def test_client_gets_configured_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch, content="ok")
        OpenAISummarizer("k", "m", max_tokens=10, timeout=42.0)
        assert captured["timeout"] == 42.0

    def test_timeout_becomes_actionable_runtime_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A backend timeout must surface as a specific, actionable message
        # (not the generic "failed") so the model/user knows what to do (#937).
        _install_fake_openai(monkeypatch, raise_error="timeout")
        summ = OpenAISummarizer("k", "m", max_tokens=10, timeout=90.0)
        with pytest.raises(
            RuntimeError, match="exceeded the 90s per-request budget"
        ) as exc:
            summ.summarize("s", "u")
        # The model can narrow the request, so it is a change of request (#1608),
        # still a RuntimeError for callers written against the old contract.
        from markdown_vault_mcp.exceptions import InvalidRequestError

        assert isinstance(exc.value, InvalidRequestError)
        assert "MARKDOWN_VAULT_MCP" not in str(exc.value)

    def test_refusal_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_fake_openai(monkeypatch, content=None, refusal="nope")
        summ = OpenAISummarizer("k", "m", max_tokens=10)
        with pytest.raises(RuntimeError, match="was refused: nope"):
            summ.summarize("s", "u")

    def test_empty_content_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_fake_openai(monkeypatch, content=None, finish_reason="stop")
        summ = OpenAISummarizer("k", "m", max_tokens=10)
        with pytest.raises(RuntimeError, match="returned no text"):
            summ.summarize("s", "u")

    def test_empty_content_on_length_hints_at_max_tokens(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Reasoning models can burn the whole budget on internal reasoning;
        # the error must point the operator at the knob to turn (#919).
        _install_fake_openai(monkeypatch, content=None, finish_reason="length")
        summ = OpenAISummarizer("k", "gpt-5-mini", max_tokens=10)
        with pytest.raises(RuntimeError, match="SUMMARIZE_MAX_TOKENS"):
            summ.summarize("s", "u")

    def test_empty_choices_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_fake_openai(monkeypatch, no_choices=True)
        summ = OpenAISummarizer("k", "m", max_tokens=10)
        with pytest.raises(RuntimeError, match="returned no text"):
            summ.summarize("s", "u")

    def test_get_summarizer_auto_detects_on_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch)
        cfg = _config_with(SummarizeConfig(openai_api_key="k"))
        assert isinstance(get_summarizer(cfg), OpenAISummarizer)

    def test_get_summarizer_auto_detects_on_base_url(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch)
        cfg = _config_with(SummarizeConfig(openai_base_url="http://localhost:11434/v1"))
        assert isinstance(get_summarizer(cfg), OpenAISummarizer)

    def test_get_summarizer_passes_the_backend_settings(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _install_fake_openai(monkeypatch)
        config = SummarizeConfig(
            openai_api_key="k",
            openai_base_url="http://localhost:11434/v1",
            openai_model="llama3.2",
            max_tokens=99,
            timeout=42.0,
        )
        get_summarizer(_config_with(config)).summarize("s", "u")
        assert captured["api_key"] == "k"
        assert captured["base_url"] == "http://localhost:11434/v1"
        assert captured["timeout"] == 42.0
        [request] = captured["calls"]
        assert request["model"] == "llama3.2"
        assert request["max_completion_tokens"] == 99

    def test_get_summarizer_explicit_provider(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch)
        cfg = _config_with(SummarizeConfig(provider=" OpenAI ", openai_api_key="k"))
        assert isinstance(get_summarizer(cfg), OpenAISummarizer)


# ---------------------------------------------------------------------------
# SummarizeFacet and Vault wiring
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestSummarizeFacet:
    def test_the_request_reaches_the_manager(self) -> None:
        manager = create_autospec(SummarizeManager, instance=True)
        facet = SummarizeFacet(summarize_mgr=manager, require_built=lambda: None)
        result = facet.summarize(["a.md"], focus="dates", mode="per_note", max_notes=3)
        assert result is manager.summarize.return_value
        manager.summarize.assert_called_once_with(
            ["a.md"], focus="dates", mode="per_note", max_notes=3, closed=frozenset()
        )

    def test_nothing_is_summarized_before_the_index_is_built(self) -> None:
        manager = create_autospec(SummarizeManager, instance=True)
        gate = Mock(
            side_effect=IndexUnavailableError("not built", reason="never_built")
        )
        facet = SummarizeFacet(summarize_mgr=manager, require_built=gate)
        with pytest.raises(IndexUnavailableError):
            facet.summarize(["a.md"])
        manager.summarize.assert_not_called()


@pytest.mark.medium  # a Vault starts its writer thread
class TestVaultSummarizer:
    def test_the_vaults_notes_are_summarized_within_its_limits(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "alpha.md").write_text("# Alpha\n\nabout cats", encoding="utf-8")
        (tmp_path / "sub").mkdir()
        (tmp_path / "sub/big.md").write_text("x" * 65, encoding="utf-8")
        (tmp_path / "sub/one.md").write_text("# One\n\nfirst", encoding="utf-8")
        (tmp_path / "sub/two.md").write_text("# Two\n\nsecond", encoding="utf-8")
        settings = VaultSettings(summarize_max_notes=3, max_note_read_bytes=64)
        with closing(
            Vault(source_dir=tmp_path, summarizer=stub_summarizer(), settings=settings)
        ) as vault:
            vault.index.build_index()
            result = vault.summarizer.summarize(["alpha.md", "sub"])
        assert result.sources == [
            SummarySource("alpha.md", "Alpha"),
            SummarySource("sub/one.md", "One"),
        ]
        assert result.skipped == [SummarySkip("sub/big.md", "over_read_limit")]
        assert (result.notes_limit, result.notes_omitted) == (3, 1)

    def test_a_request_is_kept_to_the_vaults_size(self, tmp_path: Path) -> None:
        (tmp_path / "a.md").write_text("x" * 100, encoding="utf-8")
        backend = stub_summarizer()
        settings = VaultSettings(summarize_max_input_chars=80)
        with closing(
            Vault(source_dir=tmp_path, summarizer=backend, settings=settings)
        ) as vault:
            vault.index.build_index()
            assert vault.summarizer.summarize(["a.md"]).truncated
        [call] = backend.summarize.call_args_list
        assert len(call.args[1]) <= 80

    def test_without_a_backend_there_is_no_summarizer(self, tmp_path: Path) -> None:
        with (
            closing(Vault(source_dir=tmp_path)) as vault,
            pytest.raises(RuntimeError, match="Summarization is not configured"),
        ):
            _ = vault.summarizer


# ---------------------------------------------------------------------------
# config.to_vault_instances summarizer gating
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestVaultInstancesSummarizer:
    def test_backend_loaded_passes_summarizer_and_caps(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch)
        cfg = _config_with(
            SummarizeConfig(openai_api_key="k", max_notes=9, max_input_chars=1234)
        )
        instances = to_vault_instances(cfg)
        settings = to_vault_settings(cfg, instances=instances)
        assert isinstance(instances.summarizer, OpenAISummarizer)
        assert settings.summarize_max_notes == 9
        assert settings.summarize_max_input_chars == 1234

    def test_explicit_provider_load_failure_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "openai", None)  # force ImportError
        cfg = _config_with(SummarizeConfig(provider="openai", openai_api_key="k"))
        with pytest.raises(ConfigurationError, match="explicitly configured"):
            to_vault_instances(cfg)

    def test_removed_anthropic_provider_raises_migration_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_openai(monkeypatch)
        cfg = _config_with(SummarizeConfig(provider="anthropic", openai_api_key="k"))
        with pytest.raises(ConfigurationError, match="was removed"):
            to_vault_instances(cfg)

    def test_autodetect_load_failure_disables_silently(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "openai", None)  # force ImportError
        cfg = _config_with(SummarizeConfig(openai_api_key="k"))
        instances = to_vault_instances(cfg)
        assert instances.summarizer is None

    def test_no_provider_no_summarizer(self) -> None:
        cfg = _config_with(SummarizeConfig())
        instances = to_vault_instances(cfg)
        assert instances.summarizer is None


# ---------------------------------------------------------------------------
# End-to-end MCP tool gating
# ---------------------------------------------------------------------------


def _base_env(monkeypatch: pytest.MonkeyPatch, source_dir: Path) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(source_dir))


async def test_summarize_hidden_without_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "simple.md").write_text("# Simple\n\nhi", encoding="utf-8")
    _base_env(monkeypatch, tmp_path)
    server = make_server()
    async with Client(server) as client:
        names = {t.name for t in await client.list_tools()}
    assert "summarize" not in names


async def test_summarize_description_carries_live_note_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The configured limit is substituted into the tool description so a
    # calling model can plan folder splits before its first call (#925).
    (tmp_path / "simple.md").write_text("# Simple\n\nhi", encoding="utf-8")
    _base_env(monkeypatch, tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SUMMARIZE_MAX_NOTES", "7")
    server = make_server()
    async with Client(server) as client:
        tools = {t.name: t for t in await client.list_tools()}
    description = tools["summarize"].description or ""
    assert "at most 7 notes per call" in description
    assert "{max_notes}" not in description
    # The Args: docstring entry lands in the parameter schema, a separate
    # field from the tool description; no placeholder may survive there either.
    param_desc = tools["summarize"].input_schema["properties"]["max_notes"][
        "description"
    ]
    assert "{max_notes}" not in param_desc


def test_apply_summarize_limits_tolerates_missing_description() -> None:
    # A summarize tool registered without a docstring has description=None;
    # the substitution must skip it rather than crash on None.replace().
    from fastmcp import FastMCP

    from markdown_vault_mcp._tools.summarize import apply_summarize_limits

    mcp = FastMCP(name="test")

    @mcp.tool(name="summarize")
    def summarize(paths: list[str]) -> str:
        return ",".join(paths)

    apply_summarize_limits(mcp, max_notes=5)


def test_instructions_leave_the_note_limit_to_the_tool() -> None:
    from markdown_vault_mcp._instructions import GuidanceConfig, _domain_snippets

    def guidance(**kwargs: object) -> str:
        config = GuidanceConfig(read_only=True, **kwargs)  # type: ignore[arg-type]
        return "\n\n".join(s.text for s in _domain_snippets(config))

    # With a backend configured the summarize tool states its own limit
    # (#1599), and route trade-offs are operator-facing (#1035).
    with_limit = guidance(summarize_note_limit=7)
    assert "summarize" not in with_limit
    # No backend does not mean no summarization: the instructions point
    # clients at the client-side prompt route (#1035).
    assert "summarize-subtree" in guidance()


@pytest.mark.medium  # starts a server
async def test_summarize_visible_with_base_url_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Keyless local endpoints (Ollama) enable the tool via the prefixed
    # base URL alone.
    (tmp_path / "simple.md").write_text("# Simple\n\nhi", encoding="utf-8")
    _base_env(monkeypatch, tmp_path)
    monkeypatch.setenv(
        "MARKDOWN_VAULT_MCP_SUMMARIZE_OPENAI_BASE_URL", "http://localhost:11434/v1"
    )
    monkeypatch.setattr(
        "markdown_vault_mcp.summarizer.get_summarizer",
        lambda _config: stub_summarizer(),
    )
    server = make_server()
    async with Client(server) as client:
        names = {t.name for t in await client.list_tools()}
    assert "summarize" in names


@pytest.mark.medium  # starts a server
async def test_summarize_visible_and_callable_with_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "simple.md").write_text("# Simple\n\nabout cats", encoding="utf-8")
    _base_env(monkeypatch, tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")

    backend = stub_summarizer("SERVER SUMMARY")
    monkeypatch.setattr(
        "markdown_vault_mcp.summarizer.get_summarizer",
        lambda _config: backend,
    )

    server = make_server()
    async with Client(server) as client:
        tools = {t.name: t for t in await client.list_tools()}
        assert "summarize" in tools
        ann = tools["summarize"].annotations
        assert ann is not None
        assert ann.read_only_hint is True
        assert ann.destructive_hint is False

        await wait_for_mcp_writer_drain(client)
        result = await client.call_tool(
            "summarize", {"paths": ["simple.md"], "max_notes": 5}
        )
    data = result.data
    assert data["summary"] == "SERVER SUMMARY"
    assert data["sources"] == [{"path": "simple.md", "title": "Simple"}]
    # The per-call limit is accepted end to end and reported back (#925).
    assert data["notes_limit"] == 5
    assert data["hint"] is None
    # The note content reached the (fake) model.
    assert "cats" in backend.summarize.call_args.args[1]
