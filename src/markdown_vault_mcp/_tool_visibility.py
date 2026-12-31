"""Operator-facing tool-visibility filtering.

Ported from ``fastmcp_pvl_core._visibility`` 10.2.0, with ``_icons``'s
``_index_tools_by_name`` (#2278).

Applies the ``{PREFIX}_TOOLS_ALLOW`` / ``{PREFIX}_TOOLS_DENY`` operator
contract carried by ``ServerConfig`` to a FastMCP server, so an instance only exposes the tools its operator wants
— every hidden tool disappears from ``tools/list`` *and* is rejected on
``tools/call``.

The env vars are operator-side configuration; the semantics are fixed:

- ``{PREFIX}_TOOLS_ALLOW`` — comma-separated explicit tool names; when
  set, the instance exposes *only* these tools.
- ``{PREFIX}_TOOLS_DENY`` — comma-separated explicit tool names; the
  listed tools are hidden.
- Setting both is a ``ConfigurationError``
  (an allowlist already expresses every exclusion).
- A name matching no tool this server registers in any configuration is
  not an error, so one operator config survives a release that renames or
  removes a tool, but it is reported: one ``WARNING`` per list names the
  unmatched entries (#2801). A deny-list entry that matches nothing hides
  nothing, so a renamed tool would otherwise come back unannounced. A name
  that is a tool in another configuration (``sync_now`` on a vault with no
  managed remote) does not warn.
- An allowlist that leaves *zero* tools exposed logs a second ``WARNING``
  (the server still boots), because a fully mistyped or fully stale
  ``TOOLS_ALLOW`` would otherwise present as a silent total tool outage.
- The allow-list narrows what the server offers and never widens it: a tool
  the server hid itself (``write`` on a read-only vault) stays hidden when
  the list names it.
- Only tools are affected; resources, resource templates, and prompts
  stay untouched.
"""

from __future__ import annotations

import asyncio
import logging
from types import MappingProxyType
from typing import TYPE_CHECKING

from fastmcp.server.context import reset_transport, set_transport
from fastmcp.server.transforms.visibility import Visibility

from markdown_vault_core.exceptions import ConfigurationError

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

    from fastmcp import FastMCP
    from fastmcp.server.transforms import GetToolNext
    from fastmcp.tools.base import Tool
    from fastmcp.utilities.versions import VersionSpec

    from markdown_vault_mcp.config_sections.server import ServerConfig

logger = logging.getLogger(__name__)

#: Tools a release renamed, old name to new name. Record every rename here.
#: Read only to name the new tool in the unmatched-entry warning; a list
#: entry is never re-mapped, because the old name is not an alias (#2502).
RENAMED_TOOLS: Mapping[str, str] = MappingProxyType({"git_sync": "sync_now"})


def _index_tools_by_name(mcp: FastMCP) -> dict[str, list[Tool]]:
    """Group a FastMCP instance's registered tools by tool name.

    ``local_provider`` is the public access point on FastMCP; ``_components``
    is its internal store keyed as ``"<prefix>:<name>@<version>"`` (the ``@``
    is always present; version is empty for unversioned tools). FastMCP does
    not expose a public sync ``tools`` accessor today, so we go one level
    deep: the public async ``list_tools()`` would force callers to be async,
    which is heavier than the maintenance risk of one private attribute.

    Raises:
        RuntimeError: FastMCP's internal component API changed (the guard
            turns a future rename into an actionable error rather than a
            bare ``AttributeError`` that looks like a caller bug).
    """
    # Imported lazily so callers that never use this helper don't pay for
    # the fastmcp.tools import at package load time.
    from fastmcp.tools.base import Tool

    try:
        components = mcp.local_provider._components
    except AttributeError as exc:
        raise RuntimeError(
            "FastMCP internal API changed: cannot enumerate tools via "
            "local_provider._components."
        ) from exc

    tools_by_name: dict[str, list[Tool]] = {}
    for component in components.values():
        if isinstance(component, Tool):
            tools_by_name.setdefault(component.name, []).append(component)
    return tools_by_name


def withdraw_tools_tagged(mcp: FastMCP, tag: str) -> tuple[str, ...]:
    """Take every tool carrying *tag* off *mcp*, for a deployment it cannot serve.

    A tag disabled with ``mcp.disable(tags=...)`` is hidden only until a
    later transform enables the tool again. A tool that is withdrawn is not
    registered, so nothing offers it and a call to it ends as a call to an
    unknown tool does.

    Args:
        mcp: The server to take the tools off.
        tag: The tag that marks them.

    Returns:
        The names withdrawn, sorted.
    """
    names = sorted(
        name
        for name, tools in _index_tools_by_name(mcp).items()
        if any(tag in tool.tags for tool in tools)
    )
    for name in names:
        mcp.local_provider.remove_tool(name)
    return tuple(names)


def _reject_both_lists(config: ServerConfig) -> None:
    """Raise if *config* sets both ``tools_allow`` and ``tools_deny``.

    Shared by :func:`apply_tool_visibility` and :func:`effective_tool_names` so
    the message lives in one place.
    """
    if config.tools_allow and config.tools_deny:
        raise ConfigurationError(
            "tools_allow and tools_deny are both set; set at most one — "
            "an allowlist already expresses every exclusion."
        )


class _HideUnlisted(Visibility):
    """Disable every tool an allow-list does not name, and enable none.

    ``mcp.disable(components={"tool"})`` followed by ``mcp.enable(names=...)``
    would enable a listed tool that an earlier pass disabled by tag, so the
    allow-list would widen what the server offers (#2801). A tool the list
    names passes through this transform with whatever mark it already carries.
    """

    def __init__(self, allow: Collection[str]) -> None:
        super().__init__(False, components={"tool"})
        self._allow = frozenset(allow)

    async def list_tools(self, tools: Sequence[Tool]) -> Sequence[Tool]:
        """Mark the unlisted tools disabled; pass the listed ones through."""
        marked = await super().list_tools(tools)
        return [
            tool if tool.name in self._allow else hidden
            for tool, hidden in zip(tools, marked, strict=True)
        ]

    async def get_tool(
        self, name: str, call_next: GetToolNext, *, version: VersionSpec | None = None
    ) -> Tool | None:
        """Mark an unlisted tool disabled; pass a listed one through."""
        if name in self._allow:
            return await call_next(name, version=version)
        return await super().get_tool(name, call_next, version=version)


def _unmatched_fields(
    names: Collection[str], known: Collection[str]
) -> tuple[str, str] | None:
    """Return the fields of the unmatched-entry warning, or ``None``.

    Args:
        names: The entries of one list.
        known: Every tool name this server registers in any configuration.

    Returns:
        The unmatched entries, and the known renames among them as
        ``old->new`` (``none`` without one), each sorted and joined;
        ``None`` when every entry names a tool.
    """
    unmatched = sorted(set(names) - set(known))
    if not unmatched:
        return None
    renamed = [f"{n}->{RENAMED_TOOLS[n]}" for n in unmatched if n in RENAMED_TOOLS]
    return ", ".join(unmatched), ", ".join(renamed) or "none"


def apply_tool_visibility(
    mcp: FastMCP, config: ServerConfig, registered_elsewhere: Collection[str] = ()
) -> None:
    """Apply the operator's tool allow-/denylist to *mcp*.

    Call once while building the server, as the *last* step after tools
    are registered and after any visibility calls the server makes
    itself: the unmatched-entry and zero-tools-exposed diagnostics below
    are only meaningful once the tools they judge are registered. The
    filtering itself is order-independent: both lists only ever disable,
    and transforms are evaluated at listing/call time, so they cover tools
    registered (or mounted) afterwards.

    An entry that names no tool is reported, not refused: one ``WARNING``
    per list, ``tool_denylist_unmatched`` or ``tool_allowlist_unmatched``,
    names the entries and any known rename (:data:`RENAMED_TOOLS`). An
    entry is unmatched when it is neither registered on *mcp* nor in
    *registered_elsewhere*.

    Both parameters are wiring, not hooks: *config* carries the
    operator-side ``tools_allow`` / ``tools_deny`` values (env-driven via
    :meth:`ServerConfig.from_env`), and there is deliberately no kwarg to
    alter the semantics.

    Args:
        mcp: The server instance to filter.
        config: Universal server config; only ``tools_allow`` and
            ``tools_deny`` are read. With neither set this is a no-op.
        registered_elsewhere: Names of tools this server registers in
            another configuration and not in this one (withdrawn, or behind
            a transport), so that naming one is not reported as unmatched.

    Raises:
        ConfigurationError: If ``tools_allow`` and ``tools_deny`` are both
            non-empty. (:meth:`ServerConfig.from_env` already rejects this
            naming the offending env vars; this guard covers directly
            constructed configs.)
    """
    _reject_both_lists(config)
    allow = config.tools_allow
    deny = config.tools_deny
    known = registered_tool_names(mcp) | frozenset(registered_elsewhere)
    if allow:
        mcp.add_transform(_HideUnlisted(allow))
        logger.info("tool_allowlist_active names=%s", ", ".join(sorted(allow)))
        unmatched = _unmatched_fields(allow, known)
        if unmatched:
            logger.warning(
                "tool_allowlist_unmatched names=%s renamed=%s detail=offers_no_tool",
                unmatched[0],
                unmatched[1],
            )
        _warn_if_no_tools_exposed(mcp, allow)
    elif deny:
        mcp.disable(names=set(deny), components={"tool"})
        logger.info("tool_denylist_active names=%s", ", ".join(sorted(deny)))
        unmatched = _unmatched_fields(deny, known)
        if unmatched:
            logger.warning(
                "tool_denylist_unmatched names=%s renamed=%s detail=hides_no_tool",
                unmatched[0],
                unmatched[1],
            )


def _warn_if_no_tools_exposed(mcp: FastMCP, allow: tuple[str, ...]) -> None:
    """Warn when the applied allowlist leaves zero tools exposed.

    A partially matching allowlist gets the unmatched-entry warning alone,
    but a fully mistyped (or fully stale) ``TOOLS_ALLOW`` turns the instance into a
    silent total tool outage that an operator can only detect from a
    connected client seeing no tools. Warning — not raising — keeps the
    forward-compat tolerance: a deployment must not be taken down by a
    name that stops matching after an upgrade.

    The check needs the (async) listing path, so it runs in a private
    event loop; inside an already-running loop it is skipped rather than
    guessed at. Best-effort by construction: a failure here must never
    take down startup.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        return
    try:
        visible = asyncio.run(mcp.list_tools())
    except Exception:
        logger.debug("tool_allowlist_zero_match_check_skipped", exc_info=True)
        return
    if not visible:
        logger.warning(
            "tool_allowlist_zero_match names=%s consequence=%s action=%s",
            ", ".join(sorted(allow)),
            "this instance exposes ZERO tools",
            "check the configured names for typos or names gone stale after an upgrade",
        )


def registered_tool_names(mcp: FastMCP) -> frozenset[str]:
    """Names of every tool registered on *mcp*, before any visibility rule.

    Callers that already have the
    effective set use this to tell two reasons a name is missing apart: a local
    name in this set was hidden by visibility, while a name outside it was
    never registered locally (or arrives only through a mounted provider).

    Raises:
        RuntimeError: FastMCP's component enumeration changed shape.
    """
    return frozenset(_index_tools_by_name(mcp))


async def _list_effective_tools(mcp: FastMCP) -> frozenset[str]:
    """List the global stdio tool surface without request middleware or auth."""
    transport_token = set_transport("stdio")
    try:
        tools = await mcp.list_tools(run_middleware=False)
    finally:
        reset_transport(transport_token)
    return frozenset(tool.name for tool in tools)


def _list_effective_tools_in_new_loop(mcp: FastMCP) -> frozenset[str]:
    """Run FastMCP's asynchronous listing oracle in a fresh event loop."""
    return asyncio.run(_list_effective_tools(mcp))


def effective_tool_names(mcp: FastMCP, config: ServerConfig) -> frozenset[str]:
    """Return globally visible tool names after FastMCP transforms.

    FastMCP's listing path is the authority for provider mounts, namespaces,
    and ordered key/name/tag visibility transforms. The stdio transport context
    intentionally bypasses component auth: one static instruction string
    cannot vary by authenticated subject. Request middleware and session
    transforms are likewise outside this global startup view.

    The public finalizer is synchronous and must run during synchronous server
    construction. An active event loop is rejected rather than moving
    potentially loop-affine providers onto an unsafe worker loop.

    Raises:
        ConfigurationError: ``tools_allow`` and ``tools_deny`` are both set.
        RuntimeError: Called from an active event loop, or FastMCP's effective
            listing fails.
    """
    _reject_both_lists(config)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return _list_effective_tools_in_new_loop(mcp)
    raise RuntimeError(
        "instruction finalization requires synchronous server construction; "
        "call finalize_instructions before entering an event loop"
    )
