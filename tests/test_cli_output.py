"""Output stays machine-readable without emitting terminal controls."""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any, Literal
from unittest.mock import patch

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from markdown_vault_mcp._cli_output import render_reply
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
