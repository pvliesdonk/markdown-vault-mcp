"""Integration tests for the OKF migration transforms (#963).

Exercised through the ``vault.writer.okf_*`` facet surface with a writable
Vault (writable fixture + ``wait_for_writer_drain``).
The last tests need no vault: they give the transforms doubles.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING
from unittest.mock import Mock, create_autospec

import pytest

from markdown_vault_core.exceptions import (
    DocumentUnreadableError,
    ReadOnlyError,
    VaultUnavailableError,
)
from markdown_vault_core.managers.document import DocumentManager
from markdown_vault_core.managers.git_query import GitQueryManager
from markdown_vault_core.managers.link import LinkManager
from markdown_vault_core.managers.okf_migrate import OkfMigrationManager
from markdown_vault_core.managers.search import SearchManager
from markdown_vault_core.okf_navigation import listing_entries
from markdown_vault_core.types import ListedNote
from markdown_vault_core.vault import Vault, VaultSettings
from tests.conftest import wait_for_writer_drain

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from markdown_vault_core.types import ContentListing


@pytest.fixture
def source_dir(tmp_path: Path) -> Path:
    root = tmp_path / "vault"
    root.mkdir()
    return root


@pytest.fixture
def vault(source_dir: Path) -> Iterator[Vault]:
    col = Vault(source_dir=source_dir, settings=VaultSettings(read_only=False))
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


def _write(vault: Vault, path: str, body: str) -> None:
    vault.writer.write(path, body)
    wait_for_writer_drain(vault)


def _place(vault: Vault, path: str, body: str) -> None:
    """Put a file on disk directly, as an external editor would.

    The index has not taken it in yet, as it would have after a write.
    """
    target = vault.source_dir / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")


def _place_on(root: Path, path: str, body: str) -> None:
    """Put a file under *root* before any vault is opened on it."""
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")


def _outlink_targets(vault: Vault, path: str) -> set[str]:
    return {o.target_path for o in vault.graph.get_outlinks(path)}


_ENFORCED_ROOT_INDEX = '---\nokf_version: "0.2"\n---\n# Bundle\n'


@pytest.fixture
def enforced_vault(source_dir: Path) -> Iterator[Vault]:
    """A declared bundle whose writes are stamped and logged (#1401)."""
    (source_dir / "index.md").write_text(_ENFORCED_ROOT_INDEX, encoding="utf-8")
    col = Vault(
        source_dir=source_dir,
        settings=VaultSettings(
            read_only=False, okf_mode="on", okf_write=True, okf_maintain_log=True
        ),
    )
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


def _frontmatter_of(vault: Vault, path: str) -> dict[str, object]:
    from markdown_vault_core.scanner import parse_frontmatter

    raw = (vault.source_dir / path).read_text(encoding="utf-8")
    return dict(parse_frontmatter(raw).metadata)


@pytest.mark.medium
class TestTransformsAreMechanicalThroughEveryEntryPoint:
    """#1401: the suppression belongs to the transform, not to the tool layer.

    The enforced-write layer stamps `generated` on a
    content write. A mechanical rewrite is exempt — `docs/design/okf.md` says
    so without qualifying it by caller — but the suppression was entered in the
    MCP tool handlers only, so a library caller got its bundle stamped.
    """

    def test_converted_links_keep_the_note_s_own_provenance(
        self, enforced_vault: Vault
    ) -> None:
        # A link rewrite must not re-stamp the note or discard a human
        # attestation: the bytes changed mechanically, not by an author.
        _write(enforced_vault, "guides/target.md", "---\ntitle: T\n---\n# T\n")
        (enforced_vault.source_dir / "guides" / "src.md").write_text(
            "---\ntype: Note\ntitle: S\ngenerated:\n  by: human:someone\n  at: '2020-01-01T00:00:00Z'\n"
            "verified:\n  - by: human:someone\n    at: '2020-01-01T00:00:00Z'\n---\n"
            "See [[target]].\n",
            encoding="utf-8",
        )
        enforced_vault.index.reindex()

        enforced_vault.writer.okf_convert_links(folder="guides")
        wait_for_writer_drain(enforced_vault)

        meta = _frontmatter_of(enforced_vault, "guides/src.md")
        assert meta["generated"] == {
            "by": "human:someone",
            "at": "2020-01-01T00:00:00Z",
        }
        assert "verified" in meta

    def test_a_transform_does_not_trigger_convention_maintenance(
        self, enforced_vault: Vault
    ) -> None:
        # A mechanical rewrite must not make the folder log itself. This holds
        # by routing rather than by suppression: `WriterFacet` calls the
        # convention maintainer for ordinary writes only, and the transforms
        # delegate straight to the migration manager. Pinned because the
        # suppression this issue moves would otherwise be the only thing
        # anyone could point at for it.
        _write(enforced_vault, "guides/target.md", "---\ntitle: T\n---\n# T\n")
        _write(enforced_vault, "guides/src.md", "---\ntitle: S\n---\nSee [[target]].\n")
        # The writes above made this log, so upkeep is on.
        (enforced_vault.source_dir / "guides" / "log.md").unlink()

        enforced_vault.writer.okf_convert_links(folder="guides")
        wait_for_writer_drain(enforced_vault)

        assert not (enforced_vault.source_dir / "guides" / "log.md").exists()


@pytest.mark.medium
class TestConvertLinks:
    def test_graph_round_trips(self, vault: Vault) -> None:
        _write(vault, "guides/playbook.md", "# Playbook\nSteps.\n")
        _write(
            vault,
            "guides/plain.md",
            "# Plain\nSee [[playbook]] and [[playbook|the playbook]].\n",
        )
        before = _outlink_targets(vault, "guides/plain.md")
        assert before == {"guides/playbook.md"}

        result = vault.writer.okf_convert_links()
        wait_for_writer_drain(vault)

        assert result.files_changed == 1
        assert result.links_converted == 2
        assert result.links_skipped == 0
        # The graph is preserved edge-for-edge.
        assert _outlink_targets(vault, "guides/plain.md") == before
        body = vault.reader.read("guides/plain.md").content
        assert "[[playbook]]" not in body
        assert "[playbook](/guides/playbook.md)" in body
        assert "[the playbook](/guides/playbook.md)" in body

    def test_frontmatter_preserved(self, vault: Vault) -> None:
        # read() returns the full raw file (frontmatter included) in
        # NoteContent.content, and the converter writes it back verbatim, so
        # frontmatter — including OKF conformance fields — must survive.
        _write(vault, "target.md", "# Target\n")
        _write(
            vault,
            "note.md",
            "---\ntype: Playbook\ntags: [a, b]\nstatus: stable\n---\n"
            "# Note\nSee [[target]].\n",
        )
        vault.writer.okf_convert_links()
        wait_for_writer_drain(vault)
        read = vault.reader.read("note.md")
        assert read.frontmatter == {
            "type": "Playbook",
            "tags": ["a", "b"],
            "status": "stable",
        }
        assert "[target](/target.md)" in read.content
        assert "[[target]]" not in read.content

    def test_a_note_with_unread_frontmatter_is_left_alone(
        self, vault: Vault, source_dir: Path
    ) -> None:
        """#3225: a link in the block may be a property's value."""
        _write(vault, "target.md", "# Target\n")
        _write(vault, "note.md", "See [[target]].\n")
        _write(vault, "other.md", "See [[target]].\n")
        broken = "---\nup: [open [[target]]\n---\nSee [[target]].\n"
        (source_dir / "note.md").write_text(broken, encoding="utf-8")
        vault.index.reindex()
        result = vault.writer.okf_convert_links()
        assert (result.files_changed, result.links_converted) == (1, 1)
        assert result.links_skipped == 2
        assert (source_dir / "note.md").read_text(encoding="utf-8") == broken

    def test_unresolvable_wikilink_skipped(self, vault: Vault) -> None:
        _write(vault, "note.md", "# Note\nSee [[ghost]].\n")
        result = vault.writer.okf_convert_links()
        assert result.links_converted == 0
        assert result.links_skipped == 1
        assert result.files_changed == 0
        assert "[[ghost]]" in vault.reader.read("note.md").content

    def test_folder_scope(self, vault: Vault) -> None:
        _write(vault, "a/x.md", "# X\n")
        _write(vault, "a/y.md", "# Y\nSee [[x]].\n")
        _write(vault, "b/z.md", "# Z\nSee [[x]].\n")
        result = vault.writer.okf_convert_links(folder="a")
        wait_for_writer_drain(vault)
        assert result.files_changed == 1
        assert "[[x]]" in vault.reader.read("b/z.md").content

    def test_read_only_rejected(self, source_dir: Path) -> None:
        col = Vault(source_dir=source_dir, settings=VaultSettings(read_only=True))
        col.index.build_index()
        try:
            with pytest.raises(ReadOnlyError):
                col.writer.okf_convert_links()
        finally:
            col.close()

    def test_runs_under_write_protection(self, source_dir: Path) -> None:
        """The transform rewrites notes it has read, so the guard exempts it."""
        col = Vault(
            source_dir=source_dir,
            settings=VaultSettings(read_only=False, write_protect_existing=True),
        )
        col.index.build_index()
        try:
            _write(col, "x.md", "# X\n")
            _write(col, "y.md", "# Y\nSee [[x]].\n")

            result = col.writer.okf_convert_links()
            wait_for_writer_drain(col)

            assert result.files_changed == 1
            assert "(/x.md)" in col.reader.read("y.md").content
        finally:
            col.close()


@pytest.mark.medium
class TestGenerateIndex:
    def test_a_block_with_only_comments_is_kept_and_reported(
        self, vault: Vault
    ) -> None:
        _write(vault, "index.md", "---\n# keep me\n---\n# Old body\n")

        result = vault.writer.okf_generate_index()

        assert result.frontmatter_preserved is True
        raw = (vault.source_dir / "index.md").read_text(encoding="utf-8")
        assert raw.startswith("---\n# keep me\n---\n# Index\n")

    def test_lists_notes_and_preserves_frontmatter(self, vault: Vault) -> None:
        _write(
            vault,
            "index.md",
            '---\nokf_version: "0.2"\n---\n# Old body\n',
        )
        _write(
            vault,
            "playbook.md",
            "---\ntitle: The Playbook\ndescription: How to migrate.\n---\n# P\n",
        )
        _write(vault, "plain.md", "# Plain Note\n")

        result = vault.writer.okf_generate_index()
        wait_for_writer_drain(vault)

        assert result.path == "index.md"
        assert result.frontmatter_preserved is True
        content = vault.reader.read("index.md")
        # okf_version survived regeneration.
        assert content.frontmatter.get("okf_version") == "0.2"
        body = content.content
        assert "- [The Playbook](/playbook.md) - How to migrate." in body
        assert "- [Plain Note](/plain.md)" in body
        # index.md does not list itself.
        assert "/index.md)" not in body

    def test_keeps_the_root_frontmatter_bytes(self, vault: Vault) -> None:
        # OKF 0.3 §8.1 keeps the root block; §4 says not to re-serialize the
        # values the regeneration did not change (#2485).
        block = "---\n# the bundle\nokf_version: \"0.3\"\ntitle: 'Acme'\n---\n\n"
        _write(vault, "index.md", block + "# Old body\n")
        _write(vault, "plain.md", "# Plain Note\n")

        vault.writer.okf_generate_index()
        wait_for_writer_drain(vault)

        raw = (vault.source_dir / "index.md").read_text(encoding="utf-8")
        assert raw.startswith(block)
        assert "# Old body" not in raw
        assert "- [Plain Note](/plain.md)" in raw

    def test_lists_no_dot_path(self, vault: Vault) -> None:
        # OKF 0.3 §3.2 rule 4: a dot path is not part of the bundle (#2451).
        for path in ("a.md", "sub/b.md"):
            _write(vault, path, "# Note\n")
        # No client may write a dot path (#2602); they arrive on disk.
        for path in (".dot.md", ".hidden/x.md", "sub/.wip.md"):
            (vault.source_dir / path).parent.mkdir(parents=True, exist_ok=True)
            (vault.source_dir / path).write_text("# Note\n", encoding="utf-8")
        vault.index.reindex()
        vault.writer.okf_generate_index()
        wait_for_writer_drain(vault)
        raw = (vault.source_dir / "index.md").read_text(encoding="utf-8")
        assert "/a.md)" in raw
        assert "/." not in raw and ".hidden" not in raw
        sub = (vault.source_dir / "sub" / "index.md").read_text(encoding="utf-8")
        assert ".wip" not in sub
        assert not (vault.source_dir / ".hidden" / "index.md").exists()

    def test_regenerates_under_write_protection(self, source_dir: Path) -> None:
        """Regeneration reads the existing index.md, so the guard exempts it."""
        col = Vault(
            source_dir=source_dir,
            settings=VaultSettings(read_only=False, write_protect_existing=True),
        )
        col.index.build_index()
        try:
            _write(col, "index.md", '---\nokf_version: "0.2"\n---\n# Old body\n')
            _write(col, "plain.md", "# Plain Note\n")

            result = col.writer.okf_generate_index()
            wait_for_writer_drain(col)

            assert result.frontmatter_preserved is True
            assert "- [Plain Note](/plain.md)" in col.reader.read("index.md").content
        finally:
            col.close()

    def test_folder_index(self, vault: Vault) -> None:
        _write(vault, "guides/one.md", "# One\n")
        result = vault.writer.okf_generate_index(folder="guides")
        wait_for_writer_drain(vault)
        assert result.path == "guides/index.md"
        assert result.frontmatter_preserved is False
        assert "# guides" in vault.reader.read("guides/index.md").content

    def test_folder_index_folds_folder_spellings(self, vault: Vault) -> None:
        """A folder spelling with slashes indexes the same folder (#1103).

        The path arithmetic here slices note paths by ``len(folder) + 1``, so
        an unnormalized ``"guides/"`` built the prefix ``"guides//"`` and every
        listed entry lost its first character, while the heading derived from
        ``rsplit("/", 1)[-1]`` came out empty.
        """
        _write(vault, "guides/one.md", "# One\n")
        result = vault.writer.okf_generate_index(folder="/guides/")
        wait_for_writer_drain(vault)
        assert result.path == "guides/index.md"
        body = vault.reader.read("guides/index.md").content
        assert "# guides" in body
        assert "- [One](/guides/one.md)" in body

    def test_progressive_disclosure_one_level(self, vault: Vault) -> None:
        # index.md lists only immediate notes plus a pointer per immediate
        # subfolder — it does not flatten the whole subtree.
        _write(vault, "top.md", "# Top\n")
        _write(vault, "guides/one.md", "# One\n")
        _write(vault, "guides/sub/two.md", "# Two\n")

        vault.writer.okf_generate_index()
        wait_for_writer_drain(vault)
        root = vault.reader.read("index.md").content
        assert "- [Top](/top.md)" in root
        assert "- [guides/](/guides/index.md)" in root
        assert "/guides/one.md" not in root  # deferred to guides/index.md
        assert "/two.md" not in root

        vault.writer.okf_generate_index(folder="guides")
        wait_for_writer_drain(vault)
        guides = vault.reader.read("guides/index.md").content
        assert "- [One](/guides/one.md)" in guides
        assert "- [sub/](/guides/sub/index.md)" in guides
        assert "/two.md" not in guides  # deferred to guides/sub/index.md

    def test_creates_missing_subfolder_indexes(self, vault: Vault) -> None:
        """A pointer never names an index.md that does not exist (#1647)."""
        _write(vault, "guides/one.md", "# One\n")
        _write(vault, "guides/sub/two.md", "# Two\n")
        _write(vault, "kept/three.md", "# Three\n")
        _write(vault, "kept/index.md", "# Hand-written\n")

        result = vault.writer.okf_generate_index()
        wait_for_writer_drain(vault)

        assert result.created == ("guides/index.md", "guides/sub/index.md")
        guides = vault.reader.read("guides/index.md").content
        assert "- [One](/guides/one.md)" in guides
        assert "- [sub/](/guides/sub/index.md)" in guides
        assert "- [Two](/guides/sub/two.md)" in (
            vault.reader.read("guides/sub/index.md").content
        )
        # An existing subfolder index is pointed at, not regenerated.
        assert vault.reader.read("kept/index.md").content == "# Hand-written\n"
        assert vault.graph.get_broken_links() == []

    def test_refreshing_an_existing_index_creates_nothing(self, vault: Vault) -> None:
        _write(vault, "guides/one.md", "# One\n")
        vault.writer.okf_generate_index()
        wait_for_writer_drain(vault)

        assert vault.writer.okf_generate_index().created == ()

    def test_unreadable_subfolder_index_counts_as_present(
        self, vault: Vault, source_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An index.md that exists but cannot be read is never overwritten."""
        _write(vault, "guides/one.md", "# One\n")
        _write(vault, "guides/index.md", "# Hand-written\n")
        real_read = vault._doc_mgr.read

        def refuse(path: str, **kwargs: object) -> object:
            if path == "guides/index.md":
                raise DocumentUnreadableError(path, "permission denied")
            return real_read(path, **kwargs)

        monkeypatch.setattr(vault._doc_mgr, "read", refuse)
        result = vault.writer.okf_generate_index()

        assert result.created == ()
        text = (source_dir / "guides" / "index.md").read_text(encoding="utf-8")
        assert text == "# Hand-written\n"


class TestGenerateIndexFromTheInventory:
    """A listing is built from what the store serves, not what the index admits (#1442).

    OKF north star: generated listings "follow OKF's own rules only: the
    bundle root, the dot prefix (§3.2 rule 4), and the concept rule".
    """

    @staticmethod
    def _vault(source_dir: Path, **settings: object) -> Vault:
        col = Vault(
            source_dir=source_dir,
            settings=VaultSettings(read_only=False, **settings),  # type: ignore[arg-type]
        )
        col.index.build_index()
        return col

    @pytest.mark.medium
    def test_lists_index_excluded_notes_and_folders(self, source_dir: Path) -> None:
        _place_on(source_dir, "kept.md", "# Kept\n")
        _place_on(
            source_dir,
            "draft.md",
            "---\ntitle: A Draft\ndescription: Not searchable.\n---\n# D\n",
        )
        _place_on(source_dir, "drafts/deep.md", "# Deep\n")
        col = self._vault(source_dir, exclude_patterns=["draft.md", "drafts/**"])
        try:
            result = col.writer.okf_generate_index()
            wait_for_writer_drain(col)
            root = (source_dir / "index.md").read_text(encoding="utf-8")
            assert "- [A Draft](/draft.md) - Not searchable." in root
            assert "- [drafts/](/drafts/index.md)" in root
            assert "- [Kept](/kept.md)" in root
            assert result.created == ("drafts/index.md",)
            assert "- [Deep](/drafts/deep.md)" in (
                source_dir / "drafts" / "index.md"
            ).read_text(encoding="utf-8")
        finally:
            col.close()

    @pytest.mark.medium
    def test_lists_a_note_the_index_has_not_read(self, vault: Vault) -> None:
        _write(vault, "kept.md", "# Kept\n")
        # Placed behind the index's back: no row until the next scan.
        _place(vault, "fresh.md", "---\nheadline: Fresh\n---\n# Fresh Heading\n")
        vault.writer.okf_generate_index()
        wait_for_writer_drain(vault)
        root = (vault.source_dir / "index.md").read_text(encoding="utf-8")
        assert "- [Fresh Heading](/fresh.md)" in root

    @pytest.mark.medium
    def test_titles_an_unread_note_by_the_title_field(self, source_dir: Path) -> None:
        _place_on(source_dir, "kept.md", "# Kept\n")
        col = self._vault(source_dir, title_field="headline")
        try:
            _place(col, "fresh.md", "---\nheadline: Fresh\n---\n# Heading\n")
            col.writer.okf_generate_index()
            wait_for_writer_drain(col)
            root = (source_dir / "index.md").read_text(encoding="utf-8")
            assert "- [Fresh](/fresh.md)" in root
        finally:
            col.close()

    @pytest.mark.medium
    def test_lists_a_malformed_note_by_its_heading(self, vault: Vault) -> None:
        _write(vault, "kept.md", "# Kept\n")
        _place(vault, "broken.md", "---\ntitle: [unclosed\n---\n# Broken\n")
        vault.index.reindex()
        vault.writer.okf_generate_index()
        wait_for_writer_drain(vault)
        root = (vault.source_dir / "index.md").read_text(encoding="utf-8")
        assert "- [Broken](/broken.md)" in root

    @pytest.mark.medium
    def test_lists_a_note_missing_a_required_field(self, gated_vault: Vault) -> None:
        # REQUIRED_FIELDS decides index admission only (#1610): such a note
        # is an ordinary bundle member.
        _write(gated_vault, "kept.md", "---\ntitle: Kept\n---\n# K\n")
        _place(gated_vault, "untitled.md", "---\ndescription: D.\n---\n# Untitled\n")
        gated_vault.index.reindex()
        gated_vault.writer.okf_generate_index()
        wait_for_writer_drain(gated_vault)
        root = (gated_vault.source_dir / "index.md").read_text(encoding="utf-8")
        assert "/kept.md)" in root
        assert "- [Untitled](/untitled.md) - D." in root

    @pytest.mark.medium
    def test_leaves_out_the_templates_folder(self, source_dir: Path) -> None:
        _place_on(source_dir, "kept.md", "# Kept\n")
        _place_on(source_dir, "_templates/daily.md", "# Daily\n")
        col = self._vault(source_dir, templates_folder="_templates")
        try:
            col.writer.okf_generate_index()
            wait_for_writer_drain(col)
            root = (source_dir / "index.md").read_text(encoding="utf-8")
            assert "_templates" not in root
            assert not (source_dir / "_templates" / "index.md").exists()
        finally:
            col.close()

    @pytest.mark.medium
    def test_lists_no_note_whose_file_is_gone(self, vault: Vault) -> None:
        _write(vault, "kept.md", "# Kept\n")
        _write(vault, "gone.md", "# Gone\n")
        # Removed behind the index's back: its row is still there.
        (vault.source_dir / "gone.md").unlink()
        vault.writer.okf_generate_index()
        wait_for_writer_drain(vault)
        root = (vault.source_dir / "index.md").read_text(encoding="utf-8")
        assert "/gone.md" not in root

    @pytest.mark.medium
    def test_refuses_a_folder_whose_walk_was_incomplete(
        self, vault: Vault, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write(vault, "guides/one.md", "# One\n")
        _write(vault, "guides/index.md", "# Hand-written\n")
        real_list = vault._content.list_content

        def incomplete(**kwargs: object) -> ContentListing:
            return replace(real_list(**kwargs), complete=False)  # type: ignore[arg-type]

        monkeypatch.setattr(vault._content, "list_content", incomplete)
        with pytest.raises(VaultUnavailableError, match="'guides'"):
            vault.writer.okf_generate_index(folder="guides")
        text = (vault.source_dir / "guides" / "index.md").read_text(encoding="utf-8")
        assert text == "# Hand-written\n"

    @pytest.mark.medium
    def test_refuses_before_writing_any_subfolder_index(
        self, vault: Vault, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write(vault, "guides/one.md", "# One\n")
        real_list = vault._content.list_content

        def incomplete(**kwargs: object) -> ContentListing:
            return replace(real_list(**kwargs), complete=False)  # type: ignore[arg-type]

        monkeypatch.setattr(vault._content, "list_content", incomplete)
        with pytest.raises(VaultUnavailableError, match="the vault root"):
            vault.writer.okf_generate_index()
        assert not (vault.source_dir / "index.md").exists()
        assert not (vault.source_dir / "guides" / "index.md").exists()

    @pytest.mark.medium
    def test_an_empty_vault_gets_an_empty_listing(self, vault: Vault) -> None:
        # An empty root reads as an incomplete walk (#1791), but with nothing
        # indexed either there is nothing a listing could lose.
        result = vault.writer.okf_generate_index()
        assert (result.path, result.entries) == ("index.md", 0)

    @pytest.mark.small
    def test_lists_no_dot_path_the_store_serves(self) -> None:
        # OKF 0.3 §3.2 rule 4 holds even where an operator serves a dot path.
        notes = [
            ListedNote(
                path=path, title=path, folder="", frontmatter={}, modified_at=0.0
            )
            for path in (".wip.md", "a.md", ".hidden/b.md", "c/.d.md", "c/e.md")
        ]
        entries, subfolders = listing_entries("", notes)
        assert [link for _, link, _ in entries] == ["/a.md"]
        assert subfolders == {"c"}
        inner, _ = listing_entries("c/", notes[3:])
        assert [link for _, link, _ in inner] == ["/c/e.md"]

    @pytest.mark.medium
    def test_walks_the_store_once_per_call(
        self, vault: Vault, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write(vault, "a/b/c/note.md", "# Note\n")
        real_list = vault._content.list_content
        calls: list[object] = []

        def counted(**kwargs: object) -> ContentListing:
            calls.append(kwargs.get("folder"))
            return real_list(**kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(vault._content, "list_content", counted)
        result = vault.writer.okf_generate_index()
        assert result.created == ("a/index.md", "a/b/index.md", "a/b/c/index.md")
        assert calls == [None]


@pytest.mark.medium
class TestSeedLog:
    def test_empty_history_writes_empty_log(self, vault: Vault) -> None:
        # No git strategy in this vault → empty history.
        result = vault.writer.okf_seed_log()
        wait_for_writer_drain(vault)
        assert result.path == "log.md"
        assert result.revisions == 0
        assert vault.reader.read("log.md").content == "# Log\n"

    def test_folder_writes_to_folder_path(self, vault: Vault) -> None:
        # This vault has no git strategy, so history is empty regardless of
        # scope; the folder still chooses the write path (guides/log.md).
        _write(vault, "guides/note.md", "# Note\n")
        result = vault.writer.okf_seed_log(folder="guides")
        wait_for_writer_drain(vault)
        assert result.path == "guides/log.md"
        assert vault.reader.read("guides/log.md") is not None

    def test_folder_log_folds_folder_spellings(self, vault: Vault) -> None:
        """``log.md`` lands at the folder's real path for any spelling (#1103)."""
        _write(vault, "guides/note.md", "# Note\n")
        result = vault.writer.okf_seed_log(folder="/guides/")
        wait_for_writer_drain(vault)
        assert result.path == "guides/log.md"
        assert vault.reader.read("guides/log.md") is not None

    def test_folder_scopes_content_to_subtree(self, tmp_path: Path) -> None:
        # A git-backed vault: seeding guides/log.md includes only the commits
        # that touched guides/**, not the whole vault's history (#974).
        import subprocess

        from markdown_vault_core.git.strategy import GitWriteStrategy

        repo = tmp_path / "gitvault"
        repo.mkdir()

        def _git(*args: str) -> None:
            subprocess.run(
                ["git", "-C", str(repo), *args], capture_output=True, check=True
            )

        _git("init")
        _git("config", "user.email", "t@t.test")
        _git("config", "user.name", "T")
        (repo / "guides").mkdir()
        (repo / "notes").mkdir()
        (repo / "guides" / "a.md").write_text("# A\n")
        _git("add", ".")
        _git("commit", "-m", "guides work")
        (repo / "notes" / "b.md").write_text("# B\n")
        _git("add", ".")
        _git("commit", "-m", "notes work")

        col = Vault(
            source_dir=repo,
            settings=VaultSettings(
                read_only=False,
            ),
            git_strategy=GitWriteStrategy(),
        )
        try:
            col.index.build_index()
            result = col.writer.okf_seed_log(folder="guides")
            wait_for_writer_drain(col)
            content = col.reader.read("guides/log.md").content
            assert "- **guides work**\n" in content
            assert "notes work" not in content
            assert result.revisions == 1
        finally:
            col.close()

    def test_refuses_to_overwrite_existing_log(self, vault: Vault) -> None:
        # A log seeded with abbreviated ids counts like any other (#2502).
        old = "# Log\n\n## 2026-01-01\n\n- **write: note.md** (abc1234)\n"
        _write(vault, "log.md", old)
        with pytest.raises(FileExistsError, match=r"log\.md"):
            vault.writer.okf_seed_log()
        assert vault.reader.read("log.md").content == old


@pytest.mark.small
def test_facet_without_migration_manager_raises() -> None:
    """WriterFacet built without a migration manager rejects okf_* calls."""
    from markdown_vault_core.facets.writer import WriterFacet

    facet = WriterFacet(Mock(spec=DocumentManager))
    with pytest.raises(RuntimeError, match="migration manager"):
        facet.okf_convert_links()
    with pytest.raises(RuntimeError, match="migration manager"):
        facet.okf_generate_index()
    with pytest.raises(RuntimeError, match="migration manager"):
        facet.okf_seed_log()


@pytest.fixture
def gated_vault(source_dir: Path) -> Iterator[Vault]:
    """A vault whose index gate excludes notes without a ``title`` (#1174)."""
    col = Vault(
        source_dir=source_dir,
        settings=VaultSettings(read_only=False, required_frontmatter=["title"]),
    )
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


def _indexed_paths(vault: Vault) -> set[str]:
    return {note.path for note in vault.reader.list_documents()}


@pytest.mark.medium
class TestReservedFilesUnderRequiredFrontmatter:
    """The generators' output survives the vault's own index gate.

    Each of these fails before #1174 / #1175: the generated file carries no
    frontmatter, so the scanner classifies it as a ``missing_frontmatter``
    skip and the bundle's own navigation and history vanish from the
    enumeration surfaces while staying readable from disk.
    """

    def test_seeded_log_is_indexed(self, gated_vault: Vault) -> None:
        gated_vault.writer.okf_seed_log()
        wait_for_writer_drain(gated_vault)

        assert gated_vault.reader.read("log.md").frontmatter["title"] == "Log"
        assert "log.md" in _indexed_paths(gated_vault)

    def test_generated_index_is_indexed(self, gated_vault: Vault) -> None:
        _write(gated_vault, "note.md", "---\ntitle: A Note\n---\n# A Note\n")

        gated_vault.writer.okf_generate_index()
        wait_for_writer_drain(gated_vault)

        assert gated_vault.reader.read("index.md").frontmatter["title"] == "Index"
        assert "index.md" in _indexed_paths(gated_vault)

    def test_generated_index_is_audited_like_any_index(
        self, gated_vault: Vault
    ) -> None:
        # The seeded title keeps the file indexed, and the audit still reports
        # a folder index carrying it: the index-file rule does not ask who
        # wrote the file (#1396). The root index may carry a title (§8.1).
        _write(gated_vault, "guides/one.md", "---\ntitle: One\n---\n# One\n")

        gated_vault.writer.okf_generate_index()
        gated_vault.writer.okf_generate_index(folder="guides")
        wait_for_writer_drain(gated_vault)

        assert "guides/index.md" in _indexed_paths(gated_vault)
        report = gated_vault.reader.okf_validate()
        assert report.index_frontmatter.examples == ("guides/index.md",)

    def test_folder_index_takes_the_folder_name_as_its_title(
        self, gated_vault: Vault
    ) -> None:
        _write(gated_vault, "guides/one.md", "---\ntitle: One\n---\n# One\n")

        result = gated_vault.writer.okf_generate_index(folder="guides")
        wait_for_writer_drain(gated_vault)

        index = gated_vault.reader.read("guides/index.md")
        assert result.frontmatter_preserved is False
        assert index.frontmatter["title"] == "guides"
        # Only the bundle root declares okf_version (§8.1).
        assert "okf_version" not in index.frontmatter

    def test_root_declaration_survives_regeneration(self, gated_vault: Vault) -> None:
        _write(gated_vault, "index.md", '---\nokf_version: "0.2"\n---\n# Old\n')

        result = gated_vault.writer.okf_generate_index()
        wait_for_writer_drain(gated_vault)

        index = gated_vault.reader.read("index.md")
        assert result.frontmatter_preserved is True
        assert index.frontmatter["okf_version"] == "0.2"
        assert index.frontmatter["title"] == "Index"

    def test_an_added_required_field_keeps_the_other_bytes(
        self, gated_vault: Vault
    ) -> None:
        # The added title is spliced in; the comment and quoting stay (#2485).
        _write(
            gated_vault,
            "index.md",
            "---\n# the bundle\nokf_version: '0.3'\n---\n# Old\n",
        )

        gated_vault.writer.okf_generate_index()
        wait_for_writer_drain(gated_vault)

        raw = (gated_vault.source_dir / "index.md").read_text(encoding="utf-8")
        assert raw.startswith(
            "---\n# the bundle\nokf_version: '0.3'\ntitle: Index\n---"
        )

    def test_subfolder_stays_reachable_from_the_parent_listing(
        self, gated_vault: Vault
    ) -> None:
        """The second-order effect in #1175: a folder falling out of navigation.

        The parent's listing synthesises a sub-folder pointer only from
        entries the *index* returns. A folder whose notes are all skipped by
        the gate contributes nothing, so before the fix its generated
        ``index.md`` was skipped too and the folder became unreachable by
        navigation from the bundle root.
        """
        # Skipped by the gate: no title, so nothing under archive/ is indexed.
        _write(gated_vault, "archive/draft.md", "# Draft\n")
        gated_vault.writer.okf_generate_index(folder="archive")
        wait_for_writer_drain(gated_vault)

        gated_vault.writer.okf_generate_index()
        wait_for_writer_drain(gated_vault)

        assert (
            "- [archive/](/archive/index.md)"
            in gated_vault.reader.read("index.md").content
        )


_UNREADABLE = b"# caf\xe9 log\n"  # not UTF-8: exists, but cannot be read
_BROKEN_BLOCK = b"---\ntitle: [unclosed\n---\n# Old\n"


@pytest.mark.medium
class TestUnreadableReservedFiles:
    """An unreadable reserved file is never taken for an absent one (#1608)."""

    def test_seed_log_refuses_an_unreadable_log(
        self, vault: Vault, source_dir: Path
    ) -> None:
        (source_dir / "guides").mkdir()
        (source_dir / "guides" / "log.md").write_bytes(_UNREADABLE)
        with pytest.raises(DocumentUnreadableError):
            vault.writer.okf_seed_log(folder="guides")
        assert (source_dir / "guides" / "log.md").read_bytes() == _UNREADABLE

    @pytest.mark.parametrize("raw", [_UNREADABLE, _BROKEN_BLOCK])
    def test_generate_index_refuses_an_unreadable_index(
        self, vault: Vault, source_dir: Path, raw: bytes
    ) -> None:
        """``read`` returns a broken block as text, which must not be lost (#3253)."""
        (source_dir / "guides").mkdir()
        (source_dir / "guides" / "index.md").write_bytes(raw)
        with pytest.raises(DocumentUnreadableError):
            vault.writer.okf_generate_index(folder="guides")
        assert (source_dir / "guides" / "index.md").read_bytes() == raw


@pytest.mark.small
class TestComposeRegeneratedReserved:
    """The text a regeneration writes (#2485)."""

    BODY = "# Index\n\n- [A](/a.md)\n"

    def test_body_only_when_no_frontmatter_is_needed(self) -> None:
        from markdown_vault_core.okf import compose_regenerated_reserved

        assert compose_regenerated_reserved("---\na: 1\n---\nx", None, self.BODY) == (
            self.BODY
        )

    @pytest.mark.parametrize(
        ("frontmatter", "head"),
        [
            (None, "---\n# keep me\n---\n"),
            ({"title": "Index"}, "---\n# keep me\ntitle: Index\n---\n"),
        ],
        ids=["no-field", "added-field"],
    )
    def test_a_block_with_only_comments_is_kept(
        self, frontmatter: dict[str, str] | None, head: str
    ) -> None:
        """#3071: tools keep the comments when they write the file back."""
        from markdown_vault_core.okf import compose_regenerated_reserved

        stored = "---\n# keep me\n---\n# Old\n"
        out = compose_regenerated_reserved(stored, frontmatter, self.BODY)
        assert out == head + self.BODY

    @pytest.mark.parametrize(
        "stored",
        [
            None,
            "# No block yet\n",
            "---\ntitle: [unclosed\n---\n# Old\n",
        ],
    )
    def test_serializes_whole_when_the_stored_block_cannot_be_kept(
        self, stored: str | None
    ) -> None:
        from markdown_vault_core.okf import compose_regenerated_reserved

        out = compose_regenerated_reserved(stored, {"title": "Index"}, self.BODY)
        assert out.startswith("---\ntitle: Index\n---\n")
        assert out.rstrip().endswith(self.BODY.rstrip())

    def test_a_changed_stored_value_is_not_kept(self) -> None:
        from markdown_vault_core.okf import compose_regenerated_reserved

        stored = "---\n# c\ntitle: Old\n---\n# Old\n"
        out = compose_regenerated_reserved(stored, {"title": "New"}, self.BODY)
        assert out.startswith("---\ntitle: New\n---\n")
        assert "# c" not in out

    def test_serializing_whole_keeps_every_property(self) -> None:
        """#2951: ``handler`` was dropped and ``content`` raised."""
        from markdown_vault_core.okf import compose_regenerated_reserved

        out = compose_regenerated_reserved(
            None, {"handler": "x", "content": "y"}, self.BODY
        )
        assert out.startswith("---\nhandler: x\ncontent: y\n---\n")


@pytest.mark.medium
class TestNoCaseOnlyReservedFiles:
    """OKF 0.3 §6: "Producers SHOULD NOT make two paths that differ only by case" (#2454)."""

    def test_generate_index_refuses_beside_a_case_variant(self, vault: Vault) -> None:
        from markdown_vault_core.exceptions import InvalidRequestError

        _write(vault, "sub/Index.md", "# My index note\n")
        with pytest.raises(InvalidRequestError, match=r"sub/Index\.md"):
            vault.writer.okf_generate_index(folder="sub")
        assert sorted(p.name for p in (vault.source_dir / "sub").iterdir()) == [
            "Index.md"
        ]

    def test_a_parent_listing_skips_a_subfolder_it_cannot_index(
        self, vault: Vault
    ) -> None:
        _write(vault, "a.md", "# A\n")
        _write(vault, "sub/INDEX.md", "# Shouting\n")
        vault.writer.okf_generate_index()
        wait_for_writer_drain(vault)
        raw = (vault.source_dir / "index.md").read_text(encoding="utf-8")
        assert "/sub/" not in raw
        assert not (vault.source_dir / "sub" / "index.md").exists()

    def test_seed_log_refuses_beside_a_case_variant(self, vault: Vault) -> None:
        from markdown_vault_core.exceptions import InvalidRequestError

        _write(vault, "Log.md", "# My log note\n")
        with pytest.raises(InvalidRequestError, match=r"Log\.md"):
            vault.writer.okf_seed_log()
        assert not (vault.source_dir / "log.md").exists()

    def test_the_same_name_is_not_a_collision(self, vault: Vault) -> None:
        _write(vault, "index.md", "# Index\n")
        doc_mgr = vault._doc_mgr
        assert doc_mgr.case_only_sibling("index.md") is None
        assert doc_mgr.case_only_sibling("missing/index.md") is None


@pytest.fixture
def doubles() -> Doubles:
    return Doubles()


class Doubles:
    """The transforms over doubles, with an index that a refresh changes (#1464)."""

    def __init__(self) -> None:
        self.documents = create_autospec(DocumentManager, instance=True)
        self.documents.in_submodule.return_value = False
        self.documents.case_only_sibling.return_value = None
        self.documents.read.return_value = None
        self.links = create_autospec(LinkManager, instance=True)
        self.links.get_outlinks.return_value = []
        self.search = create_autospec(SearchManager, instance=True)
        self.migration = OkfMigrationManager(
            doc_mgr=self.documents,
            link_mgr=self.links,
            search_mgr=self.search,
            git_query_mgr=create_autospec(GitQueryManager, instance=True),
            require_built=lambda: None,
        )

    def listing(self, method: str, *, before: list[Mock], after: list[Mock]) -> None:
        """Let *method* list *before* until the index is refreshed, then *after*."""
        listed = getattr(self.search, method)
        listed.return_value = before

        def refresh() -> None:
            listed.return_value = after

        self.documents.ensure_index_current.side_effect = refresh


@pytest.mark.small
def test_links_are_converted_from_the_refreshed_index(doubles: Doubles) -> None:
    doubles.listing("list_indexed", before=[], after=[Mock(path="late.md")])
    assert doubles.migration.convert_links().notes_scanned == 1


@pytest.mark.small
def test_an_index_is_generated_from_the_refreshed_index(doubles: Doubles) -> None:
    # The listing takes a note's title from its row in the index.
    old, new = (Mock(path="a.md", title=title, frontmatter={}) for title in "XY")
    doubles.listing("list_served_notes", before=[old], after=[new])
    doubles.migration.generate_index()
    (_, content), _ = doubles.documents.write.call_args
    assert "[Y](/a.md)" in content
