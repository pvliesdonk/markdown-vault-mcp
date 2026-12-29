"""Output stays machine-readable without emitting terminal controls."""

from __future__ import annotations

import json
import subprocess
import sys
import unicodedata
from typing import Any, Literal
from unittest.mock import patch

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from markdown_vault_mcp._cli_output import render_reply, terminal_text
from markdown_vault_mcp._cli_remote import RemoteReply
from markdown_vault_mcp._read_payloads import ReadPayloadError
from tests.fixtures.hypothesis_budget import examples


@pytest.mark.small
class TestAgentOutput:
    """One header line, then one JSON record a line."""

    def test_agent_header_and_unicode_records(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        data = [
            {"path": "文\x1b[31m\n\u202e.md", "score": 1.0, "search_type": "semantic"},
            {"path": "b.md", "score": 0.5, "search_type": "keyword"},
        ]
        meta = {"requested_mode": "auto", "index_stale": True}
        render_reply("search", RemoteReply(data, meta), "agent")
        output = capsys.readouterr()
        header, *records = output.out.splitlines()
        assert header == (
            "OK search count=2 requested_mode=auto actual_mode=keyword,semantic"
            " index_stale=true"
        )
        assert [json.loads(record) for record in records] == data
        assert "文" in records[0]
        assert "\x1b" not in output.out
        assert "\u202e" not in output.out
        # The header says that the index is stale, so no warning does.
        assert output.err == ""

    def test_what_the_server_did_not_say_is_unknown(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # Not a list, so one record; and a mode this version does not know.
        data = {"notes": 3, "search_type": "other"}
        render_reply("stats", RemoteReply(data), "agent")
        header, record = capsys.readouterr().out.splitlines()
        assert header == (
            "OK stats count=1 requested_mode=unknown actual_mode=unknown"
            " index_stale=unknown"
        )
        assert json.loads(record) == data

    def test_a_record_need_not_be_an_object(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        render_reply("folders", RemoteReply(["", "notes"]), "agent")
        header, *records = capsys.readouterr().out.splitlines()
        assert header.startswith("OK folders count=2 ")
        assert records == ['""', '"notes"']

    def test_untrusted_metadata_cannot_add_header_lines(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        meta = {"index_stale": "\nBAD\x1b[31m", "requested_mode": "\nBAD\x1b[31m"}
        render_reply("search", RemoteReply([], meta), "agent")
        output = capsys.readouterr().out
        assert len(output.splitlines()) == 1
        assert "\x1b" not in output
        assert "index_stale=unknown" in output


@pytest.mark.medium  # Hypothesis
@given(st.text(st.integers(0, 0x10FFFF).map(chr)))
@example(value="\ud800\udc00")
@example(value="\U00010000\U0010ffff")
@example(value="\ud800")
@example(value="\udc00")
@example(value="\udc00\ud800")
@example(value=r"\ud800\udc00")
@example(value="文\x7f\x85\U000e0001.md")
@example(value='"\\\r\n\x1b\x85\u202e\u2028\u2029OK search count=99')
@settings(max_examples=examples(100), deadline=None)
def test_agent_record_roundtrip(value: str) -> None:
    """Terminal-safe records preserve decoded JSON keys and nested values."""
    with patch("typer.echo") as echo:
        data = {"path": value, "score": 1.0, "frontmatter": {value: [value]}}
        expected = json.loads(json.dumps(data))
        render_reply("search", RemoteReply([data]), "agent")
    record = echo.call_args_list[-1].args[0]
    assert json.loads(record) == expected
    assert len(record.splitlines()) == 1
    assert "\x1b" not in record


@pytest.mark.medium  # Hypothesis runs a hundred examples.
@given(st.text())
@settings(deadline=None)
def test_no_text_can_control_the_terminal(value: str) -> None:
    escaped = terminal_text(value)
    assert not any(unicodedata.category(char).startswith("C") for char in escaped)
    assert len(escaped.splitlines()) <= 1


@pytest.mark.small
class TestPathReceipts:
    """What the header of a path search says about the search itself."""

    @pytest.mark.parametrize("truncated", [False, True])
    def test_the_header_carries_coverage_and_truncation(
        self, capsys: pytest.CaptureFixture[str], truncated: bool
    ) -> None:
        # The count is of records, and the whole object is one record.
        data = {
            "items": [{"path": "a.md"}, {"path": "b.md"}],
            "coverage": "文 truncated=no\n\x1b[31m\ud800",
            "truncated": truncated,
            "total": 99,
        }
        render_reply("query path", RemoteReply(data), "agent")
        output = capsys.readouterr().out
        header, record = output.splitlines()
        assert header == (
            "OK query path count=1 requested_mode=unknown actual_mode=unknown"
            " index_stale=unknown"
            r' coverage="文 truncated=no\n\u001b[31m\ud800"'
            f" truncated={str(truncated).lower()}"
        )
        assert json.loads(record) == data

    @pytest.mark.parametrize(
        ("command", "receipts"),
        [
            ("query path", {}),
            ("query path", {"coverage": None, "truncated": None}),
            ("query path", {"coverage": ["complete"], "truncated": 0}),
            ("query path", {"coverage": 1, "truncated": "false"}),
            ("query note", {"coverage": "complete", "truncated": False}),
        ],
        ids=["absent", "null", "list-and-int", "int-and-text", "another-command"],
    )
    def test_the_header_leaves_out_what_is_no_receipt(
        self,
        capsys: pytest.CaptureFixture[str],
        command: str,
        receipts: dict[str, Any],
    ) -> None:
        data = {"items": [], "index_stale": False, **receipts}
        render_reply(command, RemoteReply(data), "agent")
        header, record = capsys.readouterr().out.splitlines()
        # The object's own "index_stale" is not the reply's metadata.
        assert header.endswith(" index_stale=unknown")
        assert json.loads(record) == data

    def test_a_list_carries_no_receipts(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        render_reply("query path", RemoteReply(["a.md"]), "agent")
        header, record = capsys.readouterr().out.splitlines()
        assert header.endswith(" index_stale=unknown")
        assert record == '"a.md"'


@pytest.mark.small
class TestJsonAndText:
    """The forms for a script and for a person."""

    def test_json_is_the_payload_with_the_warning_beside_it(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        data = [{"path": "文.md", "score": 1.0, "okf": {"status": "stable"}}]
        render_reply("search", RemoteReply(data, {"index_stale": True}), "json")
        output = capsys.readouterr()
        assert json.loads(output.out) == data
        assert output.err == "WARNING: search index may be stale.\n"

    @pytest.mark.parametrize("meta", [{}, {"index_stale": False}])
    def test_search_text_is_one_note_a_line_with_its_title_below(
        self, capsys: pytest.CaptureFixture[str], meta: dict[str, Any]
    ) -> None:
        hits = [
            {"path": "café\x1b[31m.md", "title": "title\r\nforged", "score": 0.12345},
            {"path": "b.md", "title": None, "score": 1.0},
        ]
        render_reply("search", RemoteReply(hits, meta), "text")
        output = capsys.readouterr()
        assert output.out == (
            "  café\\x1b[31m.md (0.1235)\n    title\\r\\nforged\n  b.md (1.0000)\n"
        )
        assert output.err == ""

    def test_other_text_is_the_payload_on_one_line(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # DEL is a control that JSON itself leaves as it is.
        data = {"notes": 3, "root": "文\x7f\u2028"}
        render_reply("stats", RemoteReply(data), "text")
        output = capsys.readouterr().out
        assert output == '{"notes": 3, "root": "文\\x7f\\u2028"}\n'


_ATTACHMENT = {
    "path": "a\x1b.png",
    "mime_type": "image/png",
    "size_bytes": 14,
    "content_base64": "eA==",
}
_SUMMARY = {key: value for key, value in _ATTACHMENT.items() if key != "content_base64"}


@pytest.mark.small
class TestRead:
    """What ``read`` prints: a note's text, or what an attachment is."""

    def test_text_is_the_note_line_by_line(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # Only a line feed ends a line; every other control is written out.
        note = {"path": "a.md", "content": "# Æ\n\x1b[31mred\r\n\u2028end\n"}
        render_reply("read", RemoteReply(note), "text")
        output = capsys.readouterr()
        assert output.out == "# Æ\n\\x1b[31mred\\r\n\\u2028end\n\n"
        assert output.err == ""

    @pytest.mark.parametrize(
        ("mime_type", "shown"),
        [("image/\x07png", r"image/\x07png"), (None, "unknown type")],
    )
    def test_text_of_an_attachment_says_what_it_is(
        self, capsys: pytest.CaptureFixture[str], mime_type: str | None, shown: str
    ) -> None:
        data = {**_ATTACHMENT, "mime_type": mime_type}
        render_reply("read", RemoteReply(data), "text")
        assert capsys.readouterr().out == (
            f"a\\x1b.png: 14 bytes ({shown}); use --json for base64.\n"
        )

    def test_only_json_holds_the_bytes_of_an_attachment(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        render_reply("read", RemoteReply(_ATTACHMENT), "json")
        assert json.loads(capsys.readouterr().out) == _ATTACHMENT
        render_reply("read", RemoteReply(_ATTACHMENT), "agent")
        header, record = capsys.readouterr().out.splitlines()
        assert header.startswith("OK read count=1 ")
        assert json.loads(record) == {**_SUMMARY, "content_omitted": True}

    def test_an_agent_gets_the_whole_note(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        note = {"path": "a.md", "content": "# A\n"}
        render_reply("read", RemoteReply(note), "agent")
        _header, record = capsys.readouterr().out.splitlines()
        assert json.loads(record) == note

    @pytest.mark.parametrize("output", ["text", "json", "agent"])
    @pytest.mark.parametrize(
        "data",
        [
            [],
            {"content": "# A"},
            {"path": None, "content": "# A"},
            {"path": "a.md"},
            {"path": "a.md", "content": None},
            {**_ATTACHMENT, "content_base64": None},
            _SUMMARY,
            {"path": "a.png", "content_base64": "eA==", "mime_type": None},
            {**_ATTACHMENT, "mime_type": 1},
        ],
        ids=[
            "no-object",
            "no-path",
            "null-path",
            "no-content",
            "null-content",
            "null-bytes",
            "no-bytes",
            "no-size",
            "type-not-text",
        ],
    )
    def test_what_is_no_note_or_attachment_is_refused(
        self,
        capsys: pytest.CaptureFixture[str],
        output: Literal["text", "json", "agent"],
        data: Any,
    ) -> None:
        with pytest.raises(ReadPayloadError, match="invalid read payload") as error:
            render_reply("read", RemoteReply(data), output)
        assert error.value.code == 1
        assert capsys.readouterr().out == ""


@pytest.mark.medium  # Hypothesis runs a hundred examples.
@given(
    st.one_of(
        st.none(),
        st.booleans(),
        st.floats(),
        st.text(),
        st.lists(st.none()),
        st.integers(max_value=-1),
    )
)
@settings(deadline=None)
def test_a_size_that_is_no_count_is_refused(size: object) -> None:
    data = {**_ATTACHMENT, "size_bytes": size}
    with pytest.raises(ReadPayloadError, match="invalid read payload"):
        render_reply("read", RemoteReply(data), "text")


@pytest.mark.small
@pytest.mark.parametrize("output", ["json", "agent"])
@pytest.mark.parametrize("value", [float("nan"), object()])
def test_invalid_render_payload_fails_before_output(
    capsys: pytest.CaptureFixture[str], output: Literal["json", "agent"], value: object
) -> None:
    reply = RemoteReply([{"value": value}])
    with pytest.raises(ReadPayloadError, match="not JSON-compatible") as error:
        render_reply("search", reply, output)
    assert error.value.code == 1
    assert capsys.readouterr().out == ""


@pytest.mark.medium  # a pipe that its reader has closed
def test_broken_pipe_exits_without_traceback() -> None:
    code = (
        "from markdown_vault_mcp._cli_output import render_reply; "
        "from markdown_vault_mcp._cli_remote import RemoteReply; "
        "render_reply('search', RemoteReply([{'path': 'x'*100000, 'score':1.}]), 'agent')"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    assert process.stdout is not None
    process.stdout.close()
    assert process.stderr is not None
    error = process.stderr.read()
    assert process.wait(timeout=30) == 0, error
    assert error == b""
