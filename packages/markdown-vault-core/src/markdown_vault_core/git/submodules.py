"""Refuse writes hidden inside submodules or nested repositories (#1564, #1949).

Writes use the superproject, which refuses to stage a path
inside a submodule (``fatal: Pathspec ... is in submodule``). A write there
would land on disk and never reach git, so the write managers ask
:class:`SubmoduleGuard` first and refuse. What git does is recorded in
``docs/design/reference/git-submodules.md``.

The guard decides and caches; it runs no git. It asks an engine, through
:class:`~markdown_vault_core.git._engine.NestingPort`, which paths the
history records as nested histories and whether a directory is the root of
one (#1310, #2503).

For registered submodules, a gitlink (mode ``160000`` in
``git ls-files --stage``) makes git refuse, whether initialised or not. The list
is read again only when the index file changes, so an unchanged index costs
one ``stat``. When git cannot list the index the guard logs it, keeps the
gitlinks it last listed, and asks again on the next write. With no successful
listing it has no gitlink boundaries; live marker discovery still applies.

Plain nested repositories have no gitlink: the engine checks their .git
directory or gitfile live, confirming metadata through native structural
resolution. File and inside-only queries inspect ancestors; holding queries
walk the requested directory, pruning metadata and stopping at the first
repository. Filesystem inspection and Git launch faults propagate.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from markdown_vault_core.exceptions import SubmodulePathError
from markdown_vault_core.git._engine import EngineError
from markdown_vault_core.git._engines import GIT_COMMAND_LINE
from markdown_vault_core.utils.fs import is_directory

if TYPE_CHECKING:
    from collections.abc import Callable

    from markdown_vault_core.git._engine import NestingPort
    from markdown_vault_core.git._engines import EngineBuilder

__all__ = ["SubmoduleGuard", "history_through"]

logger = logging.getLogger(__name__)

# (st_mtime_ns, st_ctime_ns, st_size, st_ino) of the index file, or None when
# it is absent.
_IndexKey = tuple[int, int, int, int] | None


class SubmoduleGuard:
    """Answer whether a path lies in, or holds, a submodule or nested repository.

    The git root is found from the vault directory on the first call and kept,
    found or not, as the git strategy keeps its own; never from the path
    asked about, which may itself be inside a submodule. With no repository
    nothing is refused. Thread-safe.

    Args:
        source_dir: The vault root.
        history_of: Returns the engine of the history that holds a
            directory, or ``None`` where there is none. The default asks
            the engine builder, which answers a vault in no repository with
            the engine that keeps no history (:func:`history_through`).
        inactive_reason: What the guard logs as the reason when
            *history_of* finds no history; a builder names its own
            (``EngineBuilder.no_history_reason``).
    """

    def __init__(
        self,
        source_dir: Path,
        history_of: Callable[[Path], NestingPort | None] | None = None,
        *,
        inactive_reason: str = GIT_COMMAND_LINE.no_history_reason,
    ) -> None:
        self._source_dir = source_dir.resolve()
        self._history_of = history_of or history_through(GIT_COMMAND_LINE)
        self._inactive_reason = inactive_reason
        self._lock = threading.Lock()
        self._root_checked = False
        self._engine: NestingPort | None = None
        self._root: Path | None = None
        self._index: Path | None = None
        self._index_key: _IndexKey = None
        self._listed = False
        self._gitlinks: tuple[Path, ...] = ()

    def submodule_of(
        self, abs_path: Path, *, holding: bool = True
    ) -> tuple[str, bool] | None:
        """Return the submodule or nested repository *abs_path* lies in or holds.

        Args:
            abs_path: An absolute path inside the vault.
            holding: Also look for repositories below a directory. ``False``
                checks only the target and its ancestors.

        Returns:
            ``(repository, inside)``: its vault-relative POSIX path, and
            ``True`` when *abs_path* is the repository or lies inside it,
            ``False`` when it is a folder holding the repository. ``None`` when
            no requested relation holds, or the vault is not in a git repository.

        Raises:
            OSError: If filesystem inspection is refused.
        """
        target = abs_path.resolve()
        gitlinks = self._current_gitlinks()
        engine = self._engine
        if engine is None:
            return None
        for gitlink in gitlinks:
            if target == gitlink or target.is_relative_to(gitlink):
                return self._name(gitlink), True
        # Every containing boundary precedes holding-only matches: an outer
        # plain repository can itself hold an indexed gitlink (#1949).
        nested = self._containing_repository(engine, target)
        if nested is not None:
            return self._name(nested), True
        if not holding:
            return None
        for gitlink in gitlinks:
            if gitlink.is_relative_to(target):
                return self._name(gitlink), False
        nested = self._held_repository(engine, target)
        return (self._name(nested), False) if nested is not None else None

    def _containing_repository(self, engine: NestingPort, target: Path) -> Path | None:
        """Find a real repository on the target's ancestry below the vault."""
        candidate = target
        while candidate != self._source_dir and candidate.is_relative_to(
            self._source_dir
        ):
            if engine.is_history_root(candidate):
                return candidate
            candidate = candidate.parent
        return None

    def _held_repository(self, engine: NestingPort, target: Path) -> Path | None:
        """Find the first repository below this directory, without following links."""
        if not is_directory(target):
            return None
        for dirpath, dirnames, _files in os.walk(
            target, onerror=_raise_walk_error, followlinks=False
        ):
            dirnames[:] = [name for name in dirnames if name != ".git"]
            candidate = Path(dirpath)
            if candidate != target and engine.is_history_root(candidate):
                return candidate
        return None

    def refuse(
        self, abs_path: Path, argument: str, path: str, *, holding: bool = True
    ) -> None:
        """Raise when *abs_path* lies in or holds a submodule or nested repository.

        Args:
            abs_path: The validated absolute path the write would touch.
            argument: The tool parameter that carried *path*.
            path: The path as the caller sent it.
            holding: Also refuse a folder holding a protected repository. ``False``
                for a destination folder, whose repositories a move leaves
                alone.

        Raises:
            SubmodulePathError: When :meth:`submodule_of` finds a repository
                that the arguments refuse.
        """
        found = self.submodule_of(abs_path, holding=holding)
        if found is None:
            return
        submodule, inside = found
        build = SubmodulePathError.inside if inside else SubmodulePathError.holds
        raise build(argument, path, submodule)

    def _name(self, gitlink: Path) -> str:
        return gitlink.relative_to(self._source_dir).as_posix()

    def _current_gitlinks(self) -> tuple[Path, ...]:
        with self._lock:
            engine = self._history()
            if engine is None:
                return ()
            # An index file git would not name cannot be watched: list it
            # on every call instead.
            key = _index_key(self._index) if self._index is not None else None
            if self._listed and self._index is not None and key == self._index_key:
                return self._gitlinks
            gitlinks = self._read_gitlinks(engine)
            if gitlinks is None:
                # Key left as it was, so the next call asks git again.
                return self._gitlinks
            self._gitlinks, self._index_key, self._listed = gitlinks, key, True
            return gitlinks

    def _history(self) -> NestingPort | None:
        """Find the vault's history once, and the file to watch with it."""
        if not self._root_checked:
            engine = self._history_of(self._source_dir)
            if engine is None:
                logger.info(
                    "submodule_guard_inactive source_dir=%s reason=%s",
                    self._source_dir,
                    self._inactive_reason,
                )
            else:
                self._engine = engine
                self._root = engine.root.resolve()
                self._index = _index_file(engine, self._root)
            self._root_checked = True
        return self._engine

    def _read_gitlinks(self, engine: NestingPort) -> tuple[Path, ...] | None:
        """List the gitlinks under the vault, or ``None`` when the engine fails."""
        root = self._root if self._root is not None else engine.root
        try:
            names = engine.nested_histories()
        except (EngineError, FileNotFoundError) as exc:
            logger.warning("submodule_list_failed root=%s err=%s", root, exc)
            return None
        # A gitlink outside the vault (a vault that is a repository's
        # subfolder) is never a write target.
        return tuple(
            gitlink
            for gitlink in (root / name for name in names)
            if gitlink.is_relative_to(self._source_dir)
        )


def history_through(engines: EngineBuilder) -> Callable[[Path], NestingPort | None]:
    """Return a ``history_of`` whose engines *engines* builds.

    Args:
        engines: What builds the engine of a history root.

    Returns:
        A callable that asks *engines* where the history around a directory
        is rooted and for the engine of that root, and returns that engine,
        or ``None`` where the engine says it keeps no history: such a vault
        has no nested history to guard.
    """

    def history_of(source_dir: Path) -> NestingPort | None:
        found = engines.history_root(source_dir)
        engine = engines.engine(None if found is None else found.resolve())
        return engine if engine.keeps_history() else None

    return history_of


def _raise_walk_error(exc: OSError) -> None:
    """Keep an unreadable subtree from looking like a safe empty directory."""
    raise exc


def _index_file(engine: NestingPort, root: Path) -> Path | None:
    """Return the file to watch for the history at *root*, if the engine names one."""
    try:
        return engine.nesting_record()
    except (EngineError, FileNotFoundError) as exc:
        logger.warning("submodule_index_unknown root=%s err=%s", root, exc)
        return None


def _index_key(index: Path) -> _IndexKey:
    """Identify the index file's current version, or ``None`` when absent."""
    try:
        st = index.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino
