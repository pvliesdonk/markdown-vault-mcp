"""A store written to ``VersionedStore`` as declared gets its dispatch (#1308)."""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp._commit_scope import bound_commit_scope
from markdown_vault_mcp._identity import Principal, bound_principal
from markdown_vault_mcp.git import VersionedStore, Versioner
from markdown_vault_mcp.write_callback import WriteCallbackDispatcher
from tests.fixtures import declared_store
from tests.fixtures.declared_store import DeclaredStore, PerWriteStore

if TYPE_CHECKING:
    from collections.abc import Callable


_WHO = Principal(
    subject="u1", display_name="Ada", email="ada@example.com", kind="human"
)


def _one_tool_call(store: VersionedStore) -> None:
    """Fire a write and a rename under one commit scope, then drain."""
    dispatcher = WriteCallbackDispatcher(store)
    try:
        with bound_principal(_WHO), bound_commit_scope("rename") as scope:
            dispatcher.fire(Path("/v/a.md"), "a", "write", written_bytes=b"a")
            dispatcher.fire(Path("/v/c.md"), "", "rename", Path("/v/b.md"))
            dispatcher.end_scope(scope)
        assert dispatcher.drain(timeout=10.0)
    finally:
        dispatcher.close()


class TestBatchingIsOnTheProtocol:
    """A store written to ``VersionedStore`` gets the dispatch it declares (#1308)."""

    @pytest.mark.small
    @pytest.mark.parametrize("store_class", [DeclaredStore, PerWriteStore])
    def test_store_as_declared_is_a_versioned_store(
        self, store_class: type[DeclaredStore]
    ) -> None:
        """The members the protocol declares are enough, whatever they answer."""
        store = store_class()
        assert isinstance(store, VersionedStore)
        assert isinstance(store, Versioner)

    @pytest.mark.medium
    def test_batching_store_gets_one_batch(self) -> None:
        """``accepts_batch`` true: the tool call arrives once, with every keyword."""
        store = DeclaredStore()

        _one_tool_call(store)

        assert store.calls == [
            (
                "batch",
                (
                    [
                        (Path("/v/a.md"), "write", None, _WHO),
                        (Path("/v/c.md"), "rename", Path("/v/b.md"), _WHO),
                    ],
                    "rename",
                ),
                {
                    "primary_paths": frozenset({Path("/v/a.md"), Path("/v/c.md")}),
                    "written_bytes": (b"a", None),
                },
            )
        ]

    @pytest.mark.medium
    def test_per_write_store_gets_each_write_and_no_keyword(self) -> None:
        """``accepts_batch`` false: one call per write, and nothing opted out of."""
        store = PerWriteStore()

        _one_tool_call(store)

        assert store.calls == [
            ("write", (Path("/v/a.md"), "a", "write"), {}),
            ("write", (Path("/v/c.md"), "", "rename"), {}),
        ]

    @pytest.mark.medium
    def test_batching_store_gets_a_write_outside_a_tool_call_alone(self) -> None:
        """A write with no owning tool call reaches ``__call__``, keywords and all."""
        store = DeclaredStore()
        dispatcher = WriteCallbackDispatcher(store)
        try:
            with bound_principal(_WHO):
                dispatcher.fire(
                    Path("/v/c.md"), "", "rename", Path("/v/b.md"), written_bytes=b"c"
                )
            assert dispatcher.drain(timeout=10.0)
        finally:
            dispatcher.close()

        assert store.calls == [
            (
                "write",
                (Path("/v/c.md"), "", "rename"),
                {
                    "old_path": Path("/v/b.md"),
                    "principal": _WHO,
                    "written_bytes": b"c",
                },
            )
        ]

    @pytest.mark.small
    @pytest.mark.parametrize(
        "missing",
        [
            None,
            "accepts_old_path",
            "accepts_batch",
            "accepts_primary_paths",
            "accepts_written_bytes",
            "on_write_batch",
        ],
    )
    def test_store_missing_a_batching_member_is_not_a_versioned_store(
        self, missing: str | None
    ) -> None:
        """Each member #1308 added is required; ``None`` is the control."""
        members = {
            name: value
            for name, value in vars(DeclaredStore).items()
            if name != missing and name not in ("__dict__", "__weakref__")
        }
        store = type("_Partial", (), members)()

        assert isinstance(store, VersionedStore) is (missing is None)
        assert isinstance(store, Versioner) is (missing is None)


_ASSIGNMENTS = """
from markdown_vault_mcp.git import GitWriteStrategy, VersionedStore

_declared: VersionedStore = DeclaredStore()
_per_write: VersionedStore = PerWriteStore()
_shipped: VersionedStore = GitWriteStrategy()
"""


def _probe_errors(tmp_path: Path, edit: Callable[[str], str]) -> list[str]:
    """Type-check the fixture's source, edited, assigned to ``VersionedStore``."""
    mypy_api = pytest.importorskip("mypy.api")
    probe = tmp_path / "probe.py"
    probe.write_text(
        edit(inspect.getsource(declared_store)) + _ASSIGNMENTS, encoding="utf-8"
    )
    stdout, _stderr, _status = mypy_api.run(
        ["--strict", "--no-error-summary", "--hide-error-context", str(probe)]
    )
    return [
        line
        for line in stdout.splitlines()
        if line.startswith(str(probe)) and ": error:" in line
    ]


@pytest.mark.medium
class TestStoresTypeCheckAgainstTheProtocol:
    """mypy holds a store to the declared members, flags and signatures."""

    def test_declared_and_shipped_stores_are_accepted(self, tmp_path: Path) -> None:
        """A class attribute and a computed property both satisfy a flag."""
        assert _probe_errors(tmp_path, lambda source: source) == []

    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ("    accepts_batch = True\n", ""),
            ("def on_write_batch(", "def on_batch("),
            ("        written_bytes: bytes | None = None,\n", ""),
        ],
        ids=["no-flag", "no-batch-entry", "no-bytes-keyword"],
    )
    def test_store_short_of_the_protocol_is_rejected(
        self, tmp_path: Path, old: str, new: str
    ) -> None:
        """Dropping a flag, the batch entry point or a keyword is a type error."""

        def edit(source: str) -> str:
            assert source.count(old) == 1
            return source.replace(old, new)

        errors = _probe_errors(tmp_path, edit)

        assert any("VersionedStore" in line for line in errors), errors
