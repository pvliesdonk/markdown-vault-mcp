"""What the reader commands say of a recorded review of a note (#2385).

A review is not bound to the text it was given for. So the terminal shows the
recorded classification with a notice, and never as a judgment of the text.
Which notes carry a review is tested in ``test_okf_evidence.py``.
"""

from __future__ import annotations

import json
from typing import Any, Literal

import pytest

from markdown_vault_core.okf import derive_annotation
from markdown_vault_mcp._cli_output import render_reply
from markdown_vault_mcp._cli_remote import RemoteReply

pytestmark = pytest.mark.small

_NOTICE = "Applicability to current content: unknown."


def _note(okf: Any) -> dict[str, Any]:
    return {"path": "n.md", "content": "# Text\nBody", "score": 1.0, "okf": okf}


@pytest.mark.parametrize(
    "applicability",
    [{"review_applicability": {"state": "unknown"}}, {}, {"review_applicability": 1}],
    ids=["unknown", "not told", "unreadable"],
)
def test_a_review_that_may_apply_gets_the_notice(
    capsys: pytest.CaptureFixture[str], applicability: dict[str, Any]
) -> None:
    note = _note({"trust_tier": "human-reviewed", **applicability})
    notice = f"Recorded review metadata: human-reviewed. {_NOTICE}\n"
    render_reply("read", RemoteReply(note), "text")
    # Apart from the text of the note, which another program may read.
    assert capsys.readouterr() == ("# Text\nBody\n", notice)
    render_reply("search", RemoteReply([note]), "text")
    assert capsys.readouterr() == (f"  n.md (1.0000)\n    {notice}", "")


@pytest.mark.parametrize(
    "okf",
    [
        None,
        {"trust_tier": None},
        {"trust_tier": ""},
        {"trust_tier": "unverified", "review_applicability": {"state": "none"}},
    ],
    ids=["no OKF", "no tier", "empty tier", "no review"],
)
def test_without_a_review_there_is_no_notice(
    capsys: pytest.CaptureFixture[str], okf: Any
) -> None:
    render_reply("read", RemoteReply(_note(okf)), "text")
    assert capsys.readouterr() == ("# Text\nBody\n", "")
    render_reply("search", RemoteReply([_note(okf)]), "text")
    assert capsys.readouterr() == ("  n.md (1.0000)\n", "")


@pytest.mark.parametrize(
    ("metadata", "notice"), [({}, False), ({"verified": "malformed"}, True)]
)
def test_the_answer_of_the_server_decides(
    capsys: pytest.CaptureFixture[str], metadata: dict[str, Any], notice: bool
) -> None:
    okf = derive_annotation(metadata, include_sources=True)
    render_reply("read", RemoteReply(_note(okf)), "text")
    assert (_NOTICE in capsys.readouterr().err) is notice


def test_the_classification_cannot_control_the_terminal(
    capsys: pytest.CaptureFixture[str],
) -> None:
    note = _note({"trust_tier": "claim\n\x1b[31m"})
    render_reply("search", RemoteReply([note]), "text")
    [_, notice] = capsys.readouterr().out.splitlines()
    assert notice == rf"    Recorded review metadata: claim\n\x1b[31m. {_NOTICE}"


@pytest.mark.parametrize("output", ["json", "agent"])
def test_the_output_for_a_program_has_the_data_alone(
    capsys: pytest.CaptureFixture[str], output: Literal["json", "agent"]
) -> None:
    note = _note({"trust_tier": "human-reviewed"})
    for command, data in (("read", note), ("search", [note])):
        render_reply(command, RemoteReply(data), output)
        shown = capsys.readouterr()
        assert shown.err == ""
        if output == "agent":
            assert json.loads(shown.out.splitlines()[1]) == note
        else:
            assert json.loads(shown.out) == data
