"""The OKF capability report as the server serves it (#1432, #3198).

The vault reports what it does itself: read semantics, stamping, and index and
log upkeep. The ``okf_verify`` tool belongs to the server, so the server adds
the ``verify`` entry. ``config://vault``, the ``stats`` tool and the ``stats``
command all take the report from here, so they cannot disagree.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from markdown_vault_core.okf import OkfState
    from markdown_vault_core.vault import Vault
    from markdown_vault_mcp.config import ProjectConfig


def capabilities_payload(
    vault: Vault, config: ProjectConfig, state: OkfState
) -> dict[str, Any]:
    """Return the vault's capability report with the server's ``verify`` entry.

    Args:
        vault: Vault whose capabilities to report.
        config: The server's configuration.
        state: The detection snapshot to report on.

    Returns:
        The report ``config://vault`` carries as ``okf_capabilities``.
    """
    return {**vault.okf_capabilities(state), "verify": _verify_entry(config)}


def stats_payload(vault: Vault, config: ProjectConfig) -> dict[str, Any]:
    """Return the ``okf`` section of ``stats``, with the ``verify`` entry.

    Args:
        vault: Vault to report on.
        config: The server's configuration.

    Returns:
        The section the ``stats`` tool and the ``stats`` command report.
    """
    section = vault.okf_stats_report()
    capabilities = {**section["capabilities"], "verify": _verify_entry(config)}
    return {**section, "capabilities": capabilities}


def _verify_entry(config: ProjectConfig) -> dict[str, Any]:
    """Report whether ``okf_verify`` is listed, and the first veto if it is not."""
    content = config.content
    configured = content.okf_verify != "off"
    if content.okf_mode == "off":
        reason = "okf_mode_off"
    elif not configured:
        reason = "verify_off"
    elif config.read_only:
        reason = "read_only"
    else:
        reason = "active"
    return {
        "configured": configured,
        "effective": reason == "active",
        "reason": reason,
    }
