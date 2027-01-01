"""Tests for markdown_vault_core.utils.links."""

from __future__ import annotations

import pytest

from markdown_vault_core.utils.links import (
    apply_link_replacement,
    compute_new_raw_target,
)

# ---------------------------------------------------------------------------
# compute_new_raw_target
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestComputeNewRawTarget:
    def test_wikilink_without_md_extension(self) -> None:
        result = compute_new_raw_target(
            link_type="wikilink",
            raw_target="old-note",
            fragment=None,
            new_path="notes/new-note.md",
        )
        # Should strip .md since original didn't have it
        assert result == "notes/new-note"

    def test_wikilink_with_md_extension(self) -> None:
        result = compute_new_raw_target(
            link_type="wikilink",
            raw_target="old-note.md",
            fragment=None,
            new_path="notes/new-note.md",
        )
        assert result == "notes/new-note.md"

    def test_wikilink_with_fragment(self) -> None:
        result = compute_new_raw_target(
            link_type="wikilink",
            raw_target="old-note#heading",
            fragment="heading",
            new_path="new-note.md",
        )
        # original has no .md before #
        assert result == "new-note#heading"

    def test_markdown_link_root_relative(self) -> None:
        result = compute_new_raw_target(
            link_type="markdown",
            raw_target="notes/old.md",
            fragment=None,
            new_path="notes/new.md",
            source_path="index.md",
            old_path="notes/old.md",
        )
        # raw_target matches old_path, so root-relative
        assert result == "notes/new.md"

    def test_markdown_link_source_relative(self) -> None:
        result = compute_new_raw_target(
            link_type="markdown",
            raw_target="../archive/old.md",
            fragment=None,
            new_path="archive/new.md",
            source_path="docs/index.md",
            old_path="archive/old.md",
        )
        # raw_target != old_path, so recompute relative
        assert result == "../archive/new.md"

    def test_markdown_link_leading_slash_root_relative(self) -> None:
        """A leading-slash link keeps its leading slash (#1105).

        `/folder/note.md` is the spelling OKF recommends and its migration
        tooling emits. It never equals `old_path` (which carries no leading
        slash), so it used to fall into the relative-to-source branch and be
        rewritten as a bare filename, undoing the vault's link conformance on
        any rename or folder move.
        """
        result = compute_new_raw_target(
            link_type="markdown",
            raw_target="/0-Inbox/x/beta.md",
            fragment=None,
            new_path="0-Inbox/x/delta.md",
            source_path="0-Inbox/x/alpha.md",
            old_path="0-Inbox/x/beta.md",
        )
        assert result == "/0-Inbox/x/delta.md"

    def test_markdown_link_leading_slash_across_directories(self) -> None:
        """The leading-slash shape survives a move to another directory."""
        result = compute_new_raw_target(
            link_type="markdown",
            raw_target="/a/target.md",
            fragment=None,
            new_path="b/target.md",
            source_path="c/src.md",
            old_path="a/target.md",
        )
        assert result == "/b/target.md"

    def test_markdown_link_leading_slash_with_fragment(self) -> None:
        """The fragment rides along on the leading-slash shape."""
        result = compute_new_raw_target(
            link_type="markdown",
            raw_target="/notes/old.md#section",
            fragment="section",
            new_path="notes/new.md",
            source_path="index.md",
            old_path="notes/old.md",
        )
        assert result == "/notes/new.md#section"

    def test_reference_link_leading_slash_root_relative(self) -> None:
        """Reference definitions share the markdown branch, and its shapes."""
        result = compute_new_raw_target(
            link_type="reference",
            raw_target="/notes/old.md",
            fragment=None,
            new_path="notes/new.md",
            source_path="index.md",
            old_path="notes/old.md",
        )
        assert result == "/notes/new.md"

    def test_reference_link(self) -> None:
        result = compute_new_raw_target(
            link_type="reference",
            raw_target="notes/old.md",
            fragment=None,
            new_path="notes/new.md",
            source_path="index.md",
            old_path="notes/old.md",
        )
        assert result == "notes/new.md"

    def test_markdown_link_with_fragment(self) -> None:
        result = compute_new_raw_target(
            link_type="markdown",
            raw_target="old.md#section",
            fragment="section",
            new_path="new.md",
            source_path="index.md",
            old_path="old.md",
        )
        # raw_target (old.md#section) split on # gives old.md != old.md? No,
        # raw_path_part = old.md, old_path = old.md => root-relative
        assert result == "new.md#section"

    def test_wikilink_case_insensitive_md(self) -> None:
        result = compute_new_raw_target(
            link_type="wikilink",
            raw_target="old-note.MD",
            fragment=None,
            new_path="new-note.md",
        )
        # .MD endswith check is case-insensitive
        assert result == "new-note.md"


# ---------------------------------------------------------------------------
# apply_link_replacement
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestApplyLinkReplacement:
    def test_markdown_link(self) -> None:
        content = "See [my link](old.md) for details."
        result = apply_link_replacement(content, "markdown", "old.md", "new.md")
        assert result == "See [my link](new.md) for details."

    def test_markdown_link_with_title(self) -> None:
        content = '[link](old.md "My Title")'
        result = apply_link_replacement(content, "markdown", "old.md", "new.md")
        assert result == '[link](new.md "My Title")'

    def test_markdown_image_not_affected(self) -> None:
        content = "![alt](old.md)"
        result = apply_link_replacement(content, "markdown", "old.md", "new.md")
        # Image links should NOT be replaced
        assert result == "![alt](old.md)"

    def test_wikilink(self) -> None:
        content = "See [[old-note]] for details."
        result = apply_link_replacement(content, "wikilink", "old-note", "new-note")
        assert result == "See [[new-note]] for details."

    def test_wikilink_alias_preserved(self) -> None:
        content = "See [[old-note|display text]] for details."
        result = apply_link_replacement(content, "wikilink", "old-note", "new-note")
        assert result == "See [[new-note|display text]] for details."

    def test_reference_link(self) -> None:
        content = "[ref]: old.md\nSee [ref] for details."
        result = apply_link_replacement(content, "reference", "old.md", "new.md")
        assert "[ref]: new.md" in result

    def test_reference_link_with_title(self) -> None:
        content = '[ref]: old.md "Title"'
        result = apply_link_replacement(content, "reference", "old.md", "new.md")
        assert result == '[ref]: new.md "Title"'

    def test_unknown_link_type_returns_unchanged(self) -> None:
        content = "some content"
        result = apply_link_replacement(content, "unknown", "old", "new")
        assert result == content

    def test_multiple_occurrences(self) -> None:
        content = "[[old]] and [[old]]"
        result = apply_link_replacement(content, "wikilink", "old", "new")
        assert result == "[[new]] and [[new]]"


@pytest.mark.small
@pytest.mark.parametrize(
    ("link_type", "content", "expected"),
    [
        ("markdown", "[a](a.md) [b](b.md)", "[a](b.md) [b](a.md)"),
        ("reference", "[a]: a.md\n[b]: b.md\n", "[a]: b.md\n[b]: a.md\n"),
        ("wikilink", "[[a.md|A]] [[b.md]]", "[[b.md|A]] [[a.md]]"),
        ("wikilink", r"[[a.md\|A]]", r"[[b.md\|A]]"),
        ("wikilink", "[[ a.md |A]]", "[[ b.md |A]]"),
        ("wikilink", "[[a.md|multi\nline]]", "[[b.md|multi\nline]]"),
        ("reference", "  [r]: a.md\n", "  [r]: b.md\n"),
        ("reference", r"  [r\]x]: a.md" + "\n", r"  [r\]x]: b.md" + "\n"),
        ("reference", "  [r]:\n  a.md\n", "  [r]:\n  b.md\n"),
        (
            "reference",
            "[r]: a.md\n`[r]: a.md`\n```md\n[r]: a.md\n```\n",
            "[r]: b.md\n`[r]: a.md`\n```md\n[r]: a.md\n```\n",
        ),
        (
            "markdown",
            '[x](a.md "a `title` survives")\n`[x](a.md)`\n```md\n[x](a.md)\n```\n',
            '[x](b.md "a `title` survives")\n`[x](a.md)`\n```md\n[x](a.md)\n```\n',
        ),
    ],
)
def test_batch_rewrites_swap_original_destinations(
    link_type: str, content: str, expected: str
) -> None:
    from markdown_vault_core.utils.links import rewrite_link_destinations

    assert (
        rewrite_link_destinations(content, link_type, {"a.md": "b.md", "b.md": "a.md"})[
            0
        ]
        == expected
    )
