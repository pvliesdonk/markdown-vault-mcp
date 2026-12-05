"""MCP event delivery for successful note saves."""

from __future__ import annotations

import asyncio
import logging
import os
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal, cast

from fastmcp_events import EventsExtension
from pydantic import AfterValidator, BaseModel, Field

from markdown_vault_mcp.managers.document import _note_save_path, _NoteSaveCapture
from markdown_vault_mcp.utils import folder_matches, folder_of, is_note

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


def _stored_name(directory: Path, part: str) -> str:
    """Find the stored name, retaining the validated spelling on failure."""
    try:
        alternatives = []
        folded = unicodedata.normalize("NFD", part).casefold()
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name == part:
                    return part
                if unicodedata.normalize("NFD", entry.name).casefold() == folded:
                    alternatives.append(entry.name)
        for name in alternatives:
            if (directory / name).samefile(directory / part):
                return name
    except OSError:
        return part
    return part


def _stored_path(root: Path, relative: str) -> str:
    """Recover component spelling from the pinned root and target."""
    current = root
    parts = []
    for part in Path(relative).parts:
        name = _stored_name(current, part)
        parts.append(name)
        current = current / name
    return Path(*parts).as_posix()


class NoteSaved(BaseModel):
    """A Markdown note was saved by write, edit or append."""

    path: str
    operation: Literal["write", "edit", "append"]

    def for_subscription(
        self,
        directory: Annotated[
            str | None,
            AfterValidator(
                lambda value: _directory(value) if value is not None else None
            ),
            Field(
                description="Vault-relative directory; omit to receive saves across the vault."
            ),
        ] = None,
    ) -> NoteSaved | None:
        """Select saves in a directory and its descendants."""
        if directory is None or folder_matches(folder_of(self.path), directory):
            return self
        return None


class _NoteEvents(EventsExtension):
    """Emit note saves after successful writer tool calls."""

    async def intercept_tool_call(
        self,
        params: CallToolRequestParams,
        context: Context,
        call_next: ToolCallContinuation,
    ) -> ToolCallOutcome:
        """Capture the primary validated write and emit after success."""
        del context
        if params.name not in ("write", "edit", "append"):
            return await call_next()
        captured = _NoteSaveCapture()
        token = _note_save_path.set(captured)
        try:
            result = await call_next()
        finally:
            _note_save_path.reset(token)
        if (
            captured.root is not None
            and captured.relative
            and not getattr(result, "is_error", False)
        ):
            try:
                path = await asyncio.to_thread(
                    _stored_path, captured.root, captured.relative
                )
                if is_note(path):
                    await self.emit(
                        NoteSaved(
                            path=path,
                            operation=cast(
                                "Literal['write', 'edit', 'append']", params.name
                            ),
                        )
                    )
            except Exception:
                logger.warning(
                    "note_event_emit_failed operation=%s", params.name, exc_info=True
                )
        return result


def register_note_events(mcp: FastMCP, transport: str, read_only: bool) -> None:
    """Register note-save events for Streamable HTTP servers.

    Args:
        mcp: Server receiving the extension.
        transport: Selected server transport.
        read_only: Whether the vault disallows writes.
    """
    if transport != "http" or read_only:
        return
    extension = _NoteEvents(emit_buffer=_RETENTION)
    extension.event("vault.note.saved")(NoteSaved)
    mcp.add_extension(extension)
