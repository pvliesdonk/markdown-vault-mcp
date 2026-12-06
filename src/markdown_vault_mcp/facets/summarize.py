"""Summarize facet: the LLM-backed note-summarization surface.

A thin view over :class:`~markdown_vault_mcp.managers.summarize.SummarizeManager`,
gating on the index-readiness callback first (subtree expansion needs a built
index). Reached via the ``Vault.summarizer`` accessor; present only when a
summarization backend is configured.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from markdown_vault_mcp._path_policy import PathPolicy
from markdown_vault_mcp.exceptions import DocumentNotFoundError
from markdown_vault_mcp.utils import is_note

if TYPE_CHECKING:
    from collections.abc import Callable

    from markdown_vault_mcp.managers.summarize import SummarizeManager
    from markdown_vault_mcp.types import SummaryResult


class SummarizeFacet:
    """LLM-backed summarization over the shared document manager."""

    def __init__(
        self,
        *,
        summarize_mgr: SummarizeManager,
        require_built: Callable[[], None],
        path_policy: PathPolicy | None = None,
    ) -> None:
        """Hold the manager the summarize method delegates to.

        Args:
            summarize_mgr: Path resolution, body reads, prompt build, and
                backend call.
            require_built: Index-readiness gate (subtree expansion reads the
                built index).
            path_policy: Admits every client path argument and returns its
                canonical spelling (#2605); ``None`` builds a default policy.
        """
        self._summarize_mgr = summarize_mgr
        self._require_built = require_built
        self._paths = path_policy or PathPolicy()

    def summarize(
        self,
        paths: list[str],
        *,
        focus: str | None = None,
        mode: str = "synthesis",
        max_notes: int | None = None,
    ) -> SummaryResult:
        """Summarize a note, a set of notes, or a folder subtree.

        Args:
            paths: Note paths and/or folder prefixes; folders expand to their
                notes via the subtree table-of-contents.
            focus: Optional free-text steer folded into the prompt.
            mode: ``"synthesis"`` (default) or ``"per_note"``.
            max_notes: Optional per-call note limit, clamped to the server's
                configured cap (#925). ``None`` uses the server cap.

        Returns:
            A :class:`~markdown_vault_mcp.types.SummaryResult`.

        Raises:
            InvalidRequestError: On invalid input (a path with a ``..``
                segment among it), or when the paths hold no
                note that exists and is within the read limit.
            ValueError: When every note found exists but cannot be read.
            RuntimeError: If the summarization backend call fails.
        """
        paths = [
            self._paths.admit_read(path, missing=_missing_summary_path)
            for path in paths
        ]
        self._require_built()
        return self._summarize_mgr.summarize(
            paths, focus=focus, mode=mode, max_notes=max_notes
        )


def _missing_summary_path(path: str) -> DocumentNotFoundError:
    """The not-found answer for a summarize path: a note, or a folder prefix."""
    if is_note(path):
        return DocumentNotFoundError.note(path)
    return DocumentNotFoundError.folder(path)
