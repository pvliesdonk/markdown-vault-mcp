"""Domain-specific server-instructions contributions.

Server instructions are composed from snippets rather than from one templated
string: every contributor calls
:func:`~markdown_vault_mcp._instructions_builder.instructions_for` and adds its
prose with a semantic role and the tool names it depends on, and
:func:`~markdown_vault_mcp._instructions_builder.finalize_instructions` renders
the collection once, after tool visibility is resolved.

This module holds the markdown-vault half of that:
:func:`_domain_snippets` selects the guidance that applies to a
configuration, and :func:`contribute_instructions` — called by
:func:`~markdown_vault_mcp._server_wiring.wire_domain`, which ``make_server``'s
``DOMAIN-WIRING`` block calls — hands it to the builder. Living outside the template-owned
``server.py`` keeps the domain prose from re-conflicting on a
``copier update``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from markdown_vault_mcp._instructions_builder import InstructionRole, instructions_for
from markdown_vault_mcp._write_tools import gated_tool

if TYPE_CHECKING:  # pragma: no cover - typing only
    from fastmcp import FastMCP

    from markdown_vault_mcp.okf_capabilities import OkfCapabilities

#: Tools the write-guidance fragment tells the model to call. Resolved
#: through :func:`~markdown_vault_mcp._write_tools.gated_tool` at import
#: time so a rename that updates ``WRITE_TOOL_NAMES`` fails loudly here
#: instead of leaving a stale name that silently prunes the fragment away
#: on every server.
_WRITE_SNIPPET_TOOLS = tuple(
    gated_tool(name)
    for name in ("write", "edit", "append", "rename", "delete", "move_folder")
)


@dataclass(frozen=True)
class Snippet:
    """One guidance fragment with the builder metadata it is added under.

    Attributes:
        text: Model-facing prose, with no leading or trailing whitespace.
        role: The semantic instruction role
            (``_instructions_builder.InstructionRole``) for this fragment.
        requires_tools: Names of the tools the fragment tells the model to
            call. When any of them is unregistered or hidden by the operator's
            ``TOOLS_ALLOW`` / ``TOOLS_DENY`` lists, the builder drops the whole
            fragment at finalize — so a name belongs here only when its
            absence would make the fragment actively wrong, not when the
            fragment merely mentions it or offers it as an alternative.
    """

    text: str
    role: InstructionRole
    requires_tools: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class GuidanceConfig:
    """The configuration the domain guidance branches on.

    One object rather than a keyword per switch: every fragment below is
    selected by some combination of these, and the set grows each time the
    server gains a switch an agent has to be told about (``okf_write`` was
    the fifth, #1431). Passing them as a value keeps both entry points at one
    argument and makes "what does the guidance depend on?" a type rather than
    a signature to re-read.

    Attributes:
        read_only: Whether write tools are disabled.
        conventions_file: The configured per-folder conventions filename, or
            ``None`` when conventions are not configured.
        summarize_note_limit: The configured summarize note limit, or ``None``
            when the summarize tool is not configured.
        okf_mode: The configured OKF mode (``"auto"`` / ``"off"`` / ``"on"``).
        okf_maintain_index: Whether the server keeps ``index.md`` listings
            current, which decides whether the agent is asked to.
        okf_maintain_log: Whether the server keeps ``log.md`` current, which
            decides whether the agent is asked to.
        okf_generated_indexes: The folder patterns whose ``index.md`` the
            server regenerates under ``okf_maintain_index``; empty means it
            regenerates none.
        boot_reindex: Whether startup reconciles changes made while no
            server ran; when it does not, the agent is told to reindex.
        okf_capabilities: Resolved maintenance authority and folder scope;
            ``None`` uses the legacy ``okf_write`` behavior.
    """

    read_only: bool
    conventions_file: str | None = None
    summarize_note_limit: int | None = None
    okf_mode: str = "off"
    okf_write: bool = False
    okf_maintain_index: bool = False
    okf_maintain_log: bool = False
    okf_generated_indexes: tuple[str, ...] = ()
    boot_reindex: bool = True
    okf_capabilities: OkfCapabilities | None = None


def _okf_upkeep_sentence(config: GuidanceConfig) -> str:
    """Tell the agent which reserved files it keeps current itself.

    Who keeps a reserved file current decides what to tell the agent: a file
    the server maintains is regenerated, so asking the agent to edit it
    invites work the next write silently replaces (#1431). Each file follows
    its own upkeep grant (#2380), and the server regenerates only the
    listings the operator designates, so the sentence names those folders.

    Args:
        config: The configuration the guidance branches on.

    Returns:
        One sentence naming who updates ``log.md`` and ``index.md``.
    """
    capabilities = config.okf_capabilities
    index = config.okf_maintain_index or bool(capabilities and capabilities.index)
    log = config.okf_maintain_log or bool(capabilities and capabilities.log == "writes")
    folders = config.okf_generated_indexes or (
        capabilities.folders if capabilities is not None else ()
    )
    if config.read_only:
        return "Keep 'log.md' and 'index.md' current in client workflows."
    if not (index and folders):
        if log:
            return (
                "The server maintains log.md; maintain index.md yourself. "
                "Leave 'log.md' to the server; for edits, update 'index.md'."
            )
        return "For edits, update 'log.md'/'index.md'."
    folders_text = ", ".join(f"'{pattern}'" for pattern in folders)
    if log:
        return (
            f"Leave 'log.md', and 'index.md' in folders matching {folders_text}, "
            "to the server; for edits, update any other 'index.md'. "
            "Leave 'log.md'/'index.md' to the server."
        )
    return (
        f"Leave 'index.md' in folders matching {folders_text} to the server; "
        "for edits, update 'log.md' and any other 'index.md'. "
        "The server maintains index.md; maintain log.md yourself. Generated "
        f"folders: {folders_text}."
    )


def _domain_snippets(config: GuidanceConfig) -> list[Snippet]:
    """Select the domain guidance fragments that apply, in composition order.

    Only fragments that apply to this configuration are returned; a fragment
    that does not apply is absent from the list rather than present as an
    empty string.

    Configuration gates stay Python conditionals here rather than becoming
    ``requires_tools`` declarations: the builder's pruning models the operator
    allow/deny rule and registration, and explicitly *not* the
    ``mcp.disable(tags=...)`` transforms this server uses for read-only
    mode, managed-git mode, the summarize backend, the apps UI, and the
    two OKF layers (``okf`` and ``okf-enforce``) — all six of them. A
    disabled-but-registered tool still counts as exposed, so only the
    conditionals below can keep its guidance out.

    The read-only/read-write announcement is composed here rather than by
    pvl-core, which dropped it in 4.11.2 (fastmcp-pvl-core#222) because nothing in
    the library enforced it — a server could be told to announce read-only
    while every write tool stayed listable and callable. This server does
    enforce it: write-tagged components are never registered when
    ``config.read_only`` is set, and ``DocumentManager`` raises ``ReadOnlyError``
    underneath. The sentence is therefore true here, so it is kept and owned
    domain-side (#1114).

    The folder-conventions sentence is emitted whenever *config.conventions_file*
    is configured, not gated on convention files existing on disk: in
    managed-git mode the clone happens inside the server lifespan, after
    instructions are composed, so a file-presence check here would silently
    miss on first boot.

    ``read_only`` selects both the write-guidance sentence and the
    announcement above. The ``summarize`` tool states its own note limit
    (#925, :func:`~markdown_vault_mcp._tools.summarize.apply_summarize_limits`),
    so ``summarize_note_limit`` matters here only when it is ``None``: the
    guidance then points at the client-side ``summarize-subtree`` prompt
    (#1035). Any ``okf_mode`` other than ``"off"`` emits the OKF sentence, on
    the same permits-rather-than-detects reasoning as the conventions one, and
    the two upkeep grants decide which upkeep it asks for: a reserved file the
    server does not maintain is kept current by nobody else, and one it does
    maintain is regenerated, so telling the agent to edit it invites work the
    next write replaces (#1431). Each file follows its own grant (#2380).
    With ``boot_reindex`` off, files changed while no server ran stay out of
    the index until a reindex runs, and nothing else prompts the model to run
    one, so the sentence names the tool (#1542); a deployment that keeps the
    default pays nothing.

    Args:
        config: The configuration the fragments below branch on.

    Returns:
        The applicable guidance fragments, in the order they are composed.
    """
    # Enforced here, so announced here — see above. Keep the deployment mode
    # first among INSTANCE facts because it is the most consequential routing
    # constraint for a caller.
    snippets = [
        Snippet(
            "This instance is READ-ONLY; write tools are not available."
            if config.read_only
            else "This instance is READ-WRITE; write tools are available.",
            InstructionRole.INSTANCE,
        )
    ]
    snippets.append(
        Snippet(
            "Find notes with 'search' or 'list_documents', then open one with "
            "'read' by its vault-relative path.",
            InstructionRole.CAPABILITIES,
            ("search", "read", "list_documents"),
        )
    )
    if config.summarize_note_limit is None:
        snippets.append(
            Snippet(
                "No 'summarize' tool is configured; use the 'summarize-subtree' "
                "prompt for multi-note or folder summaries.",
                InstructionRole.INSTANCE,
            )
        )
    if config.conventions_file is not None:
        snippets.append(
            Snippet(
                "Before creating, changing or linking notes, call "
                "'get_conventions' and follow it, and the 'conventions' a write "
                "returns.",
                InstructionRole.INSTANCE,
                ("get_conventions",),
            )
        )
    if config.okf_mode != "off":
        upkeep = _okf_upkeep_sentence(config)
        snippets.append(
            Snippet(
                "When 'stats' reports an OKF bundle, weigh notes by trust tier: "
                "deprecated, stale and unverified ones count for less. "
                "A human-reviewed tier records a dated review that may predate the current text. "
                # Terse on purpose: the generated instructions stay under
                # the builder's 1,536-unit generated target, and an
                # agent-authored literal space is exactly the defect #1494
                # fixed on the server's own output.
                f"{upkeep}Use root-relative Markdown links, "
                "%20 for spaces.",
                InstructionRole.INSTANCE,
            )
        )
    if not config.boot_reindex:
        snippets.append(
            Snippet(
                "Files changed while this instance was stopped stay unindexed; "
                "call 'reindex' first when they matter.",
                InstructionRole.INSTANCE,
                ("reindex",),
            )
        )
    if not config.read_only:
        snippets.append(
            Snippet(
                "Use 'write'/'edit'/'append' to change notes, "
                "'rename'/'move_folder' to move, and 'delete' to remove.",
                InstructionRole.WORKFLOWS,
                _WRITE_SNIPPET_TOOLS,
            )
        )
    return snippets


def contribute_instructions(mcp: FastMCP, config: GuidanceConfig) -> None:
    """Add this server's guidance to *mcp*'s instructions builder.

    Call before
    :func:`~markdown_vault_mcp._instructions_builder.finalize_instructions`,
    which renders the collection once and freezes the builder. Adds no identity
    snippet: ``server.py`` contributes the single shaped identity the finalizer
    requires.

    Args:
        mcp: The server whose builder to contribute to.
        config: The configuration the guidance branches on.
    """
    builder = instructions_for(mcp)
    for snippet in _domain_snippets(config):
        builder.add(
            snippet.text,
            role=snippet.role,
            requires_tools=snippet.requires_tools,
        )
