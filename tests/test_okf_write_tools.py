"""The MCP tools that record who wrote or reviewed a note (#964, design §6).

``write`` and ``fetch`` stamp the caller, and ``okf_verify`` records a review
under each of its ``OKF_VERIFY`` modes. Which tools a mode shows is in
``test_tool_visibility.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult
from fastmcp.exceptions import ToolError
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.shared.exceptions import MCPError

import markdown_vault_mcp._tools.writer as writer_mod
from markdown_vault_core import (
    ConcurrentModificationError,
    NoteContent,
    OkfReviewResult,
)
from markdown_vault_core._okf_write import package_version, tool_actor
from markdown_vault_core.hashing import compute_etag
from markdown_vault_core.scanner import parse_frontmatter
from markdown_vault_mcp._auth import build_bearer_auth
from markdown_vault_mcp._fetch import FetchResult
from markdown_vault_mcp.config_sections.server import ServerConfig
from tests.conftest import _parse_tool_data, wait_for_mcp_writer_drain
from tests.fixtures.okf import (
    KEPT_VERIFIED,
    ROOT_INDEX,
    VERIFIED_NOTE,
    assert_recent_utc_stamp,
)
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from tests.fixtures.stub_tools import StubTools

_NOTE = "guides/playbook.md"
_TOOL_ACTOR = tool_actor(package_version())


@pytest.fixture
def enforced_env(
    _clear_env: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Env for a writable, OKF-declared vault with the enforced-write layer on."""
    vault = tmp_path / "vault"
    (vault / "guides").mkdir(parents=True)
    (vault / "index.md").write_text(ROOT_INDEX, encoding="utf-8")
    # A concept, so a write that is not exempt from the stamp would get one.
    (vault / _NOTE).write_text(
        "---\ntype: Playbook\ntitle: Playbook\n---\n# Playbook\n", encoding="utf-8"
    )
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_WRITE", "true")
    return vault


@pytest.fixture
def trust_auth_env(enforced_env: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Enforced-write vault with okf_verify pinned to the no-confirmation mode."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_VERIFY", "trust-auth")
    return enforced_env


@pytest.fixture
def signed_in(monkeypatch: pytest.MonkeyPatch) -> str:
    """Give the caller a human identity; return its subject."""
    subject = "user:peter"
    monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: subject)
    monkeypatch.setattr(
        "markdown_vault_mcp._subject.get_claims", lambda: {"sub": subject}
    )
    return subject


@pytest.fixture
async def service_token(enforced_env: Path) -> AsyncIterator[None]:
    """Bind a real static verifier's result for a mapped subject label."""
    tokens_file = enforced_env.parent / "tokens.toml"
    tokens_file.write_text(
        '[tokens]\n"test-only-1463" = "user:peter"\n', encoding="utf-8"
    )
    verifier = build_bearer_auth(ServerConfig(bearer_tokens_file=tokens_file))
    assert verifier is not None
    token = await verifier.verify_token("test-only-1463")
    assert token is not None
    marker = auth_context_var.set(AuthenticatedUser(token))
    try:
        yield
    finally:
        auth_context_var.reset(marker)


async def _call(tool: str, arguments: dict[str, Any], **client: Any) -> Any:
    """Call *tool* on a fresh server and wait until its write is indexed."""
    async with Client(make_server(), **client) as mcp:
        await wait_for_mcp_writer_drain(mcp)
        try:
            return _parse_tool_data(await mcp.call_tool(tool, arguments))
        finally:
            await wait_for_mcp_writer_drain(mcp)


def _meta(path: Path) -> dict[str, Any]:
    return dict(parse_frontmatter(path.read_text(encoding="utf-8")).metadata)


async def _accept_review(*_: Any) -> bool:
    """Elicitation handler that affirmatively confirms the review."""
    return True


async def _accept_negative(*_: Any) -> bool:
    """Elicitation handler that accepts the form but answers 'no'."""
    return False


async def _decline_review(*_: Any) -> ElicitResult:
    """Elicitation handler that declines the elicitation outright."""
    return ElicitResult(action="decline")


@pytest.mark.medium
class TestWriteToolThreadsActor:
    async def test_write_stamps_tool_actor_and_keeps_verified(
        self, enforced_env: Path
    ) -> None:
        # No auth configured → get_subject() is "local" → tool actor, not human.
        note = enforced_env / "note.md"
        note.write_text(VERIFIED_NOTE, encoding="utf-8")
        await _call(
            "write",
            {
                "path": "note.md",
                "content": "---\ntype: Playbook\n---\n# New\n",
                "if_match": compute_etag(VERIFIED_NOTE.encode()),
            },
        )
        meta = _meta(note)
        assert meta["verified"] == KEPT_VERIFIED
        assert meta["generated"]["by"] == _TOOL_ACTOR
        assert_recent_utc_stamp(meta["generated"]["at"])

    async def test_write_stamps_human_actor_when_authed(
        self, enforced_env: Path, signed_in: str
    ) -> None:
        await _call(
            "write", {"path": "note.md", "content": "---\ntype: Note\n---\n# N\n"}
        )
        assert _meta(enforced_env / "note.md")["generated"]["by"] == (
            f"human:{signed_in}"
        )

    async def test_fetch_stamps_human_actor_when_authed(
        self, enforced_env: Path, signed_in: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The download is incidental: only the author of the write is under
        # test, so fetch_url (a black-box library boundary, #1028) is stubbed.
        monkeypatch.setattr(
            writer_mod,
            "fetch_url",
            AsyncMock(
                return_value=FetchResult(
                    body=b"---\ntype: Report\n---\n# Fetched\n\nBody.\n",
                    content_type="text/plain",
                    final_url="https://example.com/report.md",
                )
            ),
        )
        await _call(
            "fetch", {"url": "https://example.com/report.md", "path": "report.md"}
        )
        assert _meta(enforced_env / "report.md")["generated"]["by"] == (
            f"human:{signed_in}"
        )


@pytest.mark.medium
class TestOkfVerifyTrustAuth:
    """okf_verify under ``OKF_VERIFY=trust-auth`` — attribute to the auth subject."""

    async def test_refuses_without_auth(self, trust_auth_env: Path) -> None:
        before = (trust_auth_env / _NOTE).read_bytes()
        with pytest.raises(ToolError, match="no human identity"):
            await _call("okf_verify", {"path": _NOTE})
        assert (trust_auth_env / _NOTE).read_bytes() == before

    async def test_records_the_signed_in_reviewer(
        self, trust_auth_env: Path, signed_in: str
    ) -> None:
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "okf_verify", {"path": "./guides//playbook.md"}
            )
            await wait_for_mcp_writer_drain(client)
            read = await client.call_tool("read", {"path": _NOTE})
        # The payload names the note by its canonical path.
        assert _parse_tool_data(result) == {
            "path": _NOTE,
            "verifier": f"human:{signed_in}",
            "verified_count": 1,
        }
        meta = _meta(trust_auth_env / _NOTE)
        (entry,) = meta["verified"]
        assert entry["by"] == f"human:{signed_in}"
        assert_recent_utc_stamp(entry["at"])
        # Verifying is not generating (OKF 0.3 §5.2): no stamp on its write.
        assert "generated" not in meta
        annotation = _parse_tool_data(read)["okf"]
        assert annotation["trust_tier"] == "human-reviewed"
        assert annotation["review"]["state"] == "recorded"

    async def test_counts_a_bare_mapping_as_one(
        self, trust_auth_env: Path, signed_in: str
    ) -> None:
        # verified_count is the list length after the append; a bare-mapping
        # verified is one entry, not zero (#1357).
        (trust_auth_env / _NOTE).write_text(
            "---\nverified:\n  by: human:alice\n  at: 2026-01-01\n---\n# P\n",
            encoding="utf-8",
        )
        payload = await _call("okf_verify", {"path": _NOTE})
        assert payload["verifier"] == f"human:{signed_in}"
        assert payload["verified_count"] == 2

    @pytest.mark.usefixtures("trust_auth_env", "signed_in")
    async def test_missing_note_raises(self) -> None:
        with pytest.raises(ToolError, match="Document not found"):
            await _call("okf_verify", {"path": "nope.md"})


@pytest.mark.small
class TestOkfVerifyAnswers:
    """What okf_verify makes of the library's answer."""

    @pytest.fixture
    def tools(self, stub_tools: StubTools) -> StubTools:
        """The tools over a vault with one note, with no question to the user."""
        stub_tools.configure(okf_verify="trust-auth")
        stub_tools.vault.reader.read.return_value = NoteContent(
            path=_NOTE,
            title="Playbook",
            folder="guides",
            content="# Playbook\n",
            frontmatter={},
            modified_at=0.0,
            etag="as-read",
        )
        return stub_tools

    async def test_the_review_is_of_the_text_the_tool_read(
        self, tools: StubTools, signed_in: str
    ) -> None:
        record = tools.vault.writer.okf_record_review
        record.return_value = OkfReviewResult(
            path=_NOTE, verifier="human:someone", verified_count=3
        )
        result = await tools.call("okf_verify", path=_NOTE)
        assert _parse_tool_data(result) == {
            "path": _NOTE,
            "verifier": "human:someone",
            "verified_count": 3,
        }
        record.assert_called_once_with(_NOTE, etag="as-read", reviewer=signed_in)

    @pytest.mark.usefixtures("signed_in")
    async def test_a_note_changed_meanwhile_says_what_to_call_next(
        self, tools: StubTools
    ) -> None:
        tools.vault.writer.okf_record_review.side_effect = ConcurrentModificationError(
            _NOTE, expected="as-read", actual="changed"
        )
        result = await tools.call("okf_verify", path=_NOTE)
        assert result.is_error
        assert "Call okf_verify again" in result.content[0].text


@pytest.mark.medium
class TestOkfVerifyElicit:
    """okf_verify under the default ``OKF_VERIFY=elicit`` — human elicitation gate."""

    @pytest.mark.usefixtures("enforced_env")
    async def test_legacy_connection_uses_server_initiated_elicitation(self) -> None:
        """Handshake-era clients retain server-initiated confirmation."""
        # With no auth the elicitation, not the token, proves a human is
        # present, so the entry is attributed to the local sentinel.
        payload = await _call(
            "okf_verify",
            {"path": _NOTE},
            mode="legacy",
            elicitation_handler=_accept_review,
        )
        assert payload["verifier"] == "human:local"

    @pytest.mark.parametrize(
        ("handler", "message"),
        [
            (_decline_review, "not confirmed"),
            (_accept_negative, "not confirmed"),
            (None, "supports elicitation"),
        ],
        ids=["declined", "answered-no", "cannot-ask"],
    )
    async def test_legacy_connection_writes_nothing_unconfirmed(
        self, enforced_env: Path, handler: Any, message: str
    ) -> None:
        with pytest.raises(ToolError, match=message):
            await _call(
                "okf_verify",
                {"path": _NOTE},
                mode="legacy",
                elicitation_handler=handler,
            )
        assert "verified" not in _meta(enforced_env / _NOTE)

    async def test_writes_on_affirmative_elicitation(
        self, enforced_env: Path, signed_in: str
    ) -> None:
        payload = await _call(
            "okf_verify", {"path": _NOTE}, elicitation_handler=_accept_review
        )
        assert payload["verifier"] == f"human:{signed_in}"
        assert payload["verified_count"] == 1
        (entry,) = _meta(enforced_env / _NOTE)["verified"]
        assert entry["by"] == f"human:{signed_in}"
        assert_recent_utc_stamp(entry["at"])

    async def test_no_auth_stamps_local_after_confirmation(
        self, enforced_env: Path
    ) -> None:
        payload = await _call(
            "okf_verify", {"path": _NOTE}, elicitation_handler=_accept_review
        )
        assert payload["verifier"] == "human:local"
        (entry,) = _meta(enforced_env / _NOTE)["verified"]
        assert entry["by"] == "human:local"

    @pytest.mark.usefixtures("signed_in")
    async def test_declined_elicitation_writes_nothing(
        self, enforced_env: Path
    ) -> None:
        with pytest.raises(ToolError, match="not confirmed"):
            await _call(
                "okf_verify", {"path": _NOTE}, elicitation_handler=_decline_review
            )
        assert "verified" not in _meta(enforced_env / _NOTE)

    @pytest.mark.usefixtures("signed_in")
    async def test_negative_reply_writes_nothing(self, enforced_env: Path) -> None:
        # Accepting the form but answering 'no' is not an affirmation.
        with pytest.raises(ToolError, match="not confirmed"):
            await _call(
                "okf_verify", {"path": _NOTE}, elicitation_handler=_accept_negative
            )
        assert "verified" not in _meta(enforced_env / _NOTE)

    @pytest.mark.usefixtures("signed_in")
    async def test_unsupported_client_fails_closed(self, enforced_env: Path) -> None:
        # A client with no handler cannot answer the input request. fastmcp's
        # server refuses to send it from 4.2.12 on; before, the client refused
        # it. Each has its own text (#3203).
        refusal = (
            r"^Elicitation not supported$"
            r"|input the client did not declare support for: elicitation$"
        )
        with pytest.raises(MCPError, match=refusal):
            await _call("okf_verify", {"path": _NOTE})
        assert "verified" not in _meta(enforced_env / _NOTE)


@pytest.mark.medium
@pytest.mark.usefixtures("service_token")
class TestServiceTokenOkf:
    """A service credential is not a person, whatever its label says."""

    async def test_write_uses_tool_provenance(self, enforced_env: Path) -> None:
        await _call(
            "write", {"path": "service.md", "content": "---\ntype: Note\n---\n# S\n"}
        )
        assert _meta(enforced_env / "service.md")["generated"]["by"] == _TOOL_ACTOR

    async def test_trust_auth_refuses_without_changing_note(
        self, trust_auth_env: Path
    ) -> None:
        before = (trust_auth_env / _NOTE).read_bytes()
        with pytest.raises(ToolError, match="no human identity"):
            await _call("okf_verify", {"path": _NOTE})
        assert (trust_auth_env / _NOTE).read_bytes() == before

    async def test_elicit_attributes_confirmed_review_to_local_human(
        self, enforced_env: Path
    ) -> None:
        payload = await _call(
            "okf_verify", {"path": _NOTE}, elicitation_handler=_accept_review
        )
        assert payload["verifier"] == "human:local"
        (entry,) = _meta(enforced_env / _NOTE)["verified"]
        assert entry["by"] == "human:local"
