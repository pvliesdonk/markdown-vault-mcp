"""What reaches the embedding provider under ``EMBED_INPUT`` (#2311).

The legacy matrix pins, against values recorded from main before #2311, that
an unset ``EMBED_INPUT`` derives the same provider input and format token as
before for every ``EMBED_CONTEXT`` x searchable-fields combination.
"""

from __future__ import annotations

import dataclasses
import logging
from contextlib import closing
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core.embed_text import EmbedTextBuilder
from markdown_vault_core.exceptions import ConfigurationError
from markdown_vault_core.query_types import NoteQuery
from markdown_vault_core.scanner import parse_note_content
from markdown_vault_core.vault import Vault, VaultSettings
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections import embeddings as embeddings_section
from markdown_vault_mcp.config_sections._assembly import settings_from_config
from tests.fixtures.embedding_provider import MockEmbeddingProvider

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from markdown_vault_core.embed_text import EmbedInput

_PREFIX = "MARKDOWN_VAULT_MCP_"
_TITLE = "Example Agreement"
_FIRST = "First paragraph of the terms.\n" * 16 + "\n"
_SECOND = ("Second paragraph of the conditions.\n" * 16).rstrip("\n")


def _note(summary: str = "initialword", title: str = _TITLE) -> str:
    return (
        f"---\ntitle: {title}\nsummary: {summary}\ntype: contract\n---\n"
        f"# Terms\n{_FIRST}## Conditions\n{_SECOND}\n"
    )


class _ProviderSpy(MockEmbeddingProvider):
    def __init__(self) -> None:
        super().__init__()
        self.texts: list[str] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Record every input the provider is asked to embed."""
        self.texts.extend(texts)
        return super().embed(texts)


_BODY = [_FIRST, _SECOND]
_CONTEXT = [f"{_TITLE}\nTerms\n\n{_FIRST}", f"{_TITLE}\nConditions\n\n{_SECOND}"]


def _with_fields(value: str) -> list[str]:
    return [f"{_TITLE}\nTerms\n{value}\n\n{_FIRST}", _CONTEXT[1]]


_FIELD_ENVS = {
    "empty": {},
    "explicit": {"SEARCHABLE_FIELDS": "summary"},
    "inherited": {"INDEXED_FIELDS": "type"},
    "none": {"INDEXED_FIELDS": "type", "SEARCHABLE_FIELDS": "none"},
}

# Recorded from main (7b874535) before #2311: (fields, EMBED_CONTEXT) ->
# (format token, provider input).
_LEGACY = {
    ("empty", None): ("v1", _BODY),
    ("empty", "false"): ("v1", _BODY),
    ("empty", "true"): ("v2;fields=", _CONTEXT),
    ("explicit", None): ("v2;fields=summary", _with_fields("initialword")),
    ("explicit", "false"): ("v2;fields=summary", _with_fields("initialword")),
    ("explicit", "true"): ("v2;fields=summary", _with_fields("initialword")),
    ("inherited", None): ("v2;fields=type", _with_fields("contract")),
    ("inherited", "false"): ("v2;fields=type", _with_fields("contract")),
    ("inherited", "true"): ("v2;fields=type", _with_fields("contract")),
    ("none", None): ("v1", _BODY),
    ("none", "false"): ("v1", _BODY),
    ("none", "true"): ("v2;fields=", _CONTEXT),
}


@pytest.fixture
def read_settings(
    monkeypatch: pytest.MonkeyPatch, absent_dir: Path
) -> Callable[[dict[str, str]], VaultSettings]:
    """Return a function that maps ``MARKDOWN_VAULT_MCP_`` variables to settings."""

    def read(env: dict[str, str]) -> VaultSettings:
        with monkeypatch.context() as patched:
            patched.setenv(f"{_PREFIX}SOURCE_DIR", str(absent_dir))
            for name, value in env.items():
                patched.setenv(f"{_PREFIX}{name}", value)
            return settings_from_config(ProjectConfig.from_env())

    return read


def _input(settings: VaultSettings, note: str | None = None) -> tuple[str, list[str]]:
    """Return the format token and the text of each chunk of *note*.

    The builder takes the three settings a ``Vault`` gives it; the vault tests
    below check that this text is what the provider gets.
    """
    builder = EmbedTextBuilder(
        embed_context=settings.embed_context,
        searchable_fields=tuple(settings.searchable_frontmatter_fields or ()),
        embed_input=settings.embed_input,
    )
    parsed = parse_note_content((note or _note()).encode(), "doc.md", 0.0)
    fields = builder.fields_text(parsed.frontmatter)
    return builder.format_token(), [
        builder.build(
            title=parsed.title,
            heading=chunk.heading,
            content=chunk.content,
            fields_text=fields,
            is_first_chunk=position == 0,
        )
        for position, chunk in enumerate(parsed.chunks)
    ]


@pytest.mark.small
class TestTheInputTheSettingsSelect:
    @pytest.mark.parametrize(("fields", "context"), list(_LEGACY))
    def test_unset_embed_input_keeps_the_legacy_input(
        self,
        read_settings: Callable[[dict[str, str]], VaultSettings],
        fields: str,
        context: str | None,
    ) -> None:
        env = dict(_FIELD_ENVS[fields])
        if context is not None:
            env["EMBED_CONTEXT"] = context
        assert _input(read_settings(env)) == _LEGACY[(fields, context)]

    def test_context_without_fields_shares_the_legacy_context_token(
        self, read_settings: Callable[[dict[str, str]], VaultSettings]
    ) -> None:
        """Identical input, identical token: no spurious re-embed on migrating."""
        settings = read_settings({"EMBED_INPUT": "context+fields"})
        assert _input(settings) == _LEGACY[("empty", "true")]

    @pytest.mark.parametrize(
        ("embed_input", "summary_counts", "title_counts"),
        [
            ("body", False, False),
            ("context", False, True),
            ("context+fields", True, True),
        ],
    )
    def test_only_an_edit_to_what_the_input_holds_changes_it(
        self,
        read_settings: Callable[[dict[str, str]], VaultSettings],
        embed_input: str,
        summary_counts: bool,
        title_counts: bool,
    ) -> None:
        settings = read_settings(
            {"SEARCHABLE_FIELDS": "summary", "EMBED_INPUT": embed_input}
        )
        before = _input(settings)
        summary, title = _note(summary="updatedword"), _note(title="Renamed Agreement")
        assert (_input(settings, summary) != before) is summary_counts
        assert (_input(settings, title) != before) is title_counts

    @pytest.mark.parametrize("embed_input", ["body", "context"])
    def test_the_searchable_fields_outside_the_input_do_not_change_it(
        self,
        read_settings: Callable[[dict[str, str]], VaultSettings],
        embed_input: str,
    ) -> None:
        by_summary, by_type = (
            read_settings({"SEARCHABLE_FIELDS": fields, "EMBED_INPUT": embed_input})
            for fields in ("summary", "type")
        )
        assert _input(by_summary) == _input(by_type)


def _open(tmp_path: Path, provider: _ProviderSpy, **settings: Any) -> Vault:
    """Open the vault under *tmp_path*, whose index files outlive it."""
    source = tmp_path / "vault"
    source.mkdir(exist_ok=True)
    return Vault(
        source_dir=source,
        settings=VaultSettings(
            index_path=tmp_path / "fts.db",
            state_path=tmp_path / "state.json",
            embeddings_path=tmp_path / "vectors",
            **settings,
        ),
        embedding_provider=provider,
    )


def _write(tmp_path: Path, text: str) -> None:
    (tmp_path / "vault").mkdir(exist_ok=True)
    (tmp_path / "vault" / "doc.md").write_text(text, encoding="utf-8")


def _embedded(vault: Vault, provider: _ProviderSpy) -> list[str]:
    """Bring the index and the vectors up to date; return what that embedded."""
    provider.texts.clear()
    vault.index.build_index()
    vault.index.reindex()
    vault.index.build_embeddings()
    return list(provider.texts)


def _found(vault: Vault, word: str) -> list[str]:
    page = vault.reader.query_documents(NoteQuery(query=word, scope="metadata"))
    return [item["path"] for item in page.items]


@pytest.mark.medium
class TestTheVaultSendsThatInput:
    """The vault wires the settings to the builder, the provider and the store."""

    @pytest.mark.parametrize(
        ("embed_input", "expected"),
        [
            ("body", ("v1", _BODY)),
            ("context", ("v2;fields=", _CONTEXT)),
            ("context+fields", ("v2;fields=summary", _with_fields("initialword"))),
        ],
    )
    def test_embed_input_selects_the_provider_input(
        self,
        tmp_path: Path,
        embed_input: EmbedInput,
        expected: tuple[str, list[str]],
    ) -> None:
        _write(tmp_path, _note())
        provider = _ProviderSpy()
        settings: dict[str, Any] = {
            "searchable_frontmatter_fields": ["summary"],
            "embed_input": embed_input,
        }
        with closing(_open(tmp_path, provider, **settings)) as vault:
            sent = _embedded(vault, provider)
            status = vault.index.embeddings_status()
            assert (status["identity"]["text_format"], sent) == expected
            # The keyword index keeps the whole list, whatever is embedded.
            assert vault._index_mgr.chunking_meta.searchable_fields == "summary"
        assert _input(VaultSettings(**settings)) == expected

    def test_embed_context_reaches_the_provider(self, tmp_path: Path) -> None:
        _write(tmp_path, _note())
        provider = _ProviderSpy()
        with closing(_open(tmp_path, provider, embed_context=True)) as vault:
            assert _embedded(vault, provider) == _CONTEXT

    def test_only_an_edit_to_the_input_reaches_the_provider(
        self, tmp_path: Path
    ) -> None:
        settings: dict[str, Any] = {
            "searchable_frontmatter_fields": ["summary"],
            "embed_input": "context",
        }
        provider = _ProviderSpy()
        _write(tmp_path, _note())
        with closing(_open(tmp_path, provider, **settings)) as vault:
            assert len(_embedded(vault, provider)) == 2

            _write(tmp_path, _note(summary="updatedword"))
            assert _embedded(vault, provider) == []
            # The keyword index still carries every searchable field.
            assert _found(vault, "updatedword") == ["doc.md"]

            _write(tmp_path, _note(title="Renamed Agreement"))
            assert len(_embedded(vault, provider)) == 2

        _write(tmp_path, _note(summary="offlineword", title="Renamed Agreement"))
        with closing(_open(tmp_path, provider, **settings)) as vault:
            assert _embedded(vault, provider) == []

    @pytest.mark.parametrize(
        ("before", "after", "sent"),
        [
            # Vectors built with field values are never reused without them.
            (("summary", "context+fields"), ("summary", "context"), _CONTEXT),
            # The keyword index cold-rebuilds; the unchanged input keeps its vectors.
            (("summary", "context"), ("type", "context"), []),
        ],
        ids=["another-input", "another-keyword-field"],
    )
    def test_a_changed_setting_re_embeds_only_when_the_input_changes(
        self,
        tmp_path: Path,
        before: tuple[str, EmbedInput],
        after: tuple[str, EmbedInput],
        sent: list[str],
    ) -> None:
        _write(tmp_path, _note())
        provider = _ProviderSpy()

        def reopened(setting: tuple[str, EmbedInput]) -> Vault:
            fields, embed_input = setting
            return _open(
                tmp_path,
                provider,
                searchable_frontmatter_fields=[fields],
                embed_input=embed_input,
            )

        with closing(reopened(before)) as vault:
            _embedded(vault, provider)
        with closing(reopened(after)) as vault:
            assert _embedded(vault, provider) == sent
            word = {"summary": "initialword", "type": "contract"}[after[0]]
            assert _found(vault, word) == ["doc.md"]


# ---------------------------------------------------------------------------
# Configuration: values, conflicts, deprecation
# ---------------------------------------------------------------------------


def _config(
    monkeypatch: pytest.MonkeyPatch, absent_dir: Path, **env: str
) -> ProjectConfig:
    monkeypatch.setenv(f"{_PREFIX}SOURCE_DIR", str(absent_dir))
    for name, value in env.items():
        monkeypatch.setenv(f"{_PREFIX}{name}", value)
    return ProjectConfig.from_env()


@pytest.mark.small
def test_embed_input_is_normalised(
    monkeypatch: pytest.MonkeyPatch, absent_dir: Path
) -> None:
    config = _config(monkeypatch, absent_dir, EMBED_INPUT=" Context+Fields ")
    assert config.embeddings.embed_input == "context+fields"
    assert settings_from_config(config).embed_input == "context+fields"


@pytest.mark.small
def test_unknown_embed_input_fails_naming_the_variable(
    monkeypatch: pytest.MonkeyPatch, absent_dir: Path
) -> None:
    with pytest.raises(ConfigurationError, match=f"{_PREFIX}EMBED_INPUT must be"):
        _config(monkeypatch, absent_dir, EMBED_INPUT="fields")
    with pytest.raises(ConfigurationError, match="EMBED_INPUT must be"):
        ProjectConfig(embed_input="title")


@pytest.mark.small
def test_embed_context_true_with_body_fails_naming_both(
    monkeypatch: pytest.MonkeyPatch, absent_dir: Path
) -> None:
    with pytest.raises(ConfigurationError) as excinfo:
        _config(monkeypatch, absent_dir, EMBED_CONTEXT="true", EMBED_INPUT="body")
    message = str(excinfo.value)
    assert f"{_PREFIX}EMBED_CONTEXT=true" in message
    assert f"{_PREFIX}EMBED_INPUT=body" in message
    with pytest.raises(ConfigurationError, match="conflicts"):
        ProjectConfig(embed_context=True, embed_input="body")


@pytest.mark.small
@pytest.mark.parametrize(
    ("context", "embed_input"),
    [
        ("true", "context"),
        ("true", "context+fields"),
        ("false", "body"),
        ("false", "context"),
        ("false", "context+fields"),
    ],
)
def test_agreeing_pairs_start(
    monkeypatch: pytest.MonkeyPatch,
    absent_dir: Path,
    context: str,
    embed_input: str,
) -> None:
    config = _config(
        monkeypatch, absent_dir, EMBED_CONTEXT=context, EMBED_INPUT=embed_input
    )
    assert settings_from_config(config).embed_input == embed_input


@pytest.mark.medium
def test_library_conflict_raises_value_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="conflicts"):
        Vault(
            source_dir=tmp_path,
            settings=VaultSettings(embed_context=True, embed_input="body"),
        )


@pytest.fixture
def _fresh_deprecations(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embeddings_section, "_DEPRECATIONS_LOGGED", set())


def _deprecations(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.msg.startswith("embed_context_env_")]


@pytest.mark.small
@pytest.mark.usefixtures("_fresh_deprecations")
@pytest.mark.parametrize("value", ["true", "false"])
def test_setting_embed_context_logs_one_deprecation(
    monkeypatch: pytest.MonkeyPatch,
    absent_dir: Path,
    caplog: pytest.LogCaptureFixture,
    value: str,
) -> None:
    with caplog.at_level(logging.WARNING):
        config = _config(monkeypatch, absent_dir, EMBED_CONTEXT=value)
        for _ in range(3):
            _ = config.embeddings
        dataclasses.replace(config, read_only=True)
        settings_from_config(config)
        # A CLI command may read the environment twice.
        ProjectConfig.from_env()
    records = _deprecations(caplog)
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    assert records[0].args == (
        value == "true",
        "context+fields" if value == "true" else "unset",
    )


@pytest.mark.small
@pytest.mark.usefixtures("_fresh_deprecations")
def test_deprecation_survives_a_stricter_log_level(
    monkeypatch: pytest.MonkeyPatch,
    absent_dir: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.ERROR, logger="markdown_vault_mcp"):
        _config(monkeypatch, absent_dir, EMBED_CONTEXT="true")
    assert [r.levelno for r in _deprecations(caplog)] == [logging.ERROR]


@pytest.mark.small
@pytest.mark.usefixtures("_fresh_deprecations")
def test_unset_embed_context_logs_nothing(
    monkeypatch: pytest.MonkeyPatch,
    absent_dir: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        config = _config(monkeypatch, absent_dir, EMBED_CONTEXT="  ")
    assert config.embed_context is None
    assert not _deprecations(caplog)
