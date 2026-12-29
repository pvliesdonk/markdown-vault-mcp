"""A history that records nested ones by name, with no repository behind it.

It passes the contract in ``tests/fixtures/nesting_contract.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection
    from pathlib import Path


class FakeNesting:
    """A ``NestingPort`` that answers what the test told it.

    Its record is a real file, because a caller watches it on the disk.

    Args:
        root: An existing directory, where the record is written.
        nested: The nested histories it records, relative to *root*.
        roots: The directories that are the root of a history of their own.
    """

    def __init__(
        self, root: Path, nested: list[str], roots: Collection[Path] = ()
    ) -> None:
        self._root = root
        self._nested = nested
        self._roots = roots
        self._record = root / "record"
        self._write_record()
        self.listings = 0
        self.list_failure: Exception | None = None
        self.record_failure: Exception | None = None
        self.root_failure: OSError | None = None

    def _write_record(self) -> None:
        self._record.write_text("\n".join(["nested:", *self._nested]))

    @property
    def root(self) -> Path:
        """Return the directory the nested paths are relative to."""
        return self._root

    def set_nested(self, nested: list[str]) -> None:
        """Record *nested* from now on, which changes the record."""
        self._nested = nested
        self._write_record()

    def nested_histories(self) -> list[str]:
        """Return what it records, or fail when told to."""
        self.listings += 1
        if self.list_failure is not None:
            raise self.list_failure
        return list(self._nested)

    def nesting_record(self) -> Path:
        """Return the record, or fail when told to."""
        if self.record_failure is not None:
            raise self.record_failure
        return self._record

    def is_history_root(self, directory: Path) -> bool:
        """Answer as told, or fail when told to."""
        if self.root_failure is not None:
            raise self.root_failure
        return directory in self._roots
