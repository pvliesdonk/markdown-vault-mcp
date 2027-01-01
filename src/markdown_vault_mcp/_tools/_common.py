from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import asdict
from typing import Annotated, Any, TypeVar

from fastmcp.tools import ToolResult

from markdown_vault_core.okf import derive_annotation, is_bundle_member_path
from markdown_vault_core.vault import Vault

logger = logging.getLogger(__name__)

# Bridges a read tool's data-shaped return annotation (which drives the
# advertised output schema) to the ToolResult it returns at runtime.
# Return-only: _staleness_result() is declared `-> _T` but returns a
# ToolResult, so its result must be `return`ed directly from a tool, never
# stored or processed as `_T` (mypy would not catch the mismatch).
_T = TypeVar("_T")

_WaitForPendingWrites = Annotated[
    bool,
    "Wait for recent index writes. On timeout, answer from the current index "
    "with _meta.index_stale=true. Default false.",
]


def conventions_payload(vault: Vault, path: str) -> list[dict[str, str]]:
    """Return the JSON-able folder-convention chain for *path*.

    Args:
        vault: The vault whose conventions resolver to consult.
        path: Vault-relative note or folder path.

    Returns:
        Convention entries (root-first) as dicts, or ``[]`` when the
        feature is disabled, no convention files apply, or *path* is
        invalid (lookup failures never break the calling tool).
    """
    try:
        return [asdict(entry) for entry in vault.conventions.for_path(path)]
    except ValueError:
        logger.debug("conventions_lookup_failed path=%s", path, exc_info=True)
        return []


async def attach_conventions(
    vault: Vault, data: dict[str, Any], path: str
) -> dict[str, Any]:
    """Add the folder-convention chain for *path* to a tool result dict.

    The ``conventions`` key is omitted entirely when no conventions apply,
    keeping the enrichment additive and non-breaking. Shared by the
    ``write`` / ``edit`` / ``append`` / ``fetch`` / ``get_context`` tools so the result
    shape stays consistent across all of them.

    Args:
        vault: The vault whose conventions resolver to consult.
        data: The tool's result dict (mutated in place).
        path: Vault-relative note path the tool operated on.

    Returns:
        The same *data* dict, for call-site convenience.
    """
    conventions = await asyncio.to_thread(conventions_payload, vault, path)
    if conventions:
        data["conventions"] = conventions
    return data


def attach_remote_health(vault: Vault, data: dict[str, Any]) -> dict[str, Any]:
    """Add a ``remote`` warning to write or stats results when the clone is unsynced.

    A git-backed vault whose pushes are failing keeps accepting writes: the
    commit lands locally and ``read`` serves it back, so nothing tells the
    caller its content cannot leave the host (#1287).  Every vault-mutating
    write tool passes its result through here so that state travels with the
    write that is affected by it. The stats tool and resource also expose it
    for read-only monitoring.

    The key is **absent** whenever there is nothing to report: no git, or
    no known startup dirt or replication failure. Commit-only vaults can
    report startup dirt too; healthy deployments' responses are unchanged.

    What it can and cannot mean: the commit is dispatched off the request
    thread and the push is deferred behind an idle timer, so this reports the
    sync health *known at response time*, including uncommitted startup work,
    never the fate of this particular write. A write made just as the remote
    broke can still answer clean; the next one warns.

    Args:
        vault: The vault whose health is observed.
        data: The result dict, mutated in place.

    Returns:
        *data*, so callers can return it directly.
    """
    health = vault.sync_health()
    if health is not None:
        data["remote"] = health.as_payload()
    return data


def attach_sync_state(vault: Vault, data: dict[str, Any]) -> dict[str, Any]:
    """Add to a stats result what is known of the vault's exchange with other copies.

    ``last_synchronized`` is there on a vault that synchronizes, and ``None``
    until it has (#3246).  It is a date and not a warning, so it stays off
    write results, whose ``remote`` says that the write may not leave this
    copy.

    Args:
        vault: The vault whose synchronization is observed.
        data: The result dict, mutated in place.

    Returns:
        *data*, with the ``remote`` warning of :func:`attach_remote_health`
        when there is one.
    """
    if vault.synchronizes:
        last = vault.last_synchronized
        data["last_synchronized"] = last and last.isoformat(timespec="seconds")
    return attach_remote_health(vault, data)


async def okf_active(vault: Vault) -> bool:
    """Probe whether OKF read semantics are active for *vault*.

    The detection probe is disk I/O (it reads the root ``index.md``), so it
    runs off the event loop like every other per-request disk touch.

    Args:
        vault: The vault whose OKF detector to consult.

    Returns:
        ``True`` when OKF annotations should be attached.
    """
    return (await asyncio.to_thread(vault.okf.state)).active


async def attach_okf(
    vault: Vault,
    data: dict[str, Any],
    metadata: dict[str, Any] | None,
    *,
    include_sources: bool = False,
) -> dict[str, Any]:
    """Add the OKF read annotation for one note to a tool result dict.

    The ``okf`` key is omitted entirely when OKF read semantics are not
    active (no declaration under ``auto`` mode, or mode ``off``), keeping
    non-OKF payloads byte-identical to the pre-OKF behavior. It is also
    omitted for a note whose ``data["path"]`` is not part of the bundle (a
    dot path, OKF 0.3 §3.2 rule 4): the server presents no bundle metadata
    for a file the bundle does not hold (#2451). A *data* that carries a
    ``frontmatter_error`` gets none either: nothing is known to judge
    (#3258). Mirrors :func:`attach_conventions`.

    Args:
        vault: The vault whose OKF detector to consult.
        data: The tool result dict to enrich (mutated and returned).
        metadata: The note's frontmatter dict; ``None`` is treated as
            empty.
        include_sources: Forwarded to
            :func:`~markdown_vault_core.okf.derive_annotation` — full
            ``sources`` on read payloads, ``sources_count`` on hits.

    Returns:
        *data*, with the ``okf`` key added when active.
    """
    path = str(data.get("path", ""))
    judged = data.get("frontmatter_error") is None
    if judged and await okf_active(vault) and is_bundle_member_path(path):
        data["okf"] = derive_annotation(
            metadata or {}, path=path, include_sources=include_sources
        )
    return data


async def attach_okf_to_results(
    vault: Vault, results: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Add OKF read annotations to a list of search-hit dicts.

    One detection probe covers the whole batch; each hit's annotation is
    derived from the ``frontmatter`` the hit already carries, so no extra
    index or disk reads happen per result. Hits are annotated with
    ``sources_count`` rather than the full ``sources`` list.

    Args:
        vault: The vault whose OKF detector to consult.
        results: Search-hit dicts carrying a ``frontmatter`` key (mutated
            and returned).

    Returns:
        *results*, each with an ``okf`` key when active.
    """
    from markdown_vault_mcp._read_payloads import annotate_hits

    return annotate_hits(
        results, derive_annotation if await okf_active(vault) else None
    )


def _resolve_drain_timeout() -> float:
    """Read env var at call time so tests can monkeypatch.setenv it."""
    return float(os.environ.get("MARKDOWN_VAULT_MCP_DRAIN_TIMEOUT_S", "60"))


async def _maybe_wait_for_drain(
    vault: Vault, wait_for_drain: bool, tool_name: str
) -> bool:
    """Wait for the writer to drain when requested. Log on timeout.

    Polls :meth:`IndexFacet.is_drained` directly with ``asyncio.sleep``
    so concurrent waiters yield to the event loop instead of occupying
    ``asyncio.to_thread`` slots for the full timeout (would starve the
    default thread pool at moderate concurrency).

    Returns True when the writer was drained at the point of asking
    (or when no wait was requested), False when the bounded wait
    timed out.
    """
    if not wait_for_drain:
        return True
    timeout = _resolve_drain_timeout()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    poll_interval = 0.05
    while True:
        if vault.index.is_drained():
            return True
        if loop.time() >= deadline:
            logger.warning(
                "wait_for_drain_timeout tool=%s timeout_s=%s",
                tool_name,
                timeout,
            )
            return False
        await asyncio.sleep(poll_interval)


def _staleness_result(
    vault: Vault,
    data: _T,
    *,
    drained_on_request: bool,
    gen_before: int,
    force_result_wrap: bool = False,
) -> _T:
    """Wrap a read tool's payload with index-freshness metadata.

    The payload is returned unchanged (a bare list/dict) as the tool's
    content and structured output; freshness rides out-of-band in the MCP
    ``_meta`` channel as ``index_stale``. Clients that do not care ignore
    ``_meta`` and read the data exactly as before; the 1% that need a
    fresh-read guarantee inspect ``result.meta["index_stale"]``.

    ``index_stale`` is True when the IndexWriter had pending or in-flight
    work at any of three observation points: the optional ``wait_for_pending_writes``
    timed out (``drained_on_request`` False), a write completed inside the
    read window (``write_generation`` advanced past ``gen_before``), or the
    writer was non-idle at response time.

    ``structured_content`` mirrors FastMCP's wrap-result convention (a
    primitive/collection payload is nested under ``{"result": ...}``) so the
    client still deserializes ``result.data`` to the bare shape, matching the
    tool's data-shaped return annotation. The annotation drives the advertised
    output schema; the ``ToolResult`` is the runtime payload — hence the typed
    bridge below (the function is declared to return the data type ``_T`` while
    actually returning a ``ToolResult`` FastMCP unwraps to that same shape).

    ``content`` is the bare ``data`` value: FastMCP's ``ToolResult.content``
    accepts ``Any`` serializable value and converts it to a JSON ``TextContent``
    block, which is the documented path for non-content-block payloads (it is
    not the ``# type: ignore`` target — that is solely the ``-> _T`` bridge).

    Object payloads opt into a matching freshness field by providing the reserved
    ``index_stale`` key; it is filled from the same observation as response metadata.

    ``force_result_wrap``: pass ``True`` for union-return tools (e.g.
    ``list | dict``) whose output schema requires the ``{"result": ...}``
    envelope for every branch, overriding the default dict-passthrough.
    """
    index_stale = (
        (not drained_on_request)
        or (vault.index.write_generation() != gen_before)
        or (not vault.index.is_drained())
    )
    # A reserved payload key opts new object-shaped tools into the same observation.
    if isinstance(data, dict) and "index_stale" in data:
        data["index_stale"] = index_stale
    structured = (
        {"result": data}
        if force_result_wrap
        else (data if isinstance(data, dict) else {"result": data})
    )
    return ToolResult(  # type: ignore[return-value]
        content=data,
        structured_content=structured,
        meta={"index_stale": index_stale},
    )
