"""Revision reads and the overwrite breadcrumb (#1137).

The point of these tests is what the feature *refuses*. A revision read exists
so a caller can put the content back, so handing back bytes belonging to some
other note is worse than any error: every shape below where git cannot prove
the note the caller named existed at that revision must raise, and each one is
a shape a real vault produces.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp.exceptions import (
    DocumentUnreadableError,
    InvalidRequestError,
    ReadOnlyError,
)
from markdown_vault_mcp.git.strategy import GitWriteSettings, GitWriteStrategy
from markdown_vault_mcp.git.types import RevisionQuery
from markdown_vault_mcp.vault import Vault, VaultSettings

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_CAP = 262144


def _git(repo: Path, *args: str) -> str:
    """Run git in *repo* and return stdout."""
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _init(repo: Path, *, object_format: str | None = None) -> None:
    """Initialise a repository with a committer identity configured."""
    repo.mkdir(parents=True, exist_ok=True)
    args = ["git", "-C", str(repo), "init"]
    if object_format is not None:
        args.append(f"--object-format={object_format}")
    init = subprocess.run(args, capture_output=True, text=True)
    if init.returncode != 0:
        pytest.skip(f"git init failed: {(init.stderr or '').strip()}")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "T")


def _commit(repo: Path, message: str) -> str:
    """Stage everything and commit, returning the new commit's SHA."""
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD").strip()


def _write(repo: Path, rel: str, text: str) -> None:
    """Write *text* to *rel* inside *repo*, creating parent directories."""
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


def _read_at(
    repo: Path, note: str, ref: str, *, vault: Path | None = None, cap: int = _CAP
):
    """Read *note* at *ref* through a fresh strategy (git roots are memoised)."""
    root = vault if vault is not None else repo
    return GitWriteStrategy().get_file_at_ref(
        RevisionQuery(repo_path=root, path=root / note, ref=ref, max_bytes=cap)
    )


_BODY = "# Alpha\n" + "".join(f"line {i}\n" for i in range(40))
_LONG_BODY = "# Alpha\n" + "".join(f"line {i}\n" for i in range(60))


class TestResolvesTheNote:
    """Shapes where git's records do connect the note to the revision."""

    def test_unchanged_note(self, tmp_path: Path) -> None:
        """The base case: same path, same lineage, content comes back."""
        _init(tmp_path)
        _write(tmp_path, "note.md", "# v1\n")
        first = _commit(tmp_path, "add")
        _write(tmp_path, "note.md", "# v2\n")
        _commit(tmp_path, "edit")

        result = _read_at(tmp_path, "note.md", first)
        assert result.content == "# v1\n"
        assert result.historical_path == "note.md"
        assert result.revision == first

    def test_plain_rename_reports_the_historical_path(self, tmp_path: Path) -> None:
        """A renamed note is read by the name it has today, not the old one."""
        _init(tmp_path)
        _write(tmp_path, "old.md", _BODY)
        first = _commit(tmp_path, "add")
        _git(tmp_path, "mv", "old.md", "new.md")
        _commit(tmp_path, "rename")

        result = _read_at(tmp_path, "new.md", first)
        assert result.content == _BODY
        assert result.path == "new.md"
        assert result.historical_path == "old.md"

    def test_rename_then_later_rewrite(self, tmp_path: Path) -> None:
        """Renamed at one commit and rewritten at a later one still resolves.

        The endpoint diff git would compute between the two revisions reports
        an unrelated add and delete here; walking per commit keeps the rename.
        """
        _init(tmp_path)
        _write(tmp_path, "old.md", _BODY)
        first = _commit(tmp_path, "add")
        _git(tmp_path, "mv", "old.md", "new.md")
        _commit(tmp_path, "rename")
        _write(tmp_path, "new.md", "# Totally different\n" + "x\n" * 40)
        _commit(tmp_path, "rewrite")

        assert _read_at(tmp_path, "new.md", first).historical_path == "old.md"

    def test_rename_that_also_rewrote_half_the_note(self, tmp_path: Path) -> None:
        """A 30%-similar rename resolves; git's own 50% default would not.

        Pins the threshold as this feature's, not the operator's: at git's
        default this shape reports a bare add and the read would refuse.
        """
        _init(tmp_path)
        _write(tmp_path, "old.md", _LONG_BODY)
        first = _commit(tmp_path, "add")
        _git(tmp_path, "mv", "old.md", "new.md")
        _write(
            tmp_path,
            "new.md",
            "# Alpha\n"
            + "".join(
                f"rewritten {i}\n" if i < 35 else f"line {i}\n" for i in range(60)
            ),
        )
        rewrote = _commit(tmp_path, "rename and rewrite")

        # The premise: git's own default would not pair these as a rename.
        at_default = _git(tmp_path, "show", "--name-status", "--format=", rewrote)
        assert "R" not in at_default.split("\t")[0]

        assert _read_at(tmp_path, "new.md", first).historical_path == "old.md"

    def test_rename_carried_in_by_a_merge(self, tmp_path: Path) -> None:
        """A rename made on a branch and merged is still followed."""
        _init(tmp_path)
        _write(tmp_path, "old.md", _BODY)
        first = _commit(tmp_path, "add")
        _git(tmp_path, "checkout", "-q", "-b", "side")
        _git(tmp_path, "mv", "old.md", "new.md")
        _commit(tmp_path, "rename on side")
        _git(tmp_path, "checkout", "-q", "-")
        _write(tmp_path, "other.md", "unrelated\n")
        _commit(tmp_path, "unrelated on trunk")
        _git(tmp_path, "merge", "--no-edit", "side")

        assert _read_at(tmp_path, "new.md", first).historical_path == "old.md"

    def test_rename_performed_while_resolving_a_merge(self, tmp_path: Path) -> None:
        """A rename that exists only *in* the merge commit is still followed.

        This shape belongs to no parent's diff, so a walk without
        ``-m --first-parent`` sees no records at all and would fall through to
        trusting today's path at an old revision — the exact way a revision
        read can return a different note's content.
        """
        _init(tmp_path)
        _write(tmp_path, "old.md", _BODY)
        first = _commit(tmp_path, "add")
        _git(tmp_path, "checkout", "-q", "-b", "side")
        _write(tmp_path, "old.md", _BODY + "side change\n")
        _commit(tmp_path, "side edit")
        _git(tmp_path, "checkout", "-q", "-")
        _write(tmp_path, "other.md", "unrelated\n")
        _commit(tmp_path, "trunk edit")
        subprocess.run(
            ["git", "-C", str(tmp_path), "merge", "--no-commit", "--no-ff", "side"],
            capture_output=True,
        )
        _git(tmp_path, "mv", "old.md", "renamed.md")
        _commit(tmp_path, "merge, renaming during resolution")

        result = _read_at(tmp_path, "renamed.md", first)
        assert result.historical_path == "old.md"
        assert result.content == _BODY

    def test_note_deleted_since_is_still_readable(self, tmp_path: Path) -> None:
        """Recovering a deleted note is the other half of recovery."""
        _init(tmp_path)
        _write(tmp_path, "gone.md", "# Wanted\n")
        first = _commit(tmp_path, "add")
        _git(tmp_path, "rm", "-q", "gone.md")
        _commit(tmp_path, "delete")

        assert _read_at(tmp_path, "gone.md", first).content == "# Wanted\n"

    @pytest.mark.parametrize("note", ["star*note.md", "brack[et].md", "-dash.md"])
    def test_path_that_looks_like_a_glob_or_an_option(
        self, tmp_path: Path, note: str
    ) -> None:
        """A note named like a pattern reads as itself, not as what it matches.

        Two traps here, and the second is the dangerous one. A bare pathspec
        is a wildmatch pattern, so ``star*note.md`` would select whichever
        sibling it matched. And ``<ref>:<path>`` is a revision expression
        rather than a pathspec: git resolves an unmatched one to whatever else
        it can parse — for this name, the *commit* object — after which the
        blob read fails on stderr with an exit status of zero, which reads
        back as an empty note. Writing that over the note is what the
        documented recovery route would then do.
        """
        _init(tmp_path)
        _write(tmp_path, note, "THE PATTERN NOTE\n")
        _write(tmp_path, "starDECOYnote.md", "A DECOY the pattern would match\n")
        first = _commit(tmp_path, "add")
        _write(tmp_path, "unrelated.md", "later\n")
        _commit(tmp_path, "unrelated")

        result = _read_at(tmp_path, note, first)
        assert result.content == "THE PATTERN NOTE\n"
        assert result.historical_path == note

    def test_non_ascii_path(self, tmp_path: Path) -> None:
        """Paths git would octal-escape survive: the walk is NUL-framed (#1282)."""
        _init(tmp_path)
        _write(tmp_path, "café.md", "# Accented\n")
        first = _commit(tmp_path, "add")
        _git(tmp_path, "mv", "café.md", "résumé.md")
        _commit(tmp_path, "rename")

        result = _read_at(tmp_path, "résumé.md", first)
        assert result.historical_path == "café.md"
        assert result.content == "# Accented\n"

    def test_vault_nested_below_the_git_root(self, tmp_path: Path) -> None:
        """The walk speaks git's paths, and reports the vault's.

        Git emits repository-root-relative paths while the vault's own paths
        start at the vault root. Comparing the two forms directly would make
        every rename and creation test silently never match, disabling the
        refusals this feature is built on.
        """
        _init(tmp_path)
        vault = tmp_path / "vault"
        _write(tmp_path, "vault/old.md", _BODY)
        first = _commit(tmp_path, "add")
        _git(tmp_path, "mv", "vault/old.md", "vault/new.md")
        _commit(tmp_path, "rename")

        result = _read_at(tmp_path, "new.md", first, vault=vault)
        assert result.path == "new.md"
        assert result.historical_path == "old.md"
        assert result.content == _BODY

    def test_sha256_repository(self, tmp_path: Path) -> None:
        """A 64-hex revision reads like any other (#1284)."""
        _init(tmp_path, object_format="sha256")
        _write(tmp_path, "note.md", "# v1\n")
        first = _commit(tmp_path, "add")
        if len(first) != 64:
            pytest.skip("local git does not mint sha256 object IDs")
        _write(tmp_path, "note.md", "# v2\n")
        _commit(tmp_path, "edit")

        assert _read_at(tmp_path, "note.md", first).content == "# v1\n"


class TestRefusesRatherThanGuess:
    """Shapes where git's records do not reach — every one must raise."""

    def test_reused_filename(self, tmp_path: Path) -> None:
        """A name reused by a different note refuses, naming the creation.

        The reported shape: ``a.md`` renamed to ``b.md``, then a new and
        unrelated ``a.md`` created. Reading today's ``a.md`` at the first
        revision must not return what now lives in ``b.md`` — the documented
        recovery route would write it straight into ``a.md``.
        """
        _init(tmp_path)
        _write(tmp_path, "a.md", "ORIGINAL - this note is now called b.md\n")
        first = _commit(tmp_path, "add")
        _git(tmp_path, "mv", "a.md", "b.md")
        _commit(tmp_path, "rename")
        _write(tmp_path, "a.md", "NEW - a different note that reuses the name\n")
        _commit(tmp_path, "reuse the name")

        with pytest.raises(
            InvalidRequestError, match="was created after revision"
        ) as exc:
            _read_at(tmp_path, "a.md", first)
        assert "ORIGINAL" not in str(exc.value)

    def test_reused_filename_the_other_note_still_resolves(
        self, tmp_path: Path
    ) -> None:
        """The mirror: the note that was renamed away reads back correctly."""
        _init(tmp_path)
        _write(tmp_path, "a.md", "ORIGINAL - this note is now called b.md\n")
        first = _commit(tmp_path, "add")
        _git(tmp_path, "mv", "a.md", "b.md")
        _commit(tmp_path, "rename")
        _write(tmp_path, "a.md", "NEW - a different note that reuses the name\n")
        _commit(tmp_path, "reuse the name")

        result = _read_at(tmp_path, "b.md", first)
        assert result.content.startswith("ORIGINAL")
        assert result.historical_path == "a.md"

    def test_name_reused_by_a_note_similar_enough_to_look_copied(
        self, tmp_path: Path
    ) -> None:
        """git may call the reusing note a *copy* of the renamed one; still no.

        A copy is a birth, not a continuation: the note now at that path did
        not exist at the revision asked for, whichever way git classifies the
        resemblance.
        """
        _init(tmp_path)
        _write(tmp_path, "alpha.md", "# Alpha\n\nVersion 1.\n")
        first = _commit(tmp_path, "add")
        _write(tmp_path, "alpha.md", "# Alpha\n\nVersion 2.\n")
        _commit(tmp_path, "edit")
        _git(tmp_path, "mv", "alpha.md", "beta.md")
        _commit(tmp_path, "rename")
        _write(tmp_path, "alpha.md", "# Alpha\n\nA different note.\n")
        _commit(tmp_path, "reuse the name")

        with pytest.raises(
            InvalidRequestError, match="did not exist at that revision"
        ) as exc:
            _read_at(tmp_path, "alpha.md", first)
        assert "Version 1" not in str(exc.value)

    def test_deleted_and_recreated_at_the_same_path(self, tmp_path: Path) -> None:
        """Git cannot tell a recreation from a reused name, so neither do we."""
        _init(tmp_path)
        _write(tmp_path, "a.md", "FIRST\n")
        first = _commit(tmp_path, "add")
        _git(tmp_path, "rm", "-q", "a.md")
        _commit(tmp_path, "delete")
        _write(tmp_path, "a.md", "SECOND\n")
        _commit(tmp_path, "recreate")

        with pytest.raises(InvalidRequestError, match="was created after revision"):
            _read_at(tmp_path, "a.md", first)

    def test_untracked_note_at_a_reused_path(self, tmp_path: Path) -> None:
        """An uncommitted note leaves no creation record to stop the walk.

        Committed, deleted, then recreated *untracked*, git reports a delete
        and nothing else — so the walk alone would hand back the deleted
        note's bytes under the new note's name.
        """
        _init(tmp_path)
        _write(tmp_path, "a.md", "OLD note\n")
        first = _commit(tmp_path, "add")
        _git(tmp_path, "rm", "-q", "a.md")
        _commit(tmp_path, "delete")
        _write(tmp_path, "a.md", "NEW untracked note\n")

        with pytest.raises(InvalidRequestError, match="has no recorded history") as exc:
            _read_at(tmp_path, "a.md", first)
        assert "OLD note" not in str(exc.value)

    def test_untracked_note_whose_name_is_a_pattern_matching_a_sibling(
        self, tmp_path: Path
    ) -> None:
        """The untracked guard must not be satisfied by a *different* note.

        ``git ls-files`` and ``git log`` glob their pathspecs (``ls-tree``
        does not), so a note named ``n*te.md`` matches a tracked sibling
        ``n!te.md``. Without literal pathspecs the guard sees that sibling,
        concludes the note is tracked, and the walk goes on to hand back the
        content of the note that was deleted from this path — under the new
        note's name, which is the one failure this feature exists to prevent.
        """
        _init(tmp_path)
        _write(tmp_path, "n!te.md", "DECOY, and tracked throughout\n")
        _write(tmp_path, "n*te.md", "THE ORIGINAL at this path\n")
        first = _commit(tmp_path, "add both")
        # Literal magic here too: `git rm` globs its pathspec, so the bare
        # name would take the decoy with it and leave nothing tracked, which
        # would satisfy the guard for the wrong reason.
        _git(tmp_path, "rm", "-q", "--", ":(literal)n*te.md")
        _commit(tmp_path, "delete the pattern-named note")
        assert _git(tmp_path, "ls-files").split() == ["n!te.md"]
        _write(tmp_path, "n*te.md", "A NEW, untracked note reusing the name\n")

        with pytest.raises(InvalidRequestError, match="has no recorded history") as exc:
            _read_at(tmp_path, "n*te.md", first)
        assert "THE ORIGINAL" not in str(exc.value)

    def test_rename_that_rewrote_the_note_entirely(self, tmp_path: Path) -> None:
        """Below any similarity threshold git reports an add; that is a refusal."""
        _init(tmp_path)
        _write(tmp_path, "old.md", _BODY)
        first = _commit(tmp_path, "add")
        _git(tmp_path, "mv", "old.md", "new.md")
        _write(tmp_path, "new.md", "# Unrelated\n" + "different\n" * 40)
        _commit(tmp_path, "rename and rewrite entirely")

        with pytest.raises(InvalidRequestError, match="was created after revision"):
            _read_at(tmp_path, "new.md", first)

    def test_note_absent_at_that_revision(self, tmp_path: Path) -> None:
        """A note created later has nothing to return at an earlier revision."""
        _init(tmp_path)
        _write(tmp_path, "first.md", "# One\n")
        first = _commit(tmp_path, "add")
        _write(tmp_path, "second.md", "# Two\n")
        _commit(tmp_path, "add another")

        with pytest.raises(InvalidRequestError, match="was created after revision"):
            _read_at(tmp_path, "second.md", first)

    def test_revision_that_is_not_an_ancestor(self, tmp_path: Path) -> None:
        """A SHA from history that was rebased away cannot anchor the walk."""
        _init(tmp_path)
        _write(tmp_path, "note.md", "# v1\n")
        _commit(tmp_path, "add")
        _git(tmp_path, "checkout", "-q", "-b", "side")
        _write(tmp_path, "note.md", "# side\n")
        stranded = _commit(tmp_path, "side edit")
        _git(tmp_path, "checkout", "-q", "-")

        with pytest.raises(
            InvalidRequestError, match="not part of this vault's current history"
        ):
            _read_at(tmp_path, "note.md", stranded)

    def test_unknown_revision(self, tmp_path: Path) -> None:
        """A SHA no object matches is rejected before any content is read."""
        _init(tmp_path)
        _write(tmp_path, "note.md", "# v1\n")
        _commit(tmp_path, "add")

        with pytest.raises(InvalidRequestError, match="not a revision of this vault"):
            _read_at(tmp_path, "note.md", "0" * 40)

    def test_note_that_was_a_symlink_at_that_revision(self, tmp_path: Path) -> None:
        """Git stores a symlink's target string, which is not note content.

        The note is an ordinary file today, so nothing on disk warns the
        caller that the revision they asked for holds a link.
        """
        _init(tmp_path)
        _write(tmp_path, "real.md", "# Real\n")
        (tmp_path / "note.md").symlink_to("real.md")
        first = _commit(tmp_path, "add")
        (tmp_path / "note.md").unlink()
        _write(tmp_path, "note.md", "# A real note now\n")
        _commit(tmp_path, "replace the link with a file")

        with pytest.raises(InvalidRequestError, match="was a symlink"):
            _read_at(tmp_path, "note.md", first)

    def test_symlinked_note_today_follows_the_link(self, tmp_path: Path) -> None:
        """A link on disk reads as its target, matching a plain read of it."""
        _init(tmp_path)
        _write(tmp_path, "real.md", "# Real v1\n")
        (tmp_path / "link.md").symlink_to("real.md")
        first = _commit(tmp_path, "add")
        _write(tmp_path, "real.md", "# Real v2\n")
        _commit(tmp_path, "edit the target")

        result = _read_at(tmp_path, "link.md", first)
        assert result.content == "# Real v1\n"
        assert result.historical_path == "real.md"

    def test_content_that_is_not_utf8(self, tmp_path: Path) -> None:
        """A revision whose bytes are not text is an error, not a decode crash."""
        _init(tmp_path)
        (tmp_path / "note.md").write_bytes(b"\xff\xfe not text \x00\x01")
        first = _commit(tmp_path, "add")

        with pytest.raises(DocumentUnreadableError, match="not valid UTF-8"):
            _read_at(tmp_path, "note.md", first)

    def test_content_over_the_read_cap(self, tmp_path: Path) -> None:
        """The cap is checked from git's object size, before the blob is read."""
        _init(tmp_path)
        _write(tmp_path, "big.md", "x" * 5000)
        first = _commit(tmp_path, "add")

        with pytest.raises(InvalidRequestError, match="section="):
            _read_at(tmp_path, "big.md", first, cap=1000)

    def test_uncapped_read_returns_everything(self, tmp_path: Path) -> None:
        """``max_bytes=0`` disables the cap, matching the on-disk read."""
        _init(tmp_path)
        _write(tmp_path, "big.md", "x" * 5000)
        first = _commit(tmp_path, "add")

        assert len(_read_at(tmp_path, "big.md", first, cap=0).content) == 5000

    def test_vault_without_git(self, tmp_path: Path) -> None:
        """No git means raise: an empty string would read as an empty note."""
        with pytest.raises(InvalidRequestError, match="this vault keeps no history"):
            GitWriteStrategy().get_file_at_ref(
                RevisionQuery(
                    repo_path=tmp_path,
                    path=tmp_path / "note.md",
                    ref="abcdef",
                    max_bytes=_CAP,
                )
            )


class TestReviewFindings:
    """Shapes a reviewer found that the first round of tests did not (#1288)."""

    def test_history_outside_the_vault_is_refused(self, tmp_path: Path) -> None:
        """A note renamed in from outside the vault does not leak its old home.

        The caller's path is confined to the vault by validation, but the path
        the walk resolves to is confined by nothing — a repository can hold far
        more than the vault. Answering a vault query with a blob from outside
        it breaks the containment every other read path enforces.
        """
        _init(tmp_path)
        vault = tmp_path / "vault"
        _write(tmp_path, "outside-secret.md", "SECRET OUTSIDE THE VAULT\n")
        _write(tmp_path, "vault/seed.md", "seed\n")
        first = _commit(tmp_path, "add")
        _git(tmp_path, "mv", "outside-secret.md", "vault/note.md")
        _commit(tmp_path, "rename into the vault")

        with pytest.raises(InvalidRequestError, match="outside the vault") as exc:
            _read_at(tmp_path, "note.md", first, vault=vault)
        assert "SECRET" not in str(exc.value)

    def test_section_read_is_exempt_from_the_whole_note_cap(
        self, tmp_path: Path
    ) -> None:
        """`section=` escapes the cap at a revision exactly as it does on disk.

        The cap bounds what reaches the model and points callers at `section=`
        as the way around it; a revision read that applied it anyway would take
        that escape hatch away precisely where the note is too big to read.
        """
        repo = tmp_path / "vault"
        _init(repo)
        _write(
            repo,
            "note.md",
            "# Head\n\n## Wanted\n\nsmall section\n\n## Filler\n\n"
            + ("filler line\n" * 200),
        )
        first = _commit(repo, "seed")
        strategy = GitWriteStrategy(GitWriteSettings(push_delay_s=0))
        vault = Vault(
            source_dir=repo,
            git_strategy=strategy,
            on_write=strategy,
            settings=VaultSettings(
                read_only=False,
                max_note_read_bytes=100,
            ),
        )
        vault.index.build_index()
        try:
            on_disk = vault.reader.read("note.md", section="Wanted")
            assert on_disk is not None
            at_revision = vault.reader.read_revision("note.md", first, section="Wanted")
            assert at_revision.content.strip() == on_disk.content.strip()

            # The whole note at that revision is still over the cap.
            with pytest.raises(InvalidRequestError, match="section="):
                vault.reader.read_revision("note.md", first)
        finally:
            vault.close()

    def test_git_lfs_pointer_is_refused(self, tmp_path: Path) -> None:
        """An LFS-tracked note's blob is a pointer, and restoring it is data loss.

        The working tree holds real bytes only because the smudge filter ran at
        checkout; a revision read does not go through it.
        """
        _init(tmp_path)
        _write(
            tmp_path,
            "note.md",
            "version https://git-lfs.github.com/spec/v1\n"
            "oid sha256:1111111111111111111111111111111111111111111111111111111111111111\n"
            "size 42\n",
        )
        first = _commit(tmp_path, "commit an LFS pointer")

        with pytest.raises(DocumentUnreadableError, match="Git LFS"):
            _read_at(tmp_path, "note.md", first)

    def test_breadcrumb_and_write_share_the_lock(self, git_vault: Vault) -> None:
        """The probe runs with the vault's write lock already held.

        Without that, another caller can replace which note occupies the path
        between the probe and the write, and the breadcrumb then names a
        commit belonging to a note this write never replaced.
        """
        import threading

        held: list[bool] = []
        original = git_vault._writer_facet._previous_revision
        assert original is not None

        def probe_under_inspection(path: str) -> str | None:
            # A non-blocking acquire from another thread fails only while this
            # thread holds the lock; re-entrant locks would let *this* thread
            # take it again regardless, so the check has to be off-thread.
            def try_acquire() -> None:
                got = git_vault._file_write_lock.acquire(blocking=False)
                held.append(not got)
                if got:
                    git_vault._file_write_lock.release()

            probe = threading.Thread(target=try_acquire)
            probe.start()
            probe.join(timeout=5)
            return original(path)

        git_vault._writer_facet._previous_revision = probe_under_inspection
        result = git_vault.writer.write("note.md", "# mine\n")

        assert held == [True], "the write lock was not held during the probe"
        assert result.previous_revision is not None
        replaced = git_vault.reader.read_revision("note.md", result.previous_revision)
        assert "# Head" in replaced.content


class TestCommittedRevision:
    """The breadcrumb probe: it names a commit only when it can prove one."""

    def test_clean_note_names_its_newest_commit(self, tmp_path: Path) -> None:
        _init(tmp_path)
        _write(tmp_path, "note.md", "# v1\n")
        _commit(tmp_path, "add")
        _write(tmp_path, "other.md", "unrelated\n")
        latest_unrelated = _commit(tmp_path, "unrelated")

        found = GitWriteStrategy().committed_revision(tmp_path, tmp_path / "note.md")
        assert (
            found == _git(tmp_path, "rev-list", "-1", "HEAD", "--", "note.md").strip()
        )
        assert found != latest_unrelated

    def test_modified_note_has_no_breadcrumb(self, tmp_path: Path) -> None:
        """Uncommitted edits mean no commit holds what is about to be replaced."""
        _init(tmp_path)
        _write(tmp_path, "note.md", "# v1\n")
        _commit(tmp_path, "add")
        _write(tmp_path, "note.md", "# edited on disk\n")

        assert (
            GitWriteStrategy().committed_revision(tmp_path, tmp_path / "note.md")
            is None
        )

    def test_untracked_note_has_no_breadcrumb(self, tmp_path: Path) -> None:
        _init(tmp_path)
        _write(tmp_path, "seed.md", "# seed\n")
        _commit(tmp_path, "add")
        _write(tmp_path, "fresh.md", "# never committed\n")

        assert (
            GitWriteStrategy().committed_revision(tmp_path, tmp_path / "fresh.md")
            is None
        )

    def test_recreated_after_a_committed_delete_has_no_breadcrumb(
        self, tmp_path: Path
    ) -> None:
        """The note's newest commit is its *deletion*; it holds no content.

        A working-tree comparison against HEAD would call this clean, because
        an untracked file is invisible to it — the probe compares against the
        named commit instead.
        """
        _init(tmp_path)
        _write(tmp_path, "note.md", "# committed once\n")
        _commit(tmp_path, "add")
        _git(tmp_path, "rm", "-q", "note.md")
        _commit(tmp_path, "delete")
        _write(tmp_path, "note.md", "# back, untracked\n")

        assert (
            GitWriteStrategy().committed_revision(tmp_path, tmp_path / "note.md")
            is None
        )

    def test_no_git_yields_no_breadcrumb(self, tmp_path: Path) -> None:
        _write(tmp_path, "note.md", "# v1\n")
        assert (
            GitWriteStrategy().committed_revision(tmp_path, tmp_path / "note.md")
            is None
        )


@pytest.fixture
def git_vault(tmp_path: Path) -> Iterator[Vault]:
    """A writable, git-backed vault holding one committed note."""
    repo = tmp_path / "vault"
    _init(repo)
    _write(repo, "note.md", "---\ntitle: Original\n---\n\n# Head\n\nbody text\n")
    _commit(repo, "seed")
    strategy = GitWriteStrategy(GitWriteSettings(push_delay_s=0))
    vault = Vault(
        source_dir=repo,
        git_strategy=strategy,
        on_write=strategy,
        settings=VaultSettings(read_only=False),
    )
    vault.index.build_index()
    try:
        yield vault
    finally:
        vault.close()


class TestRecoveryThroughTheVault:
    """The route the tools document, exercised end to end."""

    def test_overwrite_then_restore_round_trips_byte_for_byte(
        self, git_vault: Vault
    ) -> None:
        """The documented two-step returns the file to exactly what it was.

        Including frontmatter: ``read_revision`` hands back the raw file and
        ``write`` with no ``frontmatter`` argument stores content verbatim, so
        the two compose without the header being re-serialised or doubled.
        """
        original = (git_vault.source_dir / "note.md").read_text()

        overwrite = git_vault.writer.write("note.md", "# Clobbered\n")
        assert overwrite.created is False
        assert overwrite.previous_revision is not None

        replaced = git_vault.reader.read_revision(
            "note.md", overwrite.previous_revision
        )
        assert replaced.content == original
        assert replaced.historical_path == "note.md"

        current = git_vault.reader.read("note.md")
        assert current is not None
        git_vault.writer.write("note.md", replaced.content, if_match=current.etag)
        assert (git_vault.source_dir / "note.md").read_text() == original

    def test_creating_a_note_has_no_breadcrumb(self, git_vault: Vault) -> None:
        """A create replaces nothing, so there is nothing to point back to."""
        result = git_vault.writer.write("fresh.md", "# New\n")
        assert result.created is True
        assert result.previous_revision is None

    def test_uncommitted_content_gets_no_breadcrumb(self, git_vault: Vault) -> None:
        """Two writes in a row: the first one's content never reached a commit.

        The commit is asynchronous, so at the second write the note's newest
        commit no longer holds what is being replaced.  Naming it anyway would
        hand the caller a revision that looks like the replaced content
        without being it.
        """
        git_vault.writer.write("note.md", "# First overwrite\n")
        second = git_vault.writer.write("note.md", "# Second overwrite\n")
        assert second.previous_revision is None

    def test_section_of_a_historical_revision(self, git_vault: Vault) -> None:
        overwrite = git_vault.writer.write("note.md", "# Clobbered\n")
        assert overwrite.previous_revision is not None

        section = git_vault.reader.read_revision(
            "note.md", overwrite.previous_revision, section="Head"
        )
        assert section.content.strip() == "body text"

    def test_missing_section_lists_what_was_there(self, git_vault: Vault) -> None:
        overwrite = git_vault.writer.write("note.md", "# Clobbered\n")
        assert overwrite.previous_revision is not None

        with pytest.raises(InvalidRequestError, match="Headings there: 'Head'"):
            git_vault.reader.read_revision(
                "note.md", overwrite.previous_revision, section="Absent"
            )

    def test_attachment_paths_are_refused(self, git_vault: Vault) -> None:
        """Attachment content at a revision is binary; the tool returns text."""
        with pytest.raises(InvalidRequestError, match="markdown notes"):
            git_vault.reader.read_revision("assets/x.png", "a" * 40)

    @pytest.mark.parametrize("revision", ["HEAD~1", "--all", "ABCDEF", "abc", "main"])
    def test_revision_must_be_an_object_id(
        self, git_vault: Vault, revision: str
    ) -> None:
        """Caller text never reaches the git argv as a revision expression."""
        with pytest.raises(
            InvalidRequestError, match="is not a revision this vault issued"
        ):
            git_vault.reader.read_revision("note.md", revision)

    def test_maintenance_writes_do_not_probe_git(self, git_vault: Vault) -> None:
        """The breadcrumb costs nothing on the server's own bulk write path.

        ``DocumentManager.write`` is what OKF link conversion drives across
        every note in a vault; a git probe wired in there would spend two
        subprocesses per file on a result no caller ever sees.  The probe
        lives one layer up, in the facet the tools call.
        """
        calls: list[str] = []
        original = git_vault._git_query_mgr.committed_revision

        def counting(path: str) -> str | None:
            calls.append(path)
            return original(path)

        git_vault._writer_facet._previous_revision = counting
        git_vault._doc_mgr.write("note.md", "# maintenance rewrite\n")
        assert calls == []

        git_vault.writer.write("note.md", "# through the facet\n")
        assert calls == ["note.md"]


class TestWithoutGit:
    """A vault with no git backing: reads raise, writes carry no breadcrumb."""

    def test_read_revision_raises(self, tmp_path: Path) -> None:
        _write(tmp_path, "note.md", "# Plain\n")
        vault = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
        vault.index.build_index()
        try:
            with pytest.raises(
                InvalidRequestError, match="this vault keeps no history"
            ):
                vault.reader.read_revision("note.md", "a" * 40)
        finally:
            vault.close()

    def test_write_reports_no_previous_revision(self, tmp_path: Path) -> None:
        _write(tmp_path, "note.md", "# Plain\n")
        vault = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
        vault.index.build_index()
        try:
            assert vault.writer.write("note.md", "# New\n").previous_revision is None
        finally:
            vault.close()


class TestWalkRules:
    """The record-walk rules, exercised directly on git's record stream.

    A malformed or unfamiliar record stream is exactly where a walk is
    tempted to carry on and answer anyway, so the rules get their own tests
    rather than only the shapes that happen to produce them.
    """

    def test_unrecognised_record_refuses(self) -> None:
        """An unfamiliar status is not evidence of continuity."""
        from markdown_vault_mcp.git._cli_engine import _iter_name_status
        from markdown_vault_mcp.git.query import _path_at_ref

        stream = "\x1eSHA\0\nU\0note.md\0"
        with pytest.raises(InvalidRequestError, match="does not establish"):
            _path_at_ref(_iter_name_status(stream), "note.md", "abc123")

    def test_record_for_another_path_refuses(self) -> None:
        """A record about a file the walk is not tracking proves nothing."""
        from markdown_vault_mcp.git._cli_engine import _iter_name_status
        from markdown_vault_mcp.git.query import _path_at_ref

        stream = "\x1eSHA\0\nM\0other.md\0"
        with pytest.raises(InvalidRequestError, match="does not establish"):
            _path_at_ref(_iter_name_status(stream), "note.md", "abc123")

    def test_truncated_record_ends_the_walk(self) -> None:
        """A rename record missing its second path is dropped, not guessed at."""
        from markdown_vault_mcp.git._cli_engine import _iter_name_status

        assert list(_iter_name_status("\x1eSHA\0\nR100\0only-one-path\0")) == []

    def test_a_copy_refusal_does_not_send_the_caller_to_another_note(self) -> None:
        """The copy source is git's similarity guess, not the caller's note.

        Advising "read that one instead" invited restoring unrelated
        content — the documented next step after a revision read is to
        write it back (#1336). The sibling ``A`` branch already pointed at
        'get_history'; this one now does too.
        """
        from markdown_vault_mcp.git._cli_engine import _iter_name_status
        from markdown_vault_mcp.git.query import _path_at_ref

        stream = "\x1eSHA\0\nC85\0unrelated.md\0note.md\0"
        with pytest.raises(InvalidRequestError) as exc:
            _path_at_ref(_iter_name_status(stream), "note.md", "abc123")

        message = str(exc.value)
        assert "get_history" in message
        # The source is still named — it is what git said, and it is what
        # explains the refusal — but it is not offered as a thing to read.
        assert "unrelated.md" in message
        assert "Read 'unrelated.md'" not in message
        assert "similarity match" in message

    def test_edits_and_deletes_carry_the_identity_forward(self) -> None:
        """The walk survives the record classes that keep a note's identity."""
        from markdown_vault_mcp.git._cli_engine import _iter_name_status
        from markdown_vault_mcp.git.query import _path_at_ref

        stream = "\x1eA\0\nM\0new.md\0\x1eB\0\nR100\0old.md\0new.md\0"
        assert _path_at_ref(_iter_name_status(stream), "new.md", "abc123") == "old.md"


class TestBreadcrumbNeverFailsAWrite:
    """A write must not fail over a breadcrumb it could not compute."""

    def test_git_failure_is_swallowed(self, git_vault: Vault) -> None:
        """A probe that raises yields no breadcrumb, and the write still lands."""

        def exploding(*_args: object, **_kwargs: object) -> str | None:
            raise subprocess.SubprocessError("git exploded")

        git_vault._git_query_mgr._git_strategy.committed_revision = exploding  # type: ignore[union-attr]
        result = git_vault.writer.write("note.md", "# Written anyway\n")

        assert result.previous_revision is None
        assert (git_vault.source_dir / "note.md").read_text() == "# Written anyway\n"


class TestHistoricalSections:
    """Section selection over content that is no longer on disk."""

    def test_empty_section_is_rejected(self, git_vault: Vault) -> None:
        overwrite = git_vault.writer.write("note.md", "# Clobbered\n")
        assert overwrite.previous_revision is not None

        with pytest.raises(InvalidRequestError, match="non-empty heading"):
            git_vault.reader.read_revision(
                "note.md", overwrite.previous_revision, section="   "
            )

    def test_malformed_historical_frontmatter(self, tmp_path: Path) -> None:
        """Frontmatter that no longer parses is an error the caller can act on.

        The note is fine today; only the revision being asked for is broken,
        so nothing on disk warns the caller.
        """
        repo = tmp_path / "vault"
        _init(repo)
        _write(repo, "note.md", "---\ntitle: [unclosed\n---\n\n# Head\n\nbody\n")
        broken = _commit(repo, "seed with broken frontmatter")
        _write(repo, "note.md", "---\ntitle: fine\n---\n\n# Head\n\nbody\n")
        _commit(repo, "fix the frontmatter")

        strategy = GitWriteStrategy(GitWriteSettings(push_delay_s=0))
        vault = Vault(
            source_dir=repo,
            git_strategy=strategy,
            on_write=strategy,
            settings=VaultSettings(read_only=False),
        )
        vault.index.build_index()
        try:
            with pytest.raises(InvalidRequestError, match="malformed frontmatter"):
                vault.reader.read_revision("note.md", broken, section="Head")
            # The whole note at that revision is still readable.
            assert "unclosed" in vault.reader.read_revision("note.md", broken).content
        finally:
            vault.close()


class TestReadOnlyVault:
    """A refused write refuses before it spends anything on a breadcrumb."""

    def test_read_only_write_raises_without_probing(self, tmp_path: Path) -> None:
        repo = tmp_path / "vault"
        _init(repo)
        _write(repo, "note.md", "# v1\n")
        _commit(repo, "seed")
        strategy = GitWriteStrategy(GitWriteSettings(push_delay_s=0))
        vault = Vault(source_dir=repo, git_strategy=strategy, on_write=strategy)
        vault.index.build_index()
        calls: list[str] = []
        vault._writer_facet._previous_revision = lambda path: calls.append(path)  # type: ignore[assignment,func-returns-value]
        try:
            with pytest.raises(ReadOnlyError):
                vault.writer.write("note.md", "# nope\n")
            assert calls == []
        finally:
            vault.close()
