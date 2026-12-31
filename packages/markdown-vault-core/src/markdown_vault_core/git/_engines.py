"""The one place that builds the engine for a vault (#2749).

Every policy module asks an :class:`EngineBuilder` for the engine of a
history root, and for what is asked before a root is known to hold a usable
history: where the history around a directory is rooted, copying another
copy into a directory, the address of the copy the vault is exchanged with,
and what the engine runs on.  Which engine a vault gets is therefore decided
here and nowhere else.

That includes a vault with no history (#2748): the policy asks the builder
for the root once, hands back what it was told, and for "none" gets
:data:`~markdown_vault_core.git._no_history.NO_HISTORY`, the engine that
records nothing and says so.  The history policy, the store, the push
scheduler and the submodule guard do not branch on the missing root: where
a vault without history has an answer of its own, they ask the engine
:meth:`~markdown_vault_core.git._engine.Engine.keeps_history`.  What still
reads the missing root itself is listed in ``docs/design/design.md``.

An operator setting names the builder (#2516): :func:`engine_builder` maps
each value of ``MARKDOWN_VAULT_MCP_VERSION_CONTROL`` to one.
:data:`GIT_COMMAND_LINE` is the default, and :data:`NO_VERSION_CONTROL`
keeps no history even for a folder inside a repository.
:data:`GIT_COMMAND_LINE` is the only name outside
:mod:`markdown_vault_core.git._cli_engine` that reaches
:class:`~markdown_vault_core.git._cli_engine.GitCliEngine`;
``tests/test_git_only_in_the_engine.py`` holds that line.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from markdown_vault_core.git._cli_engine import GitCliEngine
from markdown_vault_core.git._engine import EngineRefusal
from markdown_vault_core.git._no_history import NO_HISTORY
from markdown_vault_core.git._run import _find_git_root

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_vault_core.git._engine import Engine

__all__ = [
    "GIT_COMMAND_LINE",
    "NO_VERSION_CONTROL",
    "EngineBuilder",
    "GitCommandLine",
    "NoVersionControl",
    "engine_builder",
]


class EngineBuilder(Protocol):
    """Builds the engine for a history root, and answers before there is one.

    Attributes:
        no_history_reason: Why a vault this builder serves may have no
            history, as one word for a diagnostic.
    """

    no_history_reason: str

    def history_root(self, directory: Path) -> Path | None:
        """Return the root of the history that holds *directory*, or ``None``.

        Args:
            directory: A path inside the vault.
        """
        ...

    def engine(self, root: Path | None, env: dict[str, str] | None = None) -> Engine:
        """Return the engine for the history at *root*.

        Args:
            root: The history's root directory, or ``None`` when the vault's
                folder was found in no history: the engine returned then
                keeps none, and says so.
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
    """Builds :class:`~markdown_vault_core.git._cli_engine.GitCliEngine`."""

    no_history_reason = "no_repository"

    def history_root(self, directory: Path) -> Path | None:
        """Return the top level of the repository around *directory*, or ``None``.

        Args:
            directory: A path inside the vault.
        """
        return _find_git_root(directory)

    def engine(self, root: Path | None, env: dict[str, str] | None = None) -> Engine:
        """Return the git command line bound to the repository at *root*.

        Args:
            root: The repository's top-level directory, or ``None`` for a
                folder that is in no repository, which gets the no-history
                engine.
            env: Environment for the git subprocesses; ``None`` inherits the
                server's.
        """
        return NO_HISTORY if root is None else GitCliEngine(root, env)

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


class NoVersionControl:
    """Builds the engine that keeps no history, whatever the folder is in.

    It looks for no repository and runs no process, so a vault's folder may
    sit inside one that something else records.
    """

    no_history_reason = "version_control_none"

    def history_root(self, directory: Path) -> Path | None:
        """Return ``None`` without looking: no history is this vault's."""
        del directory
        return None

    def engine(self, root: Path | None, env: dict[str, str] | None = None) -> Engine:
        """Return the engine that keeps no history, for any *root*."""
        del root, env
        return NO_HISTORY

    def origin_address(self, root: Path) -> str | None:
        """Return ``None``: the vault is exchanged with no other copy."""
        del root
        return None

    def clone(self, source: str, path: Path, env: dict[str, str] | None = None) -> None:
        """Decline: without version control there is no history to copy.

        Raises:
            EngineRefusal: Always.
        """
        del source, path, env
        raise EngineRefusal("this vault keeps no history, so it copies none")

    def runtime_version(self) -> str:
        """Return ``"none"``: this engine runs on no program."""
        return "none"


#: The builder a vault has unless an operator setting selects another.
GIT_COMMAND_LINE: EngineBuilder = GitCommandLine()

#: The builder of a vault whose operator turned version control off.
NO_VERSION_CONTROL: EngineBuilder = NoVersionControl()

#: Each value of ``MARKDOWN_VAULT_MCP_VERSION_CONTROL`` and the builder it
#: names.  ``config_sections.git.VERSION_CONTROL_VALUES`` lists the same
#: values for validation, which cannot import this package.
_BUILDERS: dict[str, EngineBuilder] = {
    "git": GIT_COMMAND_LINE,
    "none": NO_VERSION_CONTROL,
}


def engine_builder(version_control: str) -> EngineBuilder:
    """Return the builder the version-control setting's value names.

    Args:
        version_control: A value of ``MARKDOWN_VAULT_MCP_VERSION_CONTROL``.

    Raises:
        KeyError: If no builder has that name; configuration validation
            refuses such a value before this is asked.
    """
    return _BUILDERS[version_control]
