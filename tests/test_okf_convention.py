"""Tests for OKF enforced-write convention maintenance (#964, design §6 5b).

Two layers:

- Unit tests of :class:`ConventionMaintainer` against fakes, covering the
  guards (operation, suppression, reserved file, inactive) and the
  failure-isolation contract (a secondary-write failure degrades to a WARNING
  and never propagates).
- Integration tests through a writable, OKF-active vault with the upkeep grants on,
  covering the real ``log.md`` append and ``index.md`` refresh riding a primary
  write. ``tests/test_okf_grants.py`` checks that each part needs its own grant.
"""

from __future__ import annotations

import logging
from datetime import date
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING, Any

import frontmatter as fm
import pytest

from markdown_vault_core._okf_convention import ConventionMaintainer
from markdown_vault_core._okf_write import okf_write_suppressed
from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.okf import ReservedFrontmatterPolicy
from markdown_vault_core.scanner import parse_frontmatter
from markdown_vault_core.types import NoteContent
from markdown_vault_core.vault import Vault, VaultSettings
from tests.conftest import wait_for_writer_drain
from tests.fixtures.logging import own_logs_at

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

_FIXED = date(2026, 8, 9)


# ---------------------------------------------------------------------------
# Unit: ConventionMaintainer guards + failure isolation (fakes)
# ---------------------------------------------------------------------------


class _FakeDetector:
    def __init__(self, active: bool) -> None:
        self._active = active

    def state(self) -> Any:
        return type("S", (), {"server_actions_active": self._active})()


class _FakeMigrate:
    def __init__(self) -> None:
        self.index_calls: list[str] = []
        self.predicates: list[Callable[[str], bool] | None] = []
        self.raise_on_index = False

    def generate_index(
        self, *, folder: str = "", designated: Callable[[str], bool] | None = None
    ) -> None:
        if self.raise_on_index:
            raise RuntimeError("boom")
        self.index_calls.append(folder)
        self.predicates.append(designated)


class _FakeDoc:
    def __init__(self) -> None:
        self.writes: list[tuple[str, str]] = []
        self.raise_on_write = False
        #: Stands in for an existing log.md: ``(body, frontmatter)`` or None.
        self.existing: tuple[str, dict[str, Any]] | None = None
        #: Why the block of ``existing`` could not be read, as ``read`` says.
        self.frontmatter_error: str | None = None

    def in_submodule(self, _path: str) -> bool:
        "Return false for a document manager without a git guard."
        return False

    def case_only_sibling(self, _path: str) -> str | None:
        "Report no case-only variant: the double models an empty folder."
        return None

    def read(self, _path: str) -> Any:
        """Model ``DocumentManager.read``: ``content`` is the *whole file*.

        The frontmatter block is serialised back into ``content`` exactly as
        the real read hands it back. A double that returned the body alone is
        what let #1391 stay green: the maintainer fed the block back to a
        ``write(frontmatter=...)``, which stacked a second one.
        """
        if self.existing is None:
            return None
        body, metadata = self.existing
        raw = fm.dumps(fm.Post(body, **metadata)) if metadata else body
        return NoteContent(
            path=_path,
            title="Log",
            folder="",
            content=raw,
            frontmatter=metadata,
            modified_at=1.0,
            frontmatter_error=self.frontmatter_error,
        )

    def write(self, path: str, content: str, *, allow_overwrite: bool) -> None:
        assert allow_overwrite
        if self.raise_on_write:
            raise RuntimeError("disk full")
        self.writes.append((path, content))


def _maintainer(
    *,
    active: bool = True,
    reserved_frontmatter: ReservedFrontmatterPolicy | None = None,
) -> tuple[ConventionMaintainer, _FakeDoc, _FakeMigrate]:
    doc, migrate = _FakeDoc(), _FakeMigrate()
    m = ConventionMaintainer(
        doc_mgr=doc,  # type: ignore[arg-type]
        okf_migrate=migrate,  # type: ignore[arg-type]
        detector=_FakeDetector(active),  # type: ignore[arg-type]
        maintain_index=True,
        generated_indexes=("**",),
        maintain_log=True,
        sync_index=lambda: None,
        today=lambda: _FIXED,
        reserved_frontmatter=reserved_frontmatter,
    )
    return m, doc, migrate


@pytest.mark.small
class TestMaintainerGuards:
    def test_write_triggers_log_and_index(self) -> None:
        m, doc, migrate = _maintainer()
        m.maintain("guides/note.md", "write")
        assert doc.writes == [
            (
                "guides/log.md",
                "# Log\n\n## 2026-08-09\n\n- **Update**: wrote `guides/note.md`\n",
            )
        ]
        assert migrate.index_calls == ["guides"]
        # Automatic generation is limited to the designation (#2380).
        assert migrate.predicates == [m.is_designated]

    def test_edit_uses_edited_verb(self) -> None:
        m, doc, _ = _maintainer()
        m.maintain("note.md", "edit")
        assert "edited `note.md`" in doc.writes[0][1]
        # Root-level note → root log.md.
        assert doc.writes[0][0] == "log.md"

    @pytest.mark.parametrize("operation", ["delete", "rename"])
    def test_non_content_operations_are_noops(self, operation: str) -> None:
        m, doc, migrate = _maintainer()
        m.maintain("note.md", operation)  # type: ignore[arg-type]
        assert doc.writes == [] and migrate.index_calls == []

    @pytest.mark.parametrize(
        "name",
        ["index.md", "log.md", "guides/log.md", ".drafts/a.md", "guides/.wip/b.md"],
    )
    def test_reserved_and_dot_path_writes_are_noops(self, name: str) -> None:
        # OKF 0.3 §3.2 rule 4: a dot path is not part of the bundle (#2451).
        m, doc, migrate = _maintainer()
        m.maintain(name, "write")
        assert doc.writes == [] and migrate.index_calls == []

    def test_inactive_vault_is_a_noop(self) -> None:
        m, doc, migrate = _maintainer(active=False)
        m.maintain("note.md", "write")
        assert doc.writes == [] and migrate.index_calls == []

    def test_suppressed_write_is_a_noop(self) -> None:
        m, doc, migrate = _maintainer()
        with okf_write_suppressed():
            m.maintain("note.md", "write")
        assert doc.writes == [] and migrate.index_calls == []


def _maintain(m: ConventionMaintainer, path: str) -> None:
    m.maintain(path, "write")


def _refresh(m: ConventionMaintainer, path: str) -> None:
    m.refresh_indexes(["guides"], trigger_paths=[path])


@pytest.mark.small
class TestMaintainerNativePathGuard:
    """The reserved-file guard keeps the caller's native ``Path`` parsing (#1268).

    No Windows host runs this suite, so ``PureWindowsPath`` stands in for the
    module's ``Path`` to model a native backslash path a Windows caller accepts.
    """

    @pytest.mark.parametrize("entry", [_maintain, _refresh])
    @pytest.mark.parametrize("path", [r"guides\index.md", r"guides\log.md"])
    def test_windows_reserved_path_triggers_nothing(
        self, monkeypatch: pytest.MonkeyPatch, entry: Any, path: str
    ) -> None:
        monkeypatch.setattr("markdown_vault_core._okf_convention.Path", PureWindowsPath)
        m, doc, migrate = _maintainer()
        entry(m, path)
        assert doc.writes == [] and migrate.index_calls == []

    @pytest.mark.parametrize("entry", [_maintain, _refresh])
    def test_windows_note_path_still_triggers(
        self, monkeypatch: pytest.MonkeyPatch, entry: Any
    ) -> None:
        monkeypatch.setattr("markdown_vault_core._okf_convention.Path", PureWindowsPath)
        m, doc, migrate = _maintainer()
        entry(m, r"guides\note.md")
        assert doc.writes or migrate.index_calls


@pytest.mark.small
class TestMaintainerFailureIsolation:
    def test_index_failure_does_not_block_log_or_raise(self) -> None:
        m, doc, migrate = _maintainer()
        migrate.raise_on_index = True
        m.maintain("note.md", "write")  # must not raise
        # The log append happened before the index refresh failed.
        assert doc.writes and doc.writes[0][0] == "log.md"

    def test_log_failure_does_not_block_index_or_raise(self) -> None:
        m, doc, migrate = _maintainer()
        doc.raise_on_write = True
        m.maintain("note.md", "write")  # must not raise
        # Log write raised, but the index refresh still ran.
        assert migrate.index_calls == [""]


@pytest.mark.small
class TestMaintainedLogFrontmatter:
    """The maintained ``log.md`` keeps satisfying the vault's index gate (#1174).

    ``_append_log`` is a read-modify-write, so the log's frontmatter has to be
    carried across the rewrite explicitly — the maintainer runs on *every*
    enforced write, so getting this wrong strips it again after each save.
    ``read()`` returns the whole file, block included, so the block also has
    to come *off* the text before the append, or a second one stacks (#1391).
    """

    def test_unconfigured_vault_writes_no_frontmatter(self) -> None:
        m, doc, _ = _maintainer()
        m.maintain("note.md", "write")
        assert "---" not in doc.writes[0][1]

    def test_hand_authored_frontmatter_survives_the_rewrite(self) -> None:
        m, doc, _ = _maintainer()
        doc.existing = ("# Log\n", {"title": "Change history", "type": "log"})
        m.maintain("note.md", "write")
        assert parse_frontmatter(doc.writes[0][1]).metadata == {
            "title": "Change history",
            "type": "log",
        }
        # ...and stays the only block (#1391).
        assert doc.writes[0][1].count("---") == 2

    def test_an_empty_block_is_dropped_on_an_unconfigured_vault(self) -> None:
        """A block with no keys does not survive the rewrite, deliberately.

        Taking the block off is unconditional; putting one back is the
        policy's call, and with no required fields it returns ``None``. So a
        hand-seeded ``---\n---`` goes away on the next append. It carried
        nothing, and leaving it in the body is what stacks (#1391) — a block
        with keys is still carried across, which is the case #1174 is about.
        """
        m, doc, _ = _maintainer()
        doc.existing = ("---\n---\n# Log\n", {})
        m.maintain("note.md", "write")
        assert "---" not in doc.writes[0][1]

    def test_required_field_is_seeded_on_a_fresh_log(self) -> None:
        m, doc, _ = _maintainer(
            reserved_frontmatter=ReservedFrontmatterPolicy(required_fields=("title",))
        )
        m.maintain("note.md", "write")
        assert parse_frontmatter(doc.writes[0][1]).metadata == {"title": "Log"}

    def test_a_required_field_replaces_an_empty_block(self) -> None:
        """An empty block carries no keys but is still a block (#1391)."""
        m, doc, _ = _maintainer(
            reserved_frontmatter=ReservedFrontmatterPolicy(required_fields=("title",))
        )
        doc.existing = ("---\n---\n# Log\n", {})
        m.maintain("note.md", "write")
        assert parse_frontmatter(doc.writes[0][1]).metadata == {"title": "Log"}
        assert doc.writes[0][1].count("---") == 2

    def test_a_block_with_only_comments_stays(self) -> None:
        """#3071: the append deleted the author's comments."""
        m, doc, _ = _maintainer()
        doc.existing = ("---\n# keep me\n---\n# Log\n", {})
        m.maintain("note.md", "write")
        assert doc.writes[0][1].startswith("---\n# keep me\n---\n# Log\n\n## ")

    def test_a_block_that_does_not_parse_leaves_the_log_alone(self) -> None:
        """#3253: read returns it as text; the append would cut it off."""
        m, doc, _ = _maintainer()
        doc.existing = ("---\ntitle: [open\n---\n# Log\n", {})
        doc.frontmatter_error = "line 3: bad"
        m.maintain("note.md", "write")
        assert doc.writes == []


# ---------------------------------------------------------------------------
# Integration through a writable, OKF-active vault
# ---------------------------------------------------------------------------

_ROOT_INDEX = '---\nokf_version: "0.2"\ntitle: Root\n---\n# Root\n'


def _build_vault(
    source: Path,
    *,
    okf_write: bool,
    maintain: bool | None = None,
    okf_mode: str = "on",
    required_frontmatter: list[str] | None = None,
) -> Vault:
    # Upkeep is its own grant (#2380); by default these tests grant it
    # together with stamping, as OKF_WRITE alone did before.
    upkeep = okf_write if maintain is None else maintain
    col = Vault(
        source_dir=source,
        settings=VaultSettings(
            read_only=False,
            okf_mode=okf_mode,
            okf_write=okf_write,
            okf_maintain_index=upkeep,
            okf_generated_indexes=("**",),
            okf_maintain_log=upkeep,
            required_frontmatter=required_frontmatter,
        ),
    )
    col.index.build_index()
    return col


@pytest.fixture
def enforced_vault(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "vault"
    (root / "guides").mkdir(parents=True)
    (root / "index.md").write_text(_ROOT_INDEX, encoding="utf-8")
    col = _build_vault(root, okf_write=True)
    try:
        yield col
    finally:
        col.close()


def _content(vault: Vault, path: str) -> str | None:
    note = vault.reader.read(path)
    return note.content if note is not None else None


@pytest.mark.medium
class TestConventionMaintenanceIntegration:
    def test_write_creates_folder_log_and_index(self, enforced_vault: Vault) -> None:
        enforced_vault.writer.write("guides/playbook.md", "# Playbook\n\nSteps.\n")
        wait_for_writer_drain(enforced_vault)
        log = _content(enforced_vault, "guides/log.md")
        assert log is not None
        assert "## " + date.today().isoformat() in log
        assert "wrote `guides/playbook.md`" in log
        index = _content(enforced_vault, "guides/index.md")
        assert index is not None
        # The drain makes the just-written note appear in the refreshed listing.
        assert "[Playbook](/guides/playbook.md)" in index

    def test_upkeep_creates_no_case_variant_of_a_reserved_file(
        self, enforced_vault: Vault, caplog: pytest.LogCaptureFixture
    ) -> None:
        # A user's Index.md and Log.md never gain index.md / log.md beside
        # them (OKF 0.3 §6, #2454); the skip is an INFO line.
        root = enforced_vault.source_dir
        (root / "guides" / "Index.md").write_text("# Mine\n", encoding="utf-8")
        (root / "guides" / "Log.md").write_text("# Mine too\n", encoding="utf-8")
        enforced_vault.index.build_index()
        with own_logs_at(caplog, logging.INFO):
            enforced_vault.writer.write("guides/a.md", "# A\n")
            wait_for_writer_drain(enforced_vault)
        assert sorted(p.name for p in (root / "guides").iterdir()) == [
            "Index.md",
            "Log.md",
            "a.md",
        ]
        skips = [r for r in caplog.records if "reason=case_collision" in r.getMessage()]
        assert {r.levelno for r in skips} == {logging.INFO}
        skipped = {r.args[0] for r in skips if isinstance(r.args, tuple)}
        assert {"guides/log.md", "guides/index.md"} <= skipped

    def test_log_and_index_upkeep_survive_write_protection(
        self, tmp_path: Path
    ) -> None:
        """Convention upkeep rewrites files it has read, so the guard exempts it."""
        root = tmp_path / "protected_vault"
        (root / "guides").mkdir(parents=True)
        (root / "index.md").write_text(_ROOT_INDEX, encoding="utf-8")
        col = Vault(
            source_dir=root,
            settings=VaultSettings(
                read_only=False,
                write_protect_existing=True,
                okf_mode="on",
                okf_write=True,
                okf_maintain_index=True,
                okf_generated_indexes=("**",),
                okf_maintain_log=True,
            ),
        )
        col.index.build_index()
        try:
            col.writer.write("guides/a.md", "# A\n")
            wait_for_writer_drain(col)
            col.writer.write("guides/b.md", "# B\n")
            wait_for_writer_drain(col)

            log = _content(col, "guides/log.md")
            assert log is not None
            assert log.count("- **Update**:") == 2
        finally:
            col.close()

    def test_concurrent_writes_do_not_lose_log_entries(
        self, enforced_vault: Vault
    ) -> None:
        # Concurrent writes into the same folder each append to guides/log.md.
        # The shared write lock serialises the read-modify-write, so every
        # bullet survives (no lost update).
        import concurrent.futures

        n = 8

        def _write(i: int) -> None:
            enforced_vault.writer.write(f"guides/n{i}.md", f"# N{i}\n")

        with concurrent.futures.ThreadPoolExecutor(max_workers=n) as pool:
            list(pool.map(_write, range(n)))
        wait_for_writer_drain(enforced_vault)
        log = _content(enforced_vault, "guides/log.md")
        assert log is not None
        assert log.count("- **Update**:") == n
        for i in range(n):
            assert f"wrote `guides/n{i}.md`" in log


@pytest.mark.medium
class TestUpkeepUnderRequiredFrontmatter:
    """End-to-end for #1174 on the path that runs on every save.

    The one-shot ``okf_seed_log`` is not the only generator of a reserved
    ``log.md``: with the log grant on, the maintainer creates and rewrites it
    after every content write. Under a required-field gate that made the
    bundle's own history and navigation permanently unlistable, and repairing
    the files by hand did not survive the next save.
    """

    def test_maintained_reserved_files_are_indexed(self, tmp_path: Path) -> None:
        root = tmp_path / "gated_vault"
        (root / "guides").mkdir(parents=True)
        (root / "index.md").write_text(_ROOT_INDEX, encoding="utf-8")
        col = _build_vault(root, okf_write=True, required_frontmatter=["title"])
        try:
            col.writer.write("guides/playbook.md", "---\ntitle: P\n---\n# P\n")
            wait_for_writer_drain(col)

            assert col.reader.read("guides/log.md").frontmatter["title"] == "Log"
            indexed = {note.path for note in col.reader.list_documents()}
            assert {"guides/log.md", "guides/index.md"} <= indexed
        finally:
            col.close()

    def test_repeated_writes_keep_exactly_one_frontmatter_block(
        self, tmp_path: Path
    ) -> None:
        """#1391: the read-modify-write stacked one block per write.

        ``read()`` hands back the whole file, frontmatter included; the append
        passed that straight to ``write(frontmatter=...)``, which serialises a
        fresh block above whatever it is given. Three writes, three blocks.
        """
        root = tmp_path / "gated_vault_thrice"
        (root / "guides").mkdir(parents=True)
        (root / "index.md").write_text(_ROOT_INDEX, encoding="utf-8")
        col = _build_vault(root, okf_write=True, required_frontmatter=["title"])
        try:
            for name in ("a", "b", "c"):
                col.writer.write(
                    f"guides/{name}.md", f"---\ntitle: {name}\n---\n# {name}\n"
                )
                wait_for_writer_drain(col)

            text = (root / "guides" / "log.md").read_text(encoding="utf-8")
            assert text.count("title: Log") == 1
            assert text.count("- **Update**:") == 3
            assert "guides/log.md" in {n.path for n in col.reader.list_documents()}
        finally:
            col.close()


@pytest.mark.medium
def test_unreadable_folder_log_is_not_overwritten(enforced_vault: Vault) -> None:
    """Log upkeep never takes an unreadable log.md for an absent one (#1608)."""
    log = enforced_vault.source_dir / "guides" / "log.md"
    unreadable = b"# caf\xe9 log\n"
    log.write_bytes(unreadable)
    enforced_vault.writer.write("guides/playbook.md", "# Playbook\n\nSteps.\n")
    wait_for_writer_drain(enforced_vault)
    assert log.read_bytes() == unreadable


# ---------------------------------------------------------------------------
# #1609: delete / rename / move_folder refresh the affected index.md files
# ---------------------------------------------------------------------------


def _index_links_broken(vault: Vault) -> list[str]:
    """Broken links whose source is a generated index.md."""
    return [
        f"{b.source_path} -> {b.target_path}"
        for b in vault.graph.get_broken_links()
        if b.source_path.endswith("index.md")
    ]


@pytest.mark.medium
class TestIndexRefreshOnStructuralChanges:
    def test_delete_drops_the_note_from_its_folder_index(
        self, enforced_vault: Vault
    ) -> None:
        enforced_vault.writer.write("guides/a.md", "# A\n\nx\n")
        enforced_vault.writer.write("guides/b.md", "# B\n\ny\n")
        enforced_vault.writer.delete("guides/a.md")
        wait_for_writer_drain(enforced_vault)
        index = _content(enforced_vault, "guides/index.md") or ""
        assert "/guides/a.md" not in index
        assert "/guides/b.md" in index
        assert _index_links_broken(enforced_vault) == []

    def test_rename_across_folders_updates_both_indexes(
        self, enforced_vault: Vault
    ) -> None:
        enforced_vault.writer.write("guides/a.md", "# A\n\nx\n")
        enforced_vault.writer.write("other/keep.md", "# Keep\n\nk\n")
        enforced_vault.writer.rename("guides/a.md", "other/a.md")
        wait_for_writer_drain(enforced_vault)
        assert "/guides/a.md" not in (_content(enforced_vault, "guides/index.md") or "")
        assert "/other/a.md" in (_content(enforced_vault, "other/index.md") or "")
        assert _index_links_broken(enforced_vault) == []

    def test_move_folder_refreshes_the_moved_subtree_and_both_parents(
        self, enforced_vault: Vault
    ) -> None:
        enforced_vault.writer.write("guides/sub/a.md", "# A\n\nx\n")
        enforced_vault.writer.write("guides/sub/child/c.md", "# C\n\nx\n")
        enforced_vault.writer.write("guides/top.md", "# Top\n\nt\n")
        enforced_vault.writer.write("archive/old.md", "# Old\n\no\n")
        # The move itself rewrites links; only a refresh replaces this text.
        nested = enforced_vault.source_dir / "guides/sub/child/index.md"
        nested.write_text("# Stale\n", encoding="utf-8")
        enforced_vault.writer.move_folder("guides/sub", "archive/sub")
        wait_for_writer_drain(enforced_vault)
        moved = _content(enforced_vault, "archive/sub/index.md") or ""
        assert "/archive/sub/a.md" in moved
        assert "/guides/sub/" not in moved
        child = _content(enforced_vault, "archive/sub/child/index.md") or ""
        assert "/archive/sub/child/c.md" in child
        assert "# Stale" not in child
        assert "sub/index.md" not in (_content(enforced_vault, "guides/index.md") or "")
        assert "sub/index.md" in (_content(enforced_vault, "archive/index.md") or "")
        assert _index_links_broken(enforced_vault) == []


@pytest.mark.small
class TestRefreshIndexesGuards:
    def _maintainer(
        self, *, active: bool = True
    ) -> tuple[ConventionMaintainer, _FakeMigrate]:
        migrate = _FakeMigrate()
        maintainer = ConventionMaintainer(
            doc_mgr=_FakeDoc(),  # type: ignore[arg-type]
            okf_migrate=migrate,  # type: ignore[arg-type]
            detector=_FakeDetector(active),  # type: ignore[arg-type]
            maintain_index=True,
            generated_indexes=("**",),
            maintain_log=True,
        )
        return maintainer, migrate

    def test_each_folder_is_refreshed_once_in_order(self) -> None:
        maintainer, migrate = self._maintainer()
        maintainer.refresh_indexes(["b", "a", "b", ""], trigger_paths=["b/x.md"])
        assert migrate.index_calls == ["b", "a", ""]

    def test_a_folder_with_a_case_variant_is_not_refreshed(self) -> None:
        # OKF 0.3 §6, #2454: no index.md beside a user's Index.md.
        doc = _FakeDoc()
        doc.case_only_sibling = lambda path: (  # type: ignore[method-assign]
            "a/Index.md" if path == "a/index.md" else None
        )
        migrate = _FakeMigrate()
        maintainer = ConventionMaintainer(
            doc_mgr=doc,  # type: ignore[arg-type]
            okf_migrate=migrate,  # type: ignore[arg-type]
            detector=_FakeDetector(True),  # type: ignore[arg-type]
            maintain_index=True,
            generated_indexes=("**",),
            maintain_log=True,
        )
        maintainer.refresh_indexes(["a", "b"], trigger_paths=["a/x.md"])
        assert migrate.index_calls == ["b"]

    def test_inactive_vault_is_a_noop(self) -> None:
        maintainer, migrate = self._maintainer(active=False)
        maintainer.refresh_indexes(["a"], trigger_paths=["a/x.md"])
        assert migrate.index_calls == []

    def test_suppressed_change_is_a_noop(self) -> None:
        maintainer, migrate = self._maintainer()
        with okf_write_suppressed():
            maintainer.refresh_indexes(["a"], trigger_paths=["a/x.md"])
        assert migrate.index_calls == []

    @pytest.mark.parametrize("path", ["a/index.md", "a/.wip/x.md"])
    def test_a_reserved_or_dot_path_change_triggers_nothing(self, path: str) -> None:
        """A reserved-file change never triggers its own regeneration (#1414)."""
        maintainer, migrate = self._maintainer()
        maintainer.refresh_indexes(["a"], trigger_paths=[path])
        assert migrate.index_calls == []

    def test_one_failure_does_not_stop_the_others(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        maintainer, migrate = self._maintainer()
        migrate.raise_on_index = True
        maintainer.refresh_indexes(["a", "b"], trigger_paths=["a/x.md"])
        assert migrate.index_calls == []  # both attempted, both raised, none raised out
        failures = [
            r for r in caplog.records if r.msg.startswith("okf_convention_index_failed")
        ]
        assert len(failures) == 2
        assert all(r.levelno == logging.WARNING and r.exc_info for r in failures)


class TestMaintainerFolderWalks:
    def _maintainer(
        self, source_dir: Path | None, doc: _FakeDoc | None = None
    ) -> ConventionMaintainer:
        return ConventionMaintainer(
            doc_mgr=doc or _FakeDoc(),  # type: ignore[arg-type]
            okf_migrate=_FakeMigrate(),  # type: ignore[arg-type]
            detector=_FakeDetector(True),  # type: ignore[arg-type]
            maintain_index=True,
            generated_indexes=("**",),
            maintain_log=True,
            source_dir=source_dir,
        )

    @pytest.mark.medium
    @pytest.mark.parametrize(
        ("root", "expected"),
        [
            ("b", ["b", "b/alpha", "b/subway", "b/subway/deep"]),
            ("b/sub", []),
            ("b/sub/deeper", []),
            ("", ["", "b", "b/alpha", "b/subway", "b/subway/deep"]),
        ],
    )
    def test_subtree_folders_omits_submodules(
        self, tmp_path: Path, root: str, expected: list[str]
    ) -> None:
        for rel in ("b/sub/deeper", "b/subway/deep", "b/alpha"):
            (tmp_path / rel).mkdir(parents=True)
        doc = _FakeDoc()
        doc.in_submodule = lambda path: f"{path}/".startswith("b/sub/")  # type: ignore[method-assign]
        assert self._maintainer(tmp_path, doc).subtree_folders(root) == expected

    @pytest.mark.medium
    def test_subtree_folders_skips_hidden_folders(self, tmp_path: Path) -> None:
        for rel in ("a/b/c", "a/.git/objects", "a/d"):
            (tmp_path / rel).mkdir(parents=True)
        assert self._maintainer(tmp_path).subtree_folders("a") == [
            "a",
            "a/b",
            "a/d",
            "a/b/c",
        ]

    @pytest.mark.small
    def test_without_a_vault_directory_only_the_root_is_known(self) -> None:
        maintainer = self._maintainer(None)
        assert maintainer.subtree_folders("a") == ["a"]
        assert maintainer.indexed_anchor("a/b") == "a/b"

    @pytest.mark.medium
    def test_indexed_anchor_is_the_nearest_indexed_level(self, tmp_path: Path) -> None:
        (tmp_path / "a" / "b" / "c").mkdir(parents=True)
        (tmp_path / "a" / "index.md").write_text("# a\n", encoding="utf-8")
        maintainer = self._maintainer(tmp_path)
        assert maintainer.indexed_anchor("a/b/c") == "a"
        assert maintainer.indexed_anchor("x/y") == ""

    @pytest.mark.small
    def test_a_refused_stat_counts_as_indexed(
        self, absent_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The refresh is attempted and logs its own failure (#1625)."""

        def refuse(path: Path) -> bool:
            raise PermissionError(path)

        monkeypatch.setattr(
            "markdown_vault_core._okf_convention.is_regular_file", refuse
        )
        assert self._maintainer(absent_dir).indexed_anchor("a/b") == "a/b"


@pytest.mark.medium
class TestIndexRefreshEdgeCases:
    def test_move_reserved_named_folders_preserves_handwritten_index(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "vault"
        (root / "index.md").mkdir(parents=True)
        (root / "index.md/note.md").write_text("# Note\n", encoding="utf-8")
        (root / "index.md/index.md").write_text(
            "# Precious index\n\nUnique hand-written content.\n", encoding="utf-8"
        )
        vault = Vault(
            source_dir=root,
            settings=VaultSettings(
                read_only=False,
                okf_mode="on",
                okf_maintain_index=True,
                okf_generated_indexes=("**",),
                okf_maintain_log=True,
            ),
        )
        vault.index.build_index()
        try:
            vault.writer.move_folder("index.md/", "log.md/")
            wait_for_writer_drain(vault)
            assert (root / "log.md/note.md").is_file()
            assert "Unique hand-written content." in (
                root / "log.md/index.md"
            ).read_text(encoding="utf-8")
        finally:
            vault.close()

    def test_renaming_a_note_onto_a_reserved_name_keeps_its_body(
        self, enforced_vault: Vault
    ) -> None:
        """No regeneration may overwrite the file the rename would place.

        Under ``**`` every listing is generated, so the rename is refused
        before it lands (#1419) and the note keeps its body where it was.
        """
        enforced_vault.writer.write("guides/a.md", "# A\n\nbody A precious\n")
        with pytest.raises(InvalidRequestError, match="new_path"):
            enforced_vault.writer.rename("guides/a.md", "newf/index.md")
        wait_for_writer_drain(enforced_vault)
        assert "body A precious" in (_content(enforced_vault, "guides/a.md") or "")
        assert _content(enforced_vault, "newf/index.md") is None

    def test_writing_into_a_new_nested_folder_lists_every_level(
        self, enforced_vault: Vault
    ) -> None:
        enforced_vault.writer.write("new/sub/a.md", "# A\n\nx\n")
        wait_for_writer_drain(enforced_vault)
        assert "(/new/index.md)" in (_content(enforced_vault, "index.md") or "")
        assert "(/new/sub/index.md)" in (_content(enforced_vault, "new/index.md") or "")
        assert "/new/sub/a.md" in (_content(enforced_vault, "new/sub/index.md") or "")
        assert _index_links_broken(enforced_vault) == []

    def test_renaming_a_reserved_file_triggers_nothing(
        self, enforced_vault: Vault
    ) -> None:
        """A reserved-file change never triggers its own regeneration (#1414).

        A generated listing refuses the rename (#1419), so the reserved file
        renamed here is the log.
        """
        enforced_vault.writer.write("guides/a.md", "# A\n\nx\n")
        wait_for_writer_drain(enforced_vault)
        index_before = _content(enforced_vault, "guides/index.md")
        enforced_vault.writer.rename("guides/log.md", "guides/was-log.md")
        wait_for_writer_drain(enforced_vault)
        assert _content(enforced_vault, "guides/log.md") is None
        assert _content(enforced_vault, "guides/index.md") == index_before

    def test_renaming_a_note_onto_a_log_lists_nothing(
        self, enforced_vault: Vault
    ) -> None:
        """The new name is reserved, so its folder gets no listing (#1414)."""
        enforced_vault.writer.write("guides/a.md", "# A\n\nx\n")
        enforced_vault.writer.rename("guides/a.md", "fresh/log.md")
        wait_for_writer_drain(enforced_vault)
        assert _content(enforced_vault, "fresh/log.md") is not None
        assert _content(enforced_vault, "fresh/index.md") is None

    def test_rename_into_a_nested_new_folder_leaves_no_broken_pointer(
        self, enforced_vault: Vault
    ) -> None:
        enforced_vault.writer.write("guides/a.md", "# A\n\nx\n")
        enforced_vault.writer.rename("guides/a.md", "deep/er/a.md")
        wait_for_writer_drain(enforced_vault)
        assert "/deep/er/a.md" in (_content(enforced_vault, "deep/er/index.md") or "")
        assert "(/deep/index.md)" in (_content(enforced_vault, "index.md") or "")
        assert _index_links_broken(enforced_vault) == []

    def test_move_folder_into_a_nested_new_parent_leaves_no_broken_pointer(
        self, enforced_vault: Vault
    ) -> None:
        enforced_vault.writer.write("guides/sub/a.md", "# A\n\nx\n")
        enforced_vault.writer.move_folder("guides/sub", "top/sub")
        wait_for_writer_drain(enforced_vault)
        assert "(/top/index.md)" in (_content(enforced_vault, "index.md") or "")
        top = _content(enforced_vault, "top/index.md") or ""
        assert "(/top/sub/index.md)" in top
        assert _index_links_broken(enforced_vault) == []
