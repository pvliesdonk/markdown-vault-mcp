"""A stand-in for the ``gh`` command line, for scripts that take a ``gh`` runner.

Scripts under ``scripts/`` that change GitHub state take a callable
``gh(args, stdin) -> stdout`` so a test can run them without a network. The
real ``gh`` needs a network and credentials, so this double is checked only
against the calls the scripts make.
"""

from __future__ import annotations

import json


class FakeGh:
    """Records gh calls; serves one canned ``issue list`` response."""

    def __init__(self, open_issues: list[dict[str, object]]) -> None:
        """Serve *open_issues* to every ``gh issue list`` call.

        Args:
            open_issues: The issues ``gh issue list --json ...`` returns.
        """
        self.open_issues = open_issues
        self.calls: list[tuple[list[str], str | None]] = []

    def __call__(self, args: list[str], stdin: str | None) -> str:
        """Record the call, and answer ``issue list`` with the canned issues.

        Args:
            args: The ``gh`` arguments.
            stdin: Text passed on standard input, if any.

        Returns:
            The JSON list for ``issue list``, otherwise an empty string.
        """
        self.calls.append((args, stdin))
        return json.dumps(self.open_issues) if args[:2] == ["issue", "list"] else ""

    def writes(self) -> list[list[str]]:
        """Return the first two arguments of every call that changes state."""
        return [args[:2] for args, _ in self.calls if args[:2] != ["issue", "list"]]
