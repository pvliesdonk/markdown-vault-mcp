"""The store a real-repository scenario runs against, chosen by the engine setting.

A scenario module imports :func:`store` and :func:`make_store` and names no
engine.  Both build the store from one value of
``MARKDOWN_VAULT_MCP_VERSION_CONTROL``, and :func:`version_control` hands
them every registered value in turn, so an engine registered later runs the
scenarios with no edit to them (#2517).

A scenario needs an engine that keeps a history.  The engine is asked
(:meth:`~markdown_vault_core.git._engine.Engine.keeps_history`), never
recognised by name: a value whose engine keeps none is skipped, with that as
the reason.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core.git._engines import engine_builder
from markdown_vault_core.git.strategy import GitWriteSettings, GitWriteStrategy
from markdown_vault_mcp.config_sections.git import VERSION_CONTROL_VALUES

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


def keeps_history(version_control: str, directory: Path) -> bool:
    """Return whether the engine *version_control* names keeps a history.

    The engine is built for a repository, as a scenario's is: built for a
    folder in no repository, the git command line's is the no-history engine
    too.

    Args:
        version_control: A value of ``MARKDOWN_VAULT_MCP_VERSION_CONTROL``.
        directory: An empty directory to make that repository in.
    """
    subprocess.run(
        ["git", "init", "-q", str(directory)], check=True, capture_output=True
    )
    builder = engine_builder(version_control)
    return builder.engine(builder.history_root(directory)).keeps_history()


def scenario_store(
    version_control: str, repo_path: Path | None = None, **settings: Any
) -> GitWriteStrategy:
    """Build the store of a scenario on the engine *version_control* names.

    It neither publishes nor fetches large-file content unless *settings*
    says otherwise.

    Args:
        version_control: A value of ``MARKDOWN_VAULT_MCP_VERSION_CONTROL``.
        repo_path: The served folder, where the scenario binds the store to
            one.
        **settings: Fields of :class:`GitWriteSettings` to set.
    """
    chosen: dict[str, Any] = {"enable_push": False, "git_lfs": False, **settings}
    return GitWriteStrategy(
        GitWriteSettings(engines=engine_builder(version_control), **chosen),
        repo_path=repo_path,
    )


class StoreMaker:
    """Builds a scenario's stores on one engine, and closes them afterwards."""

    def __init__(self, version_control: str) -> None:
        self._version_control = version_control
        self._made: list[GitWriteStrategy] = []

    def __call__(
        self, repo_path: Path | None = None, **settings: Any
    ) -> GitWriteStrategy:
        """Build a store as :func:`scenario_store` does."""
        made = scenario_store(self._version_control, repo_path, **settings)
        self._made.append(made)
        return made

    def close(self) -> None:
        """Close every store built, newest first."""
        while self._made:
            self._made.pop().close()


@pytest.fixture(params=VERSION_CONTROL_VALUES)
def version_control(
    request: pytest.FixtureRequest,
    tmp_path_factory: pytest.TempPathFactory,
    isolated_git: None,  # noqa: ARG001
) -> str:
    """Each registered engine setting whose engine keeps a history."""
    value: str = request.param
    if not keeps_history(value, tmp_path_factory.mktemp("history-probe")):
        pytest.skip(f"version control {value!r} keeps no history")
    return value


@pytest.fixture
def make_store(version_control: str) -> Iterator[StoreMaker]:
    """Build stores on the selected engine, for a scenario that binds its own."""
    maker = StoreMaker(version_control)
    yield maker
    maker.close()


@pytest.fixture
def store(make_store: StoreMaker) -> GitWriteStrategy:
    """The selected engine's store, bound to no folder."""
    return make_store()
