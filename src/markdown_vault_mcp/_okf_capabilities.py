"""The configured-versus-effective report of each OKF capability (#1432).

One pure function builds the report from the operator's grants, the vault's
read-only flag and one :class:`~markdown_vault_mcp.okf.OkfState` snapshot.
``config://vault``, the ``stats`` tool and the CLI all carry its output, so
they cannot disagree about what is in effect.

Each capability entry carries ``configured``, ``effective`` and a ``reason``
from a closed set. The reason names the first thing that keeps the
capability off, checked outermost first: ``okf_mode_off`` (the operator's
veto), then the capability's own setting (``not_granted`` / ``verify_off``),
then ``read_only``, then, for index upkeep, ``no_designation``. An effective
capability reports ``active``.

The declaration never appears in a capability's reason: an operator grant
keeps the server's own OKF actions on whatever the root ``index.md`` says
(#2487), and a vault-side declaration "buys advice, never authority" (OKF
north star). Read semantics are reported apart, as ``read_semantics``,
because they never depend on the switches.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from markdown_vault_mcp.okf import OkfState

ACTIVE = "active"
NOT_GRANTED = "not_granted"
OKF_MODE_OFF = "okf_mode_off"
READ_ONLY = "read_only"
NO_DESIGNATION = "no_designation"
VERIFY_OFF = "verify_off"


@dataclass(frozen=True)
class OkfCapabilityGrants:
    """The operator settings the capability report is built from.

    Attributes:
        stamp: ``OKF_WRITE``, the provenance-stamping grant.
        maintain_index: ``OKF_MAINTAIN_INDEX``, the listing-upkeep grant.
        maintain_log: ``OKF_MAINTAIN_LOG``, the ``log.md`` upkeep grant.
        generated_indexes: ``OKF_GENERATED_INDEXES``, the designated
            folder patterns.
        verify: ``OKF_VERIFY`` (``elicit`` / ``trust-auth`` / ``off``).
        read_only: Whether the vault refuses writes.
    """

    stamp: bool
    maintain_index: bool
    maintain_log: bool
    generated_indexes: tuple[str, ...]
    verify: str
    read_only: bool


def capability_report(grants: OkfCapabilityGrants, state: OkfState) -> dict[str, Any]:
    """Report each OKF capability's configured and effective state.

    Args:
        grants: The operator's OKF settings and the read-only flag.
        state: One detection snapshot, so every entry reads the same probe.

    Returns:
        A JSON-ready mapping with ``read_semantics``, ``stamp``,
        ``maintain_index`` (plus its ``generated_indexes`` patterns),
        ``maintain_log`` and ``verify``.
    """
    mode_off = state.mode == "off"
    return {
        "read_semantics": _read_semantics(state),
        "stamp": _grant(grants.stamp, mode_off, grants.read_only),
        "maintain_index": {
            **_grant(
                grants.maintain_index,
                mode_off,
                grants.read_only,
                designated=bool(grants.generated_indexes),
            ),
            "generated_indexes": list(grants.generated_indexes),
        },
        "maintain_log": _grant(grants.maintain_log, mode_off, grants.read_only),
        "verify": _entry(
            grants.verify != "off",
            (
                (mode_off, OKF_MODE_OFF),
                (grants.verify == "off", VERIFY_OFF),
                (grants.read_only, READ_ONLY),
            ),
        ),
    }


def _grant(
    granted: bool, mode_off: bool, read_only: bool, *, designated: bool = True
) -> dict[str, Any]:
    """Build one grant's entry: mode veto, grant, read-only, designation."""
    return _entry(
        granted,
        (
            (mode_off, OKF_MODE_OFF),
            (not granted, NOT_GRANTED),
            (read_only, READ_ONLY),
            (not designated, NO_DESIGNATION),
        ),
    )


def _entry(configured: bool, vetoes: tuple[tuple[bool, str], ...]) -> dict[str, Any]:
    """Build an entry whose reason is the first veto that applies."""
    reason = next((name for applies, name in vetoes if applies), ACTIVE)
    return {"configured": configured, "effective": reason == ACTIVE, "reason": reason}


def _read_semantics(state: OkfState) -> dict[str, Any]:
    """Report whether OKF read semantics apply, and why.

    ``declared`` covers a declaration latched earlier in the run and since
    removed: read semantics stay on until a restart (#2487).
    """
    if state.mode == "off":
        reason = OKF_MODE_OFF
    elif state.mode == "on":
        reason = "okf_mode_on"
    else:
        reason = "declared" if state.active else "not_declared"
    return {"active": state.active, "reason": reason}
