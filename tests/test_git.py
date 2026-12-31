"""Tests for the git write strategy module."""

from __future__ import annotations

import hashlib
import subprocess
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.vault import VaultSettings

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.git import GitRepoPair

from markdown_vault_core.git import (
    GitWriteSettings,
    GitWriteStrategy,
)
from tests.fixtures.git import _seed_remote_commit


class TestGitSyncOnce:
    @pytest.mark.medium
    def test_sync_once_fast_forwards(self, git_repo_pair: GitRepoPair) -> None:
        """sync_once() fast-forwards when the remote has advanced."""
        _seed_remote_commit(
            git_repo_pair,
            clone_name="other",
            file_name="theirs.md",
            body="# Remote advance\n",
        )
        local = git_repo_pair.local_path
        strategy = GitWriteStrategy(GitWriteSettings(enable_push=False, git_lfs=False))
        try:
            assert strategy.sync_once(local) is True
        finally:
            strategy.close()
        assert (local / "theirs.md").read_text() == "# Remote advance\n"


class TestGetFileDiff:
    """Tests for GitWriteStrategy.get_file_diff()."""

    def _make_repo_with_commits(self, tmp_path: Path) -> tuple[Path, str]:
        """Create a repo with two commits; return repo path and first commit SHA."""
        repo = tmp_path / "repo"
        repo.mkdir()
        subprocess.run(
            ["git", "-C", str(repo), "init"], capture_output=True, check=True
        )
        subprocess.run(
            ["git", "-C", str(repo), "config", "user.email", "test@test.com"],
            capture_output=True,
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(repo), "config", "user.name", "Test"],
            capture_output=True,
            check=True,
        )
        (repo / "note.md").write_text("# Note v1\n")
        subprocess.run(
            ["git", "-C", str(repo), "add", "."], capture_output=True, check=True
        )
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-m", "write: note.md"],
            capture_output=True,
            check=True,
        )
        first_sha = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        (repo / "note.md").write_text("# Note v2\n")
        subprocess.run(
            ["git", "-C", str(repo), "add", "."], capture_output=True, check=True
        )
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-m", "edit: note.md"],
            capture_output=True,
            check=True,
        )
        return repo, first_sha

    @pytest.mark.small
    def test_parse_log_block_rejects_malformed_blocks(self) -> None:
        """Empty and header-short log blocks are skipped, not parsed."""
        from markdown_vault_core.git._cli_engine import _outline

        assert _outline("") is None
        assert _outline("   \n  ") is None
        # Header with fewer than 3 NUL-separated fields is malformed.
        assert _outline("sha\x00ts") is None

    @pytest.mark.medium
    def test_prefix_a_commit_shares_with_a_blob_resolves(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A prefix a commit shares with a blob is a commit, not a refusal (#1608)."""
        # These dates make grow and rename share their first four hex digits (#1995).
        monkeypatch.setenv("GIT_AUTHOR_DATE", "1700085487 +0000")
        monkeypatch.setenv("GIT_COMMITTER_DATE", "1700085487 +0000")
        repo, _ = self._make_repo_with_commits(tmp_path)
        git = ["git", "-C", str(repo)]
        lines = "".join(f"line {i}\n" for i in range(10))
        (repo / "note.md").write_text(lines)
        subprocess.run([*git, "commit", "-qam", "grow"], check=True)
        subprocess.run([*git, "mv", "note.md", "moved.md"], check=True)
        (repo / "moved.md").write_text(lines + "line 10\n")
        subprocess.run([*git, "commit", "-qam", "rename"], check=True)
        # Choose the prefix after all commits exist; only the blob should collide.
        prefix = subprocess.run(
            [*git, "rev-parse", "--short=4", "HEAD^"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        n = 0
        while True:
            body = f"collide {n}\n".encode()
            header = f"blob {len(body)}\0".encode()
            # git's own object id, not a security use.
            blob_id = hashlib.sha1(header + body, usedforsecurity=False).hexdigest()
            if blob_id.startswith(prefix):
                break
            n += 1
        subprocess.run(
            [*git, "hash-object", "-w", "--stdin"],
            input=body,
            capture_output=True,
            check=True,
        )
        diff = GitWriteStrategy().get_file_diff(
            repo, repo / "moved.md", prefix, per_revision=False
        )
        # The rename is paired, not reported as a new file.
        assert isinstance(diff, str)
        assert "a/note.md b/moved.md" in diff
        assert GitWriteStrategy().get_file_diff(
            repo, repo / "moved.md", prefix, per_revision=True
        )

    @pytest.mark.small
    @pytest.mark.parametrize(
        ("records", "current", "expected"),
        [
            (
                "M\0other.md\0R092\0old\tname.md\0new\tname.md\0",
                "new\tname.md",
                "old\tname.md",
            ),
            ("M\0other.md\0A\0added.md\0", "missing.md", None),
            (
                "R092\0other_old.md\0other_new.md\0R100\0old.md\0target.md\0",
                "target.md",
                "old.md",
            ),
            (
                "C092\0copied_src.md\0copied_dst.md\0R100\0old.md\0wanted.md\0",
                "wanted.md",
                "old.md",
            ),
            (
                "C092\0copied_src.md\0copied_dst.md\0R100\0old.md\0wanted.md\0",
                "copied_dst.md",
                None,
            ),
        ],
        ids=[
            "tab-name",
            "no-match",
            "skip-unrelated-rename",
            "skip-copy-then-rename",
            "copy-not-resolved",
        ],
    )
    def test_resolve_path_at_ref_handles_tab_in_filename(
        self,
        absent_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
        records: str,
        current: str,
        expected: str | None,
    ) -> None:
        """Usable NUL records preserve tabs and consume unrelated records fully.

        A copy (``C*``) record has three fields like a rename; the parser must
        skip all three to reach the rename after it.
        """

        def fake_run(
            *_args: object, **_kw: object
        ) -> subprocess.CompletedProcess[bytes]:
            return subprocess.CompletedProcess([], 0, records.encode(), b"")

        monkeypatch.setattr("markdown_vault_core.git.subprocess.run", fake_run)
        assert (
            GitWriteStrategy._resolve_path_at_ref(
                absent_dir, "deadbeef", current, env=None
            )
            == expected
        )


@pytest.mark.medium
def test_every_file_of_a_moved_folder_is_recorded(git_repo: Path) -> None:
    """A moved file the vault has no tool for is recorded too (#1238)."""
    from markdown_vault_core.vault import Vault
    from tests.fixtures.git import _run_git

    (git_repo / ".gitignore").write_text(".DS_Store\n")
    src, dst = git_repo / "src", git_repo / "dst"
    src.mkdir()
    for name in ("note.md", "photo.png", "data.bin", ".DS_Store"):
        (src / name).write_text(f"{name}\n")
    _run_git(git_repo, "add", ".")
    _run_git(git_repo, "commit", "-qm", "seed")
    strategy = GitWriteStrategy(GitWriteSettings(enable_pull=False, enable_push=False))
    vault = Vault(
        source_dir=git_repo,
        git_strategy=strategy,
        on_write=strategy,
        settings=VaultSettings(read_only=False),
    )
    try:
        vault.index.build_index()
        vault.writer.move_folder("src", "dst")
    finally:
        vault.close()
        strategy.close()

    assert _run_git(git_repo, "ls-tree", "-r", "--name-only", "HEAD").split() == [
        *(".gitignore", "README.md"),
        *("dst/data.bin", "dst/note.md", "dst/photo.png"),
    ]
    assert _run_git(git_repo, "status", "--porcelain") == ""
    assert (dst / ".DS_Store").exists()


@pytest.mark.small
class TestZBlockFraming:
    """Framing traps in :func:`_split_z_block` that only bite at the edges."""

    def test_an_empty_subject_is_a_field_not_padding(self) -> None:
        """Only one trailing empty token is git's; the rest are real fields."""
        from markdown_vault_core.git._cli_engine import _split_z_block

        # `git log -z` on a commit with an empty message: the subject field is
        # empty, and git's own terminator adds one more empty token.
        split = _split_z_block("sha\0short\0ts\0author\0\0", 5)
        assert split is not None
        header, paths = split
        assert header == ["sha", "short", "ts", "author", ""]
        assert paths == []

    def test_a_leading_newline_in_a_filename_survives(self) -> None:
        """Exactly one newline separates the header from the file list."""
        from markdown_vault_core.git._cli_engine import _split_z_block

        split = _split_z_block("sha\0short\0ts\0author\0subj\0\n\nlead.md\0", 5)
        assert split is not None
        header, paths = split
        assert header[-1] == "subj"
        assert paths == ["\nlead.md"]

    def test_a_short_block_is_rejected(self) -> None:
        """Fewer header fields than the format promised is malformed."""
        from markdown_vault_core.git._cli_engine import _split_z_block

        assert _split_z_block("", 5) is None
        assert _split_z_block("sha\0short\0", 5) is None
