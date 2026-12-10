"""The engine of a vault with no version control (#2748).

A vault may have no version control at all, and that vault has an engine
too: :class:`NoHistory` records nothing, has no history, and says so
(:meth:`NoHistory.keeps_history`).  It implements the four ports of
:mod:`markdown_vault_mcp.git._engine` with the answers that follow from
that: no revision, nothing recorded, nothing to receive or to publish, no
nested history.  Where an operation needs a revision this engine cannot
have, it declines with an :class:`~markdown_vault_mcp.git._engine.EngineRefusal`
that names the reason in its own words.  It is not a gap: nothing is logged
as missing.

It runs no process and reads no file.
"""

# ruff: noqa: ARG002 -- each operation has its port's signature and reads none of it

from __future__ import annotations

from typing import TYPE_CHECKING

from markdown_vault_mcp.git._engine import EngineRefusal

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from pathlib import Path

    from markdown_vault_mcp.git._engine import (
        Accepted,
        Change,
        Comparison,
        Integration,
        PendingChange,
        RevisionChanges,
        RevisionInfo,
        Signatory,
        Standing,
        StoredEntry,
        Window,
    )

__all__ = ["NO_HISTORY", "NoHistory"]

_REASON = "this vault keeps no history"


def _declined(what: str) -> EngineRefusal:
    """Return the refusal for *what*, which needs a history this engine lacks."""
    return EngineRefusal(f"{_REASON}, so {what}")


class NoHistory:
    """Records nothing, has no history, and says so.

    It holds no state, so one instance serves every vault without version
    control.
    """

    def keeps_history(self) -> bool:
        """Return ``False``: this engine keeps no history."""
        return False

    @property
    def root(self) -> Path:
        """No history, so no directory its paths are relative to.

        Raises:
            EngineRefusal: Always.
        """
        raise _declined("it has no history root")

    # -- reading ---------------------------------------------------------

    def resolve_revision(self, ref: str) -> str | None:
        """Return ``None``: no name is a revision."""
        return None

    def has_history(self) -> bool:
        """Return ``False``: nothing is ever recorded."""
        return False

    def is_ancestor(self, revision: str) -> bool:
        """Return ``False``: the current state descends from no revision."""
        return False

    def is_recorded(self, path: str) -> bool:
        """Return ``False``: no file is being recorded."""
        return False

    def changes_since(self, revision: str, path: str) -> Iterator[Change]:
        """Yield nothing: no change is recorded."""
        return iter(())

    def revisions_changing(
        self,
        path: str,
        *,
        start: str | None = None,
        since: str | None = None,
        first_parent: bool = False,
    ) -> Sequence[RevisionChanges]:
        """Return no revision."""
        return ()

    def revision_before(self, when: str) -> str | None:
        """Return ``None``: nothing was recorded by any date."""
        return None

    def revisions_under(self, path: str, window: Window) -> Sequence[RevisionInfo]:
        """Return no revision."""
        return ()

    def revisions_following(self, path: str, window: Window) -> Sequence[RevisionInfo]:
        """Return no revision."""
        return ()

    def revisions_touching(
        self,
        path: str,
        *,
        start: str | None = None,
        exclude: Sequence[str] = (),
        window: Window,
    ) -> Sequence[str]:
        """Return no revision."""
        return ()

    def describe_revisions(self, revisions: Iterable[str]) -> Sequence[RevisionInfo]:
        """Return no description: no revision exists to describe."""
        return ()

    def parents(self, revision: str) -> Sequence[str]:
        """Return no parent."""
        return ()

    def changes_between(
        self,
        earlier: str | None,
        later: str | None,
    ) -> Sequence[Change]:
        """Return no change: no two recorded states exist to differ."""
        return ()

    def entry_at(self, revision: str, path: str) -> StoredEntry | None:
        """Return ``None``: no revision holds anything."""
        return None

    def read_object(self, object_id: str) -> bytes:
        """Decline: no content is stored.

        Raises:
            EngineRefusal: Always.
        """
        raise _declined("it stores no content")

    def latest_revision(self, path: str) -> str | None:
        """Return ``None``: no revision changed any path."""
        return None

    def matches_revision(self, revision: str, path: str) -> bool:
        """Return ``False``: no revision holds the file."""
        return False

    def revisions_since(
        self,
        path: str,
        revision: str,
        limit: int | None,
    ) -> Sequence[RevisionInfo]:
        """Return no revision."""
        return ()

    def outline_revisions(self, revisions: Iterable[str]) -> Sequence[RevisionInfo]:
        """Return no revision."""
        return ()

    def order_revisions(self, revisions: Iterable[str]) -> Sequence[str]:
        """Return no revision."""
        return ()

    def has_parent(self, revision: str) -> bool:
        """Return ``False``."""
        return False

    def empty_state(self) -> str:
        """Return the name of the state that holds no document.

        It is the only state this engine knows, and it has no identifier
        another engine would recognise.
        """
        return ""

    def is_binary(self, comparison: Comparison) -> bool:
        """Return ``False``: the engine cannot say."""
        return False

    def render(self, comparison: Comparison, *, summary: bool = False) -> str:
        """Decline: no recorded state exists to compare.

        Raises:
            EngineRefusal: Always.
        """
        raise _declined("it has no recorded state to compare")

    def render_first(self, revision: str, path: str, *, summary: bool = False) -> str:
        """Decline: no revision introduced anything.

        Raises:
            EngineRefusal: Always.
        """
        raise _declined("it has no recorded state to compare")

    # -- recording -------------------------------------------------------

    def accept(self, change: PendingChange) -> Accepted | None:
        """Return ``None``: there is nothing to record for any change."""
        return None

    def differs(self, accepted: Sequence[Accepted]) -> bool:
        """Return ``False``: nothing was taken on, so nothing differs."""
        return False

    def record(
        self,
        accepted: Sequence[Accepted],
        message: str,
        committer: Signatory,
        author: Signatory | None = None,
    ) -> None:
        """Decline: this engine issued no receipt, and records no revision.

        Raises:
            EngineRefusal: Always.
        """
        raise _declined("it records no revision")

    def has_unrecorded_changes(self, timeout: float) -> bool:
        """Return ``False``: no change is this engine's to record."""
        return False

    # -- exchange --------------------------------------------------------

    def current_revision(self) -> str | None:
        """Decline: nothing is recorded, so the vault is at no revision.

        Raises:
            EngineRefusal: Always.
        """
        raise _declined("the vault is at no revision")

    def line_name(self) -> str:
        """Decline: the vault is on no line of history.

        Raises:
            EngineRefusal: Always.
        """
        raise _declined("the vault is on no line of history")

    def receive(self) -> None:
        """Do nothing: no other copy has recorded anything for this one."""

    def counterpart(self) -> str | None:
        """Return ``None``: there is no line to exchange with."""
        return None

    def received_revision(self, counterpart: str) -> str | None:
        """Return ``None``: nothing was ever received."""
        return None

    def descends(self, revision: str, ancestor: str) -> bool:
        """Return ``False``: neither names a revision."""
        return False

    def revisions_beyond(self, revision: str, base: str | None) -> int:
        """Return ``0``."""
        return 0

    def integrate(self, revision: str, other: str) -> Integration:
        """Decline: there are no two lines to integrate.

        Raises:
            EngineRefusal: Always.
        """
        raise _declined("it has nothing to integrate")

    def record_integration(
        self,
        integration: Integration,
        message: str,
        committer: Signatory,
        author: Signatory | None = None,
        resolved: Sequence[Standing] = (),
    ) -> str:
        """Decline: this engine issued no receipt, and records no revision.

        Raises:
            EngineRefusal: Always.
        """
        raise _declined("it records no revision")

    def advance(self, revision: str) -> None:
        """Decline: there is no revision to move the vault to.

        Raises:
            EngineRefusal: Always.
        """
        raise _declined("the vault moves to no revision")

    def receive_content(self) -> str:
        """Return ``""``: no content is kept apart from a history."""
        return ""

    def has_unpublished(self, counterpart: str) -> bool:
        """Return ``False``: there is no revision to publish."""
        return False

    def publish(self) -> None:
        """Do nothing: there is no revision to send."""

    # -- nesting ---------------------------------------------------------

    def nested_histories(self) -> Sequence[str]:
        """Return none: no history records a nested one."""
        return ()

    def nesting_record(self) -> Path:
        """Decline: no file records nested histories.

        Raises:
            EngineRefusal: Always.
        """
        raise _declined("no file records nested histories")

    def is_history_root(self, directory: Path) -> bool:
        """Return ``False``: this engine recognises no history anywhere."""
        return False


#: The engine of every vault that has no version control.
NO_HISTORY = NoHistory()
