"""Tests for the versioning seam: the git facet protocols (#1229).

Two things are pinned here.  First, that ``GitWriteStrategy`` really does
satisfy each facet, so the annotations the consumers now carry are not merely
decorative.  Second — the point of the seam — that the consumers accept *any*
object of the right shape, not only that one class: the ``sync_now`` gate used
to run ``isinstance(strategy, GitWriteStrategy)`` and read a private
attribute, so a fake proves the coupling is genuinely gone.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from unittest.mock import create_autospec

import pytest

from markdown_vault_mcp.exceptions import InvalidRequestError
from markdown_vault_mcp.git import (
    GitWriteSettings,
    GitWriteStrategy,
    HistorySource,
    Syncer,
    VersionedStore,
    Versioner,
)
from markdown_vault_mcp.git.interfaces import UnrecordedPathAnswers

pytestmark = pytest.mark.small


class TestProtocolConformance:
    """``GitWriteStrategy`` implements all three facets."""

    @pytest.mark.parametrize(
        "protocol",
        [HistorySource, Syncer, Versioner, VersionedStore, UnrecordedPathAnswers],
        ids=["history", "syncer", "versioner", "store", "unrecorded"],
    )
    def test_strategy_satisfies_facet(self, protocol: type) -> None:
        """The one implementation satisfies each narrow interface.

        Constructed without ``repo_path`` so nothing touches the filesystem —
        conformance is about the shape, not about having a repository.
        """
        assert isinstance(GitWriteStrategy(), protocol)

    def test_unrelated_object_does_not_satisfy_syncer(self) -> None:
        """The runtime check is a real check, not a rubber stamp."""
        assert not isinstance(object(), Syncer)

    def test_history_source_does_not_imply_syncer(self) -> None:
        """The facets are independent: satisfying one is not satisfying all.

        This is what makes the split worth having — a history-only backend is
        expressible.
        """

        class HistoryOnly:
            def get_file_history(self, *args: Any, **kwargs: Any) -> list[Any]: ...
            def get_file_diff(self, *args: Any, **kwargs: Any) -> str: ...

        assert isinstance(HistoryOnly(), HistorySource)
        assert not isinstance(HistoryOnly(), Syncer)


class TestPromotedPublicSurface:
    """The members ``_tools/git.py`` used to reach for privately."""

    def test_is_managed_reflects_construction(self) -> None:
        """``is_managed`` replaces the private ``_managed`` read."""
        assert GitWriteStrategy(GitWriteSettings(managed=True)).is_managed is True
        assert GitWriteStrategy(GitWriteSettings(managed=False)).is_managed is False

    def test_resolve_force_repo_raises_without_repo_path(self) -> None:
        """Without a configured tree the force_* methods have nothing to act on."""
        with pytest.raises(RuntimeError, match="repo_path"):
            GitWriteStrategy().resolve_force_repo()

    def test_the_seam_names_no_line_of_history(self) -> None:
        """Nothing above the engine asks which line of history a vault is on."""
        assert not hasattr(Syncer, "branch_name")
        assert not hasattr(GitWriteStrategy, "branch_name")
        assert not hasattr(Syncer, "head_sha")
        assert not hasattr(GitWriteStrategy, "head_sha")


def _syncer(*, managed: bool) -> Any:
    """Return a store that has the shape of a :class:`Syncer` and is no strategy."""
    return create_autospec(Syncer, instance=True, is_managed=managed)


class TestManagedGateAcceptsAnySyncer:
    """The ``sync_now`` gate depends on the seam, not on the class."""

    def test_fake_syncer_passes_the_managed_gate(self) -> None:
        """A non-GitWriteStrategy store in managed mode is accepted.

        Before #1229 this raised, because the gate ran an ``isinstance``
        against the concrete class.
        """
        from markdown_vault_mcp._tools.git import _resolve_managed_strategy

        fake = _syncer(managed=True)
        vault = type("_V", (), {"_git_strategy": fake})()

        assert _resolve_managed_strategy(vault) is fake  # type: ignore[arg-type]

    def test_unmanaged_syncer_still_rejected(self) -> None:
        """Widening the type did not widen what counts as managed."""
        from markdown_vault_mcp._tools.git import _resolve_managed_strategy

        vault = type("_V", (), {"_git_strategy": _syncer(managed=False)})()

        with pytest.raises(InvalidRequestError, match="not synced with a remote"):
            _resolve_managed_strategy(vault)  # type: ignore[arg-type]

    def test_absent_strategy_still_rejected(self) -> None:
        """A vault with no git store at all keeps failing the same way."""
        from markdown_vault_mcp._tools.git import _resolve_managed_strategy

        vault = type("_V", (), {"_git_strategy": None})()

        with pytest.raises(InvalidRequestError, match="not synced with a remote"):
            _resolve_managed_strategy(vault)  # type: ignore[arg-type]


def test_interfaces_module_imports_nothing_at_runtime() -> None:
    """The seam stays dependency-free so any driver can depend on it.

    ``git/`` already may not import ``fastmcp``; this narrows it further for
    the interface module, whose whole point is to be importable without
    dragging in an implementation.
    """
    source = (
        Path(__file__).parent.parent
        / "src"
        / "markdown_vault_mcp"
        / "git"
        / "interfaces.py"
    ).read_text()
    runtime_imports = [
        line
        for line in source.splitlines()
        if re.match(r"^(import|from)\s", line)
        if "__future__" not in line and "typing" not in line
    ]
    assert runtime_imports == [], (
        f"git/interfaces.py gained runtime imports: {runtime_imports}"
    )
