"""Tests for OKF enforced-write convention maintenance (#964, design §6 5b).

Two layers:

- Unit tests of :class:`ConventionMaintainer` against fakes, covering the
  guards (operation, suppression, reserved file, inactive) and the
  failure-isolation contract (a secondary-write failure degrades to a WARNING
  and never propagates).
- Integration tests through a writable, OKF-active vault with the upkeep grants on,
  covering the real ``log.md`` append and ``index.md`` refresh riding a primary
  write, and that the layer stays off when disabled.
"""

from __future__ import annotations

import logging
from datetime import date
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock, call

import frontmatter as fm
import pytest

from markdown_vault_mcp._okf_convention import ConventionMaintainer
from markdown_vault_mcp._okf_write import okf_write_suppressed
from markdown_vault_mcp.exceptions import InvalidRequestError
from markdown_vault_mcp.git.strategy import GitWriteSettings, GitWriteStrategy
from markdown_vault_mcp.okf import ReservedFrontmatterPolicy
from markdown_vault_mcp.vault import Vault, VaultSettings
from tests.conftest import wait_for_writer_drain
from tests.fixtures.git import make_superproject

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
        self.write_kwargs: list[dict[str, object]] = []
        self.raise_on_write = False
        #: Stands in for an existing log.md: ``(body, frontmatter)`` or None.
        self.existing: tuple[str, dict[str, Any]] | None = None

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
        return type("N", (), {"content": raw, "frontmatter": metadata})()

    def write(self, path: str, content: str, **kw: object) -> None:
        if self.raise_on_write:
            raise RuntimeError("disk full")
        self.writes.append((path, content))
        self.write_kwargs.append(kw)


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

    @pytest.mark.parametrize("name", ["index.md", "log.md", "guides/log.md"])
    def test_reserved_file_writes_are_noops(self, name: str) -> None:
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
        monkeypatch.setattr("markdown_vault_mcp._okf_convention.Path", PureWindowsPath)
        m, doc, migrate = _maintainer()
        entry(m, path)
        assert doc.writes == [] and migrate.index_calls == []

    @pytest.mark.parametrize("entry", [_maintain, _refresh])
    def test_windows_note_path_still_triggers(
        self, monkeypatch: pytest.MonkeyPatch, entry: Any
    ) -> None:
        monkeypatch.setattr("markdown_vault_mcp._okf_convention.Path", PureWindowsPath)
        m, doc, migrate = _maintainer()
        entry(m, r"guides\note.md")
        assert doc.writes or migrate.index_calls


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


class TestMaintainedLogFrontmatter:
    """The maintained ``log.md`` keeps satisfying the vault's index gate (#1174).

    ``_append_log`` is a read-modify-write, so the log's frontmatter has to be
    carried across the rewrite explicitly — the maintainer runs on *every*
    enforced write, so getting this wrong strips it again after each save.
    ``read()`` returns the whole file, block included, and ``write()`` puts
    the ``frontmatter=`` mapping above the body it is given, so the block also
    has to come *off* the text before the append (#1391).
    """

    def test_unconfigured_vault_writes_no_frontmatter(self) -> None:
        m, doc, _ = _maintainer()
        m.maintain("note.md", "write")
        assert doc.write_kwargs[0]["frontmatter"] is None

    def test_hand_authored_frontmatter_survives_the_rewrite(self) -> None:
        m, doc, _ = _maintainer()
        doc.existing = ("# Log\n", {"title": "Change history", "type": "log"})
        m.maintain("note.md", "write")
        assert doc.write_kwargs[0]["frontmatter"] == {
            "title": "Change history",
            "type": "log",
        }
        # ...and comes off the text, or write() serialises a second block
        # above the one still in it (#1391).
        assert "---" not in doc.writes[0][1]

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
        assert doc.write_kwargs[0]["frontmatter"] is None
        assert "---" not in doc.writes[0][1]

    def test_required_field_is_seeded_on_a_fresh_log(self) -> None:
        m, doc, _ = _maintainer(
            reserved_frontmatter=ReservedFrontmatterPolicy(required_fields=("title",))
        )
        m.maintain("note.md", "write")
        assert doc.write_kwargs[0]["frontmatter"] == {"title": "Log"}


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

    def test_a_dot_path_write_gets_no_log_or_listing(
        self, enforced_vault: Vault
    ) -> None:
        # OKF 0.3 §3.2 rule 4: a dot path is not part of the bundle (#2451),
        # and no client may write one (#2602).
        for path in (".drafts/a.md", "guides/.wip/b.md"):
            with pytest.raises(InvalidRequestError, match="closed to clients"):
                enforced_vault.writer.write(path, "# A\n")
        wait_for_writer_drain(enforced_vault)
        root = enforced_vault.source_dir
        for folder in (".drafts", "guides/.wip", "guides"):
            assert not (root / folder / "log.md").exists()
            assert not (root / folder / "index.md").exists()

    def test_moving_a_note_into_a_dot_folder_refreshes_no_dot_listing(
        self, enforced_vault: Vault
    ) -> None:
        enforced_vault.writer.write("guides/a.md", "# A\n")
        wait_for_writer_drain(enforced_vault)
        with pytest.raises(InvalidRequestError, match="closed to clients"):
            enforced_vault.writer.rename("guides/a.md", ".drafts/a.md")
        wait_for_writer_drain(enforced_vault)
        assert not (enforced_vault.source_dir / ".drafts").exists()
        listing = _content(enforced_vault, "guides/index.md")
        assert listing is not None and "/guides/a.md" in listing

    def test_upkeep_creates_no_case_variant_of_a_reserved_file(
        self, enforced_vault: Vault, caplog: pytest.LogCaptureFixture
    ) -> None:
        # A user's Index.md and Log.md never gain index.md / log.md beside
        # them (OKF 0.3 §6, #2454); the skip is an INFO line.
        root = enforced_vault.source_dir
        (root / "guides" / "Index.md").write_text("# Mine\n", encoding="utf-8")
        (root / "guides" / "Log.md").write_text("# Mine too\n", encoding="utf-8")
        enforced_vault.index.build_index()
        with caplog.at_level(logging.INFO, logger="markdown_vault_mcp"):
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

    def test_second_same_day_write_appends_bullet(self, enforced_vault: Vault) -> None:
        enforced_vault.writer.write("guides/a.md", "# A\n")
        wait_for_writer_drain(enforced_vault)
        enforced_vault.writer.write("guides/b.md", "# B\n")
        wait_for_writer_drain(enforced_vault)
        log = _content(enforced_vault, "guides/log.md")
        assert log is not None
        assert log.count("- **Update**:") == 2
        assert "wrote `guides/a.md`" in log and "wrote `guides/b.md`" in log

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

    def test_reserved_files_are_not_provenance_stamped(
        self, enforced_vault: Vault
    ) -> None:
        enforced_vault.writer.write("guides/note.md", "# N\n")
        wait_for_writer_drain(enforced_vault)
        # The secondary writes are suppressed: no generated/verified churn.
        log_note = enforced_vault.reader.read("guides/log.md")
        index_note = enforced_vault.reader.read("guides/index.md")
        assert log_note is not None and "generated" not in log_note.frontmatter
        assert index_note is not None and "generated" not in index_note.frontmatter

    def test_editing_a_reserved_file_does_not_recurse(
        self, enforced_vault: Vault
    ) -> None:
        # A direct write to a reserved file must not itself trigger maintenance
        # (which would append a log entry about the log). Seed a note first.
        # The designated index.md refuses client writes (#1419); log.md does not.
        enforced_vault.writer.write("guides/note.md", "# N\n")
        wait_for_writer_drain(enforced_vault)
        index_before = _content(enforced_vault, "guides/index.md")
        enforced_vault.writer.write("guides/log.md", "# Manual log\n")
        wait_for_writer_drain(enforced_vault)
        log = _content(enforced_vault, "guides/log.md") or ""
        assert "guides/log.md" not in log
        assert _content(enforced_vault, "guides/index.md") == index_before

    def test_okf_write_alone_maintains_nothing(self, tmp_path: Path) -> None:
        # OKF_WRITE grants stamping only (#2380).
        root = tmp_path / "v2"
        (root / "guides").mkdir(parents=True)
        (root / "index.md").write_text(_ROOT_INDEX, encoding="utf-8")
        col = _build_vault(root, okf_write=True, maintain=False)
        try:
            col.writer.write("guides/note.md", "# N\n")
            wait_for_writer_drain(col)
            assert col.reader.read("guides/log.md") is None
            assert col.reader.read("guides/index.md") is None
        finally:
            col.close()

    def test_grant_maintains_without_declaration(self, tmp_path: Path) -> None:
        # The upkeep grant maintains under auto whatever the root index.md
        # declares (#2487).
        root = tmp_path / "v3"
        (root / "guides").mkdir(parents=True)
        col = _build_vault(root, okf_write=True, okf_mode="auto")
        try:
            col.writer.write("guides/note.md", "# N\n")
            wait_for_writer_drain(col)
            assert col.reader.read("guides/log.md") is not None
        finally:
            col.close()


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

    def test_a_second_write_does_not_strip_the_log_frontmatter(
        self, tmp_path: Path
    ) -> None:
        """The rewrite is the regression: one save seeded it, the next dropped it."""
        root = tmp_path / "gated_vault_twice"
        (root / "guides").mkdir(parents=True)
        (root / "index.md").write_text(_ROOT_INDEX, encoding="utf-8")
        col = _build_vault(root, okf_write=True, required_frontmatter=["title"])
        try:
            col.writer.write("guides/a.md", "---\ntitle: A\n---\n# A\n")
            wait_for_writer_drain(col)
            col.writer.write("guides/b.md", "---\ntitle: B\n---\n# B\n")
            wait_for_writer_drain(col)

            log = col.reader.read("guides/log.md")
            assert log.frontmatter["title"] == "Log"
            # Both bullets are still there — carrying frontmatter across the
            # rewrite must not cost the append its accumulated body.
            assert "wrote `guides/a.md`" in log.content
            assert "wrote `guides/b.md`" in log.content
            assert "guides/log.md" in {n.path for n in col.reader.list_documents()}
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
        finally:
            col.close()

    def test_an_empty_seeded_block_is_replaced_not_stacked_above(
        self, tmp_path: Path
    ) -> None:
        """#1391: an empty block carries no keys but is still a block.

        A guard that asked "did the frontmatter parse to anything?" would read
        ``---\\n---`` as no block at all and leave it in the body, so the
        seeded ``title`` would land above it — the exact defect.
        """
        root = tmp_path / "gated_vault_empty_block"
        (root / "guides").mkdir(parents=True)
        (root / "index.md").write_text(_ROOT_INDEX, encoding="utf-8")
        (root / "guides" / "log.md").write_text("---\n---\n# Log\n", encoding="utf-8")
        col = _build_vault(root, okf_write=True, required_frontmatter=["title"])
        try:
            col.writer.write("guides/a.md", "---\ntitle: A\n---\n# A\n")
            wait_for_writer_drain(col)

            text = (root / "guides" / "log.md").read_text(encoding="utf-8")
            assert text.count("---") == 2
            assert text.startswith("---\ntitle: Log\n---\n\n# Log\n")
        finally:
            col.close()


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


class TestIndexRefreshOnStructuralChanges:
    def test_move_folder_forwards_maintainer_folders(
        self, enforced_vault: Vault, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        enforced_vault.writer.write("guides/sub/child/a.md", "# A\n\nx\n")
        wait_for_writer_drain(enforced_vault)
        maintainer = enforced_vault.writer._convention_maintainer
        assert maintainer is not None
        folders = ["b", "b/child"]
        walk = Mock(return_value=folders)
        refresh = Mock()
        monkeypatch.setattr(maintainer, "subtree_folders", walk)
        monkeypatch.setattr(maintainer, "refresh_indexes", refresh)

        enforced_vault.writer.move_folder("guides/sub", "b")

        # The landing check walks the source first (#1419), the refresh then
        # the destination.
        assert walk.call_args_list[-1] == call("b")
        refresh.assert_called_once_with(
            [*folders, "guides"],
            trigger_paths=["guides/sub", "b"],
            create=[""],
        )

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
        enforced_vault.writer.write("guides/top.md", "# Top\n\nt\n")
        enforced_vault.writer.write("archive/old.md", "# Old\n\no\n")
        enforced_vault.writer.move_folder("guides/sub", "archive/sub")
        wait_for_writer_drain(enforced_vault)
        moved = _content(enforced_vault, "archive/sub/index.md") or ""
        assert "/archive/sub/a.md" in moved
        assert "/guides/sub/" not in moved
        assert "sub/index.md" not in (_content(enforced_vault, "guides/index.md") or "")
        assert "sub/index.md" in (_content(enforced_vault, "archive/index.md") or "")
        assert _index_links_broken(enforced_vault) == []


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

    def test_a_reserved_file_change_triggers_nothing(self) -> None:
        """A reserved-file change never triggers its own regeneration (#1414)."""
        maintainer, migrate = self._maintainer()
        maintainer.refresh_indexes(["a"], trigger_paths=["a/index.md"])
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
        source = make_superproject(tmp_path, sub="b/sub")
        for rel in ("b/sub/deeper", "b/subway/deep", "b/alpha", "b/.hidden/child"):
            (source / rel).mkdir(parents=True, exist_ok=True)
        vault = Vault(
            source_dir=source,
            settings=VaultSettings(read_only=False),
            git_strategy=GitWriteStrategy(
                GitWriteSettings(enable_pull=False, enable_push=False, git_lfs=False),
                repo_path=source,
            ),
        )
        try:
            maintainer = ConventionMaintainer(
                doc_mgr=vault._doc_mgr,
                okf_migrate=_FakeMigrate(),  # type: ignore[arg-type]
                detector=_FakeDetector(True),  # type: ignore[arg-type]
                maintain_index=True,
                generated_indexes=("**",),
                maintain_log=True,
                source_dir=source,
            )
            assert maintainer.subtree_folders(root) == expected
        finally:
            vault.close()

    def _maintainer(self, source_dir: Path | None) -> ConventionMaintainer:
        return ConventionMaintainer(
            doc_mgr=_FakeDoc(),  # type: ignore[arg-type]
            okf_migrate=_FakeMigrate(),  # type: ignore[arg-type]
            detector=_FakeDetector(True),  # type: ignore[arg-type]
            maintain_index=True,
            generated_indexes=("**",),
            maintain_log=True,
            source_dir=source_dir,
        )

    def test_subtree_folders_skips_hidden_folders(self, tmp_path: Path) -> None:
        for rel in ("a/b/c", "a/.git/objects", "a/d"):
            (tmp_path / rel).mkdir(parents=True)
        assert self._maintainer(tmp_path).subtree_folders("a") == [
            "a",
            "a/b",
            "a/d",
            "a/b/c",
        ]

    def test_without_a_vault_directory_only_the_root_is_known(self) -> None:
        maintainer = self._maintainer(None)
        assert maintainer.subtree_folders("a") == ["a"]
        assert maintainer.indexed_anchor("a/b") == "a/b"

    def test_indexed_anchor_is_the_nearest_indexed_level(self, tmp_path: Path) -> None:
        (tmp_path / "a" / "b" / "c").mkdir(parents=True)
        (tmp_path / "a" / "index.md").write_text("# a\n", encoding="utf-8")
        maintainer = self._maintainer(tmp_path)
        assert maintainer.indexed_anchor("a/b/c") == "a"
        assert maintainer.indexed_anchor("x/y") == ""

    def test_a_refused_stat_counts_as_indexed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The refresh is attempted and logs its own failure (#1625)."""

        def refuse(path: Path) -> bool:
            raise PermissionError(path)

        monkeypatch.setattr(
            "markdown_vault_mcp._okf_convention.is_regular_file", refuse
        )
        assert self._maintainer(tmp_path).indexed_anchor("a/b") == "a/b"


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
