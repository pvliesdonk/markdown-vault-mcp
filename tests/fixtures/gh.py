"""A stand-in for the ``gh`` command line, for scripts that take a ``gh`` runner.

Scripts under ``scripts/`` that change GitHub state take a callable
``gh(args, stdin) -> stdout`` so a test can run them without a network. The
real ``gh`` needs a network and credentials, so this double is checked only
against the calls the scripts make.
"""

from __future__ import annotations

import json


class FakeGh:
    """Records gh calls; serves canned ``issue list`` and ``run list`` responses."""

    def __init__(
        self,
        open_issues: list[dict[str, object]] | None = None,
        runs: list[dict[str, object]] | None = None,
    ) -> None:
        """Serve *open_issues* to ``gh issue list`` and *runs* to ``gh run list``.

        Args:
            open_issues: The issues ``gh issue list --json ...`` returns.
            runs: The workflow runs ``gh run list --json ...`` returns.
        """
        self.open_issues = open_issues or []
        self.runs = runs or []
        self.calls: list[tuple[list[str], str | None]] = []

    def __call__(self, args: list[str], stdin: str | None) -> str:
        """Record the call, and answer the two list commands with canned JSON.

        Args:
            args: The ``gh`` arguments.
            stdin: Text passed on standard input, if any.

        Returns:
            The JSON list for ``issue list`` or ``run list``, otherwise an
            empty string.
        """
        self.calls.append((args, stdin))
        if args[:2] == ["issue", "list"]:
            return json.dumps(self.open_issues)
        if args[:2] == ["run", "list"]:
            return json.dumps(self.runs)
        return ""

    def writes(self) -> list[list[str]]:
        """Return the first two arguments of every call that changes state."""
        return [args[:2] for args, _ in self.calls if args[:2] != ["issue", "list"]]
