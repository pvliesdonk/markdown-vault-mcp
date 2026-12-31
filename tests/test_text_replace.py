"""Tests for one text replacement across many notes (#2031).

The pure parts, and what is refused before a note is read, are tested small.
The other tests are medium: a replacement reads its notes from the disk itself.
"""

from __future__ import annotations

import os
import threading
from typing import TYPE_CHECKING
from unittest.mock import create_autospec

import frontmatter as fm
import pytest

from markdown_vault_core.exceptions import (
    ConcurrentModificationError,
    DocumentNotFoundError,
    InvalidRequestError,
    ReadOnlyError,
    SubmodulePathError,
)
from markdown_vault_core.git.submodules import SubmoduleGuard
from markdown_vault_core.managers import _replace_worker as worker
from markdown_vault_core.managers import text_replace as tr
from markdown_vault_core.managers.text_replace import (
    ReplaceRequest,
    StalePlanError,
    TextReplacer,
)
from markdown_vault_core.vault import Vault, VaultSettings
from tests.conftest import wait_for_writer_drain
from tests.fixtures.document_manager import document_manager
from tests.fixtures.paths import ABSENT_DIR

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from markdown_vault_core.managers.document import DocumentManager


_NOTES = {
    "a/one.md": "---\ntitle: foo\n---\n# foo\n\nfoo bar foo\n",
    "a/deep/two.md": "a foo here\n",
    "b.md": "no match\n",
}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "vault"


@pytest.fixture
def manager(root: Path) -> DocumentManager:
    return document_manager(root, _NOTES, read_only=False)


@pytest.fixture
def replacer(manager: DocumentManager) -> TextReplacer:
    return TextReplacer(manager)


def _text(root: Path, path: str) -> str:
    return (root / path).read_text(encoding="utf-8")


def _req(**kw: object) -> ReplaceRequest:
    kw.setdefault("folders", ("",))
    return ReplaceRequest(**kw)  # type: ignore[arg-type]


@pytest.mark.small
class TestSpanEngines:
    def test_literal_finds_non_overlapping_occurrences(self) -> None:
        spans = worker.literal_spans(
            "aa", "b", ["aaaa", "x"], max_replacements=10, max_output_chars=10
        )
        assert spans == [[(0, 2, "b"), (2, 4, "b")], []]

    def test_regex_expands_groups(self) -> None:
        spans = worker.regex_spans(
            r"(\d+)-(\d+)",
            r"\2-\1",
            ["1-2 and 3-4"],
            max_replacements=10,
            max_output_chars=100,
        )
        assert spans == [[(0, 3, "2-1"), (8, 11, "4-3")]]

    @pytest.mark.parametrize(
        ("max_replacements", "max_output_chars", "detail"),
        [(1, 100, "more than 1 replacements"), (10, 3, "more than 3 characters")],
    )
    def test_bounds_refuse(
        self, max_replacements: int, max_output_chars: int, detail: str
    ) -> None:
        with pytest.raises(worker.ReplacementLimitError, match=detail):
            worker.literal_spans(
                "x",
                "yy",
                ["x", "x"],
                max_replacements=max_replacements,
                max_output_chars=max_output_chars,
            )

    def test_a_replacement_at_both_bounds_is_accepted(self) -> None:
        spans = worker.literal_spans(
            "x", "yy", ["x", "x"], max_replacements=2, max_output_chars=4
        )
        assert spans == [[(0, 1, "yy")], [(0, 1, "yy")]]

    @pytest.mark.parametrize(
        ("pattern", "replacement", "key"),
        [
            ("(", "", "error"),
            ("a", r"\9", "error"),
            ("no match", r"\9", "error"),
            ("a", "bb", "limit"),
        ],
    )
    def test_run_reports_errors_and_limits(
        self, pattern: str, replacement: str, key: str
    ) -> None:
        response = worker.run(
            {
                "pattern": pattern,
                "replacement": replacement,
                "bodies": ["aaa"],
                "max_replacements": 10,
                "max_output_chars": 3,
            }
        )
        assert key in response

    def test_run_returns_spans(self) -> None:
        response = worker.run(
            {
                "pattern": "a",
                "replacement": "b",
                "bodies": ["a"],
                "max_replacements": 10,
                "max_output_chars": 10,
            }
        )
        assert response == {"spans": [[(0, 1, "b")]]}


def _change(text: str, spans: list[tuple[int, int, str]], head: str = "") -> tr._Change:
    return tr._Change(tr._Snapshot("n.md", "etag", head + text, head), tuple(spans))


@pytest.mark.small
class TestDiff:
    def test_lines_are_numbered_from_the_top_of_the_file(self) -> None:
        change = _change("x\nfoo\n", [(2, 5, "bar")], head="---\na: 1\n---\n")
        diff, truncated = tr._render_diff(change)
        assert not truncated
        assert "@@ -5 +5 @@\n-foo\n+bar\n" in diff

    def test_a_replaced_newline_joins_the_next_line(self) -> None:
        change = _change("a\nb\nc\n", [(1, 2, " ")])
        diff, _ = tr._render_diff(change)
        assert "@@ -1,2 +1 @@\n-a\n-b\n+a b\n" in diff

    def test_a_deleted_line_and_later_offsets(self) -> None:
        change = _change("drop\nkeep\nx\n", [(0, 5, ""), (10, 11, "y")])
        diff, _ = tr._render_diff(change)
        assert "@@ -1,2 +1 @@\n-drop\n-keep\n+keep\n" in diff
        assert "@@ -3 +2 @@\n-x\n+y\n" in diff

    def test_matches_on_one_line_share_a_hunk(self) -> None:
        change = _change("a a\n", [(0, 1, "b"), (2, 3, "b")])
        diff, _ = tr._render_diff(change)
        assert diff.count("@@") == 2
        assert "-a a\n+b b\n" in diff

    def test_an_empty_match_at_the_end(self) -> None:
        change = _change("a\n", [(2, 2, "z")])
        diff, _ = tr._render_diff(change)
        assert "@@ -1,0 +2 @@\n+z\n" in diff

    def test_a_long_diff_is_cut_at_a_line(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(tr, "PREVIEW_DIFF_CHARS", 40)
        text = "".join(f"line{i}\n" for i in range(20))
        spans = [
            (text.index(f"line{i}\n"), text.index(f"line{i}\n") + 4, "L")
            for i in range(20)
        ]
        diff, truncated = tr._render_diff(_change(text, spans))
        assert truncated
        assert len(diff) <= 40
        assert diff.endswith("\n")

    def test_a_diff_at_the_limit_is_kept_whole(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        change = _change("a\n", [(0, 1, "b")])
        whole, _ = tr._render_diff(change)
        monkeypatch.setattr(tr, "PREVIEW_DIFF_CHARS", len(whole))
        assert tr._render_diff(change) == (whole, False)


@pytest.mark.medium
class TestBody:
    @pytest.mark.parametrize(
        ("raw", "hunk"),
        [
            (b"---\nx: x\n---\nx\n", "@@ -4 +4 @@\n-x\n+y\n"),
            (b"---\n: [x\n---\nx\n", "@@ -4 +4 @@\n-x\n+y\n"),
            (b"---\nx\n", "@@ -2 +2 @@\n-x\n+y\n"),
            (b"\xef\xbb\xbf---\nx: x\n---\nx\n", "@@ -4 +4 @@\n-x\n+y\n"),
        ],
        ids=["frontmatter", "unparseable", "never-closed", "bom"],
    )
    def test_only_the_text_after_the_frontmatter_is_matched(
        self, tmp_path: Path, raw: bytes, hunk: str
    ) -> None:
        manager = document_manager(tmp_path, {"n.md": raw})
        preview = TextReplacer(manager).preview(_req(pattern="x", replacement="y"))
        assert [note.diff for note in preview.notes] == [
            f"--- a/n.md\n+++ b/n.md\n{hunk}"
        ]

    @pytest.mark.parametrize("ending", [b"\r\n", b"\r"], ids=["crlf", "cr"])
    def test_every_line_ending_is_matched_as_a_newline(
        self, tmp_path: Path, ending: bytes
    ) -> None:
        manager = document_manager(tmp_path, {"n.md": b"x" + ending + b"x" + ending})
        preview = TextReplacer(manager).preview(_req(pattern="x\nx\n"))
        assert preview.replacements == 1


@pytest.mark.medium
class TestPreview:
    def test_counts_and_diffs_without_writing(
        self, replacer: TextReplacer, root: Path
    ) -> None:
        before = (root / "a" / "one.md").read_bytes()
        preview = replacer.preview(_req(pattern="foo", replacement="baz"))
        assert [(n.path, n.replacements) for n in preview.notes] == [
            ("a/deep/two.md", 1),
            ("a/one.md", 3),
        ]
        assert preview.replacements == 4
        assert preview.scanned == 3
        assert preview.notes[1].diff is not None
        assert "+# baz" in preview.notes[1].diff
        assert (root / "a" / "one.md").read_bytes() == before

    def test_diffs_stop_after_the_first_notes(
        self, replacer: TextReplacer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(tr, "PREVIEW_DIFF_NOTES", 1)
        preview = replacer.preview(_req(pattern="foo"))
        assert preview.notes[0].diff is not None
        assert preview.notes[1].diff is None

    def test_a_note_with_a_cut_diff_says_so(
        self, replacer: TextReplacer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        shorter, longer = (
            note.diff or "" for note in replacer.preview(_req(pattern="foo")).notes
        )
        assert len(shorter) < len(longer)
        monkeypatch.setattr(tr, "PREVIEW_DIFF_CHARS", len(shorter))
        preview = replacer.preview(_req(pattern="foo"))
        assert [(n.path, n.diff_truncated) for n in preview.notes] == [
            ("a/deep/two.md", False),
            ("a/one.md", True),
        ]

    def test_regex_with_groups(self, replacer: TextReplacer) -> None:
        preview = replacer.preview(
            _req(pattern=r"(\w+) bar", replacement=r"[\1]", regex=True)
        )
        assert [n.path for n in preview.notes] == ["a/one.md"]
        assert "+[foo] foo" in (preview.notes[0].diff or "")

    def test_the_regex_process_ignores_the_servers_python_settings(
        self,
        replacer: TextReplacer,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (tmp_path / "json.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
        monkeypatch.setenv("PYTHONPATH", str(tmp_path))
        preview = replacer.preview(_req(pattern="fo+", regex=True))
        assert preview.replacements == 4

    def test_invalid_regex(self, replacer: TextReplacer) -> None:
        request = _req(pattern="(", regex=True)
        with pytest.raises(InvalidRequestError, match="not a valid regular expression"):
            replacer.preview(request)

    def test_regex_limit(
        self, replacer: TextReplacer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(tr, "MAX_REPLACEMENTS", 1)
        request = _req(pattern="foo", regex=True)
        with pytest.raises(InvalidRequestError, match="more than 1 replacements"):
            replacer.preview(request)

    def test_literal_limit(
        self, replacer: TextReplacer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(tr, "MAX_REPLACEMENTS", 1)
        request = _req(pattern="foo")
        with pytest.raises(InvalidRequestError, match="more than 1 replacements"):
            replacer.preview(request)

    def test_catastrophic_backtracking_is_killed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(tr, "REGEX_TIMEOUT_SECONDS", 0.5)
        manager = document_manager(tmp_path, {"n.md": "a" * 40 + "!\n"})
        request = _req(pattern=r"(a+)+$", regex=True)
        with pytest.raises(InvalidRequestError, match=r"ran longer than 0\.5 seconds"):
            TextReplacer(manager).preview(request)


@pytest.mark.medium
class TestDigest:
    def test_the_same_notes_give_the_same_plan(self, replacer: TextReplacer) -> None:
        request = _req(pattern="foo", replacement="baz")
        first = replacer.preview(request).plan
        assert replacer.preview(request).plan == first
        # The prefix, then a 16-byte seal and 16 bytes per changed note.
        assert first.startswith("rp2_")
        assert len(first) == len("rp2_") + 4 * (16 + 2 * 16) // 3

    def test_the_order_of_paths_does_not_change_the_plan(
        self, replacer: TextReplacer
    ) -> None:
        paths = ("a/one.md", "a/deep/two.md")
        forward = replacer.preview(_req(pattern="foo", paths=paths, folders=()))
        backward = replacer.preview(_req(pattern="foo", paths=paths[::-1], folders=()))
        assert forward.plan == backward.plan

    def test_a_changed_note_changes_the_plan(
        self, replacer: TextReplacer, root: Path
    ) -> None:
        request = _req(pattern="foo", replacement="baz")
        before = replacer.preview(request).plan
        (root / "a" / "deep" / "two.md").write_text("foo changed\n", encoding="utf-8")
        assert replacer.preview(request).plan != before


@pytest.mark.small
class TestRequest:
    @pytest.mark.parametrize(
        ("kwargs", "match"),
        [
            ({"pattern": ""}, "pattern is empty"),
            ({"pattern": "x" * 4097}, "pattern is longer"),
            ({"pattern": "x", "replacement": "y" * 16385}, "replacement is longer"),
            ({"pattern": "x", "folders": ()}, "no notes selected"),
            ({"pattern": "x", "paths": ("b.txt",), "folders": ()}, r"end with '\.md'"),
            ({"pattern": "x", "paths": ("/out.md",), "folders": ()}, "traversal"),
            ({"pattern": "x", "folders": ("../",)}, "traversal"),
            ({"pattern": "x", "folders": ("a\0",)}, "NUL"),
        ],
    )
    def test_a_malformed_request_is_refused(
        self, kwargs: dict[str, object], match: str
    ) -> None:
        replacer = TextReplacer(document_manager(ABSENT_DIR, {}))
        request = _req(**kwargs)
        with pytest.raises(InvalidRequestError, match=match):
            replacer.preview(request)

    def test_the_longest_pattern_and_replacement_are_accepted(self) -> None:
        replacer = TextReplacer(document_manager(ABSENT_DIR, {}))
        request = _req(
            pattern="x" * 4096, replacement="y" * 16384, paths=("no.md",), folders=()
        )
        with pytest.raises(DocumentNotFoundError):
            replacer.preview(request)

    @pytest.mark.parametrize(
        ("selection", "match"),
        [
            ({"paths": ("nope.md",), "folders": ()}, r"nope\.md"),
            ({"folders": ("nope",)}, "Folder not found: 'nope'"),
        ],
        ids=["note", "folder"],
    )
    def test_a_missing_note_or_folder_is_not_found(
        self, selection: dict[str, object], match: str
    ) -> None:
        replacer = TextReplacer(document_manager(ABSENT_DIR, {}))
        request = _req(pattern="x", **selection)
        with pytest.raises(DocumentNotFoundError, match=match):
            replacer.preview(request)

    def test_a_read_only_vault_refuses_an_apply_whatever_the_plan(self) -> None:
        replacer = TextReplacer(document_manager(ABSENT_DIR, {}))
        with pytest.raises(ReadOnlyError):
            replacer.apply(_req(pattern="foo"), "any")

    def test_an_apply_checks_the_request_too(self) -> None:
        manager = document_manager(ABSENT_DIR, {}, read_only=False)
        with pytest.raises(InvalidRequestError, match="pattern is empty"):
            TextReplacer(manager).apply(_req(pattern=""), "any")


@pytest.mark.medium
class TestSelectionBounds:
    @pytest.mark.parametrize(
        ("name", "value", "match"),
        [
            ("MAX_SCANNED_NOTES", 2, "more than 2 notes"),
            ("MAX_NOTE_BYTES", 10, "larger than 10 bytes"),
            ("MAX_TOTAL_BYTES", 20, "more than 20 bytes"),
            ("MAX_CHANGED_NOTES", 1, "more than 1;"),
        ],
    )
    def test_bounds_refuse_rather_than_truncate(
        self,
        replacer: TextReplacer,
        monkeypatch: pytest.MonkeyPatch,
        name: str,
        value: int,
        match: str,
    ) -> None:
        monkeypatch.setattr(tr, name, value)
        request = _req(pattern="foo")
        with pytest.raises(InvalidRequestError, match=match):
            replacer.preview(request)

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("MAX_SCANNED_NOTES", 3),
            ("MAX_NOTE_BYTES", len(_NOTES["a/one.md"])),
            ("MAX_TOTAL_BYTES", sum(map(len, _NOTES.values()))),
            ("MAX_CHANGED_NOTES", 2),
        ],
    )
    def test_a_selection_at_a_bound_is_accepted(
        self,
        replacer: TextReplacer,
        monkeypatch: pytest.MonkeyPatch,
        name: str,
        value: int,
    ) -> None:
        monkeypatch.setattr(tr, name, value)
        assert len(replacer.preview(_req(pattern="foo")).notes) == 2


@pytest.mark.medium
class TestSelection:
    def test_a_folder_leaves_out_excluded_notes_and_links_to_them(
        self, tmp_path: Path
    ) -> None:
        notes = {"in.md": "foo\n", "skip/n.md": "foo\n"}
        manager = document_manager(tmp_path, notes, exclude_patterns=["skip/**"])
        (tmp_path / "link.md").symlink_to(tmp_path / "skip" / "n.md")
        walked = TextReplacer(manager).preview(_req(pattern="foo"))
        assert [n.path for n in walked.notes] == ["in.md"]

    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
    def test_a_folder_passes_over_a_pipe(
        self, replacer: TextReplacer, root: Path
    ) -> None:
        os.mkfifo(root / "pipe.md")
        assert replacer.preview(_req(pattern="foo")).scanned == 3

    def test_an_excluded_note_may_be_named(self, tmp_path: Path) -> None:
        manager = document_manager(
            tmp_path, {"skip/n.md": "foo\n"}, exclude_patterns=["skip/**"]
        )
        named = _req(pattern="foo", paths=("skip/n.md",), folders=())
        preview = TextReplacer(manager).preview(named)
        assert [n.path for n in preview.notes] == ["skip/n.md"]

    @pytest.mark.parametrize(
        "folder", ["a/deep", "a//deep/", "./a/deep", "b/../a/deep"]
    )
    def test_a_folder_walk_covers_only_that_folder(
        self, replacer: TextReplacer, folder: str
    ) -> None:
        preview = replacer.preview(_req(pattern="foo", folders=(folder,)))
        assert [n.path for n in preview.notes] == ["a/deep/two.md"]

    def test_one_file_reached_twice_is_covered_under_its_first_name(
        self, replacer: TextReplacer, root: Path
    ) -> None:
        (root / "alias.md").symlink_to(root / "a" / "deep" / "two.md")
        (root.parent / "elsewhere.md").write_text("foo\n", encoding="utf-8")
        (root / "out.md").symlink_to(root.parent / "elsewhere.md")
        preview = replacer.preview(
            _req(pattern="foo", paths=("alias.md",), folders=("",))
        )
        assert [n.path for n in preview.notes] == ["a/one.md", "alias.md"]

    def test_not_utf8_is_refused(self, replacer: TextReplacer, root: Path) -> None:
        (root / "bin.md").write_bytes(b"\xff foo")
        preview = replacer.preview(_req(pattern="foo"))
        assert [(r.path, r.reason) for r in preview.refused] == [
            ("bin.md", "not UTF-8 text")
        ]

    def test_a_note_in_a_nested_repository_is_refused(self, root: Path) -> None:
        guard = create_autospec(SubmoduleGuard, instance=True)
        guard.submodule_of.side_effect = lambda path, **_options: (
            ("deep", True) if path.parent.name == "deep" else None
        )
        manager = document_manager(root, _NOTES, read_only=False, submodule_guard=guard)
        replacer = TextReplacer(manager)
        request = _req(pattern="foo")
        preview = replacer.preview(request)
        assert [n.path for n in preview.notes] == ["a/one.md"]
        assert [(r.path, r.reason) for r in preview.refused] == [
            ("a/deep/two.md", tr._REASON_NESTED)
        ]
        result = replacer.apply(request, preview.plan)
        assert [(n.path, n.status, n.reason) for n in result.notes] == [
            ("a/deep/two.md", "refused", tr._REASON_NESTED),
            ("a/one.md", "applied", None),
        ]
        assert _text(root, "a/deep/two.md") == _NOTES["a/deep/two.md"]

    def test_the_refusals_of_the_caller_join_the_others_in_path_order(
        self, manager: DocumentManager, root: Path
    ) -> None:
        (root / "c.md").write_bytes(b"\xff")
        replacer = TextReplacer(manager, refusal=lambda path: f"not {path}")
        preview = replacer.preview(_req(pattern="foo"))
        assert preview.notes == []
        assert [(r.path, r.reason) for r in preview.refused] == [
            ("a/deep/two.md", "not a/deep/two.md"),
            ("a/one.md", "not a/one.md"),
            ("c.md", "not UTF-8 text"),
        ]


@pytest.mark.medium
class TestApply:
    def test_writes_every_planned_note(
        self, replacer: TextReplacer, root: Path
    ) -> None:
        request = _req(pattern="foo", replacement="baz")
        preview = replacer.preview(request)
        result = replacer.apply(request, preview.plan)
        assert (result.applied, result.skipped, result.refused) == (2, 0, 0)
        assert result.missing == 0
        text = _text(root, "a/one.md")
        assert text == "---\ntitle: foo\n---\n# baz\n\nbaz bar baz\n"
        assert replacer.preview(request).notes == []

    @pytest.mark.parametrize(
        "changed",
        ["foo still matches\n", "no match any more\n"],
        ids=["still-matching", "no-longer-matching"],
    )
    def test_one_of_three_notes_changed_is_skipped_and_the_others_applied(
        self, replacer: TextReplacer, root: Path, changed: str
    ) -> None:
        (root / "c.md").write_text("foo three\n", encoding="utf-8")
        request = _req(pattern="foo", replacement="baz")
        preview = replacer.preview(request)
        assert len(preview.notes) == 3
        two = root / "a" / "deep" / "two.md"
        two.write_text(changed, encoding="utf-8")
        result = replacer.apply(request, preview.plan)
        assert [(n.path, n.status, n.reason) for n in result.notes] == [
            ("a/deep/two.md", "skipped", tr._REASON_CHANGED),
            ("a/one.md", "applied", None),
            ("c.md", "applied", None),
        ]
        assert (result.applied, result.skipped, result.missing) == (2, 1, 0)
        assert two.read_text(encoding="utf-8") == changed
        assert _text(root, "c.md") == "baz three\n"

    def test_a_match_the_preview_did_not_list_is_not_written(
        self, replacer: TextReplacer, root: Path
    ) -> None:
        request = _req(pattern="foo", replacement="baz")
        preview = replacer.preview(request)
        (root / "b.md").write_text("foo now\n", encoding="utf-8")
        (root / "new.md").write_text("foo new\n", encoding="utf-8")
        result = replacer.apply(request, preview.plan)
        assert [(n.path, n.status, n.reason) for n in result.notes] == [
            ("a/deep/two.md", "applied", None),
            ("a/one.md", "applied", None),
            ("b.md", "skipped", tr._REASON_NEW),
            ("new.md", "skipped", tr._REASON_NEW),
        ]
        assert _text(root, "b.md") == "foo now\n"
        assert _text(root, "new.md") == "foo new\n"

    def test_a_walked_note_deleted_since_the_preview_is_counted_missing(
        self, replacer: TextReplacer, root: Path
    ) -> None:
        request = _req(pattern="foo", replacement="baz")
        preview = replacer.preview(request)
        (root / "a" / "deep" / "two.md").unlink()
        result = replacer.apply(request, preview.plan)
        assert [(n.path, n.status) for n in result.notes] == [("a/one.md", "applied")]
        assert (result.applied, result.skipped, result.missing) == (1, 0, 1)

    def test_a_named_note_deleted_since_the_preview_is_skipped(
        self, replacer: TextReplacer, root: Path
    ) -> None:
        request = _req(
            pattern="foo", paths=("a/one.md", "a/deep/two.md", "b.md"), folders=()
        )
        preview = replacer.preview(request)
        (root / "a" / "deep" / "two.md").unlink()
        (root / "b.md").unlink()
        result = replacer.apply(request, preview.plan)
        assert [(n.path, n.status, n.reason) for n in result.notes] == [
            ("a/deep/two.md", "skipped", tr._REASON_CHANGED),
            ("a/one.md", "applied", None),
        ]
        assert result.missing == 0

    def test_a_named_note_whose_folder_became_a_file_is_skipped(
        self, replacer: TextReplacer, root: Path
    ) -> None:
        request = _req(pattern="foo", paths=("a/deep/two.md",), folders=())
        plan = replacer.preview(request).plan
        (root / "a" / "deep" / "two.md").unlink()
        (root / "a" / "deep").rmdir()
        (root / "a" / "deep").write_text("a file\n", encoding="utf-8")
        assert [n.status for n in replacer.apply(request, plan).notes] == ["skipped"]

    def test_a_named_path_that_became_a_folder_refuses_the_apply(
        self, replacer: TextReplacer, root: Path
    ) -> None:
        request = _req(pattern="foo", paths=("b.md",), folders=())
        preview = replacer.preview(request)
        (root / "b.md").unlink()
        (root / "b.md").mkdir()
        with pytest.raises(DocumentNotFoundError):
            replacer.apply(request, preview.plan)

    @pytest.mark.parametrize(
        "other",
        [
            {"pattern": "foo", "replacement": "qux"},
            {"pattern": "fo", "replacement": "baz"},
            {"pattern": "foo", "replacement": "baz", "regex": True},
            {"pattern": "foo", "replacement": "baz", "folders": ("a",)},
            {"pattern": "foo", "replacement": "baz", "paths": ("a/one.md",)},
        ],
        ids=["replacement", "pattern", "mode", "folders", "paths"],
    )
    def test_a_plan_for_other_arguments_refuses_the_whole_apply(
        self, replacer: TextReplacer, root: Path, other: dict[str, object]
    ) -> None:
        plan = replacer.preview(_req(pattern="foo", replacement="baz")).plan
        with pytest.raises(StalePlanError, match="Preview the same request again"):
            replacer.apply(_req(**other), plan)
        assert "foo" in _text(root, "a/one.md")

    @pytest.mark.parametrize(
        "mangle",
        [
            lambda _plan: "0" * 64,
            lambda plan: plan[:-3],
            lambda plan: plan[:-2] + ("AA" if plan[-2:] != "AA" else "BB"),
            lambda plan: plan + "!",
            lambda plan: plan.replace("rp2_", "rp1_"),
        ],
        ids=["old-digest", "truncated", "altered", "not-base64", "other-format"],
    )
    def test_a_malformed_or_altered_plan_refuses_the_whole_apply(
        self, replacer: TextReplacer, root: Path, mangle: Callable[[str], str]
    ) -> None:
        request = _req(pattern="foo", replacement="baz")
        plan = replacer.preview(request).plan
        with pytest.raises(StalePlanError, match="plan was altered"):
            replacer.apply(request, mangle(plan))
        assert "foo" in _text(root, "a/one.md")

    def test_a_plan_survives_a_new_replacer(self, manager: DocumentManager) -> None:
        request = _req(pattern="foo", replacement="baz")
        plan = TextReplacer(manager).preview(request).plan
        assert TextReplacer(manager).apply(request, plan).applied == 2

    def test_refused_notes_are_reported_and_left_alone(
        self, replacer: TextReplacer, root: Path
    ) -> None:
        (root / "bin.md").write_bytes(b"\xff foo")
        request = _req(pattern="foo")
        result = replacer.apply(request, replacer.preview(request).plan)
        assert ("bin.md", "refused", "not UTF-8 text") in [
            (n.path, n.status, n.reason) for n in result.notes
        ]
        assert (root / "bin.md").read_bytes() == b"\xff foo"

    @pytest.mark.parametrize(
        ("error", "status", "reason"),
        [
            (ConcurrentModificationError("n", "a", "b"), "skipped", "changed since"),
            (DocumentNotFoundError("gone"), "skipped", "changed since"),
            (SubmodulePathError("nested"), "refused", "nested repository"),
        ],
    )
    def test_a_write_refusal_is_a_note_outcome(
        self,
        manager: DocumentManager,
        monkeypatch: pytest.MonkeyPatch,
        error: Exception,
        status: str,
        reason: str,
    ) -> None:
        replacer = TextReplacer(manager)
        request = _req(pattern="foo", paths=("a/one.md",), folders=())
        preview = replacer.preview(request)

        def refuse(_path: str, _content: str, *, if_match: str) -> None:
            del if_match
            raise error

        monkeypatch.setattr(manager, "rewrite", refuse)
        result = replacer.apply(request, preview.plan)
        assert [n.status for n in result.notes] == [status]
        assert reason in (result.notes[0].reason or "")

    def test_a_note_changed_after_the_recompute_is_skipped(
        self, manager: DocumentManager, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        replacer = TextReplacer(manager)
        request = _req(pattern="foo", replacement="baz")
        preview = replacer.preview(request)
        real = manager.rewrite
        two = root / "a" / "deep" / "two.md"

        def race(path: str, content: str, *, if_match: str) -> None:
            if path == "a/deep/two.md":
                two.write_text("foo raced\n", encoding="utf-8")
            real(path, content, if_match=if_match)

        monkeypatch.setattr(manager, "rewrite", race)
        result = replacer.apply(request, preview.plan)
        assert [(n.path, n.status) for n in result.notes] == [
            ("a/deep/two.md", "skipped"),
            ("a/one.md", "applied"),
        ]
        assert two.read_text(encoding="utf-8") == "foo raced\n"

    def test_upkeep_runs_after_each_write_outside_the_lock(self, root: Path) -> None:
        lock = threading.RLock()
        manager = document_manager(root, _NOTES, read_only=False, write_lock=lock)
        seen: list[tuple[str, bool]] = []

        def lock_is_free() -> bool:
            free: list[bool] = []

            def probe() -> None:
                got = lock.acquire(blocking=False)
                free.append(got)
                if got:
                    lock.release()

            thread = threading.Thread(target=probe)
            thread.start()
            thread.join()
            return free[0]

        replacer = TextReplacer(
            manager, after_write=lambda p: seen.append((p, lock_is_free()))
        )
        request = _req(pattern="foo")
        replacer.apply(request, replacer.preview(request).plan)
        assert seen == [("a/deep/two.md", True), ("a/one.md", True)]

    def test_a_fault_stops_the_apply(
        self, manager: DocumentManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        written: list[str] = []
        replacer = TextReplacer(manager, after_write=written.append)
        real = manager.rewrite

        def fail_second(path: str, content: str, *, if_match: str) -> None:
            if path == "a/one.md":
                raise OSError("disk full")
            real(path, content, if_match=if_match)

        monkeypatch.setattr(manager, "rewrite", fail_second)
        request = _req(pattern="foo")
        plan = replacer.preview(request).plan
        with pytest.raises(OSError, match="disk full"):
            replacer.apply(request, plan)
        assert written == ["a/deep/two.md"]


@pytest.mark.medium  # the vault's writer thread
def test_a_vault_without_okf_replaces_in_a_reserved_file(root: Path) -> None:
    root.mkdir()
    (root / "index.md").write_text("# Root\n\nfoo listing\n", encoding="utf-8")
    vault = Vault(source_dir=root, settings=VaultSettings(read_only=False))
    try:
        preview = vault.writer.preview_replace(_req(pattern="foo"))
    finally:
        vault.close()
    assert [n.path for n in preview.notes] == ["index.md"]
    assert preview.refused == []


@pytest.mark.medium  # the vault's writer thread, which also keeps the logs
def test_a_vault_runs_the_upkeep_of_an_edit_after_each_note(tmp_path: Path) -> None:
    (tmp_path / "a" / "x").mkdir(parents=True)
    (tmp_path / "index.md").write_text(
        '---\nokf_version: "0.3"\ntitle: Root\n---\n# Root\n', encoding="utf-8"
    )
    for path in ("a/x/one.md", "a/two.md"):
        (tmp_path / path).write_text(
            "---\ntype: guide\ntitle: T\n---\nfoo body\n", encoding="utf-8"
        )
    settings = VaultSettings(
        read_only=False,
        okf_mode="on",
        okf_write=True,
        okf_maintain_index=True,
        okf_generated_indexes=("**",),
        okf_maintain_log=True,
    )
    vault = Vault(source_dir=tmp_path, settings=settings)
    try:
        vault.index.build_index()
        request = _req(pattern="foo", replacement="bar")
        plan = vault.writer.preview_replace(request).plan
        assert vault.writer.apply_replace(request, plan).applied == 2
        wait_for_writer_drain(vault)
    finally:
        vault.close()
    for folder, note in (("a/x", "one.md"), ("a", "two.md")):
        log = _text(tmp_path, f"{folder}/log.md")
        assert log.count("**Update**") == 1
        assert note in log
    post = fm.loads(_text(tmp_path, "a/x/one.md"))
    assert post.content == "bar body"
    assert "at" in post.metadata["generated"]
