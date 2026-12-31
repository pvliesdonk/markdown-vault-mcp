"""Server middleware that records each tool call's writes as one change."""

from __future__ import annotations

import logging
from contextlib import nullcontext
from typing import TYPE_CHECKING

from fastmcp.server.middleware import Middleware

if TYPE_CHECKING:
    from contextlib import AbstractContextManager

    import mcp.types as mt
    from fastmcp.server.middleware import CallNext, MiddlewareContext
    from fastmcp.tools.base import ToolResult

logger = logging.getLogger(__name__)


class CommitScopeMiddleware(Middleware):
    """Run every tool call inside a group of writes named after the tool.

    The vault records the group in the background once the call returns, so the
    tool does not wait for it, and records it on the failure path too: a tool
    that raises after writing still commits what it wrote. A tool that writes
    nothing leaves nothing to record
    (:meth:`~markdown_vault_core.vault.Vault.group_writes`).
    """

    async def on_call_tool(
        self,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: CallNext[mt.CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        """Run *call_next* with its writes grouped.

        Args:
            context: The in-flight tool call.
            call_next: The rest of the middleware chain.

        Returns:
            Whatever the tool returned, unchanged.
        """
        with self._group(context):
            return await call_next(context)

    @staticmethod
    def _group(
        context: MiddlewareContext[mt.CallToolRequestParams],
    ) -> AbstractContextManager[None]:
        """Return the call's group, or an empty one when there is no vault."""
        fastmcp_context = context.fastmcp_context
        if fastmcp_context is None:
            return nullcontext()
        tool = context.message.name
        try:
            from markdown_vault_mcp.domain import get_vault

            return get_vault(fastmcp_context).group_writes(tool)
        except Exception:
            # Deliberately broad, and deliberately swallowed: an exception
            # escaping here would refuse the call over commit bookkeeping. The
            # known cases are a missing lifespan (RuntimeError) and a vault
            # that was never built (ConfigurationError), and the tool itself
            # reports those better. Without the group, each write commits on
            # its own.
            logger.warning("write_grouping_skipped tool=%s", tool, exc_info=True)
            return nullcontext()
