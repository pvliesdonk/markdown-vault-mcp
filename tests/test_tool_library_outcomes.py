"""Library signals reach the model as the outcome the design maps them to (#1608).

That every tool applies the mapping is in ``test_tool_outcomes.py``.
"""

from __future__ import annotations

import logging

import pytest
from fastmcp.exceptions import ToolError

from markdown_vault_core.exceptions import (
    ConcurrentModificationError,
    DocumentExistsError,
    DocumentNotFoundError,
    DocumentUnreadableError,
    EditConflictError,
    EmbeddingsNotConfiguredError,
    EmbeddingsNotPublishedError,
    EmbeddingsRebuildFailedError,
    IndexUnavailableError,
    InvalidRequestError,
    ReadOnlyError,
    StoreCorruptError,
    StoreIncompatibleError,
    StoreUnavailableError,
    SubmodulePathError,
    VaultUnavailableError,
)
from markdown_vault_mcp._tool_boundary import tool_boundary
from markdown_vault_mcp._tools._outcomes import (
    library_outcomes,
    maps_library_outcomes,
    outcome_error,
)

pytestmark = pytest.mark.small


@pytest.mark.parametrize(
    "exc",
    [
        InvalidRequestError("bad path"),
        DocumentNotFoundError("no note"),
        EmbeddingsNotConfiguredError("off"),
        EditConflictError("old_text not found"),
        DocumentExistsError("taken"),
        ReadOnlyError("read-only"),
        SubmodulePathError.inside("path", "sub/a.md", "sub"),
    ],
    ids=lambda e: type(e).__name__,
)
def test_change_the_request_keeps_the_message_at_info(exc: Exception) -> None:
    err = outcome_error(exc)
    assert err is not None
    assert err.log_level == logging.INFO
    assert str(err) == str(exc)


def test_stale_etag_says_refresh_then_retry() -> None:
    err = outcome_error(ConcurrentModificationError("a.md", "e1", "e2"))
    assert err is not None
    assert err.log_level == logging.INFO
    assert "'a.md' changed since etag 'e1'" in str(err)
    assert "fails again" in str(err)
    assert "if_match" in str(err)


@pytest.mark.parametrize(
    ("exc", "said"),
    [
        (IndexUnavailableError("x", reason="busy"), "index is busy"),
        (IndexUnavailableError("x", reason="timeout"), "still building"),
        # A forced rebuild that kept the store is not a quiet success (#1505).
        (EmbeddingsNotPublishedError(failed_batches=2), "were kept"),
        # An outage of the provider is not a fault of the server (#1946).
        (EmbeddingsRebuildFailedError(), "search by keyword"),
    ],
    ids=["busy", "timeout", "not-published", "rebuild-failed"],
)
def test_what_heals_itself_says_to_retry_at_warning(exc: Exception, said: str) -> None:
    err = outcome_error(exc)
    assert err is not None
    assert err.log_level == logging.WARNING
    assert said in str(err)
    assert "the request was fine" in str(err)
    assert "Retry" in str(err)


def test_an_unavailable_vault_keeps_its_message_at_warning() -> None:
    err = outcome_error(VaultUnavailableError("The vault folder is empty."))
    assert err is not None
    assert err.log_level == logging.WARNING
    assert str(err) == "The vault folder is empty."


@pytest.mark.parametrize(
    "exc",
    [
        IndexUnavailableError("x", reason="broken"),
        IndexUnavailableError("x", reason="never_built"),
        DocumentUnreadableError("a.md", "bad bytes"),
        # A streamed vector read that fails needs an operator (#1377).
        StoreUnavailableError("x", backend="sqlite", location="v"),
        StoreCorruptError("x", backend="sqlite", location="v"),
        StoreIncompatibleError("x", backend="sqlite", location="v"),
        # Some of the signals above are of these types too.
        ValueError("internal"),
        RuntimeError("bug"),
    ],
    ids=lambda e: type(e).__name__ + getattr(e, "reason", ""),
)
def test_server_failures_are_left_to_the_boundary(exc: Exception) -> None:
    assert outcome_error(exc) is None


async def test_an_asynchronous_tool_is_mapped() -> None:
    @library_outcomes
    async def tool(exc: Exception | None) -> str:
        if exc:
            raise exc
        return "answer"

    assert await tool(None) == "answer"
    with pytest.raises(ToolError, match="bad path") as refused:
        await tool(InvalidRequestError("bad path"))
    assert refused.value.__suppress_context__
    fault = RuntimeError("bug")
    with pytest.raises(RuntimeError) as failed:
        await tool(fault)
    assert failed.value is fault


def test_a_synchronous_tool_is_mapped() -> None:
    @library_outcomes
    def tool(exc: Exception | None) -> str:
        if exc:
            raise exc
        return "answer"

    assert tool(None) == "answer"
    with pytest.raises(ToolError, match="bad path") as refused:
        tool(InvalidRequestError("bad path"))
    assert refused.value.__suppress_context__
    fault = RuntimeError("bug")
    with pytest.raises(RuntimeError) as failed:
        tool(fault)
    assert failed.value is fault


def test_the_mapping_counts_only_below_the_boundary() -> None:
    """Above it, the boundary has turned every signal into a fault already."""

    async def tool() -> None: ...

    assert maps_library_outcomes(tool_boundary(library_outcomes(tool)))
    assert not maps_library_outcomes(library_outcomes(tool_boundary(tool)))
    assert not maps_library_outcomes(library_outcomes(tool))
    assert not maps_library_outcomes(tool_boundary(tool))
