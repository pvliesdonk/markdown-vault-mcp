"""Index upkeep regenerates only the listings the operator designates (#2380).

The OKF north star: "Operator policy may explicitly designate the navigation
listing at named paths, or path patterns, as generated output; granting
maintenance designates nothing by itself", and "Without that designation,
the server preserves the existing file". Navigation and history "do not share
a regeneration model", so designation never scopes ``log.md``.

The matcher table is ported from PR #2210 by salmonumbrella.
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp._okf_convention import folder_is_designated
from markdown_vault_mcp.config_sections.content import ContentConfig
from markdown_vault_mcp.exceptions import ConfigurationError
from markdown_vault_mcp.vault import Vault, VaultSettings
from tests.conftest import wait_for_writer_drain

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_DECLARED = '---\nokf_version: "0.3"\n---\n# Root\n'
_AUTHORED = "# Authored navigation\n"


@pytest.mark.small
@pytest.mark.parametrize(
    ("folder", "patterns", "expected"),
    [
        ("docs", ("docs/",), True),
        ("docs", ("./docs",), True),
        ("docs", ("/docs",), True),
        ("", (".",), True),
        ("", ("./",), True),
        ("", ("/",), True),
        ("", ("**",), True),
        ("", ("*",), False),
        ("", (), False),
        ("docs", (), False),
        ("docs/a", ("docs",), False),
        ("", (".", "*"), True),
        ("a", (".", "*"), True),
        ("a/b", (".", "*"), False),
        ("a/b", (".", "*", "*/*"), True),
        ("a/b/c", (".", "*", "*/*"), False),
        ("a/b/c", ("**",), True),
        ("a", ("a/**",), False),
        ("a/b/c", ("a/**",), True),
        ("a/c", ("a/**/c",), True),
        ("a/b/c", ("a/**/c",), True),
        ("a/b/d", ("a/**/c",), False),
        ("Docs", ("docs",), False),
        ("a/b", ("*/b",), True),
    ],
)
def test_designation_matches_whole_segments(
    folder: str, patterns: tuple[str, ...], expected: bool
) -> None:
    assert folder_is_designated(folder, patterns) is expected


def _vault(root: Path, *patterns: str, log: bool = False) -> Vault:
    vault = Vault(
        source_dir=root,
        settings=VaultSettings(
            read_only=False,
            okf_mode="auto",
            okf_maintain_index=True,
            okf_maintain_log=log,
            okf_generated_indexes=patterns,
        ),
    )
    vault.index.build_index()
    return vault


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "vault"
    (path / "guides").mkdir(parents=True)
    (path / "index.md").write_text(_DECLARED, encoding="utf-8")
    return path


def _text(root: Path, rel: str) -> str:
    return (root / rel).read_text("utf-8")


@pytest.mark.medium
class TestNothingDesignated:
    @pytest.fixture
    def vault(self, root: Path) -> Iterator[Vault]:
        vault = _vault(root)
        try:
            yield vault
        finally:
            vault.close()

    def test_write_creates_no_listing(self, vault: Vault, root: Path) -> None:
        vault.writer.write("guides/note.md", "# Note\n")
        wait_for_writer_drain(vault)
        assert not (root / "guides" / "index.md").exists()
        assert _text(root, "index.md") == _DECLARED

    def test_delete_preserves_an_existing_listing(
        self, vault: Vault, root: Path
    ) -> None:
        (root / "guides" / "index.md").write_text(_AUTHORED, encoding="utf-8")
        (root / "guides" / "gone.md").write_text("# Gone\n", encoding="utf-8")
        vault.index.build_index()
        vault.writer.delete("guides/gone.md")
        wait_for_writer_drain(vault)
        assert _text(root, "guides/index.md") == _AUTHORED


@pytest.mark.medium
class TestRootDesignated:
    def test_lists_root_and_leaves_undesignated_folders(self, root: Path) -> None:
        vault = _vault(root, ".")
        try:
            vault.writer.write("root-note.md", "# Root note\n")
            vault.writer.write("guides/note.md", "# Note\n")
            wait_for_writer_drain(vault)
            listing = _text(root, "index.md")
            assert "root-note.md" in listing
            assert listing.startswith('---\nokf_version: "0.3"\n---')
            assert "/guides/index.md" not in listing
            assert not (root / "guides" / "index.md").exists()
        finally:
            vault.close()


@pytest.mark.medium
class TestPartialDesignation:
    def test_child_designated_and_existing_undesignated_index(self, root: Path) -> None:
        (root / "a" / "b").mkdir(parents=True)
        (root / "a" / "b" / "note.md").write_text("# Nested\n", encoding="utf-8")
        (root / "existing").mkdir()
        (root / "existing" / "index.md").write_text(_AUTHORED, encoding="utf-8")
        (root / "existing" / "note.md").write_text("# Existing\n", encoding="utf-8")
        vault = _vault(root, ".", "a")
        try:
            vault.writer.write("root.md", "# Root note\n")
            wait_for_writer_drain(vault)
            assert (root / "a" / "index.md").exists()
            assert not (root / "a" / "b" / "index.md").exists()
            assert "/a/b/index.md" not in _text(root, "a/index.md")
            # An existing undesignated listing is pointed at, never rewritten.
            assert "/existing/index.md" in _text(root, "index.md")
            assert _text(root, "existing/index.md") == _AUTHORED
        finally:
            vault.close()

    def test_designated_folder_below_undesignated_parent(self, root: Path) -> None:
        (root / "a" / "b").mkdir(parents=True)
        vault = _vault(root, ".", "a/b")
        try:
            vault.writer.write("a/b/note.md", "# Nested\n")
            wait_for_writer_drain(vault)
            assert (root / "a" / "b" / "index.md").exists()
            assert not (root / "a" / "index.md").exists()
            assert "/a/index.md" not in _text(root, "index.md")
        finally:
            vault.close()

    def test_rename_refreshes_only_designated_listings(self, root: Path) -> None:
        (root / "guides" / "index.md").write_text(_AUTHORED, encoding="utf-8")
        (root / "guides" / "note.md").write_text("# Note\n", encoding="utf-8")
        (root / "docs").mkdir()
        vault = _vault(root, "docs")
        try:
            vault.writer.rename("guides/note.md", "docs/note.md")
            wait_for_writer_drain(vault)
            assert _text(root, "guides/index.md") == _AUTHORED
            assert "/docs/note.md" in _text(root, "docs/index.md")
        finally:
            vault.close()

    def test_folder_move_preserves_an_undesignated_moved_listing(
        self, root: Path
    ) -> None:
        (root / "old").mkdir()
        (root / "old" / "index.md").write_text(_AUTHORED, encoding="utf-8")
        (root / "old" / "one.md").write_text("# One\n", encoding="utf-8")
        vault = _vault(root, ".")
        try:
            vault.writer.move_folder("old", "new")
            wait_for_writer_drain(vault)
            assert _text(root, "new/index.md") == _AUTHORED
            assert "/new/index.md" in _text(root, "index.md")
        finally:
            vault.close()


@pytest.mark.medium
class TestDesignationFollowsTheResolvedFolder:
    """Ported from #2210 (salmonumbrella): a directory alias is no way around it."""

    def test_alias_does_not_reach_an_undesignated_listing(self, root: Path) -> None:
        (root / "team" / "links").mkdir(parents=True)
        (root / "private").mkdir()
        (root / "team" / "links" / "private").symlink_to(
            root / "private", target_is_directory=True
        )
        (root / "private" / "index.md").write_text(_AUTHORED, encoding="utf-8")
        vault = _vault(root, "team/*/*")
        try:
            vault.writer.write("team/links/private/new.md", "# New\n")
            wait_for_writer_drain(vault)
            assert (root / "private" / "new.md").is_file()
            assert _text(root, "private/index.md") == _AUTHORED
        finally:
            vault.close()

    @pytest.mark.parametrize(
        "target", ["../other/index.md", "../other/note.md"], ids=["listing", "note"]
    )
    def test_a_symlinked_listing_is_not_written_through(
        self, root: Path, target: str
    ) -> None:
        (root / "other").mkdir()
        (root / "other" / "index.md").write_text(_AUTHORED, encoding="utf-8")
        (root / "other" / "note.md").write_text("# Note\n", encoding="utf-8")
        (root / "guides" / "index.md").symlink_to(target)
        vault = _vault(root, "guides")
        try:
            vault.writer.write("guides/new.md", "# New\n")
            wait_for_writer_drain(vault)
            assert _text(root, "other/index.md") == _AUTHORED
            assert _text(root, "other/note.md") == "# Note\n"
            assert (root / "guides" / "index.md").is_symlink()
        finally:
            vault.close()

    def test_a_folder_resolving_outside_the_vault_is_not_designated(
        self, root: Path, tmp_path: Path
    ) -> None:
        outside = tmp_path / "outside"
        outside.mkdir()
        (root / "escape").symlink_to(outside, target_is_directory=True)
        vault = _vault(root, "**")
        try:
            maintainer = vault._okf_convention
            assert maintainer is not None
            assert maintainer.is_designated("escape") is False
            assert maintainer.is_designated("guides") is True
        finally:
            vault.close()


@pytest.mark.medium
class TestIncompleteWalkKeepsTheListing:
    """A folder the store could not read in full is never regenerated (#1442).

    Storage north star: "An unreadable or unmounted store is unavailable,
    never empty."
    """

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads any folder")
    def test_an_unreadable_folder_drops_no_entry(
        self, root: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        vault = _vault(root, ".")
        locked = root / "guides"
        try:
            vault.writer.write("root-note.md", "# Root note\n")
            vault.writer.write("guides/note.md", "# Note\n")
            vault.writer.okf_generate_index()
            wait_for_writer_drain(vault)
            before = _text(root, "index.md")
            assert "/guides/index.md" in before
            locked.chmod(0)
            caplog.set_level(logging.INFO, logger="markdown_vault_mcp._okf_convention")
            vault.writer.write("second.md", "# Second\n")
            wait_for_writer_drain(vault)
            assert _text(root, "index.md") == before
            skipped = [
                r
                for r in caplog.records
                if r.msg == "okf_convention_skipped path=%s reason=store_unavailable"
            ]
            assert [r.args for r in skipped] == [("index.md",)]
            assert skipped[0].levelno == logging.WARNING
            assert skipped[0].exc_info is None
            assert not any(
                r.msg.startswith("okf_convention_index_failed") for r in caplog.records
            )
        finally:
            locked.chmod(0o755)
            vault.close()


@pytest.mark.medium
class TestLogIsNotScopedByDesignation:
    def test_log_kept_in_an_undesignated_folder(self, root: Path) -> None:
        vault = _vault(root, ".", log=True)
        try:
            vault.writer.write("guides/note.md", "# Note\n")
            wait_for_writer_drain(vault)
            assert (root / "guides" / "log.md").is_file()
            assert not (root / "guides" / "index.md").exists()
        finally:
            vault.close()


@pytest.mark.medium
class TestExplicitGenerationIsUnrestricted:
    def test_okf_generate_index_still_recurses(self, root: Path) -> None:
        (root / "a" / "b").mkdir(parents=True)
        (root / "a" / "b" / "note.md").write_text("# Note\n", encoding="utf-8")
        vault = _vault(root)
        try:
            vault.writer.okf_generate_index()
            assert (root / "a" / "index.md").exists()
            assert (root / "a" / "b" / "index.md").exists()
        finally:
            vault.close()


class TestConfig:
    @pytest.mark.small
    def test_defaults_to_nothing_designated(self) -> None:
        assert ContentConfig().okf_generated_indexes is None
        assert VaultSettings().okf_generated_indexes is None

    @pytest.mark.small
    def test_freezes_and_strips_entries(self) -> None:
        cfg = ContentConfig(okf_generated_indexes=[" . ", "docs/*", ""])
        assert cfg.okf_generated_indexes == (".", "docs/*")

    @pytest.mark.small
    def test_empty_list_is_nothing(self) -> None:
        assert (
            ContentConfig(okf_generated_indexes=["", " "]).okf_generated_indexes is None
        )

    @pytest.mark.small
    @pytest.mark.parametrize("bad", ["../x", "a/../b", ".."])
    def test_refuses_parent_segments(self, bad: str) -> None:
        with pytest.raises(ConfigurationError, match="okf_generated_indexes"):
            ContentConfig(okf_generated_indexes=[bad])

    @pytest.mark.small
    def test_refuses_a_non_string_entry(self) -> None:
        with pytest.raises(ConfigurationError, match="okf_generated_indexes"):
            ContentConfig(okf_generated_indexes=[".", 3])  # type: ignore[list-item]

    @pytest.mark.small
    def test_refuses_a_bare_string(self) -> None:
        with pytest.raises(ConfigurationError, match="okf_generated_indexes"):
            ContentConfig(okf_generated_indexes="docs")  # type: ignore[arg-type]

    @pytest.mark.medium
    def test_reads_env(self, _mcp_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
        from markdown_vault_mcp.config import ProjectConfig

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_GENERATED_INDEXES", ".,docs/*")
        config = ProjectConfig.from_env()
        assert config.content.okf_generated_indexes == (".", "docs/*")
        settings = VaultSettings.from_project_config(config)
        assert tuple(settings.okf_generated_indexes or ()) == (".", "docs/*")


def _startup_messages(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    prefix: str,
    **env: str,
) -> list[tuple[int, str]]:
    from tests.server_factory import make_server

    for name, value in env.items():
        monkeypatch.setenv(f"MARKDOWN_VAULT_MCP_{name}", value)
    with caplog.at_level(logging.INFO, logger="markdown_vault_mcp._server_wiring"):
        make_server(transport="stdio")
    return [
        (r.levelno, r.getMessage())
        for r in caplog.records
        if r.getMessage().startswith(prefix)
    ]


@pytest.mark.medium
@pytest.mark.usefixtures("_mcp_env")
class TestStartupHints:
    def test_index_grant_without_designation_warns(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        records = _startup_messages(
            monkeypatch,
            caplog,
            "okf_generated_indexes_empty ",
            READ_ONLY="false",
            OKF_MAINTAIN_INDEX="true",
        )
        assert [level for level, _ in records] == [logging.WARNING]

    def test_designation_without_index_grant_is_inert(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        records = _startup_messages(
            monkeypatch,
            caplog,
            "okf_generated_indexes_inert ",
            READ_ONLY="false",
            OKF_GENERATED_INDEXES=".",
        )
        assert records == [
            (logging.INFO, "okf_generated_indexes_inert reason=no_index_grant")
        ]

    def test_silent_when_granted_and_designated(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        records = _startup_messages(
            monkeypatch,
            caplog,
            "okf_generated_indexes_",
            READ_ONLY="false",
            OKF_MAINTAIN_INDEX="true",
            OKF_GENERATED_INDEXES=".",
        )
        assert records == []


@pytest.mark.small
class TestGuidance:
    @staticmethod
    def _okf_sentence(**config: object) -> str:
        from markdown_vault_mcp._instructions import GuidanceConfig, _domain_snippets

        snippets = _domain_snippets(
            GuidanceConfig(read_only=False, okf_mode="auto", **config)  # type: ignore[arg-type]
        )
        (sentence,) = [s.text for s in snippets if "OKF bundle" in s.text]
        return sentence

    def test_index_grant_without_designation_asks_the_agent(self) -> None:
        text = self._okf_sentence(okf_maintain_index=True)
        assert "For edits, update 'log.md'/'index.md'." in text

    def test_names_the_designated_folders(self) -> None:
        text = self._okf_sentence(
            okf_maintain_index=True,
            okf_maintain_log=True,
            okf_generated_indexes=(".", "docs/*"),
        )
        assert (
            "Leave 'log.md', and 'index.md' in folders matching '.', 'docs/*', to the server"
            in text
        )
