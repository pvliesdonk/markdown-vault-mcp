"""MCP event delivery for successful note mutations."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Annotated, Literal, cast

from fastmcp_events import EventsExtension
from pydantic import AfterValidator, BaseModel, Field

from markdown_vault_mcp.managers.document import _note_save_path, _NoteSaveCapture
from markdown_vault_mcp.utils import folder_matches, folder_of, is_note
from markdown_vault_mcp.utils.fs import stored_path

if TYPE_CHECKING:
    from fastmcp import Context, FastMCP
    from fastmcp.server.extensions import ToolCallContinuation, ToolCallOutcome
    from mcp_types import CallToolRequestParams

logger = logging.getLogger(__name__)

_RETENTION = 1_000


def _directory(value: str) -> str:
    """Validate a vault-relative directory without folding unsafe paths."""
    if "\x00" in value:
        raise ValueError(
            "Use a vault-relative directory, or omit it for the whole vault"
        )
    directory = value.removesuffix("/")
    if any(part in ("", ".", "..") for part in directory.split("/")):
        raise ValueError(
            "Use a vault-relative directory, or omit it for the whole vault"
        )
    return directory


_Directory = Annotated[
    str | None,
    AfterValidator(lambda value: _directory(value) if value is not None else None),
    Field(
        description="Vault-relative directory; omit to receive events across the vault."
    ),
]


def _in_directory(directory: str | None, *paths: str) -> bool:
    return directory is None or any(
        folder_matches(folder_of(path), directory) for path in paths
    )


class NoteSaved(BaseModel):
    """A Markdown note was saved by write, edit or append."""

    path: str
    operation: Literal["write", "edit", "append"]

    def for_subscription(self, directory: _Directory = None) -> NoteSaved | None:
        """Select saves in a directory and its descendants."""
        return self if _in_directory(directory, self.path) else None


class NoteDeleted(BaseModel):
    """A Markdown note was deleted."""

    path: str

    def for_subscription(self, directory: _Directory = None) -> NoteDeleted | None:
        """Select deletions in a directory and its descendants."""
        return self if _in_directory(directory, self.path) else None


class NoteReviewRecorded(BaseModel):
    """An explicit OKF review was recorded for a Markdown note."""

    path: str

    def for_subscription(
        self, directory: _Directory = None
    ) -> NoteReviewRecorded | None:
        """Select reviews in a directory and its descendants."""
        return self if _in_directory(directory, self.path) else None


class NoteRenamed(BaseModel):
    """A Markdown note was renamed or moved."""

    old_path: str
    new_path: str

    def for_subscription(self, directory: _Directory = None) -> NoteRenamed | None:
        """Select moves touching a directory or its descendants."""
        return self if _in_directory(directory, self.old_path, self.new_path) else None


def _build_event(
    captured: _NoteSaveCapture, operation: str
) -> NoteSaved | NoteDeleted | NoteRenamed | NoteReviewRecorded | None:
    previous = captured.previous
    if operation == "delete":
        return NoteDeleted(path=previous) if previous and is_note(previous) else None
    if captured.root is None or not captured.relative:
        return None
    path = stored_path(captured.root, captured.relative)
    if operation == "rename":
        return (
            NoteRenamed(old_path=previous, new_path=path)
            if previous and (is_note(previous) or is_note(path))
            else None
        )
    if not is_note(path):
        return None
    if operation == "okf_verify":
        return NoteReviewRecorded(path=path)
    return NoteSaved(
        path=path, operation=cast("Literal['write', 'edit', 'append']", operation)
    )


class _NoteEvents(EventsExtension):
    """Emit note events after successful writer tool calls."""

    async def intercept_tool_call(
        self,
        params: CallToolRequestParams,
        context: Context,
        call_next: ToolCallContinuation,
    ) -> ToolCallOutcome:
        """Capture the primary validated mutation and emit after success."""
        del context
        if params.name not in (
            "write",
            "edit",
            "append",
            "delete",
            "rename",
            "okf_verify",
        ):
            return await call_next()
        captured = _NoteSaveCapture()
        token = _note_save_path.set(captured)
        try:
            result = await call_next()
        finally:
            _note_save_path.reset(token)
        if captured.root is not None and not getattr(result, "is_error", False):
            try:
                event = await asyncio.to_thread(_build_event, captured, params.name)
                if event is not None:
                    await self.emit(event)
            except Exception:
                logger.warning(
                    "note_event_emit_failed operation=%s", params.name, exc_info=True
                )
        return result


def register_note_events(mcp: FastMCP, transport: str, read_only: bool) -> None:
    """Register note events for Streamable HTTP servers.

    Args:
        mcp: Server receiving the extension.
        transport: Selected server transport.
        read_only: Whether the vault disallows writes.
    """
    if transport != "http" or read_only:
        return
    extension = _NoteEvents(emit_buffer=_RETENTION)
    extension.event("vault.note.saved")(NoteSaved)
    extension.event("vault.note.deleted")(NoteDeleted)
    extension.event("vault.note.renamed")(NoteRenamed)
    extension.event("vault.note.review_recorded")(NoteReviewRecorded)
    mcp.add_extension(extension)
