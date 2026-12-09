"""The one place that builds the engine for a vault (#2749).

Every policy module asks an :class:`EngineBuilder` for the engine of a
history root, and for the three things asked before a root is known to hold
a usable history: copying another copy into a directory, the address of the
copy the vault is exchanged with, and what the engine runs on.  Which engine
a vault gets is therefore decided here and nowhere else.

:data:`GIT_COMMAND_LINE` is the builder every vault has today.  It is the
only name outside :mod:`markdown_vault_mcp.git._cli_engine` that reaches
:class:`~markdown_vault_mcp.git._cli_engine.GitCliEngine`;
``tests/test_git_only_in_the_engine.py`` holds that line.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from markdown_vault_mcp.git._cli_engine import GitCliEngine

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_vault_mcp.git._engine import Engine

__all__ = ["GIT_COMMAND_LINE", "EngineBuilder", "GitCommandLine"]


class EngineBuilder(Protocol):
    """Builds the engine for a history root, and answers before there is one."""

    def engine(self, root: Path, env: dict[str, str] | None = None) -> Engine:
        """Return the engine for the history at *root*.

        Args:
            root: The history's root directory.
            env: The environment the engine's commands run in; ``None`` is
                the server's own.  The caller creates it and cleans it up.
        """
        ...

    def origin_address(self, root: Path) -> str | None:
        """Return the address of the copy *root* is exchanged with, or ``None``.

        Raises:
            FileNotFoundError: If the engine's program is not installed.
        """
        ...

    def clone(self, source: str, path: Path, env: dict[str, str] | None = None) -> None:
        """Copy the history at *source* into *path*.

        Raises:
            FileNotFoundError: If the engine's program is not installed.
            EngineCommandError: If the copy fails.
        """
        ...

    def runtime_version(self) -> str:
        """Return what the engine runs on, for a startup diagnostic.

        Raises:
            OSError: If the engine's program cannot be run.
            EngineError: If it does not answer.
        """
        ...


class GitCommandLine:
    """Builds :class:`~markdown_vault_mcp.git._cli_engine.GitCliEngine`."""

    def engine(self, root: Path, env: dict[str, str] | None = None) -> Engine:
        """Return the git command line bound to the repository at *root*.

        Args:
            root: The repository's top-level directory.
            env: Environment for the git subprocesses; ``None`` inherits the
                server's.
        """
        return GitCliEngine(root, env)

    def origin_address(self, root: Path) -> str | None:
        """Return the ``origin`` remote's address in *root*, or ``None``.

        Raises:
            FileNotFoundError: If git is not installed.
        """
        return GitCliEngine(root).origin_address()

    def clone(self, source: str, path: Path, env: dict[str, str] | None = None) -> None:
        """Clone *source* into *path*.

        Raises:
            FileNotFoundError: If git is not installed.
            EngineCommandError: If the clone fails, carrying git's stderr.
        """
        GitCliEngine.clone(source, path, env)

    def runtime_version(self) -> str:
        """Return what ``git --version`` prints.

        Raises:
            OSError: If git cannot be run.
            EngineError: If it exits non-zero or does not answer in time.
        """
        return GitCliEngine.runtime_version()


#: The builder every vault has until an operator setting selects another.
GIT_COMMAND_LINE: EngineBuilder = GitCommandLine()
