"""An in-memory exchange engine, for running the sync policy with no git behind it.

It passes the contract in ``tests/fixtures/exchange_contract.py``.
"""

from __future__ import annotations

import contextlib
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from markdown_vault_core.git import GitWriteSettings, GitWriteStrategy
from markdown_vault_core.git._engine import (
    Conflict,
    EngineCommandError,
    EngineError,
    EngineRefusal,
    Integration,
)
from markdown_vault_core.git.bootstrap import RepoBootstrap
from markdown_vault_core.git.push_scheduler import PushScheduler
from tests.fixtures.one_engine import OneEngine

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from markdown_vault_core.git._engine import Signatory, Standing
    from markdown_vault_core.git._engines import EngineBuilder
    from markdown_vault_core.git.health import SyncHealthTracker

COUNTERPART = "the-other-copy"


class FakeExchange:
    """An ``ExchangePort`` over a parent map: revisions are names, not commits.

    Args:
        parents: Each revision's parents.
        here: The revision the vault is at, or ``None`` for none yet.
        there: The revision the other copy is at, or ``None`` for none yet.
        linked: Whether there is a line to exchange with at all.
    """

    def __init__(
        self,
        parents: dict[str, tuple[str, ...]],
        here: str | None,
        there: str | None,
        *,
        linked: bool = True,
    ) -> None:
        self._parents = dict(parents)
        self.linked = linked
        self.here = here
        self.there = there
        self.reachable = True
        self.comparable = True
        self.count_failure: EngineError | None = None
        self.publish_failure: Exception | None = None
        self.conflicts: tuple[Conflict, ...] = ()
        self.integration_failure: EngineError | None = None
        self.recording_failure: EngineError | None = None
        self.content_failure: Exception | None = None
        self.unrecorded_change = False
        self.leftovers: bool | Exception = False
        self.inspections = 0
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

    def keeps_history(self) -> bool:
        """Return ``True``: it has revisions to exchange."""
        return True

    def has_unrecorded_changes(self, timeout: float) -> bool:
        """Answer :attr:`leftovers`, or fail with it.

        :attr:`unrecorded_change` is another matter: it stands in the way of
        an advance.
        """
        del timeout
        self.inspections += 1
        if isinstance(self.leftovers, Exception):
            raise self.leftovers
        return self.leftovers

    def _history(self, revision: str | None) -> set[str]:
        """Return *revision* and all it descends from; nothing for no revision."""
        if revision is None:
            return set()
        if revision not in self._parents:
            raise EngineCommandError(("history",), 128, f"no revision {revision}")
        seen: set[str] = set()
        pending = [revision]
        while pending:
            current = pending.pop()
            if current not in seen:
                seen.add(current)
                pending.extend(self._parents[current])
        return seen

    def current_revision(self) -> str | None:
        """Return where the vault is."""
        return self.here

    def record_here(self) -> str:
        """Record a revision on top of where the vault is, and return it."""
        base = self.here
        self.here = "first" if base is None else f"{base}'"
        self._parents[self.here] = () if base is None else (base,)
        return self.here

    def receive(self) -> None:
        """Do nothing, or fail when the other copy is out of reach."""
        self.calls.append("receive")
        if not self.reachable:
            raise EngineCommandError(("receive",), 1, "the other copy is away")

    def counterpart(self) -> str | None:
        """Return the one name this engine has for the other copy's line."""
        return COUNTERPART if self.linked else None

    def received_revision(self, counterpart: str) -> str | None:
        """Return where the other copy is."""
        assert counterpart == COUNTERPART
        return self.there

    def descends(self, revision: str, ancestor: str) -> bool:
        """Answer from the parent map, or fail when told it cannot tell."""
        if not self.comparable:
            raise EngineCommandError(("descends",), 128, "cannot tell\n  why\n")
        return ancestor in self._history(revision)

    def revisions_beyond(self, revision: str, base: str | None) -> int:
        """Count what *revision* has that *base* lacks, or fail as told."""
        if self.count_failure is not None:
            raise self.count_failure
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
        """Add a revision with the integrated two as parents, or fail as told."""
        del author
        merged = "+".join(integration.handle)
        self.calls.append(f"record_integration {merged}")
        if self.recording_failure is not None:
            raise self.recording_failure
        self.resolved.append(tuple(resolved))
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
        if self.here is not None and self.here not in self._history(revision):
            raise EngineRefusal("not a descendant")
        if self.unfinished_operation:
            raise EngineRefusal("not advanced: a rebase is in progress")
        if self.unrecorded_change:
            raise EngineCommandError(("advance",), 1, "would overwrite a change")
        self.here = revision

    def receive_content(self) -> str:
        """Fetch nothing, or fail as told."""
        self.calls.append("receive_content")
        if self.content_failure is not None:
            raise self.content_failure
        return ""

    def has_unpublished(self, counterpart: str) -> bool:
        """Return whether the vault is ahead of the other copy."""
        assert counterpart == COUNTERPART
        return (
            self.here is not None and self.revisions_beyond(self.here, self.there) > 0
        )

    def publish(self) -> None:
        """Move the other copy to where the vault is.

        It fails when the other copy has more or is out of reach.
        """
        self.calls.append("publish")
        if self.publish_failure is not None:
            raise self.publish_failure
        if not self.reachable:
            raise EngineCommandError(("publish",), 128, "the other copy is away")
        if self.there is not None and self.there not in self._history(self.here):
            raise EngineCommandError(("publish",), 1, "rejected (non-fast-forward)")
        self.there = self.here


def exchanging_settings(engine: FakeExchange, **settings: Any) -> GitWriteSettings:
    """Return settings of a store that pulls and pushes through *engine*.

    Args:
        engine: The engine the store uses.
        **settings: Fields of :class:`GitWriteSettings` to set; pulling and
            pushing are on, and large-file content is off.
    """
    return GitWriteSettings(
        **{
            "engines": cast("EngineBuilder", OneEngine(engine)),
            "enable_pull": True,
            "enable_push": True,
            "git_lfs": False,
            **settings,
        }
    )


def exchanging_store(engine: FakeExchange, **settings: Any) -> GitWriteStrategy:
    """Return a started store over *engine*; see :func:`exchanging_settings`."""
    return GitWriteStrategy(
        exchanging_settings(engine, **settings), repo_path=engine.root
    )


def record_quiescing(
    store: GitWriteStrategy, log: list[str], *, drained: bool = True
) -> None:
    """Have *store* write down in *log* when it holds writes back, and drains them.

    Args:
        store: The store whose pulls are to be watched.
        log: Gets ``pause``, ``drain`` and ``resume`` as they happen.
        drained: Whether the queue of writes is said to have drained.
    """

    @contextlib.contextmanager
    def pause() -> Iterator[None]:
        log.append("pause")
        try:
            yield
        finally:
            log.append("resume")

    def drain() -> bool:
        log.append("drain")
        return drained

    store.set_write_quiescer(pause_writes=pause, drain_writes=drain)


def scheduler_over(
    engine: FakeExchange,
    health: SyncHealthTracker,
    *,
    lock: threading.Lock | None = None,
    token: str | None = None,
) -> PushScheduler:
    """Return a push scheduler that publishes through *engine*, with no timer.

    Args:
        engine: The engine it publishes through.
        health: Where it reports each outcome.
        lock: The lock it shares with the store; its own when left out.
        token: A credential to keep out of the log.
    """
    lock = lock or threading.Lock()
    bootstrap = RepoBootstrap(
        lock=lock,
        token=token,
        username="user",
        repo_url=None,
        engines=cast("EngineBuilder", OneEngine(engine)),
    )
    bootstrap.ensure_git_root(engine.root)
    return PushScheduler(
        lock=lock,
        bootstrap=bootstrap,
        health=health,
        enable_push=True,
        push_delay_s=0,
    )
