"""An in-memory exchange engine, for running the sync policy with no git behind it."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from markdown_vault_mcp.git._engine import (
    Conflict,
    EngineCommandError,
    EngineError,
    EngineRefusal,
    Integration,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from markdown_vault_mcp.git._engine import Signatory, Standing

COUNTERPART = "the-other-copy"


class FakeExchange:
    """An ``ExchangePort`` over a parent map: revisions are names, not commits.

    Args:
        parents: Each revision's parents.
        here: The revision the vault is at.
        there: The revision the other copy is at, or ``None`` for no line to
            exchange with.
    """

    def __init__(
        self, parents: dict[str, tuple[str, ...]], here: str, there: str | None
    ) -> None:
        self._parents = parents
        self.here = here
        self.there = there
        self.reachable = True
        self.comparable = True
        self.countable = True
        self.conflicts: tuple[Conflict, ...] = ()
        self.integration_failure: EngineError | None = None
        self.unrecorded_change = False
        self.unfinished_operation = False
        self.recorded: list[tuple[str, Signatory]] = []
        self.objects: dict[str, bytes] = {}
        self.held: set[tuple[str, str]] = set()
        self.resolved: list[tuple[Standing, ...]] = []
        self.calls: list[str] = []

    @property
    def root(self) -> Path:
        """A directory nothing is read from."""
        return Path("nowhere")

    def _history(self, revision: str) -> set[str]:
        seen: set[str] = set()
        pending = [revision]
        while pending:
            current = pending.pop()
            if current not in seen:
                seen.add(current)
                pending.extend(self._parents[current])
        return seen

    def current_revision(self) -> str:
        """Return where the vault is."""
        return self.here

    def receive(self) -> None:
        """Do nothing, or fail when the other copy is out of reach."""
        self.calls.append("receive")
        if not self.reachable:
            raise EngineCommandError(("receive",), 1, "the other copy is away")

    def counterpart(self) -> str | None:
        """Return the one name this engine has for the other copy's line."""
        return None if self.there is None else COUNTERPART

    def received_revision(self, counterpart: str) -> str | None:
        """Return where the other copy is."""
        assert counterpart == COUNTERPART
        return self.there

    def descends(self, revision: str, ancestor: str) -> bool:
        """Answer from the parent map, or fail when told it cannot tell."""
        if not self.comparable:
            raise EngineCommandError(("descends",), 128, "cannot tell")
        return ancestor in self._history(revision)

    def revisions_beyond(self, revision: str, base: str) -> int:
        """Count what *revision* has that *base* lacks, or fail when told to."""
        if not self.countable:
            raise EngineCommandError(("count",), 128, "cannot count")
        return len(self._history(revision) - self._history(base))

    def integrate(self, revision: str, other: str) -> Integration:
        """Join two revisions, with the conflicts or the failure it was told of."""
        self.calls.append(f"integrate {revision} {other}")
        if self.integration_failure is not None:
            raise self.integration_failure
        return Integration((revision, other), self.conflicts)

    def record_integration(
        self,
        integration: Integration,
        message: str,
        committer: Signatory,
        author: Signatory | None = None,
        resolved: Sequence[Standing] = (),
    ) -> str:
        """Add a revision whose parents are the two that were integrated."""
        del author
        self.resolved.append(tuple(resolved))
        merged = "+".join(integration.handle)
        self.calls.append(f"record_integration {merged}")
        self._parents[merged] = integration.handle
        self.recorded.append((message, committer))
        return merged

    def read_object(self, object_id: str) -> bytes:
        """Return the bytes the test stored under *object_id*."""
        return self.objects[object_id]

    def entry_at(self, revision: str, path: str) -> object | None:
        """Return something when the test said *revision* holds *path*."""
        return path if (revision, path) in self.held else None

    def advance(self, revision: str) -> None:
        """Move the vault to *revision* when it descends from where it is."""
        self.calls.append(f"advance {revision}")
        if self.here not in self._history(revision):
            raise EngineRefusal("not a descendant")
        if self.unfinished_operation:
            raise EngineRefusal("not advanced: a rebase is in progress")
        if self.unrecorded_change:
            raise EngineCommandError(("advance",), 1, "would overwrite a change")
        self.here = revision

    def receive_content(self) -> str:
        """Fetch nothing."""
        self.calls.append("receive_content")
        return ""

    def has_unpublished(self, counterpart: str) -> bool:
        """Return whether the vault is ahead of the other copy."""
        assert counterpart == COUNTERPART and self.there is not None
        return self.revisions_beyond(self.here, self.there) > 0

    def publish(self) -> None:
        """Move the other copy to where the vault is, unless it has more."""
        self.calls.append("publish")
        if self.there is not None and self.there not in self._history(self.here):
            raise EngineRefusal("rejected: non-fast-forward")
        self.there = self.here
