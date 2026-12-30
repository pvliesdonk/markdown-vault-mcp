"""The ``fetch`` tool: what it downloads, what it saves, and what it refuses.

How a URL is judged and downloaded is tested in ``test_fetch.py``. Here
``fetch_url`` is a stub, but for the one test that shows the tool uses it. The
tool takes no downloader of its own, so the stub replaces the imported name.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, call

import httpx
import pytest
from fastmcp import Client

from markdown_vault_mcp._fetch import FetchResult
from markdown_vault_mcp.conventions import ConventionEntry
from markdown_vault_mcp.exceptions import InvalidRequestError
from markdown_vault_mcp.types import WriteResult
from tests.fixtures.git import make_superproject
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.stub_tools import StubTools

_URL = "https://example.com/source"
_CDN = "https://cdn.example.net/moved"
_NO_LIMIT = 2**63 - 1


@pytest.fixture
def download(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """The download that the tool asks for: a short text, after a redirect."""
    stub = AsyncMock(return_value=FetchResult(b"# Text\n", "text/plain", _CDN))
    monkeypatch.setattr("markdown_vault_mcp._tools.writer.fetch_url", stub)
    return stub


@pytest.mark.small
async def test_a_note_is_downloaded_whole_and_written(
    stub_tools: StubTools, download: AsyncMock
) -> None:
    stub_tools.vault.max_attachment_size_mb = 1.0  # not for a note
    writer = stub_tools.vault.writer
    writer.write.return_value = WriteResult("n/a.md", created=True)
    result = await stub_tools.call("fetch", url=_URL, path="n/a.md")
    assert result.structured_content == {
        "path": "n/a.md",
        "created": True,
        "content_length": 7,
        "content_type": "text/plain",
        "final_url": _CDN,
    }
    assert download.mock_calls == [call(_URL, max_bytes=_NO_LIMIT, timeout_s=30.0)]
    assert writer.mock_calls == [
        call.write("n/a.md", "# Text\n", frontmatter=None, if_match=None)
    ]


@pytest.mark.small
async def test_what_the_client_adds_to_a_note_is_passed_on(
    stub_tools: StubTools, download: AsyncMock
) -> None:
    writer = stub_tools.vault.writer
    writer.write.return_value = WriteResult("a.md", created=False)
    result = await stub_tools.call(
        "fetch",
        url=_URL,
        path="a.md",
        frontmatter={"title": "T"},
        if_match="e",
        timeout_s=2.5,
    )
    assert result.data["created"] is False
    assert download.mock_calls == [call(_URL, max_bytes=_NO_LIMIT, timeout_s=2.5)]
    assert writer.mock_calls == [
        call.write("a.md", "# Text\n", frontmatter={"title": "T"}, if_match="e")
    ]


@pytest.mark.small
async def test_a_byte_order_mark_is_counted_but_not_written(
    stub_tools: StubTools, download: AsyncMock
) -> None:
    download.return_value = FetchResult(b"\xef\xbb\xbf# Text\n", None, _URL)
    writer = stub_tools.vault.writer
    writer.write.return_value = WriteResult("a.md", created=True)
    result = await stub_tools.call("fetch", url=_URL, path="a.md")
    assert result.data["content_length"] == 10
    assert result.data["content_type"] is None
    assert writer.write.call_args.args == ("a.md", "# Text\n")


@pytest.mark.small
@pytest.mark.parametrize(
    ("cap_mb", "limit"),
    [(1.0, 1024 * 1024), (0, _NO_LIMIT), (0.0000005, _NO_LIMIT)],
    ids=["a cap", "no cap", "a cap below one byte"],
)
async def test_an_attachment_is_downloaded_up_to_the_cap_and_saved_as_it_is(
    stub_tools: StubTools, download: AsyncMock, cap_mb: float, limit: int
) -> None:
    raw = b"\xef\xbb\xbf\x89PNG\xff"
    download.return_value = FetchResult(raw, "image/png", _URL)
    vault = stub_tools.vault
    vault.max_attachment_size_mb = cap_mb
    vault.writer.write_attachment.return_value = WriteResult("p.png", created=True)
    result = await stub_tools.call("fetch", url=_URL, path="p.png", if_match="e")
    assert result.structured_content == {
        "path": "p.png",
        "created": True,
        "content_length": len(raw),
        "content_type": "image/png",
        "final_url": _URL,
    }
    assert download.mock_calls == [call(_URL, max_bytes=limit, timeout_s=30.0)]
    assert vault.writer.mock_calls == [
        call.write_attachment("p.png", raw, if_match="e")
    ]


@pytest.mark.small
@pytest.mark.usefixtures("download")
async def test_only_a_note_comes_with_the_conventions_of_its_folder(
    stub_tools: StubTools,
) -> None:
    vault = stub_tools.vault
    vault.conventions.for_path.return_value = [ConventionEntry("n", "n/c.md", "rules")]
    vault.writer.write.return_value = WriteResult("n/a.md", created=True)
    vault.writer.write_attachment.return_value = WriteResult("n/p.png", created=True)
    note = await stub_tools.call("fetch", url=_URL, path="n/a.md")
    picture = await stub_tools.call("fetch", url=_URL, path="n/p.png")
    assert note.data["conventions"] == [
        {"folder": "n", "path": "n/c.md", "content": "rules"}
    ]
    assert "conventions" not in picture.data


@pytest.mark.small
@pytest.mark.parametrize(
    "guarded",
    [
        ("_validate_path", "a.md"),
        ("_validate_attachment_path", "p.png"),
        ("_doc_mgr.refuse_folder_in_submodule", "a.md"),
        ("_doc_mgr.refuse_folder_in_submodule", "p.png"),
    ],
)
@pytest.mark.parametrize(
    ("raised", "told"),
    [
        (InvalidRequestError("not there"), "not there"),
        (OSError("disk"), "request itself was fine"),
    ],
    ids=["a refusal", "a fault"],
)
async def test_a_path_that_does_not_pass_costs_no_download(
    stub_tools: StubTools,
    download: AsyncMock,
    guarded: tuple[str, str],
    raised: Exception,
    told: str,
) -> None:
    guard, path = guarded
    stub_tools.vault.configure_mock(**{f"{guard}.side_effect": raised})
    result = await stub_tools.call("fetch", url=_URL, path=path)
    assert result.is_error
    assert told in result.content[0].text
    download.assert_not_called()


def _status(code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://user:hunter2@example.com/x?sig=SECRET")
    return httpx.HTTPStatusError(
        f"HTTP {code} response from https://example.com/x",
        request=request,
        response=httpx.Response(code),
    )


@pytest.mark.small
@pytest.mark.parametrize(
    ("raised", "outcome"),
    [
        (_status(404), ("HTTP 404, so nothing was saved. Check the URL", logging.INFO)),
        (
            _status(503),
            ("HTTP 503, so nothing was saved. Retry later", logging.WARNING),
        ),
        (_status(429), ("retry later", logging.WARNING)),
        (httpx.ReadTimeout("slow"), ("timed out", logging.WARNING)),
        (httpx.TooManyRedirects("20"), ("redirects too many times", logging.INFO)),
        (ValueError("private address"), ("private address", logging.INFO)),
        (
            ValueError("Download from x exceeded the size cap of 1048576 bytes."),
            ("over the 1,048,576-byte limit", logging.INFO),
        ),
        (
            ValueError("exceeded the size cap of 1048576 bytes. is no host"),
            ("is no host", logging.INFO),
        ),
    ],
    ids=[
        "not found",
        "server error",
        "rate limit",
        "timeout",
        "redirects",
        "refused address",
        "over the cap",
        "a URL that quotes the cap",
    ],
)
async def test_a_failed_download_saves_nothing_and_says_what_to_do(
    stub_tools: StubTools,
    download: AsyncMock,
    caplog: pytest.LogCaptureFixture,
    raised: Exception,
    outcome: tuple[str, int],
) -> None:
    told, level = outcome
    download.side_effect = raised
    stub_tools.vault.max_attachment_size_mb = 1.0
    secret = "https://user:hunter2@example.com/x?sig=SECRET"
    with caplog.at_level(logging.INFO):
        result = await stub_tools.call("fetch", url=secret, path="p.png")
    assert result.is_error
    text = result.content[0].text
    assert told in text
    assert stub_tools.vault.writer.mock_calls == []
    levels = [
        r.levelno for r in caplog.records if r.getMessage().startswith("Error calling")
    ]
    assert levels == [level]
    assert "hunter2" not in text + caplog.text
    assert "SECRET" not in text + caplog.text


@pytest.mark.small
async def test_what_is_not_text_cannot_be_a_note(
    stub_tools: StubTools, download: AsyncMock
) -> None:
    download.return_value = FetchResult(b"\x89PNG\xff", None, _URL)
    result = await stub_tools.call("fetch", url=_URL, path="a.md")
    assert result.is_error
    assert "not valid UTF-8 (content-type: unknown)" in result.content[0].text
    assert stub_tools.vault.writer.mock_calls == []


@pytest.mark.small
async def test_the_download_is_the_guarded_one(stub_tools: StubTools) -> None:
    """Not a stub: an address needs no lookup, so nothing goes on the network."""
    result = await stub_tools.call("fetch", url="http://100.64.0.1/x", path="a.md")
    assert result.is_error
    assert "private" in result.content[0].text
    assert stub_tools.vault.writer.mock_calls == []


@pytest.mark.medium  # The server builds a vault of files, with its writer thread.
async def test_a_download_reaches_the_disk_but_not_a_submodule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, download: AsyncMock
) -> None:
    source = make_superproject(tmp_path)
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(source))
    before = {p: p.read_bytes() for p in (source / "sub").rglob("*") if p.is_file()}
    async with Client(make_server()) as client:

        async def fetch(path: str, **more: Any) -> Any:
            arguments = {"url": _URL, "path": path, **more}
            return await client.call_tool("fetch", arguments, raise_on_error=False)

        for path, told in {
            "sub/new.md": "inside the submodule or nested repository 'sub'",
            "sub/new.png": "inside the submodule or nested repository 'sub'",
            "../a.md": "has a '..' segment",
            "../a.png": "has a '..' segment",
            "new.exe": "not in the attachment allowlist",
        }.items():
            refused = await fetch(path)
            assert refused.is_error, path
            assert told in refused.content[0].text, path
        download.assert_not_called()

        for path in ("subway/new.png", "subway/new.md"):
            assert not (await fetch(path)).is_error
            assert (source / path).read_bytes() == b"# Text\n"
        assert not (await fetch("titled.md", frontmatter={"title": "T"})).is_error
    titled = (source / "titled.md").read_text(encoding="utf-8")
    assert titled.startswith("---\ntitle: T\n---\n")
    assert "# Text" in titled
    after = {p: p.read_bytes() for p in (source / "sub").rglob("*") if p.is_file()}
    assert after == before
