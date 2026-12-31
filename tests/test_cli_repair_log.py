"""``admin repair-log``: preview the repair of a log.md, then apply it (#1403).

What is repaired, and what is kept of the original, is tested in
``test_okf_log_repair.py``.
"""

from __future__ import annotations

import shlex
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from markdown_vault_core import (
    OkfLogRepairInterruptedError,
    OkfLogRepairPreview,
    OkfLogRepairResult,
)
from markdown_vault_core.exceptions import (
    ConcurrentModificationError,
    ReadOnlyError,
    StoreBusyError,
    StoreUnavailableError,
)
from markdown_vault_core.hashing import compute_etag
from markdown_vault_mcp.cli import app
from tests.fixtures.git import _git_commit, _run_git
from tests.fixtures.keyword_index_holder import Holder

if TYPE_CHECKING:
    from pathlib import Path

    from click.testing import Result

    from tests.fixtures.cli_vault import BuiltVault

_LOG = "guides/log.md"
_BACKUP = "log.md.frontmatter-repair.bak"


def _repair(*args: str) -> Result:
    return CliRunner().invoke(app, ["admin", "repair-log", *args])


def _candidate(blocks: int = 2) -> OkfLogRepairPreview:
    """A preview that proposes to remove *blocks* blocks."""
    return OkfLogRepairPreview(
        path=_LOG,
        etag="e1",
        status="review_required",
        explanation="Review it.",
        removal_start=20,
        removal_end=60,
        removed_blocks=blocks,
        removal_text="---\ntitle: Log\n---\n\n",
    )


@pytest.mark.small
class TestThePreview:
    @pytest.mark.parametrize(
        ("options", "source_dir", "shown"),
        [
            ([], None, ""),
            (["--source-dir", "my notes"], "my notes", "--source-dir 'my notes' "),
        ],
        ids=["the-configured-folder", "another-folder"],
    )
    def test_it_reads_the_log_without_owning_the_files_of_a_server(
        self,
        built_vault: BuiltVault,
        options: list[str],
        source_dir: str | None,
        shown: str,
    ) -> None:
        """The command it prints works when it is pasted into a shell."""
        preview = built_vault.vault.writer.okf_preview_log_repair
        preview.return_value = _candidate()
        result = _repair(_LOG, *options)
        assert result.exit_code == 0, result.output
        preview.assert_called_once_with(_LOG)
        built_vault.build.assert_called_once_with(
            source_dir, ":memory:", scratch_state=True, shared_files=True
        )
        assert result.stdout.splitlines()[-1] == (
            "To remove it, run: markdown-vault-mcp admin repair-log "
            f"guides/log.md {shown}--apply e1"
        )

    @pytest.mark.parametrize(("blocks", "said"), [(1, "block"), (2, "blocks")])
    def test_it_shows_exactly_what_would_go(
        self, built_vault: BuiltVault, blocks: int, said: str
    ) -> None:
        built_vault.vault.writer.okf_preview_log_repair.return_value = _candidate(
            blocks
        )
        result = _repair(_LOG)
        assert result.exit_code == 0, result.output
        assert result.stdout.rpartition("To remove it")[0] == (
            f"guides/log.md: {blocks} repeated frontmatter {said} to remove, "
            "bytes 20 to 59. Review it.\n"
            ">>> removal begins\n"
            "---\ntitle: Log\n---\n\n"
            "<<< removal ends\n"
        )

    def test_a_log_without_a_repeat_needs_no_repair(
        self, built_vault: BuiltVault
    ) -> None:
        built_vault.vault.writer.okf_preview_log_repair.return_value = (
            OkfLogRepairPreview(path=_LOG, etag="e1", explanation="No repeat.")
        )
        result = _repair(_LOG)
        assert result.exit_code == 0, result.output
        assert result.stdout == "Nothing to repair in guides/log.md. No repeat.\n"


@pytest.mark.small
class TestTheRepair:
    @pytest.mark.parametrize(("blocks", "said"), [(1, "1 block"), (2, "2 blocks")])
    def test_it_applies_the_reviewed_preview_and_names_the_original(
        self, built_vault: BuiltVault, blocks: int, said: str
    ) -> None:
        apply = built_vault.vault.writer.okf_apply_log_repair
        apply.return_value = OkfLogRepairResult(
            path=_LOG,
            etag="e2",
            recovery_path=f"guides/{_BACKUP}",
            original_etag="e1",
            removed_blocks=blocks,
        )
        result = _repair(_LOG, "--source-dir", "notes", "--apply", "e1")
        assert result.exit_code == 0, result.output
        apply.assert_called_once_with(_LOG, etag="e1")
        built_vault.build.assert_called_once_with("notes", None)
        assert result.stdout == (
            f"Repaired guides/log.md: removed {said}. The complete original is "
            f"at guides/{_BACKUP}; inspect both before deleting it.\n"
        )

    def test_a_log_that_changed_has_to_be_reviewed_again(
        self, built_vault: BuiltVault
    ) -> None:
        built_vault.vault.writer.okf_apply_log_repair.side_effect = (
            ConcurrentModificationError(_LOG, expected="e1", actual="e2")
        )
        result = _repair(_LOG, "--apply", "e1")
        assert result.exit_code == 1
        assert result.stderr == (
            "ERROR: guides/log.md changed since the preview, so nothing was "
            "changed. Preview it again and review the new removal.\n"
        )
        built_vault.vault.close.assert_called_once_with()

    def test_a_repair_that_stopped_halfway_says_why(
        self, built_vault: BuiltVault
    ) -> None:
        stopped = OkfLogRepairInterruptedError(
            f"guides/{_BACKUP}", target_may_have_changed=True
        )
        stopped.__cause__ = OSError("disk full")
        built_vault.vault.writer.okf_apply_log_repair.side_effect = stopped
        result = _repair(_LOG, "--apply", "e1")
        assert result.exit_code == 1
        assert result.stderr == f"ERROR: {stopped} Cause: disk full\n"
        built_vault.vault.close.assert_called_once_with()

    @pytest.mark.parametrize(
        ("refusal", "said"),
        [
            (StoreUnavailableError, "no such volume"),
            (
                StoreBusyError,
                "sqlite:i.db is being written by another process. Stop the server "
                "first, then run admin repair-log again.",
            ),
        ],
        ids=["unavailable", "busy"],
    )
    def test_an_index_that_does_not_open_is_one_line(
        self, built_vault: BuiltVault, refusal: type[StoreUnavailableError], said: str
    ) -> None:
        built_vault.build.side_effect = refusal(
            "no such volume", backend="sqlite", location="i.db"
        )
        result = _repair(_LOG, "--apply", "e1")
        assert result.exit_code == 1
        assert result.stderr == f"ERROR: {said}\n"
        assert result.stdout == ""


@pytest.mark.small
@pytest.mark.parametrize("options", [[], ["--apply", "e1"]], ids=["preview", "apply"])
def test_a_refusal_of_the_vault_is_one_line(
    built_vault: BuiltVault, options: list[str]
) -> None:
    refusal = ReadOnlyError("Vault is read-only")
    built_vault.vault.writer.okf_preview_log_repair.side_effect = refusal
    built_vault.vault.writer.okf_apply_log_repair.side_effect = refusal
    result = _repair(_LOG, *options)
    assert result.exit_code == 1
    assert result.stderr == "ERROR: Vault is read-only\n"
    assert result.stdout == ""
    built_vault.vault.close.assert_called_once_with()
    built_vault.instances.close.assert_called_once_with()


_UNIT = b"---\ntitle: Log\n---\n\n"
_REST = b"# Log\n\n## 2026-09-07\n\n- **Update**: wrote `a.md`\n"
_STACKED = _UNIT * 3 + _REST


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder of a stacked log.md, in the vault that the environment names."""
    folder = tmp_path / "vault" / "my guides"
    folder.mkdir(parents=True)
    (folder / "log.md").write_bytes(_STACKED)
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(folder.parent))
    return folder


@pytest.mark.medium  # The log, its backup and the index are files.
class TestOnDisk:
    def test_the_printed_command_repairs_the_log(self, folder: Path) -> None:
        preview = _repair("my guides/log.md", "--source-dir", str(folder.parent))
        assert preview.exit_code == 0, preview.output
        assert [path.name for path in folder.parent.rglob("*")] == [
            "my guides",
            "log.md",
        ]
        assert (folder / "log.md").read_bytes() == _STACKED
        printed = preview.stdout.partition("To remove it, run: ")[2]
        applied = CliRunner().invoke(app, shlex.split(printed)[1:])
        assert applied.exit_code == 0, applied.output
        assert (folder / "log.md").read_bytes() == _UNIT + _REST
        assert (folder / _BACKUP).read_bytes() == _STACKED

    def test_a_server_that_owns_the_index_stops_only_the_repair(
        self, folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        index = tmp_path / "index.db"
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", str(index))
        server = Holder(index)
        try:
            preview = _repair("my guides/log.md")
            applied = _repair("my guides/log.md", "--apply", compute_etag(_STACKED))
        finally:
            server.stop()
        assert preview.exit_code == 0, preview.output
        assert applied.exit_code == 1
        assert "Stop the server first" in applied.stderr
        assert [path.name for path in folder.iterdir()] == ["log.md"]
        assert (folder / "log.md").read_bytes() == _STACKED

    def test_the_upkeep_of_a_bundle_adds_nothing(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (folder.parent / "index.md").write_text("---\nokf_version: 0.2\n---\n# B\n")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_MODE", "on")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_WRITE", "true")
        result = _repair("my guides/log.md", "--apply", compute_etag(_STACKED))
        assert result.exit_code == 0, result.output
        assert (folder / "log.md").read_bytes() == _UNIT + _REST

    @pytest.mark.usefixtures("folder")
    def test_the_next_reindex_sees_the_repaired_log(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", str(tmp_path / "index.db"))
        built = CliRunner().invoke(app, ["admin", "index"])
        assert built.exit_code == 0, built.output
        result = _repair("my guides/log.md", "--apply", compute_etag(_STACKED))
        assert result.exit_code == 0, result.output
        reindexed = CliRunner().invoke(app, ["admin", "reindex"])
        assert reindexed.exit_code == 0, reindexed.output
        assert "0 added, 1 modified, 0 deleted" in reindexed.stdout

    def test_a_git_vault_commits_the_repair_and_the_original(
        self, git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The commits are made before the command ends."""
        _git_commit(git_repo, "log.md", _STACKED, "stacked")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(git_repo))
        result = _repair("log.md", "--apply", compute_etag(_STACKED))
        assert result.exit_code == 0, result.output
        assert _run_git(git_repo, "status", "--porcelain") == ""
        for name, content in (("log.md", _UNIT + _REST), (_BACKUP, _STACKED)):
            assert _run_git(git_repo, "show", f"HEAD:{name}") == content.decode()
