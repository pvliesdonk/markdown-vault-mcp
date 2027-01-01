"""What a summary covers, what it asks the model, and what it reports.

The documents and the model are stubs.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING
from unittest.mock import create_autospec

import pytest

from markdown_vault_core.exceptions import (
    DocumentUnreadableError,
    InvalidRequestError,
    NoteTooLargeError,
)
from markdown_vault_core.managers.document import DocumentManager
from markdown_vault_core.managers.summarize import SummarizeManager
from markdown_vault_core.types import (
    NoteContent,
    SubtreeNote,
    SubtreeToc,
    SummaryResult,
    SummarySkip,
    SummarySource,
)
from tests.fixtures.summarizer import stub_summarizer

if TYPE_CHECKING:
    from collections.abc import Mapping
    from unittest.mock import Mock

_NOTES = {
    "alpha.md": "about cats",
    "beta.md": "about dogs",
    "sub/one.md": "first",
    "sub/two.md": "second",
}


def _documents(notes: Mapping[str, str | Exception]) -> Mock:
    """Stub a document manager holding *notes*; reading an exception raises it."""

    def read(path: str) -> NoteContent | None:
        DocumentManager.check_read(path, None)
        body = notes.get(path)
        if isinstance(body, Exception):
            raise body
        if body is None:
            return None
        return NoteContent(path, f"Title {path}", "", body, {}, 0.0)

    def get_toc(path: str, *, max_notes: int) -> SubtreeToc:
        found = [
            SubtreeNote(note, f"Title {note}", [])
            for note in sorted(notes)
            if note.startswith(f"{path}/")
        ]
        return SubtreeToc(path, found[:max_notes], len(found) > max_notes)

    documents: Mock = create_autospec(DocumentManager, instance=True)
    documents.read.side_effect = read
    documents.get_toc.side_effect = get_toc
    documents.check_read.side_effect = DocumentManager.check_read
    return documents


def _manager(
    notes: Mapping[str, str | Exception],
    backend: Mock | None = None,
    *,
    max_notes: int = 50,
    max_input_chars: int = 200_000,
) -> SummarizeManager:
    return SummarizeManager(
        doc_mgr=_documents(notes),
        summarizer=backend or stub_summarizer(),
        max_notes=max_notes,
        max_input_chars=max_input_chars,
    )


def _block(path: str, body: str) -> str:
    return f"### {path}\n(title: Title {path})\n\n{body}"


def _first_path(user: str) -> str:
    """The path of the first note in a prompt."""
    return user.splitlines()[0].removeprefix("### ")


def _prompts(backend: Mock) -> list[tuple[str, str]]:
    """The system and user prompt of each request the model was sent."""
    return [call.args for call in backend.summarize.call_args_list]


@pytest.mark.small
class TestRefusals:
    @pytest.mark.parametrize(
        ("paths", "options", "match"),
        [
            (["alpha.md"], {"mode": "nope"}, "mode must be one of"),
            ([], {}, "at least one"),
            (["alpha.md"], {"max_notes": 0}, "max_notes must be >= 1"),
            (["no-such-folder"], {}, "No notes found"),
            (["missing.md"], {}, "No readable notes"),
        ],
        ids=["mode", "no-paths", "max-notes", "no-notes", "all-missing"],
    )
    def test_what_the_caller_can_change_is_an_invalid_request(
        self, paths: list[str], options: dict[str, object], match: str
    ) -> None:
        with pytest.raises(InvalidRequestError, match=match):
            _manager(_NOTES).summarize(paths, **options)  # type: ignore[arg-type]

    def test_notes_that_all_exist_unread_are_the_servers_fault(self) -> None:
        manager = _manager({"a.md": DocumentUnreadableError("a.md", "boom")})
        with pytest.raises(ValueError, match="server cannot read them") as exc:
            manager.summarize(["a.md"])
        assert not isinstance(exc.value, InvalidRequestError)

    def test_a_fault_while_reading_is_not_skipped(self) -> None:
        manager = _manager({"a.md": ValueError("internal failure"), "b.md": "text"})
        with pytest.raises(ValueError, match="internal failure"):
            manager.summarize(["a.md", "b.md"])


@pytest.mark.small
class TestCoverage:
    def test_a_note_and_a_folder_are_summarized_in_one_request(self) -> None:
        backend = stub_summarizer("S1")
        result = _manager(_NOTES, backend).summarize(["alpha.md", "sub"])
        paths = ["alpha.md", "sub/one.md", "sub/two.md"]
        assert result == SummaryResult(
            summary="S1",
            sources=[SummarySource(path, f"Title {path}") for path in paths],
            mode="synthesis",
            truncated=False,
            notes_included=3,
            notes_omitted=0,
            notes_limit=50,
            hint=None,
            skipped=[],
        )
        [(_system, user)] = _prompts(backend)
        assert user == "\n\n---\n\n".join(_block(path, _NOTES[path]) for path in paths)

    def test_a_note_named_twice_is_summarized_once(self) -> None:
        result = _manager(_NOTES).summarize(["sub/two.md", "sub", "sub/two.md"])
        assert [s.path for s in result.sources] == ["sub/two.md", "sub/one.md"]

    @pytest.mark.parametrize(
        ("server_limit", "asked"),
        [(1, None), (50, 1), (1, 99)],
        ids=["server", "call", "call-above-server"],
    )
    def test_notes_past_the_lower_limit_are_omitted(
        self, server_limit: int, asked: int | None
    ) -> None:
        manager = _manager(_NOTES, max_notes=server_limit)
        result = manager.summarize(["sub"], max_notes=asked)
        assert [s.path for s in result.sources] == ["sub/one.md"]
        assert (result.notes_included, result.notes_omitted) == (1, 1)
        assert result.notes_limit == 1
        assert result.truncated
        assert result.skipped == []
        assert "note limit (1) left out 1 of 2 matched notes" in (result.hint or "")
        assert "subfolders" in (result.hint or "")

    @pytest.mark.parametrize(("max_notes", "listed"), [(1, 10_000), (20_000, 20_000)])
    def test_a_folder_is_listed_past_the_limit_so_omissions_can_be_counted(
        self, max_notes: int, listed: int
    ) -> None:
        documents = _documents(_NOTES)
        SummarizeManager(
            doc_mgr=documents,
            summarizer=stub_summarizer(),
            max_notes=max_notes,
            max_input_chars=1000,
        ).summarize(["sub"])
        documents.get_toc.assert_called_once_with("sub", max_notes=listed)

    @pytest.mark.parametrize(
        ("path", "held", "reason", "step"),
        [
            ("b.md", None, "not_found", "list_documents"),
            ("b.md", NoteTooLargeError("big"), "over_read_limit", "section"),
            ("b.md", DocumentUnreadableError("b.md", "x"), "unreadable", "the user"),
            ("b\x00.md", None, "invalid_path", "list_documents"),
        ],
        ids=["missing", "too-large", "unreadable", "nul-byte"],
    )
    def test_a_note_that_cannot_be_read_is_skipped_with_the_next_step(
        self, path: str, held: Exception | None, reason: str, step: str
    ) -> None:
        notes = {"a.md": "text"} | ({path: held} if held else {})
        result = _manager(notes).summarize(["a.md", path])
        assert [s.path for s in result.sources] == ["a.md"]
        assert [(s.path, s.reason) for s in result.skipped] == [(path, reason)]
        assert result.notes_omitted == 0
        assert result.truncated
        hint = result.hint or ""
        assert repr(path) in hint  # a control character is shown escaped
        assert step in hint
        assert "note limit" not in hint

    def test_an_unreadable_note_is_logged_for_the_operator(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        notes = {"a.md": "text", "bad.md": DocumentUnreadableError("bad.md", "x")}
        with caplog.at_level(logging.WARNING):
            _manager(notes).summarize(["a.md", "bad.md"])
        [record] = [
            r
            for r in caplog.records
            if r.name == "markdown_vault_core.managers.summarize"
        ]
        assert record.levelno == logging.WARNING
        assert record.getMessage().startswith("summarize_skip_unreadable path=bad.md")

    def test_every_matched_note_is_included_skipped_or_omitted(self) -> None:
        notes = {f"f/n{i}.md": "body" for i in range(5)}
        # The missing note is matched first, so it takes a place in the limit.
        result = _manager(notes).summarize(["ghost.md", "f"], max_notes=3)
        assert result.notes_included == 2
        assert result.skipped == [SummarySkip("ghost.md", "not_found")]
        assert result.notes_omitted == 3
        assert "note limit" in (result.hint or "")
        assert "ghost.md" in (result.hint or "")


@pytest.mark.small
class TestClosedPaths:
    def test_a_closed_path_is_answered_as_one_with_nothing_there(self) -> None:
        closed = frozenset({"beta.md", "sub"})
        result = _manager(_NOTES).summarize(
            ["alpha.md", "beta.md", "sub"], closed=closed
        )
        assert [s.path for s in result.sources] == ["alpha.md"]
        assert result.skipped == [SummarySkip("beta.md", "not_found")]
        assert result.notes_omitted == 0

    def test_a_closed_note_with_a_nul_byte_is_an_invalid_path(self) -> None:
        path = "b\x00.md"
        result = _manager(_NOTES).summarize(
            ["alpha.md", path], closed=frozenset({path})
        )
        assert result.skipped == [SummarySkip(path, "invalid_path")]

    def test_a_closed_folder_with_a_nul_byte_is_refused(self) -> None:
        with pytest.raises(InvalidRequestError, match="NUL"):
            _manager(_NOTES).summarize(["b\x00"], closed=frozenset({"b\x00"}))


@pytest.mark.small
class TestPrompt:
    @pytest.mark.parametrize(
        ("mode", "instruction"),
        [
            ("synthesis", "reference that note by its path"),
            ("per_note", "separate concise summary for each note"),
        ],
    )
    def test_each_mode_has_its_instruction(self, mode: str, instruction: str) -> None:
        backend = stub_summarizer()
        result = _manager(_NOTES, backend).summarize(["alpha.md"], mode=mode)
        assert result.mode == mode
        [(system, _user)] = _prompts(backend)
        assert instruction in system
        # A tool result is no conversation: nobody can answer an offer (#921).
        assert "no offers of further help" in system

    @pytest.mark.parametrize(
        ("focus", "added"),
        [(" action items ", " Focus specifically on: action items"), ("  ", "")],
        ids=["focus", "blank"],
    )
    def test_a_focus_is_added_to_the_instruction(self, focus: str, added: str) -> None:
        backend = stub_summarizer()
        manager = _manager(_NOTES, backend)
        manager.summarize(["alpha.md"])
        manager.summarize(["alpha.md"], focus=focus)
        [(plain, _), (focused, _)] = _prompts(backend)
        assert focused == plain + added


#: What one note takes of a request besides its text, the separator included.
_OVERHEAD = len(_block("a.md", "")) + len("\n\n---\n\n")


@pytest.mark.small
class TestOneRequest:
    @pytest.mark.parametrize(
        ("budget", "sent"),
        [(_OVERHEAD + 10, 10), (_OVERHEAD + 9, 9), (1, 1)],
        ids=["fits", "one-over", "no-room"],
    )
    def test_a_note_is_cut_to_what_one_request_holds(
        self, budget: int, sent: int
    ) -> None:
        backend = stub_summarizer()
        manager = _manager({"a.md": "x" * 10}, backend, max_input_chars=budget)
        result = manager.summarize(["a.md"])
        assert _prompts(backend)[0][1] == _block("a.md", "x" * sent)
        assert result.truncated is (sent < 10)
        assert (result.notes_included, result.notes_omitted) == (1, 0)

    def test_notes_that_fill_a_request_exactly_share_it(self) -> None:
        backend = stub_summarizer()
        notes = {"a.md": "x" * 10, "b.md": "x" * 10}
        budget = 2 * (_OVERHEAD + 10)
        _manager(notes, backend, max_input_chars=budget).summarize(["a.md", "b.md"])
        assert len(_prompts(backend)) == 1


#: Four notes of one size, and what one of them takes of a request.
_FOUR = {f"{name}.md": "x" * 50 for name in "abcd"}
_ONE_EACH = _OVERHEAD + 50


@pytest.mark.medium  # the batches go to a thread pool
class TestBatches:
    def test_notes_one_character_over_a_request_do_not_share_it(self) -> None:
        backend = stub_summarizer()
        manager = _manager(_FOUR, backend, max_input_chars=2 * _ONE_EACH - 1)
        manager.summarize(["a.md", "b.md"], mode="per_note")
        assert len(_prompts(backend)) == 2

    def test_the_parts_are_summarized_then_combined_in_note_order(self) -> None:
        backend = stub_summarizer()
        backend.summarize.side_effect = lambda system, user: (
            "WHOLE" if "combine partial summaries" in system else _first_path(user)
        )
        manager = _manager(_FOUR, backend, max_input_chars=2 * _ONE_EACH)
        result = manager.summarize(list(_FOUR))
        *parts, (_system, combined) = _prompts(backend)
        assert sorted(user for _, user in parts) == [
            "\n\n---\n\n".join(_block(path, _FOUR[path]) for path in pair)
            for pair in (("a.md", "b.md"), ("c.md", "d.md"))
        ]
        assert all("one part of a larger" in system for system, _ in parts)
        assert combined == "a.md\n\nc.md"
        assert result.summary == "WHOLE"
        assert [s.path for s in result.sources] == list(_FOUR)
        assert not result.truncated
        assert (result.notes_included, result.notes_omitted) == (4, 0)

    def test_summaries_per_note_are_joined_and_not_combined(self) -> None:
        backend = stub_summarizer()
        backend.summarize.side_effect = lambda _system, user: _first_path(user)
        manager = _manager(_FOUR, backend, max_input_chars=_ONE_EACH)
        result = manager.summarize(list(_FOUR), mode="per_note")
        assert result.summary == "a.md\n\nb.md\n\nc.md\n\nd.md"
        assert len(_prompts(backend)) == 4
        assert all("separate concise summary" in s for s, _ in _prompts(backend))

    def test_the_focus_goes_with_every_request(self) -> None:
        backend = stub_summarizer()
        manager = _manager(_FOUR, backend, max_input_chars=_ONE_EACH)
        manager.summarize(list(_FOUR), focus="action items")
        assert len(_prompts(backend)) == 5
        assert all("on: action items" in system for system, _ in _prompts(backend))

    def test_four_parts_at_a_time_are_summarized(self) -> None:
        four_at_once = threading.Barrier(4)
        workers: set[int] = set()
        backend = stub_summarizer()

        def summarize(_system: str, user: str) -> str:
            four_at_once.wait(timeout=10)
            workers.add(threading.get_ident())
            return _first_path(user)

        backend.summarize.side_effect = summarize
        notes = {f"n{i}.md": "x" * 50 for i in range(10, 50)}
        manager = _manager(notes, backend, max_input_chars=_ONE_EACH)
        summary = manager.summarize(list(notes), mode="per_note").summary
        assert summary == "\n\n".join(notes)
        assert len(workers) == 4

    def test_parts_too_long_to_share_a_request_are_combined_in_rounds(self) -> None:
        three = ["a.md", "b.md", "c.md"]
        backend = stub_summarizer("R" * (_ONE_EACH - 10))
        manager = _manager(_FOUR, backend, max_input_chars=_ONE_EACH)
        result = manager.summarize(three)
        combining = [u for s, u in _prompts(backend) if "combine partial" in s]
        # Three parts make two, and two make one; that one is not sent again.
        assert len(combining) == 3
        assert max(map(len, combining)) == _ONE_EACH
        assert result.summary == "R" * (_ONE_EACH - 10)
        assert result.truncated

    def test_parts_that_fill_a_request_exactly_share_it(self) -> None:
        # Three parts of 28 characters, each counted with a blank line, are 90.
        backend = stub_summarizer("R" * 28)
        manager = _manager(_FOUR, backend, max_input_chars=90)
        assert not manager.summarize(["a.md", "b.md", "c.md"]).truncated
        combining = [u for s, u in _prompts(backend) if "combine partial" in s]
        assert combining == ["\n\n".join(["R" * 28] * 3)]

    def test_a_part_longer_than_a_request_is_cut_and_reported(self) -> None:
        backend = stub_summarizer("short")
        backend.summarize.side_effect = lambda _system, user: (
            "R" * 1000 if user.startswith("### a.md") else "short"
        )
        manager = _manager(_FOUR, backend, max_input_chars=_ONE_EACH)
        result = manager.summarize(["a.md", "b.md", "c.md"])
        combining = [u for s, u in _prompts(backend) if "combine partial" in s]
        assert sorted(combining) == ["R" * _ONE_EACH, *["short\n\nshort"] * 2]
        assert result.summary == "short"
        assert result.truncated
