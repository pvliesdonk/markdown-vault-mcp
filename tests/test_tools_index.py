"""The index tools: what each asks of the vault and answers.

What a pass over the files does is tested in ``test_managers_index.py`` and
``test_empty_vault_root.py``, the status in ``test_facet_index.py``, and how a
slow call becomes a job in ``test_job_tools.py``.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
from typing import TYPE_CHECKING, Any
from unittest.mock import call

import pytest
from fastmcp import Client

from markdown_vault_core.exceptions import EmbeddingsNotConfiguredError
from markdown_vault_core.facets.index import IndexFacet
from markdown_vault_core.types import IndexStats, ReindexResult
from tests.conftest import wait_for_mcp_writer_drain
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.stub_tools import StubTools


def _done(outcome: Any) -> Future[Any]:
    """The future of work that ended with *outcome*, a result or an exception."""
    future: Future[Any] = Future()
    if isinstance(outcome, Exception):
        future.set_exception(outcome)
    else:
        future.set_result(outcome)
    return future


@pytest.mark.small
@pytest.mark.parametrize(
    ("called", "work", "asked", "told"),
    [
        (
            ("reindex", {}),
            ReindexResult(added=1, modified=2, deleted=3, unchanged=4, skipped=5),
            call.reindex_async(),
            {
                "status": "completed",
                "added": 1,
                "modified": 2,
                "deleted": 3,
                "unchanged": 4,
                "skipped": 5,
                "full_rebuild": False,
            },
        ),
        (
            ("reindex", {"force": True}),
            IndexStats(documents_indexed=6, chunks_indexed=9, skipped=5),
            call.build_index_async(force=True),
            {
                "status": "completed",
                "added": 6,
                "modified": 0,
                "deleted": 0,
                "unchanged": 0,
                "skipped": 5,
                "full_rebuild": True,
            },
        ),
        (
            ("build_embeddings", {}),
            7,
            call.build_embeddings_async(force=False),
            {"status": "completed", "chunks_embedded": 7},
        ),
        (
            ("build_embeddings", {"force": True}),
            7,
            call.build_embeddings_async(force=True),
            {"status": "completed", "chunks_embedded": 7},
        ),
    ],
    ids=["reindex", "rebuild", "embed", "embed again"],
)
async def test_work_that_ends_in_time_is_answered_with_its_counts(
    stub_tools: StubTools,
    called: tuple[str, dict[str, Any]],
    work: Any,
    asked: Any,
    told: dict[str, Any],
) -> None:
    index = stub_tools.vault.index
    for method in ("reindex_async", "build_index_async", "build_embeddings_async"):
        getattr(index, method).return_value = _done(work)
    tool, arguments = called
    assert (await stub_tools.call(tool, **arguments)).structured_content == told
    assert index.mock_calls == [call.is_queryable(), asked]


@pytest.mark.small
@pytest.mark.parametrize("tool", ["embeddings_status", "get_index_status"])
async def test_a_status_is_passed_on_as_it_is(stub_tools: StubTools, tool: str) -> None:
    status = {"provider": None, "skipped_files": [{"path": "a.md"}]}
    getattr(stub_tools.vault.index, tool).return_value = status
    assert (await stub_tools.call(tool)).structured_content == status


@pytest.mark.small
async def test_an_empty_vault_folder_is_no_completed_reindex(
    stub_tools: StubTools,
) -> None:
    """The volume is not mounted, which the caller cannot repair (#1791)."""
    nothing = ReindexResult(0, 0, 0, 0, vault_root_empty=True)
    stub_tools.vault.index.reindex_async.return_value = _done(nothing)
    result = await stub_tools.call("reindex")
    assert result.is_error
    text = result.content[0].text
    assert text.startswith("The vault folder is empty")
    assert "tell the user" in text


@pytest.mark.small
async def test_what_the_vault_refuses_is_told_to_the_client(
    stub_tools: StubTools,
) -> None:
    """The refusal comes with the call, not later in the status (#1033)."""
    refusal = EmbeddingsNotConfiguredError("no provider")
    stub_tools.vault.index.build_embeddings_async.return_value = _done(refusal)
    result = await stub_tools.call("build_embeddings")
    assert result.is_error
    assert [block.text for block in result.content] == ["no provider"]


@pytest.mark.medium  # The server builds a vault of files, with its writer thread.
async def test_the_tools_keep_the_index_of_a_vault_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "a.md").write_text("# A\n")
    (vault / "bad.md").write_text("---\ntitle: [unclosed\n---\n")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault))
    async with Client(make_server()) as client:

        async def ask(tool: str, **arguments: Any) -> dict[str, Any]:
            return (await client.call_tool(tool, arguments)).structured_content

        await wait_for_mcp_writer_drain(client)
        (vault / "b.md").write_text("# B\n")
        changed = await ask("reindex")
        assert (changed["added"], changed["unchanged"]) == (1, 1)
        rebuilt = await ask("reindex", force=True)
        assert (rebuilt["added"], rebuilt["skipped"]) == (2, 1)

        status = await ask("get_index_status")
        assert status["documents_indexed"] == 2
        assert [
            (skipped["path"], skipped["category"])
            for skipped in status["skipped_files"]
        ] == [("bad.md", "parse_error")]
        assert (await ask("embeddings_status"))["provider"] is None

        vault.rename(tmp_path / "away")
        vault.mkdir()
        refused = await client.call_tool("reindex", raise_on_error=False)
        assert refused.is_error
        assert "vault folder is empty" in refused.content[0].text


@pytest.mark.medium
async def test_a_slow_reindex_promotes_to_a_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A client without tasks gets a job to poll once the deadline has passed."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_JOBS_SOFT_DEADLINE_S", "0.15")
    running: Future[ReindexResult] = Future()
    monkeypatch.setattr(IndexFacet, "reindex_async", lambda _self: running)
    # Legacy mode cannot negotiate tasks. A call that is not promoted waits for
    # the work, which ends only below.
    async with asyncio.timeout(10), Client(make_server(), mode="legacy") as client:

        async def ask(tool: str, **arguments: Any) -> dict[str, Any]:
            return (await client.call_tool(tool, arguments)).structured_content

        job = await ask("reindex")
        assert (job["status"], job["poll_with"]) == ("working", "get_job_result")
        running.set_result(ReindexResult(added=1, modified=0, deleted=0, unchanged=0))
        polled = job
        while polled["status"] == "working":
            await asyncio.sleep(0.01)
            polled = await ask("get_job_result", job_id=job["job_id"])
    assert polled["status"] == "completed"
    assert polled["result"]["added"] == 1
