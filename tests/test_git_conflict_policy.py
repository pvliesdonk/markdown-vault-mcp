"""What a conflicted pull decides, with no engine and no git behind it (#2742)."""

from __future__ import annotations

import datetime
import json
import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core.git._engine import Conflict, Standing, Stored
from markdown_vault_core.git.conflict import (
    ConflictNotResolved,
    Resolution,
    conflict_message,
    resolve_conflicts,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.small

# What ``write_conflict_files`` wrote for these inputs before the policy
# replaced it on the pull path, captured by running it.
_EXPECTED: dict[str, Any] = json.loads(
    (
        Path(__file__).parent / "fixtures" / "conflict_frontmatter_expected.json"
    ).read_text(encoding="utf-8")
)
_WHEN = datetime.datetime.fromisoformat(_EXPECTED["when"])
_STAMP = "20261208-093015"
_DATE = "2026-12-08T09:30:15+00:00"
_OURS = Stored("ours", "100644")
_THEIRS = Stored("theirs", "100755")


def _decide(
    conflict: Conflict,
    ours: bytes | None = None,
    theirs: bytes | None = None,
    taken: tuple[str, ...] = (),
) -> Resolution:
    """Resolve one conflict whose two sides hold *ours* and *theirs*."""
    stored = {"ours": ours, "theirs": theirs}

    def read(object_id: str) -> bytes:
        data = stored[object_id]
        assert data is not None, f"the policy read {object_id}"
        return data

    return resolve_conflicts([conflict], read, lambda path: path in taken, _WHEN)


@pytest.mark.parametrize("case", _EXPECTED["cases"], ids=lambda case: case["name"])
def test_a_note_is_marked_as_the_earlier_resolver_marked_it(
    case: dict[str, str],
) -> None:
    conflict = Conflict(case["path"], "contents", None, _OURS, _THEIRS)

    decided = _decide(conflict, case["here"].encode(), case["there"].encode())

    assert decided == Resolution(
        (
            Standing(case["path"], content=case["original"].encode()),
            Standing(case["sibling_path"], content=case["sibling"].encode()),
        ),
        (case["sibling_path"],),
    )


def test_the_revision_says_what_the_earlier_one_said() -> None:
    siblings = [case["sibling_path"] for case in _EXPECTED["cases"]]

    assert conflict_message(siblings) == _EXPECTED["message"].rstrip("\n")


@pytest.mark.parametrize(
    "path", ["image.png", "archive.tar.gz", "Makefile", "notes.MD", ".md"]
)
def test_a_file_that_is_no_note_is_kept_as_stored_and_never_read(path: str) -> None:
    decided = _decide(Conflict(path, "contents", None, _OURS, _THEIRS))

    (sibling,) = decided.siblings
    assert decided.standing == (Standing(path, _THEIRS), Standing(sibling, _OURS))


def test_the_sibling_is_named_after_the_stem_in_the_same_directory() -> None:
    names = {
        "image.png": f"image.conflict-mcp-{_STAMP}.png",
        "a/b/archive.tar.gz": f"a/b/archive.tar.conflict-mcp-{_STAMP}.gz",
        "dir/Makefile": f"dir/Makefile.conflict-mcp-{_STAMP}",
        ".gitignore": f".gitignore.conflict-mcp-{_STAMP}",
    }
    for path, sibling in names.items():
        decided = _decide(Conflict(path, "contents", None, _OURS, _THEIRS))
        assert decided.siblings == (sibling,)


@pytest.mark.parametrize(
    ("ours", "theirs"),
    [(b"\xff\xfe local", b"remote\n"), (b"local\n", b"caf\xe9\n")],
    ids=["ours", "theirs"],
)
def test_a_note_that_is_not_utf8_on_either_side_is_kept_as_stored(
    ours: bytes, theirs: bytes
) -> None:
    decided = _decide(Conflict("n.md", "contents", None, _OURS, _THEIRS), ours, theirs)

    assert decided.standing == (
        Standing("n.md", _THEIRS),
        Standing(f"n.conflict-mcp-{_STAMP}.md", _OURS),
    )


def test_a_note_with_crlf_endings_keeps_them() -> None:
    ours = b"---\r\ntitle: Ours\r\n---\r\n\r\nline one\r\nline two\r\n"
    theirs = b"remote one\r\nremote two\r\n"

    decided = _decide(Conflict("n.md", "contents", None, _OURS, _THEIRS), ours, theirs)

    sibling = f"n.conflict-mcp-{_STAMP}.md"
    assert decided.standing == (
        Standing(
            "n.md",
            content=(
                f"---\r\nx-markdown-vault-mcp-conflict-with: {sibling}\r\n"
                f"x-markdown-vault-mcp-conflict-date: '{_DATE}'\r\n---\r\n\r\n"
                "remote one\r\nremote two"
            ).encode(),
        ),
        Standing(
            sibling,
            content=(
                "---\r\ntitle: Ours\r\nx-markdown-vault-mcp-conflict-with: n.md\r\n"
                f"x-markdown-vault-mcp-conflict-date: '{_DATE}'\r\n---\r\n\r\n"
                "line one\r\nline two"
            ).encode(),
        ),
    )


def test_a_note_with_mixed_endings_comes_out_with_lf() -> None:
    decided = _decide(
        Conflict("n.md", "contents", None, _OURS, _THEIRS), b"a\r\nb\nc\n", b"r\n"
    )

    kept = decided.standing[1].content
    assert kept is not None and kept.endswith(b"---\n\na\nb\nc")


def test_a_byte_order_mark_is_not_part_of_the_note() -> None:
    decided = _decide(
        Conflict("n.md", "contents", None, _OURS, _THEIRS),
        b"\xef\xbb\xbf---\ntitle: Ours\n---\nbody\n",
        b"remote\n",
    )

    kept = decided.standing[1].content
    assert kept is not None and kept.startswith(b"---\ntitle: Ours\n")


_UNREADABLE = b"\xef\xbb\xbf---\r\ntitle: [unclosed\r\n---\r\n\r\nbody\r\n\r\n"


def test_a_local_version_with_unreadable_frontmatter_is_kept_as_stored(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """New keys would push the author's own into the body (#2553)."""
    with caplog.at_level(logging.WARNING, logger="markdown_vault_core.git"):
        decided = _decide(
            Conflict("n.md", "contents", None, _OURS, _THEIRS),
            _UNREADABLE,
            b"theirs\n",
        )

    sibling = f"n.conflict-mcp-{_STAMP}.md"
    original, kept = decided.standing
    assert kept == Standing(sibling, _OURS)
    assert original.content is not None
    assert f"conflict-with: {sibling}\n".encode() in original.content
    assert [(r.msg.split()[0], r.args) for r in caplog.records] == [
        ("git_conflict_note_left_unmarked", (sibling,))
    ]


def test_a_remote_version_with_unreadable_frontmatter_stands_as_stored(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="markdown_vault_core.git"):
        decided = _decide(
            Conflict("n.md", "contents", None, _OURS, _THEIRS), b"ours\n", _UNREADABLE
        )

    original, kept = decided.standing
    assert original == Standing("n.md", _THEIRS)
    assert kept.content is not None
    assert b"conflict-with: n.md\n" in kept.content
    assert [(r.msg.split()[0], r.args) for r in caplog.records] == [
        ("git_conflict_note_left_unmarked", ("n.md",))
    ]


@pytest.mark.parametrize(
    "note",
    [
        pytest.param(b"---\n# a comment\n---\nbody\n", id="a-comment"),
        pytest.param(b"---\ntitle: x\nno closing line\n", id="never-closed"),
        pytest.param(b'{\n"a": 1,\n}\nbody\n', id="json-that-does-not-parse"),
        pytest.param(b"---\na: !!timestamp foo\n---\nbody\n", id="a-bad-timestamp"),
    ],
)
def test_frontmatter_that_cannot_be_rewritten_is_kept_as_stored(note: bytes) -> None:
    """The parser drops a comment without an error, and the note lost it."""
    decided = _decide(
        Conflict("n.md", "contents", None, _OURS, _THEIRS), note, b"theirs\n"
    )

    assert decided.standing[1] == Standing(f"n.conflict-mcp-{_STAMP}.md", _OURS)


def test_a_note_that_starts_with_text_between_two_rules_gets_the_keys() -> None:
    note = b"---\n- a\n- b\n---\nbody\n"

    decided = _decide(
        Conflict("n.md", "contents", None, _OURS, _THEIRS), note, b"theirs\n"
    )

    kept = decided.standing[1].content
    assert kept is not None
    assert b"conflict-with: n.md\n" in kept
    assert kept.rstrip().endswith(note.rstrip())


@pytest.fixture
def default_recursion_limit() -> Iterator[None]:
    """Python's own limit, which mypy raises when another test runs it here."""
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(1000)
    yield
    sys.setrecursionlimit(limit)


@pytest.mark.usefixtures("default_recursion_limit")
def test_frontmatter_nested_too_deep_to_write_is_kept_as_stored() -> None:
    note = b"---\na: " + b"[" * 500 + b"]" * 500 + b"\n---\nbody\n"

    decided = _decide(
        Conflict("n.md", "contents", None, _OURS, _THEIRS), note, b"theirs\n"
    )

    assert decided.standing[1] == Standing(f"n.conflict-mcp-{_STAMP}.md", _OURS)


@pytest.mark.parametrize("note", [b"---\n---\nbody\n", b"---\n\n---\nbody\n"])
def test_an_empty_block_gets_the_keys(note: bytes) -> None:
    decided = _decide(
        Conflict("n.md", "contents", None, _OURS, _THEIRS), note, b"theirs\n"
    )

    assert (
        decided.standing[1].content
        == (
            "---\nx-markdown-vault-mcp-conflict-with: n.md\n"
            f"x-markdown-vault-mcp-conflict-date: '{_DATE}'\n---\n\nbody"
        ).encode()
    )


@pytest.mark.parametrize("key", ["content: x", "handler: x", "2025: 400"])
def test_a_property_of_any_name_is_kept_beside_the_keys(key: str) -> None:
    """#2951: such a note could not be read, or lost ``handler``."""
    decided = _decide(
        Conflict("n.md", "contents", None, _OURS, _THEIRS),
        f"---\n{key}\n---\nbody\n".encode(),
        b"theirs\n",
    )

    assert (
        decided.standing[1].content
        == (
            f"---\n{key}\nx-markdown-vault-mcp-conflict-with: n.md\n"
            f"x-markdown-vault-mcp-conflict-date: '{_DATE}'\n---\n\nbody"
        ).encode()
    )


def test_an_unreadable_note_the_other_copy_removed_is_kept_as_stored() -> None:
    decided = _decide(Conflict("n.md", "removed", _OURS, _OURS, None), _UNREADABLE)

    assert decided.standing == (
        Standing("n.md"),
        Standing(f"n.conflict-mcp-{_STAMP}.md", _OURS),
    )


def test_a_file_the_other_copy_removed_is_gone_and_kept_beside() -> None:
    decided = _decide(Conflict("doc/old.pdf", "removed", _OURS, _OURS, None))

    sibling = f"doc/old.conflict-mcp-{_STAMP}.pdf"
    assert decided == Resolution(
        (Standing("doc/old.pdf"), Standing(sibling, _OURS)), (sibling,)
    )


def test_a_note_the_other_copy_removed_is_kept_with_the_keys() -> None:
    decided = _decide(Conflict("old.md", "removed", _OURS, _OURS, None), b"ours\n")

    sibling = f"old.conflict-mcp-{_STAMP}.md"
    marked = (
        "---\nx-markdown-vault-mcp-conflict-with: old.md\n"
        f"x-markdown-vault-mcp-conflict-date: '{_DATE}'\n---\n\nours"
    )
    assert decided == Resolution(
        (Standing("old.md"), Standing(sibling, content=marked.encode())), (sibling,)
    )


def test_a_note_that_is_not_utf8_and_was_removed_there_is_kept_as_stored() -> None:
    decided = _decide(Conflict("old.md", "removed", _OURS, _OURS, None), b"\xff")

    assert decided.standing == (
        Standing("old.md"),
        Standing(f"old.conflict-mcp-{_STAMP}.md", _OURS),
    )


@pytest.mark.parametrize("path", ["back.md", "back.png"])
def test_a_file_this_copy_removed_stands_as_the_other_copy_has_it(path: str) -> None:
    decided = _decide(Conflict(path, "removed", _OURS, None, _THEIRS))

    assert decided == Resolution((Standing(path, _THEIRS),), ())


@pytest.mark.parametrize(
    "conflict",
    [
        Conflict("a.md", "other", _OURS, None, None, "renamed on both sides"),
        Conflict("a.md", "other", None, _OURS, _THEIRS, "distinct modes"),
        Conflict("a.md", "contents", None, _OURS, None, "half a file"),
        Conflict("a.md", "contents", None, None, _THEIRS, "half a file"),
        Conflict("a.md", "removed", _OURS, _OURS, _THEIRS, "removed by nobody"),
        Conflict("a.md", "removed", _OURS, None, None, "removed by both"),
    ],
)
def test_any_other_conflict_is_not_decided(conflict: Conflict) -> None:
    with pytest.raises(ConflictNotResolved) as raised:
        _decide(conflict)

    assert str(raised.value) == f"a.md: {conflict.description}"


def test_a_conflict_with_no_account_is_named_by_its_kind() -> None:
    with pytest.raises(ConflictNotResolved, match=r"^a\.md: a conflict of kind other$"):
        _decide(Conflict("a.md", "other", None, None, None))


def test_one_undecided_conflict_decides_nothing_for_the_others() -> None:
    conflicts = [
        Conflict("a.png", "contents", None, _OURS, _THEIRS),
        Conflict("b.md", "other", None, None, None, "a directory in the way"),
    ]

    with pytest.raises(ConflictNotResolved):
        resolve_conflicts(conflicts, lambda _id: b"", lambda _path: False, _WHEN)


def test_a_sibling_name_that_is_taken_gets_the_next_number() -> None:
    conflict = Conflict("a/n.png", "contents", None, _OURS, _THEIRS)
    first = f"a/n.conflict-mcp-{_STAMP}.png"
    second = f"a/n.conflict-mcp-{_STAMP}-2.png"

    assert _decide(conflict, taken=(first,)).siblings == (second,)
    assert _decide(conflict, taken=(first, second)).siblings == (
        f"a/n.conflict-mcp-{_STAMP}-3.png",
    )


def test_a_note_points_at_the_sibling_it_was_given() -> None:
    conflict = Conflict("n.md", "contents", None, _OURS, _THEIRS)
    second = f"n.conflict-mcp-{_STAMP}-2.md"

    decided = _decide(
        conflict, b"ours\n", b"theirs\n", (f"n.conflict-mcp-{_STAMP}.md",)
    )

    original = decided.standing[0].content
    assert decided.siblings == (second,)
    assert original is not None
    assert f"x-markdown-vault-mcp-conflict-with: {second}\n".encode() in original


def test_the_siblings_of_one_pull_share_its_time() -> None:
    conflicts = [
        Conflict("a.png", "contents", None, _OURS, _THEIRS),
        Conflict("b/a.png", "contents", None, _OURS, _THEIRS),
    ]

    decided = resolve_conflicts(conflicts, lambda _id: b"", lambda _path: False, _WHEN)

    assert decided.siblings == (
        f"a.conflict-mcp-{_STAMP}.png",
        f"b/a.conflict-mcp-{_STAMP}.png",
    )
