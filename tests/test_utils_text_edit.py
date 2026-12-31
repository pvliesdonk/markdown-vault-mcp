"""The text rules of an ``edit``.

How text is normalized and what a diagnostic holds: ``test_utils_text.py``.
"""

from __future__ import annotations

import pytest

from markdown_vault_core.exceptions import EditConflictError, InvalidRequestError
from markdown_vault_core.utils.text_edit import check_edit_target, edit_text

pytestmark = pytest.mark.small


class TestCheckEditTarget:
    @pytest.mark.parametrize(
        ("target", "lines"),
        [
            (("old", None, None), None),
            ((None, 1, 1), (1, 1)),
            (("old", 2, 3), (2, 3)),
        ],
        ids=["text", "lines", "text within lines"],
    )
    def test_what_names_text_is_accepted(
        self,
        target: tuple[str | None, int | None, int | None],
        lines: tuple[int, int] | None,
    ) -> None:
        assert check_edit_target(*target) == lines

    @pytest.mark.parametrize(
        ("target", "message"),
        [
            (("", None, None), "old_text must not be empty"),
            (("", 1, 1), "old_text must not be empty"),
            ((None, None, None), "Must provide old_text, line_start/line_end, or both"),
            ((None, 1, None), "both line_start and line_end"),
            (("old", None, 1), "both line_start and line_end"),
            ((None, 0, 1), "line_start must be >= 1"),
            ((None, 3, 2), r"line_start \(3\) must be <= line_end \(2\)"),
        ],
    )
    def test_what_names_no_text_is_refused(
        self, target: tuple[str | None, int | None, int | None], message: str
    ) -> None:
        with pytest.raises(InvalidRequestError, match=message):
            check_edit_target(*target)


class TestLines:
    @pytest.mark.parametrize(
        ("new_text", "lines", "result"),
        [
            ("new", (2, 3), "one\nnew\nfour\n"),
            ("new\n", (2, 3), "one\nnew\nfour\n"),
            ("x\ny", (1, 1), "x\ny\ntwo\nthree\nfour\n"),
            ("", (2, 3), "one\nfour\n"),
            ("\n", (2, 3), "one\n\nfour\n"),
            ("end", (4, 4), "one\ntwo\nthree\nend\n"),
        ],
        ids=["replaced", "own newline", "more lines", "removed", "blanked", "last"],
    )
    def test_the_range_is_replaced(
        self, new_text: str, lines: tuple[int, int], result: str
    ) -> None:
        text = "one\ntwo\nthree\nfour\n"
        edited = edit_text(text, None, new_text, lines=lines, path="n.md")
        assert edited == (result, "exact")

    def test_a_last_line_without_a_newline_counts(self) -> None:
        edited = edit_text("one\ntwo", None, "new", lines=(2, 2), path="n.md")
        assert edited == ("one\nnew", "exact")

    @pytest.mark.parametrize("text", ["one\ntwo\n", "one\ntwo"])
    def test_a_range_past_the_last_line_is_refused(self, text: str) -> None:
        with pytest.raises(
            InvalidRequestError, match=r"line_end \(3\) out of range \(file has 2 lines"
        ):
            edit_text(text, None, "new", lines=(1, 3), path="n.md")


class TestOldText:
    def test_the_one_match_is_replaced(self) -> None:
        edited = edit_text("a-b c\u2014d\n", "a-b", "new", lines=None, path="n.md")
        assert edited == ("new c\u2014d\n", "exact")

    def test_an_exact_match_wins_from_a_normalized_one(self) -> None:
        edited = edit_text("a\u2014b a-b\n", "a-b", "new", lines=None, path="n.md")
        assert edited == ("a\u2014b new\n", "exact")

    @pytest.mark.parametrize(
        ("text", "old_text", "result"),
        [
            (
                "\u201cin\u201d\na \u2014 b\n\u201cout\u201d",
                "a - b",
                "\u201cin\u201d\nnew\n\u201cout\u201d",
            ),
            ("a-b\n", "a\u2014b", "new\n"),
            ("a   b  c\n", "a b", "new  c\n"),
            ("x   y a\u2014b\n", "a-b", "x   y new\n"),
            ("a  \nb c\n", "a\nb", "new c\n"),
            ("cafe\u0301 au lait\n", "caf\u00e9", "new au lait\n"),
            ("say \u201chi\u201d", 'say "hi"', "new"),
        ],
        ids=[
            "dash",
            "dash in old_text",
            "spaces",
            "after spaces",
            "line end",
            "decomposed letter",
            "up to the end",
        ],
    )
    def test_a_normalized_match_leaves_the_rest_as_it_was(
        self, text: str, old_text: str, result: str
    ) -> None:
        edited = edit_text(text, old_text, "new", lines=None, path="n.md")
        assert edited == (result, "normalized")

    @pytest.mark.parametrize(
        ("text", "message"),
        [
            ("a-b a-b a-b", r"appears 3 times in n\.md; must appear exactly once"),
            ("a\u2014b a\u2013b", r"appears 2 times in n\.md after normalization"),
        ],
        ids=["exact", "normalized"],
    )
    def test_several_matches_are_refused_with_a_way_out(
        self, text: str, message: str
    ) -> None:
        with pytest.raises(EditConflictError, match=message) as raised:
            edit_text(text, "a-b", "new", lines=None, path="n.md")
        assert "pass line_start and line_end" in str(raised.value)

    def test_no_match_names_the_closest_line(self) -> None:
        text = "one\nthe quick brown fox\n"
        with pytest.raises(EditConflictError, match=r"not found in n\.md$") as raised:
            edit_text(text, "the quick brown fax", "new", lines=None, path="n.md")
        conflict = raised.value
        assert (conflict.closest_match_line, conflict.first_diff_char) == (2, 17)
        assert conflict.expected_snippet is not None
        assert conflict.found_snippet is not None

    def test_no_match_and_nothing_close_names_no_line(self) -> None:
        with pytest.raises(EditConflictError) as raised:
            edit_text("aaaa\n", "xyz 123", "new", lines=None, path="n.md")
        assert raised.value.closest_match_line is None


class TestOldTextWithinLines:
    @pytest.mark.parametrize(
        ("old_text", "result", "match_type"),
        [
            ("a", "a\nnew\u2014b\na\u2014b\n", "exact"),
            ("a-b", "a\nnew\na\u2014b\n", "normalized"),
        ],
    )
    def test_only_the_range_is_searched(
        self, old_text: str, result: str, match_type: str
    ) -> None:
        text = "a\na\u2014b\na\u2014b\n"
        edited = edit_text(text, old_text, "new", lines=(2, 2), path="n.md")
        assert edited == (result, match_type)

    def test_an_empty_replacement_leaves_the_line_standing(self) -> None:
        edited = edit_text("a\nb\nc\n", "b", "", lines=(2, 2), path="n.md")
        assert edited == ("a\n\nc\n", "exact")

    @pytest.mark.parametrize(
        ("old_text", "message"),
        [("c", "not found in lines 1-2 of"), ("a", "2 times in lines 1-2 of")],
    )
    def test_a_refusal_names_the_range(self, old_text: str, message: str) -> None:
        with pytest.raises(EditConflictError, match=rf"{message} n\.md"):
            edit_text("a\na\nc\n", old_text, "new", lines=(1, 2), path="n.md")
