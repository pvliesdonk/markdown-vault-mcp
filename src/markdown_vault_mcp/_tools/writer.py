"""Write-tool registrations.

FastMCP 4 protocol-era behavior used by ``okf_verify`` is recorded in
``docs/design/reference/fastmcp-4.md``; how Claude answers its elicitation,
in ``docs/design/reference/claude-mcp-client.md``.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
from dataclasses import asdict
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, TypeVar

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from markdown_vault_mcp.types import EditResult, WriteResult

import httpx
from fastmcp import Context, FastMCP
from fastmcp.dependencies import CurrentContext, Depends
from fastmcp.exceptions import ToolError
from fastmcp.server.elicitation import AcceptedElicitation
from mcp.shared.exceptions import MCPError
from mcp.types import (
    ElicitRequest,
    ElicitRequestFormParams,
    ElicitResult,
    InputRequiredResult,
)
from mcp_types.version import MODERN_PROTOCOL_VERSIONS

from markdown_vault_mcp._fetch import fetch_url
from markdown_vault_mcp._tool_boundary import tool_boundary
from markdown_vault_mcp._tools._outcomes import library_outcomes
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.exceptions import (
    ConcurrentModificationError,
    DocumentNotFoundError,
    EditConflictError,
    FolderMoveInterruptedError,
    InvalidRequestError,
)
from markdown_vault_mcp.managers.text_replace import ReplaceRequest, StalePlanError
from markdown_vault_mcp.okf import (
    _HUMAN_ACTOR_PREFIX,
    append_okf_verification,
    verified_entries,
)
from markdown_vault_mcp.utils import is_note
from markdown_vault_mcp.utils.text import decode_utf8
from markdown_vault_mcp.vault import Vault

from .._icons import _TOOL_ICONS
from .._identity import bound_principal, resolve_mcp_principal
from .._okf_write import (
    OkfWriteIntent,
    okf_write_intent,
    okf_write_suppressed,
    package_version,
    resolve_human_subject,
    resolve_verify_subject,
)
from ..domain import get_config, get_vault
from ._common import attach_conventions, attach_remote_health

logger = logging.getLogger(__name__)

_T = TypeVar("_T")


@contextlib.contextmanager
def write_identity_scope(*, okf_intent: bool = True) -> Iterator[None]:
    """Resolve the caller's identity once and bind it for a write (#1160).

    Resolves a :class:`~markdown_vault_mcp._identity.Principal` from the MCP
    request context and binds it on the identity contextvar, so the write
    path — and the write-callback dispatcher's ``fire()`` snapshot, which is
    what carries it onto the commit thread (#1218) — sees it. Enter this
    **before** the ``asyncio.to_thread`` call so the copied worker context
    carries the binding.

    Args:
        okf_intent: Also bind an :class:`~markdown_vault_mcp._okf_write.
            OkfWriteIntent` whose actor derives from the same principal —
            for the content writes the OKF enforced-write enricher stamps
            (``write``/``edit`` operations). ``False`` for operations the
            enricher never stamps (delete, rename, move_folder, attachments),
            which bind only the principal for git-commit attribution.
    """
    principal = resolve_mcp_principal()
    with contextlib.ExitStack() as stack:
        stack.enter_context(bound_principal(principal))
        if okf_intent:
            actor = principal.okf_actor(package_version())
            stack.enter_context(okf_write_intent(OkfWriteIntent(actor=actor)))
        yield


# ``fetch_url`` requires a positive size cap. Markdown fetches and
# cap-disabled attachment fetches are intentionally unbounded, so they get a
# bound no real download can reach.
_FETCH_UNCAPPED_BYTES = 2**63 - 1

_REVIEW_RESPONSE_KEY = "review_confirmed"


async def _require_review_authority(config: ProjectConfig, vault: Vault) -> None:
    """Refuse independent review when the vault is not active."""
    if (
        not config.content.okf_write
        and not (await asyncio.to_thread(vault.okf.state)).active
    ):
        raise ToolError(
            "OKF is not active for this vault, so okf_verify cannot record a review. "
            "Ask the operator to declare the bundle or enable OKF for this vault.",
            log_level=logging.INFO,
        )


def _review_message(path: str) -> str:
    """Build the human-review confirmation prompt for *path*."""
    return (
        f"Confirm you have personally reviewed {path!r} and want to attest it "
        "as human-reviewed. This records a verification in the note's OKF "
        "frontmatter and promotes its trust tier."
    )


def _review_input_required(path: str) -> InputRequiredResult:
    """Build the modern-protocol review request for *path*."""
    request = ElicitRequest(
        method="elicitation/create",
        params=ElicitRequestFormParams(
            message=_review_message(path),
            requested_schema={
                "type": "object",
                "properties": {
                    "value": {
                        "type": "boolean",
                        "title": "Confirm human review",
                    }
                },
                "required": ["value"],
            },
        ),
    )
    return InputRequiredResult(
        result_type="input_required",
        input_requests={_REVIEW_RESPONSE_KEY: request},
    )


def _require_modern_review(ctx: Context, path: str) -> InputRequiredResult | None:
    """Return a review request or validate its modern-protocol response.

    Raises:
        ToolError: If the human declines, cancels, or answers negatively.
    """
    responses = ctx.input_responses
    if responses is None:
        return _review_input_required(path)
    answer = responses.get(_REVIEW_RESPONSE_KEY)
    if (
        isinstance(answer, ElicitResult)
        and answer.action == "accept"
        and isinstance(answer.content, dict)
        and answer.content.get("value") is True
    ):
        return None
    raise ToolError(
        "Human review was not confirmed, so no verification was written.",
        log_level=logging.INFO,
    )


def _remote_status_error(exc: httpx.HTTPStatusError) -> ToolError | None:
    """Map the remote site's HTTP status for fetch to an outcome (#1608).

    The message names the status, never the URL: the caller's URL may carry
    credentials or a signed query, and the middleware logs this text. A 429
    goes back to ``tool_boundary``, which tells the model to retry later at
    WARNING; a 5xx heals on the remote side, so it is a WARNING retry; any
    other status means the URL is wrong for this request.

    Returns:
        The ``ToolError`` to raise, or ``None`` for a 429, which the caller
        re-raises unchanged.
    """
    status = exc.response.status_code
    if status == 429:
        return None
    if status >= 500:
        return ToolError(
            f"The site answered HTTP {status}, so nothing was saved. Retry later.",
            log_level=logging.WARNING,
        )
    return ToolError(
        f"The site answered HTTP {status}, so nothing was saved. Check the URL.",
        log_level=logging.INFO,
    )


async def _require_review_elicitation(ctx: Context, path: str) -> None:
    """Gate okf_verify's ``elicit`` mode on an affirmative human elicitation.

    Fails **closed**: raises :class:`ToolError` (writing nothing) when the client
    cannot elicit, or the human declines, cancels, or answers negatively. A model
    cannot answer an elicitation, so the attestation leaves its control by
    construction — a headless agent (no human) can never confirm.

    Args:
        ctx: The FastMCP request context used to issue the elicitation.
        path: The note being attested (surfaced in the prompt).

    Raises:
        ToolError: If elicitation is unsupported or the review is not confirmed.
    """
    try:
        # A scalar bool wraps into a single-field object schema; an affirmative
        # reply deconstructs back to True.
        result = await ctx.elicit(_review_message(path), response_type=bool)
    except MCPError as exc:
        logger.info("okf_verify_elicitation_unsupported path=%s", path)
        raise ToolError(
            "okf_verify needs a human to confirm the review, and this client "
            "cannot ask one, so nothing was written. Tell the user the review "
            "needs a client that supports elicitation.",
            log_level=logging.INFO,
        ) from exc
    if isinstance(result, AcceptedElicitation) and result.data:
        return
    raise ToolError(
        "Human review was not confirmed, so no verification was written.",
        log_level=logging.INFO,
    )


async def _resolve_verify_mode_subject(
    *, mode: str, ctx: Context, path: str
) -> str | InputRequiredResult:
    """Resolve the ``human:`` subject to stamp, enforcing *mode*'s gate.

    ``trust-auth`` requires a human principal (refuses service credentials
    and auth mode ``none``); any other mode is treated as ``elicit`` and requires an
    affirmative elicitation before attributing to the authenticated subject (or
    the local sentinel). ``off`` never reaches here — the server hides the tool.

    Raises:
        ToolError: If the mode's gate is not satisfied.
    """
    if mode == "trust-auth":
        subject = resolve_human_subject()
        if subject is None:
            raise ToolError(
                "okf_verify attributes a review to the authenticated person, and "
                "this connection has no human identity, so nothing was written. "
                "Tell the user the review needs a signed-in person.",
                log_level=logging.INFO,
            )
        return subject
    request_context = ctx.request_context
    if (
        request_context is not None
        and request_context.protocol_version in MODERN_PROTOCOL_VERSIONS
    ):
        request = _require_modern_review(ctx, path)
        if request is not None:
            return request
    else:
        await _require_review_elicitation(ctx, path)
    return resolve_verify_subject()


def _write_payload(
    result: WriteResult | EditResult, *, link_report: bool = False
) -> dict[str, Any]:
    """Serialise a write or edit result, dropping keys that carry nothing.

    ``previous_revision`` is only ever set by an overwriting ``write`` on a
    git-backed vault whose replaced content is provably in a commit (#1137).
    Every other producer of this result type — ``append``,
    ``write_attachment``, ``fetch`` — leaves it ``None``, and a permanently
    null key on those responses spends client context on nothing.  Absent says
    "no route back" just as well as null does, without the noise.

    ``unresolved_links`` is kept only when the call asked for the link report
    (*link_report*, #1725), and then kept even as null: there, null says the
    check could not run, which an absent key would hide.  Every other
    response stays exactly as it was before the report existed.

    ``missing_required_fields`` is advice that is present only when the write
    left a required field missing (#1606); absent says there is none.
    """
    data = asdict(result)
    for optional in ("previous_revision", "missing_required_fields"):
        if data.get(optional) is None:
            data.pop(optional, None)
    if not link_report:
        data.pop("unresolved_links", None)
    return data


async def _replace_call(fn: Callable[..., _T], *args: Any) -> _T:
    """Run a text-replacement call off the event loop, naming the tool in refusals.

    The library's refusals say what to change; this adds the call to make next,
    which only the tool knows. A missing note or folder keeps the library's
    own message, which already names the tool that finds the path.

    Args:
        fn: ``WriterFacet.preview_replace`` or ``WriterFacet.apply_replace``.
        *args: Its arguments.

    Returns:
        Whatever *fn* returns.

    Raises:
        ToolError: The plan is stale, or the request must change.
    """
    try:
        return await asyncio.to_thread(fn, *args)
    except StalePlanError as exc:
        raise ToolError(
            "The plan does not belong to these arguments: they differ from the "
            "dry run's, or the plan was altered, so nothing was written and "
            "resending this call fails again. Call replace_text with the same "
            "arguments and dry_run=true for a new plan, review it, and pass that.",
            log_level=logging.INFO,
        ) from exc
    except DocumentNotFoundError:
        raise
    except InvalidRequestError as exc:
        raise ToolError(
            f"{exc} Then call replace_text again with dry_run=true.",
            log_level=logging.INFO,
        ) from exc


def register(mcp: FastMCP) -> None:
    """Register write/mutation tools on *mcp*."""

    @mcp.tool(
        tags={"write"},
        icons=_TOOL_ICONS["write"],
        annotations={
            "title": "Write Note",
            "read_only_hint": False,
            "destructive_hint": False,
            "idempotent_hint": True,
        },
    )
    @tool_boundary
    @library_outcomes
    async def write(
        path: str,
        content: str = "",
        frontmatter: dict[str, Any] | None = None,
        content_base64: str = "",
        if_match: str | None = None,
        vault: Vault = Depends(get_vault),
    ) -> dict[str, Any]:
        """Create a note or attachment, or replace one whole; returns its path and
        whether it was created.

        Use edit for targeted changes and append to add to the end. Parent folders are
        created as needed.

        Args:
            path: Path in the vault, such as `"Journal/note.md"` or `"assets/photo.png"`; the
                extension decides between note and attachment.
            content: The note's Markdown body, without frontmatter.
            frontmatter: The note's frontmatter, such as
                `{"title": "My Note", "tags": ["draft"]}`.
            content_base64: An attachment's bytes, base64-encoded; for paths not ending
                in .md.
            if_match: Etag from read, to replace an existing file; omit for a new file.

        Returns:
            Dict with path (str) and created (bool: true if new file,
            false if overwrite). On a git-backed vault, an overwrite also
            carries 'previous_revision': the commit holding the content this
            write just replaced. Read it back with
            read(path, revision=<that sha>), then write it again with if_match
            set to the etag from a plain read(path). The key is absent when no
            commit provably holds the replaced content: a create, no git, or
            content that was never committed (which git cannot recover at all).
            For .md files, may include 'conventions':
            the user's authoring conventions for the target folder
            (root-first list of {folder, path, content}). When present,
            verify the note you just wrote complies, such as with self-containment
            or linking-direction rules, and issue a follow-up 'edit' if it
            does not. To check conventions *before* writing, call
            'get_conventions(path)'.

            - unresolved_links (list[str] or null, optional): present only
              for a .md path, when the server runs with
              `MARKDOWN_VAULT_MCP_REPORT_UNRESOLVED_LINKS=true`. The target,
              as written, of each link this write added that
              get_broken_links reports; links the note already held are left
              out. An empty list means every new link resolves; null means
              the index could not be checked this time.
            - missing_required_fields (list[str], optional): present only for
              a .md path when the server runs with
              `MARKDOWN_VAULT_MCP_REQUIRED_FIELDS`, and this write created the
              note without some of those frontmatter fields or removed some it
              had. The write landed; the index leaves the note out until the
              fields are added, so add them with a follow-up 'edit' or 'write'.
            - remote (dict, optional): present only while the vault's git clone
              cannot reach its remote, with state, reason, since and detail; the
              change is committed locally only.

        Raises:
            ValueError: If content_base64 is missing/invalid for
                attachments, or the content exceeds
                `MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB`.
            `MCPError`: If if_match is provided and the file has been
                modified, or if_match is supplied for a file that does not
                yet exist (ConcurrentModificationError). Also when the server
                runs with `MARKDOWN_VAULT_MCP_WRITE_PROTECT_EXISTING=true` (default)
                and path already exists while no if_match is supplied
                (DocumentExistsError); use 'edit' or 'append' instead, or
                read the file first and pass its etag as if_match.
        """
        if not is_note(path):
            if not content_base64:
                raise InvalidRequestError(
                    f"content_base64 is required for non-.md attachments: {path}"
                )
            try:
                raw_bytes = base64.b64decode(content_base64)
            except Exception as exc:
                raise InvalidRequestError(
                    f"Invalid base64 in content_base64: {exc}"
                ) from exc
            cap_mb = vault.max_attachment_size_mb
            if cap_mb > 0 and len(raw_bytes) > int(cap_mb * 1024 * 1024):
                raise InvalidRequestError(
                    f"Attachment {path!r} is {len(raw_bytes):,} bytes, over the "
                    f"{int(cap_mb * 1024 * 1024):,}-byte limit this server "
                    "accepts in a write. Upload it with create_upload_link if "
                    "that tool is available."
                )
            # Attachments carry no OKF frontmatter; bind only the principal
            # so the git commit is attributed to the caller (#1218).
            with write_identity_scope(okf_intent=False):
                result = await asyncio.to_thread(
                    vault.writer.write_attachment, path, raw_bytes, if_match=if_match
                )
            return attach_remote_health(vault, _write_payload(result))
        # Bind the caller's Principal plus the OKF provenance actor for the
        # enforced-write layer (#964, #1160). The OKF intent is a no-op unless
        # OKF_WRITE is on; both values ride contextvars into the to_thread
        # worker, where the enricher runs and the dispatcher snapshots the
        # principal for the git commit.
        report = vault.report_unresolved_links
        with write_identity_scope():
            result = await asyncio.to_thread(
                vault.writer.write,
                path,
                content,
                frontmatter=frontmatter,
                if_match=if_match,
                report_unresolved_links=report,
            )
        payload = _write_payload(result, link_report=report)
        return attach_remote_health(
            vault, await attach_conventions(vault, payload, path)
        )

    @mcp.tool(
        tags={"write"},
        icons=_TOOL_ICONS["edit"],
        annotations={
            "title": "Edit Note",
            "read_only_hint": False,
            "destructive_hint": False,
            "idempotent_hint": False,
        },
    )
    @tool_boundary
    @library_outcomes
    async def edit(
        path: str,
        old_text: str | None = None,
        new_text: str = "",
        if_match: str | None = None,
        line_start: int | None = None,
        line_end: int | None = None,
        vault: Vault = Depends(get_vault),
    ) -> dict[str, Any]:
        """Replace text in an existing note, chosen by an exact old_text, by a range of
        lines, or by an old_text within a range of lines.

        Read the note first for its current text. When old_text has no
        exact match, a unique match after normalising Unicode, dashes, quotes and
        whitespace is used and reported as match_type `"normalized"`.

        Args:
            path: Path of the note.
            old_text: Text to replace, occurring once in the note or in the line range;
                omit to replace the whole line range.
            new_text: Replacement text; empty deletes the matched text or the lines.
            if_match: Etag from read. Pass it, one edit per read, when line_start and
                line_end are given; omit it for several old_text-only edits to one note
                at once.
            line_start: First line to replace, counting from 1 over the content read
                returns, frontmatter included; pass with line_end.
            line_end: Last line to replace, inclusive; pass with line_start.

        Returns:
            - **path** (str): path of the edited document.
            - **replacements** (int): always 1.
            - **match_type** (str): `'exact'` or `'normalized'`.
            - **conventions** (list, optional): the user's authoring
              conventions for the note's folder (root-first list of
              {folder, path, content}). When present, verify the edited
              note complies and issue a follow-up 'edit' if it does not.
            - **unresolved_links** (list[str] or null, optional): present only
              when the server runs with
              `MARKDOWN_VAULT_MCP_REPORT_UNRESOLVED_LINKS=true`. The target,
              as written, of each link this edit added that get_broken_links
              reports; links the note already held are left out. An empty list
              means every new link resolves; null means the index could not be
              checked this time.
            - **missing_required_fields** (list[str], optional): present only when
              the server runs with `MARKDOWN_VAULT_MCP_REQUIRED_FIELDS` and this
              edit removed some of those frontmatter fields from the note. The edit
              landed; the index leaves the note out until the fields are added, so
              add them with a follow-up 'edit'.
            - **remote** (dict, optional): present only while the vault's git clone
              cannot reach its remote, with state, reason, since and detail; the
              change is committed locally only.

        Raises:
            ValueError: If parameter combination is invalid, or line
                numbers are out of range.
            EditConflictError: If old_text is not found or appears more
                than once; a not-found error may name the closest line and the
                first differing character.
            DocumentNotFoundError: If no file exists at the given path.
            `MCPError`: If if_match is provided and the file has been modified
                (ConcurrentModificationError).
        """
        report = vault.report_unresolved_links
        try:
            with write_identity_scope():
                result = await asyncio.to_thread(
                    vault.writer.edit,
                    path,
                    old_text=old_text,
                    new_text=new_text,
                    if_match=if_match,
                    line_start=line_start,
                    line_end=line_end,
                    report_unresolved_links=report,
                )
            payload = _write_payload(result, link_report=report)
            return attach_remote_health(
                vault, await attach_conventions(vault, payload, path)
            )
        except EditConflictError as exc:
            parts = [str(exc)]
            if exc.closest_match_line is not None:
                parts.append(f"closest_match_line: {exc.closest_match_line}")
            if exc.first_diff_char is not None:
                parts.append(f"first_diff_at_char: {exc.first_diff_char}")
            if exc.expected_snippet is not None:
                parts.append(f"expected: {exc.expected_snippet!r}")
            if exc.found_snippet is not None:
                parts.append(f"found: {exc.found_snippet!r}")
            raise ToolError("\n".join(parts), log_level=logging.INFO) from exc

    @mcp.tool(
        tags={"write"},
        icons=_TOOL_ICONS["append"],
        annotations={
            "title": "Append to Note",
            "read_only_hint": False,
            "destructive_hint": False,
            "idempotent_hint": False,
        },
    )
    @tool_boundary
    @library_outcomes
    async def append(
        path: str,
        content: str,
        if_match: str | None = None,
        create_if_missing: bool = False,
        vault: Vault = Depends(get_vault),
    ) -> dict[str, Any]:
        """Add text to the end of an existing note without reading it first.

        Prefer it over edit when the change only adds at the end, such as a log entry.
        The text starts on a new line; begin it with a blank line or a heading to start
        a paragraph or section.

        Args:
            path: Path of the note, such as `"Journal/2026.md"`.
            content: Non-empty text to add after everything the note holds.
            if_match: Etag from read; the text is then added only to that version. Omit
                to append regardless.
            create_if_missing: Create the note with content as its body when path does
                not exist. Default false, so a mistyped path creates nothing.

        Returns:
            - **path** (str): path of the document.
            - **created** (bool): true only when create_if_missing created
              a new note.
            - **conventions** (list, optional): the user's authoring
              conventions for the note's folder (root-first list of
              {folder, path, content}). When present, verify the appended
              content complies and issue a follow-up 'edit' if it does not.
            - **unresolved_links** (list[str] or null, optional): present only
              when the server runs with
              `MARKDOWN_VAULT_MCP_REPORT_UNRESOLVED_LINKS=true`. The target,
              as written, of each link this append added that
              get_broken_links reports; links the note already held are left
              out. An empty list means every new link resolves; null means the
              index could not be checked this time.
            - **missing_required_fields** (list[str], optional): present only when
              the server runs with `MARKDOWN_VAULT_MCP_REQUIRED_FIELDS` and this
              append created the note without some of those frontmatter fields. The
              append landed; the index leaves the note out until the fields are
              added, so add them with a follow-up 'edit'.
            - **remote** (dict, optional): present only while the vault's git clone
              cannot reach its remote, with state, reason, since and detail; the
              change is committed locally only.

        Raises:
            ValueError: If content is empty.
            DocumentNotFoundError: If no file exists at the given path and
                create_if_missing is false.
            `MCPError`: If if_match is provided and the file has been modified
                (ConcurrentModificationError).
        """
        report = vault.report_unresolved_links
        with write_identity_scope():
            result = await asyncio.to_thread(
                vault.writer.append,
                path,
                content,
                if_match=if_match,
                create_if_missing=create_if_missing,
                report_unresolved_links=report,
            )
        payload = _write_payload(result, link_report=report)
        return attach_remote_health(
            vault, await attach_conventions(vault, payload, path)
        )

    @mcp.tool(
        tags={"write"},
        icons=_TOOL_ICONS["delete"],
        annotations={
            "title": "Delete Note",
            "read_only_hint": False,
            "destructive_hint": True,
            "idempotent_hint": True,
        },
    )
    @tool_boundary
    @library_outcomes
    async def delete(
        path: str,
        if_match: str | None = None,
        vault: Vault = Depends(get_vault),
    ) -> dict[str, Any]:
        """Permanently delete a note or attachment; only git history can bring it back.

        Args:
            path: Path of the note or attachment.
            if_match: Etag from read; the file is then deleted only as that version.
                Omit to delete it as it is.

        Returns:
            Dict with path (str) of the deleted file.

            - remote (dict, optional): present only while the vault's git clone
              cannot reach its remote, with state, reason, since and detail; the
              change is committed locally only.

        Raises:
            DocumentNotFoundError: If no file exists at the given path.
            `MCPError`: If if_match is provided and the file has been modified
                (ConcurrentModificationError).
        """
        # Bind the caller's Principal so the delete commit is attributed
        # (#1218); the OKF enricher never runs for deletes, so no intent.
        with write_identity_scope(okf_intent=False):
            result = await asyncio.to_thread(
                vault.writer.delete, path, if_match=if_match
            )
        return attach_remote_health(vault, asdict(result))

    @mcp.tool(
        tags={"write"},
        icons=_TOOL_ICONS["rename"],
        annotations={
            "title": "Rename Note",
            "read_only_hint": False,
            "destructive_hint": False,
            "idempotent_hint": False,
        },
    )
    @tool_boundary
    @library_outcomes
    async def rename(
        old_path: str,
        new_path: str,
        if_match: str | None = None,
        update_links: bool = False,
        vault: Vault = Depends(get_vault),
    ) -> dict[str, Any]:
        """Rename or move a note or attachment; with update_links, links to it in other
        notes follow it.

        For a note, always pass update_links=True. Parent folders are created as needed.

        Args:
            old_path: Current path, such as `"drafts/idea.md"` or `"assets/old.png"`.
            new_path: New path, such as `"projects/idea.md"`, where nothing exists yet.
            if_match: Etag from read of old_path; still accepted when the only
                changes since are link rewrites the server made.
            update_links: Rewrite links to old_path in other notes so they point at
                new_path; attachment references are not tracked. Default false; pass
                true for every note. The moved note's own links may change; read
                new_path for its current etag before a guarded write.

        Returns:
            Dict with old_path (str), new_path (str), and updated_links (int)
            counting the number of source documents whose links were updated.
            Carries hint (str) when update_links was requested for an attachment
            or when the moved note's links could not be rewritten.

            - link_rewrites_since_etag (int, optional): present only when
              if_match was accepted although the server had since rewritten links
              in the note; counts those rewrites, which the rename kept.

            - remote (dict, optional): present only while the vault's git clone
              cannot reach its remote, with state, reason, since and detail; the
              change is committed locally only.

        Raises:
            DocumentNotFoundError: If old_path does not exist.
            DocumentExistsError: If new_path already exists.
            ValueError: If the path fails traversal validation.
            `MCPError`: If if_match is provided and the file has changed since,
                other than through link rewrites the server made
                (ConcurrentModificationError).
            TimeoutError: With update_links on a note, if writes queued before the
                call have not reached the index within 60 seconds; nothing is
                changed.
            IndexUnavailableError: With update_links on a note, if the index build
                failed; nothing is changed.
        """
        # Bind the caller's Principal so the rename commit (and any link-
        # rewrite commits) are attributed (#1218); no OKF intent — the
        # enricher's actor for link rewrites stays the tool actor, as before.
        with write_identity_scope(okf_intent=False):
            result = await asyncio.to_thread(
                vault.writer.rename,
                old_path,
                new_path,
                if_match=if_match,
                update_links=update_links,
                # Parallel renames of linked notes stale each other's etags
                # through link rewrites alone (#1492).
                tolerate_link_rewrites=True,
            )
        data = asdict(result)
        # Absent, not null, when there is nothing to say — like `remote`.
        for key in ("hint", "link_rewrites_since_etag"):
            if data[key] is None:
                del data[key]
        return attach_remote_health(vault, data)

    @mcp.tool(
        tags={"write"},
        icons=_TOOL_ICONS["rename"],
        annotations={
            "title": "Move Folder",
            "read_only_hint": False,
            # Removes the source directory tree (shutil.rmtree) and can leave a
            # partial state on a mid-move OS error — materially larger blast
            # radius than single-file rename, so flag it destructive.
            "destructive_hint": True,
            "idempotent_hint": False,
        },
    )
    @tool_boundary
    @library_outcomes
    async def move_folder(
        old_dir: str,
        new_dir: str,
        vault: Vault = Depends(get_vault),
    ) -> dict[str, Any]:
        """Move a folder and everything under it to a new location, rewriting every link
        into it across the vault: rename for a whole folder.

        Notes whose links could not be rewritten are listed in failed_links.

        Args:
            old_dir: Folder to move, such as `"drafts"`.
            new_dir: Destination folder, such as `"archive/2026"`; an existing folder is
                merged into.

        Returns:
            Dict with old_dir (str), new_dir (str), files_moved (int) and
            updated_links (int), plus:

            - failed_links (list[str]): paths of notes whose links could not be
              rewritten; the move itself stands.
            - remote (dict, optional): present only while the vault's git clone
              cannot reach its remote, with state, reason, since and detail; the
              change is committed locally only.

        Raises:
            DocumentNotFoundError: If no non-empty folder exists at old_dir.
            DocumentExistsError: If any destination file already exists; nothing
                is moved.
            ValueError: If a path fails traversal validation or the two paths
                are nested.
            ToolError: If a file error on the server interrupts the move, so some
                files may already be under new_dir; call reindex so search
                matches the files.
            TimeoutError: If writes queued before the call have not reached the index
                within 60 seconds; nothing is changed.
            IndexUnavailableError: If the index build failed; nothing is changed.
        """
        # Bind the caller's Principal so every per-file commit of the move is
        # attributed (#1218); no OKF intent — the enricher's actor for the
        # link-rewrite edits stays the tool actor, as before.
        with write_identity_scope(okf_intent=False):
            try:
                result = await asyncio.to_thread(
                    vault.writer.move_folder, old_dir, new_dir
                )
            except FolderMoveInterruptedError as exc:
                # A file error while moving can leave the subtree part-moved
                # with the index still naming the old paths; reindex is the one
                # repair the model can make. It needs an operator: ERROR. Any
                # error raised before a file moved stays tool_boundary's.
                logger.exception(
                    "move_folder_os_error old_dir=%s new_dir=%s", old_dir, new_dir
                )
                raise ToolError(
                    f"Moving {old_dir!r} to {new_dir!r} hit a file error on the "
                    "server, so some files may already be under new_dir. The "
                    "request was fine: call reindex so search matches the files, "
                    "then tell the user."
                ) from exc
        return attach_remote_health(vault, asdict(result))

    @mcp.tool(
        tags={"write"},
        icons=_TOOL_ICONS["replace_text"],
        annotations={
            "title": "Replace Text Across Notes",
            "read_only_hint": False,
            # An apply rewrites many notes in one call; a dry run writes nothing.
            "destructive_hint": True,
            "idempotent_hint": False,
        },
    )
    @tool_boundary
    @library_outcomes
    async def replace_text(
        pattern: str,
        replacement: str = "",
        paths: list[str] | None = None,
        folders: list[str] | None = None,
        regex: bool = False,
        dry_run: bool = True,
        plan: str | None = None,
        vault: Vault = Depends(get_vault),
    ) -> dict[str, Any]:
        """Replace every match of one text or regular expression in the bodies of many
        notes; returns a preview with per-note diffs, or each note's outcome.

        Use edit for one change in one note. Frontmatter is never matched. A call
        with dry_run true returns a plan; the same arguments with dry_run false and
        that plan write each note still as the dry run showed it.

        Args:
            pattern: Exact text to find, or a Python regular expression when regex is
                true.
            replacement: Text each match becomes; with regex, `\\1` and `\\g<name>`
                insert capture groups.
            paths: Notes to cover, by path.
            folders: Folders whose notes are all covered, recursively; `""` is the
                whole vault. Paths with a part starting with `.` are left out.
            regex: Treat pattern as a regular expression.
            dry_run: True previews and writes nothing; false writes the plan.
            plan: The plan the dry run returned; needed when dry_run is false.

        Returns:
            A dry run returns dry_run (true), plan (str), replacements (int),
            scanned (int), notes (list of {path, replacements, diff,
            diff_truncated}; diff is null after the first 10 notes) and
            refused (list of {path, reason}: notes it will not write).

            A write returns dry_run (false), the applied, skipped, refused
            and missing counts (int), and notes (list of {path, status,
            reason}). Status is `applied`; `skipped`, for a note that changed
            since the dry run or that the dry run did not list, which is left
            as it is while the others are written; or `refused`. `missing`
            counts the dry run's notes no longer covered, such as deleted
            ones. While the vault's git clone cannot reach its remote,
            `remote` (dict) is present too, and the change is committed
            locally only.

        Raises:
            ValueError: If the request is malformed or past a fixed bound, or
                a path is not a note inside the vault.
            DocumentNotFoundError: If a named folder does not exist, or a named
                path is not a file; a write reports a named note deleted
                since the dry run instead.
            ToolError: If dry_run is false without a plan, or the plan is not
                one a dry run with these arguments returned; nothing is
                written.
        """
        request = ReplaceRequest(
            pattern=pattern,
            replacement=replacement,
            paths=tuple(paths or ()),
            folders=tuple(folders or ()),
            regex=regex,
        )
        if dry_run:
            preview = await _replace_call(vault.writer.preview_replace, request)
            return {"dry_run": True, **asdict(preview)}
        if not plan:
            raise ToolError(
                "replace_text with dry_run=false needs plan. Call replace_text "
                "with the same arguments and dry_run=true, show the user the "
                "diffs, then pass the plan it returns.",
                log_level=logging.INFO,
            )
        with write_identity_scope():
            result = await _replace_call(vault.writer.apply_replace, request, plan)
        return attach_remote_health(vault, {"dry_run": False, **asdict(result)})

    @mcp.tool(
        tags={"write"},
        icons=_TOOL_ICONS["fetch"],
        annotations={
            "title": "Fetch to Vault",
            "read_only_hint": False,
            "destructive_hint": False,
            # Treat like write — calling twice with the same inputs is safe
            # (overwrites with same content). Remote content may change between
            # calls, but repeated invocations do not cause harm.
            "idempotent_hint": True,
        },
    )
    @tool_boundary
    @library_outcomes
    async def fetch(
        url: str,
        path: str,
        frontmatter: dict[str, Any] | None = None,
        if_match: str | None = None,
        timeout_s: float = 30.0,
        vault: Vault = Depends(get_vault),
    ) -> dict[str, Any]:
        """Download a URL on the server and save it in the vault as a note or
        attachment; returns its path, size and final_url.

        The bytes never pass through the conversation, so use it for large files and
        then pass the path to other tools.

        Args:
            url: An HTTP or HTTPS URL on the public internet. Redirects are followed, so
                check final_url in the result when the source host matters.
            path: Destination path, such as `"notes/report.md"` or `"assets/diagram.png"`; .md
                saves a note, anything else an attachment.
            frontmatter: Frontmatter for a note, such as
                `{"title": "Report", "source": "https://example.org/report"}`.
            if_match: Etag from read, to replace an existing file; omit for a new file.
            timeout_s: Download timeout in seconds (default 30); raise it for a large
                file from a slow host.

        Returns:
            Dict with:

            - path (str): vault path of the written file
            - created (bool): true if new file, false if overwrite
            - content_length (int): bytes downloaded
            - content_type (str or null): Content-Type from the response
            - final_url (str): the URL the bytes actually came from: equal
              to `url` when nothing redirected, otherwise the last hop.
              A user name or password in the URL is stripped; the query string is not, so do not log
              it verbatim
            - conventions (list, optional; .md only): the user's authoring
              conventions for the target folder (root-first list of
              {folder, path, content}). When present, verify the saved note
              complies and issue a follow-up 'edit' if it does not.
            - missing_required_fields (list[str], optional; .md only): as on
              'write'.
            - remote (dict, optional): present only while the vault's git clone
              cannot reach its remote, with state, reason, since and detail; the
              change is committed locally only.

        Raises:
            DocumentExistsError: If the server runs with
                `MARKDOWN_VAULT_MCP_WRITE_PROTECT_EXISTING=true` (default) and *path*
                already exists while no *if_match* is supplied. The save
                routes through the same guarded `write` /
                `write_attachment` path as the write tools, so read the
                existing note first and pass its etag as *if_match* to
                replace it deliberately, or fetch to a fresh path.
            InvalidRequestError: If the URL scheme is not http/https, the host
                is not publicly routable (private, loopback, link-local,
                carrier-grade NAT and reserved ranges are refused) or cannot be
                resolved, checked on the supplied URL and on every redirect hop,
                the download exceeds the size limit, or the response cannot be
                decoded.
            ToolError: If the remote site answers a non-2xx status (retry
                later for a 5xx, check the URL otherwise; the message never
                names the URL) or redirects more times than the client allows.
            `httpx.HTTPStatusError`: On a 429; `tool_boundary` turns it into a
                `"retry later"` answer.
            `httpx.TransportError`: On a timeout or a failed connection; it
                propagates to `tool_boundary`.
        """
        # Attachment size cap only: markdown notes are not size-limited, and
        # a non-positive configured cap disables the limit. `capped` derives
        # from the computed byte count, not the MB value, so a sub-byte
        # positive setting (which floors to 0 bytes) counts as "no cap" —
        # matching the pre-#862 guard — rather than tripping fetch_url's
        # positive-max_bytes validation on every attachment fetch.
        is_markdown = is_note(path)
        await asyncio.to_thread(
            vault._validate_path if is_markdown else vault._validate_attachment_path,
            path,
        )
        await asyncio.to_thread(vault._doc_mgr.refuse_folder_in_submodule, path, "path")
        cap_bytes = (
            0
            if is_markdown or vault.max_attachment_size_mb <= 0
            else int(vault.max_attachment_size_mb * 1024 * 1024)
        )
        capped = cap_bytes > 0
        max_bytes = cap_bytes if capped else _FETCH_UNCAPPED_BYTES

        # All SSRF hardening (scheme allowlist, non-public-address rejection
        # incl. CGNAT, DNS-rebind pinning, trust_env=False, per-redirect-hop
        # revalidation of all of those, streaming size cap, userinfo/query
        # redaction) lives in ``_fetch.fetch_url``: this tool's guard was lifted
        # into pvl-core (#862; fastmcp-pvl-core#219) and ported back here (#2282).
        try:
            fetched = await fetch_url(url, max_bytes=max_bytes, timeout_s=timeout_s)
        except ValueError as exc:
            # Every ValueError fetch_url raises is the URL's: a scheme, host or
            # address it refuses, a name that does not resolve, or a body over
            # the cap (#1608). The size-cap one is restated in the vault's
            # terms. Matches fetch_url's full terminal suffix — not a
            # substring: the message embeds the (redacted) URL, which is
            # caller-supplied, so a substring test could be spoofed by a URL
            # crafted to contain the phrase; the suffix is fetch_url's own text
            # and cannot be. On a reword, the original message is passed on.
            if capped and str(exc).endswith(
                f"exceeded the size cap of {max_bytes} bytes."
            ):
                raise InvalidRequestError(
                    f"The download is over the {max_bytes:,}-byte limit this "
                    "server accepts for an attachment, so nothing was saved. "
                    "Ask the user for a smaller file or another source."
                ) from exc
            raise InvalidRequestError(str(exc)) from exc
        except httpx.HTTPStatusError as exc:
            mapped = _remote_status_error(exc)
            if mapped is None:
                raise
            raise mapped from exc
        except httpx.TooManyRedirects as exc:
            raise ToolError(
                "The URL redirects too many times, so nothing was saved. Check "
                "the URL.",
                log_level=logging.INFO,
            ) from exc

        raw_bytes = fetched.body
        content_type = fetched.content_type
        content_length = fetched.size
        # Where the bytes actually came from. Equal to `url` when nothing
        # redirected; since #1116 redirects are followed, so a caller that
        # cares which host served the content has to be told (validating the
        # supplied URL alone is no longer sufficient). Surfaced rather than
        # logged: fetch_url already logged the redacted source, and this
        # string keeps its query, which may be a pre-signed token.
        final_url = fetched.final_url

        # Dispatch to the appropriate write method.
        if is_markdown:
            try:
                text = decode_utf8(raw_bytes)  # strips a leading BOM (#681)
            except UnicodeDecodeError as exc:
                ct = content_type or "unknown"
                raise InvalidRequestError(
                    f"Response body is not valid UTF-8 (content-type: {ct}). "
                    "Only UTF-8 encoded responses can be saved as .md notes; "
                    "save it under a non-.md path as an attachment instead."
                ) from exc
            # Bind the caller's Principal + OKF provenance actor (#964,
            # #1160): fetch writes .md notes through the same
            # DocumentManager.write path as the write/edit tools, so the
            # enricher fires on an OKF-active vault. Attribute the save to
            # the authenticated caller, not the default tool actor.
            with write_identity_scope():
                result = await asyncio.to_thread(
                    vault.writer.write,
                    path,
                    text,
                    frontmatter=frontmatter,
                    if_match=if_match,
                )
        else:
            # Attachments never carry OKF frontmatter and go through
            # write_attachment, which the enricher does not touch — bind only
            # the principal for git-commit attribution (#1218).
            with write_identity_scope(okf_intent=False):
                result = await asyncio.to_thread(
                    vault.writer.write_attachment,
                    path,
                    raw_bytes,
                    if_match=if_match,
                )

        # fetch_url already logged the (redacted) source URL; record the vault
        # destination only after the write actually landed.
        logger.info("fetch_saved bytes=%d path=%s", content_length, path)

        data = {
            **_write_payload(result),
            "content_length": content_length,
            "content_type": content_type,
            "final_url": final_url,
        }
        if is_markdown:
            data = await attach_conventions(vault, data, path)
        return attach_remote_health(vault, data)

    @mcp.tool(
        tags={"okf", "write"},
        icons=_TOOL_ICONS["okf_convert_links"],
        annotations={
            "title": "OKF: Convert Wikilinks",
            "read_only_hint": False,
            "destructive_hint": True,
            "idempotent_hint": True,
        },
    )
    @tool_boundary
    @library_outcomes
    async def okf_convert_links(
        folder: str | None = None,
        vault: Vault = Depends(get_vault),
    ) -> dict[str, Any]:
        """Rewrite wikilinks as bundle-root-absolute Markdown links, the Open Knowledge
        Format's recommended style; returns counts of links converted and skipped.

        A wikilink whose target is not in the vault stays as it is. Running it again
        changes nothing already converted.

        Args:
            folder: Only notes in this folder and below, such as `"guides"`; omit for the
                whole vault.

        Returns:
            Dict with:

            - files_changed (int): notes rewritten.
            - links_converted (int): wikilinks turned into Markdown links.
            - links_skipped (int): wikilinks left as they are because the target
              is not in the vault.
            - notes_scanned (int): notes examined.
            - remote (dict, optional): present only while the vault's git clone
              cannot reach its remote, with state, reason, since and detail; the
              change is committed locally only.

            An attachment embed such as `![[pic.png]]` is not a link, so it is
            left as it is and not counted.

        Raises:
            TimeoutError: If writes queued before the call have not reached the index
                within 60 seconds; nothing is changed.
            IndexUnavailableError: If the index build failed; nothing is changed.
            DocumentUnreadableError: If a note it rewrites cannot be read; notes
                converted before it keep their changes.
        """
        # The suppression lives on the transform itself (#1401), so the
        # library facade and this tool get the same mechanical write.
        result = await asyncio.to_thread(vault.writer.okf_convert_links, folder=folder)
        return attach_remote_health(vault, asdict(result))

    @mcp.tool(
        tags={"okf", "write"},
        icons=_TOOL_ICONS["okf_generate_index"],
        annotations={
            "title": "OKF: Generate index.md",
            "read_only_hint": False,
            "destructive_hint": True,
            "idempotent_hint": True,
        },
    )
    @tool_boundary
    @library_outcomes
    async def okf_generate_index(
        folder: str = "",
        vault: Vault = Depends(get_vault),
    ) -> dict[str, Any]:
        """Write a folder's Open Knowledge Format index.md: a link to each note directly
        in it with its description, and one to each subfolder's index.md, replacing
        the old listing and keeping its frontmatter.

        Subfolders without an index.md get one too.

        Args:
            folder: Folder to index, such as `"guides"`; omit for the bundle root.

        Returns:
            Dict with:

            - path (str): the index.md written.
            - entries (int): notes and subfolder links listed.
            - frontmatter_preserved (bool): true when the file already had
              frontmatter, which is kept; false when it had none, though the
              fields the vault requires are still added.
            - created (list[str]): index.md files written for subfolders that
              had none, outermost first.
            - remote (dict, optional): present only while the vault's git clone
              cannot reach its remote, with state, reason, since and detail; the
              change is committed locally only.

        Raises:
            TimeoutError: If writes queued before the call have not reached the index
                within 60 seconds; nothing is changed.
            IndexUnavailableError: If the index build failed; nothing is changed.
            DocumentUnreadableError: If the folder's index.md exists but cannot be
                read; it is left untouched.
        """
        result = await asyncio.to_thread(vault.writer.okf_generate_index, folder=folder)
        return attach_remote_health(vault, asdict(result))

    @mcp.tool(
        tags={"okf", "write"},
        icons=_TOOL_ICONS["okf_seed_log"],
        annotations={
            "title": "OKF: Seed log.md",
            "read_only_hint": False,
            "destructive_hint": False,
            "idempotent_hint": False,
        },
    )
    @tool_boundary
    @library_outcomes
    async def okf_seed_log(
        folder: str = "",
        vault: Vault = Depends(get_vault),
    ) -> dict[str, Any]:
        """Create a folder's Open Knowledge Format log.md from the git history of the
        notes under it, one dated section per day, newest first.

        It never replaces an existing log.md. It covers the 100 most recent commits. A
        vault without git history gets an empty log.

        Args:
            folder: Folder to write log.md in, whose history it covers, such as `"guides"`;
                omit for the bundle root and the whole vault's history.

        Returns:
            Dict with path (str), commits (int) and dates (int, the number of
            distinct days), plus:

            - remote (dict, optional): present only while the vault's git clone
              cannot reach its remote, with state, reason, since and detail; the
              change is committed locally only.

        Raises:
            ToolError: If log.md already exists in the folder; nothing is written.
            DocumentUnreadableError: If log.md exists but cannot be read; it is left
                untouched.
        """
        try:
            result = await asyncio.to_thread(vault.writer.okf_seed_log, folder=folder)
        except FileExistsError as exc:
            raise ToolError(str(exc), log_level=logging.INFO) from exc
        return attach_remote_health(vault, asdict(result))

    @mcp.tool(
        tags={"okf", "write", "okf-enforce"},
        icons=_TOOL_ICONS["okf_verify"],
        annotations={
            "title": "OKF: Verify Note",
            "read_only_hint": False,
            "destructive_hint": False,
            "idempotent_hint": False,
        },
    )
    @tool_boundary
    @library_outcomes
    async def okf_verify(
        path: str,
        ctx: Context = CurrentContext(),
        config: ProjectConfig = Depends(get_config),
        vault: Vault = Depends(get_vault),
    ) -> dict[str, Any] | InputRequiredResult:
        """Record that a person reviewed a note, raising its Open Knowledge Format trust
        tier to human-reviewed; returns the verifier recorded.

        The user may be asked to confirm the review. The record means a person looked,
        not that the content is correct. A retained review may describe an older
        version of the note; it is not bound to the current content.

        Args:
            path: Path of the note the user reviewed.

        Returns:
            On the modern protocol's first round, an input request asking the
            client for human confirmation. After confirmation, a dict with:

            - `path`: the verified note.
            - `verifier`: the `human:<subject>` actor recorded.
            - `verified_count`: the number of verification entries after the
              append.
            - remote (dict, optional): present only while the vault's git clone
              cannot reach its remote, with state, reason, since and detail; the
              change is committed locally only.

        Raises:
            ToolError: If the mode's confirmation gate is not met, or the note
                changed since it was read; call okf_verify again to attest the
                current text. Under `elicit` the gate needs a client that can
                ask the user, and the user's confirmation; under `trust-auth`,
                an authenticated identity.
            DocumentNotFoundError: If the note does not exist.
        """
        await _require_review_authority(config, vault)
        subject_or_request = await _resolve_verify_mode_subject(
            mode=config.content.okf_capabilities.verify, ctx=ctx, path=path
        )
        if isinstance(subject_or_request, InputRequiredResult):
            return subject_or_request
        subject = subject_or_request
        note = await asyncio.to_thread(vault.reader.read, path)
        if note is None:
            raise DocumentNotFoundError.note(path)
        verified_count = len(verified_entries(note.frontmatter)) + 1
        new_text = append_okf_verification(
            note.content, subject=subject, now=datetime.now(UTC)
        )
        # Verification attests to a specific set of bytes, so the read-modify-
        # write must be atomic: pass the read's etag as if_match so a concurrent
        # write/edit/delete in the window fails the attestation instead of
        # silently clobbering it or resurrecting a deleted note (#964). Suppress
        # the enricher: a verification is not a generation, so `generated` stays.
        try:
            with okf_write_suppressed():
                await asyncio.to_thread(
                    vault.writer.write, path, new_text, if_match=note.etag
                )
        except ConcurrentModificationError as exc:
            raise ToolError(
                f"Note {path!r} changed while it was being verified, so nothing "
                "was written. Call okf_verify again to attest the current text.",
                log_level=logging.INFO,
            ) from exc
        return attach_remote_health(
            vault,
            {
                "path": note.path,
                "verifier": f"{_HUMAN_ACTOR_PREFIX}{subject}",
                "verified_count": verified_count,
            },
        )
