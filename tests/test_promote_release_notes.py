"""Promoting the staged release notes to the page of their release series.

The promotion itself takes and returns text. Which files it reads is decided
in ``plan_promotion``, and the script writes and stages them.
"""

from __future__ import annotations

import importlib
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

from scripts.promote_release_notes import (
    PromotionError,
    PromotionPlan,
    _opening_fence,
    apply_plan,
    main,
    normalize_target,
    plan_promotion,
    promote_new_page,
    promote_patch_page,
)

NEXT = """# Next release

<!-- notes-range-end: 0123456789abcdef0123456789abcdef01234567 -->

<!-- RELEASE-SUMMARY NEXT START -->
Operators can now rotate credentials without restarting the server.
<!-- RELEASE-SUMMARY NEXT END -->

## Credential rotation

The server reloads credentials after the configured interval ([#42](https://github.com/example/project/issues/42)).
"""

INDEX = """# Release Notes

<!-- RELEASE-PAGES-START: newest series first; one list entry per page.
     The first real entry replaces the placeholder line below. -->
No release pages yet. The first entry appears with the first stable
release cut after this project adopted release-notes pages.
<!-- RELEASE-PAGES-END -->
"""

INDEX_WITH_EXISTING = """# Release Notes

<!-- RELEASE-PAGES-START: newest series first; one list entry per page.
     The first real entry replaces the placeholder line below. -->
- [2.3](2.3.md)
<!-- RELEASE-PAGES-END -->
"""


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def canonical(tag: str = "v2.4.0") -> str:
    return f"""# 2.4

<!-- notes-range-end: 1111111111111111111111111111111111111111 -->

<!-- RELEASE-SUMMARY {tag} START -->
Existing reviewed summary.
<!-- RELEASE-SUMMARY {tag} END -->

## Existing theme

Existing evidence.

<!-- PATCH-RELEASES-START -->
<!-- PATCH-RELEASES-END -->
"""


def with_patch(tag: str) -> str:
    section = f"""## {tag}

<!-- RELEASE-SUMMARY {tag} START -->
Earlier patch summary.
<!-- RELEASE-SUMMARY {tag} END -->

### Earlier patch theme

Earlier patch evidence.

"""
    return canonical().replace(
        "<!-- PATCH-RELEASES-END -->", section + "<!-- PATCH-RELEASES-END -->"
    )


ROOT = Path("/repository")
PAGE = ROOT / "docs/releases/2.4.md"
INDEX_PAGE = ROOT / "docs/releases/index.md"
STAGED_PAGE = ROOT / "docs/releases/next.md"


def promote_new(index: str = INDEX, staged: str = NEXT) -> PromotionPlan:
    """The plan for v2.4.0, the first release of its series."""
    return promote_new_page(ROOT, normalize_target("2.4.0"), staged, index)


def promote_patch(version: str, page: str, staged: str = NEXT) -> str:
    """The page of the 2.4 series after *staged* is promoted into it."""
    plan = promote_patch_page(ROOT, normalize_target(version), staged, page)
    assert plan.deletes == (STAGED_PAGE,)
    return plan.writes[PAGE]


def snapshot(root: Path) -> dict[Path, bytes]:
    return {
        path.relative_to(root): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and ".git" not in path.parts
    }


def init_repository(root: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(
        ["git", "config", "user.email", "tests@example.com"], cwd=root, check=True
    )
    subprocess.run(
        ["git", "config", "user.name", "Release Notes Tests"],
        cwd=root,
        check=True,
    )
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "fixtures"], cwd=root, check=True)


def cached_status(root: Path, *, detect_renames: bool = True) -> list[str]:
    arguments = ["git", "diff", "--cached", "--name-status"]
    if not detect_renames:
        arguments.append("--no-renames")
    return subprocess.run(
        arguments,
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()


@pytest.mark.small
@pytest.mark.parametrize(
    ("version", "tag", "minor"),
    [
        ("2.4.0", "v2.4.0", "2.4"),
        ("v2.4.0", "v2.4.0", "2.4"),
        ("2.4.0-rc.3", "v2.4.0", "2.4"),
        ("2.4.0-rc.0", "v2.4.0", "2.4"),
    ],
)
def test_normalize_target(version: str, tag: str, minor: str) -> None:
    target = normalize_target(version)
    assert (target.tag, target.minor, target.page) == (
        tag,
        minor,
        Path("docs/releases/2.4.md"),
    )


@pytest.mark.medium
def test_target_present_without_next_is_a_noop(tmp_path: Path) -> None:
    write(tmp_path / "docs/releases/2.4.md", canonical())
    plan = plan_promotion(tmp_path, "2.4.0-rc.2")
    assert plan.writes == {}
    assert plan.deletes == ()
    assert plan.stage_paths == ()


@pytest.mark.medium
def test_missing_target_with_next_plans_promotion(tmp_path: Path) -> None:
    write(tmp_path / "docs/releases/next.md", NEXT)
    write(tmp_path / "docs/releases/index.md", INDEX)
    plan = plan_promotion(tmp_path, "2.4.0-rc.1")
    assert tmp_path / "docs/releases/2.4.md" in plan.writes
    assert plan.deletes == (tmp_path / "docs/releases/next.md",)


@pytest.mark.medium
def test_missing_target_and_next_refuses(tmp_path: Path) -> None:
    with pytest.raises(PromotionError, match="no reviewed release notes"):
        plan_promotion(tmp_path, "2.4.0")


@pytest.mark.medium
def test_a_new_series_needs_the_index(tmp_path: Path) -> None:
    write(tmp_path / "docs/releases/next.md", NEXT)
    with pytest.raises(PromotionError, match=r"index\.md is required"):
        plan_promotion(tmp_path, "2.4.0")


@pytest.mark.medium
def test_target_and_next_together_refuse(tmp_path: Path) -> None:
    write(tmp_path / "docs/releases/2.4.md", canonical())
    write(tmp_path / "docs/releases/next.md", NEXT)
    with pytest.raises(PromotionError, match="ambiguous"):
        plan_promotion(tmp_path, "2.4.0-rc.2")


@pytest.mark.small
@pytest.mark.parametrize(
    "version",
    ["", "2.4", "02.4.0", "2.04.0", "2.4.00", "2.4.0-rc.01", "2.4.0-beta.1"],
)
def test_invalid_release_version_refuses(version: str) -> None:
    with pytest.raises(PromotionError, match="invalid release version"):
        normalize_target(version)


@pytest.mark.small
def test_new_minor_page_promotion() -> None:
    plan = promote_new()

    assert (
        plan.writes[PAGE]
        == """---
description: "Release notes for the 2.4 series, with the steps to upgrade to it."
kind: how-to
---

# 2.4

<!-- notes-range-end: 0123456789abcdef0123456789abcdef01234567 -->

<!-- RELEASE-SUMMARY v2.4.0 START -->
Operators can now rotate credentials without restarting the server.
<!-- RELEASE-SUMMARY v2.4.0 END -->

## Credential rotation

The server reloads credentials after the configured interval ([#42](https://github.com/example/project/issues/42)).

<!-- PATCH-RELEASES-START -->
<!-- PATCH-RELEASES-END -->
"""
    )
    assert (
        plan.writes[INDEX_PAGE]
        == """# Release Notes

<!-- RELEASE-PAGES-START: newest series first; one list entry per page.
     The first real entry replaces the placeholder line below. -->
- [2.4](2.4.md)
<!-- RELEASE-PAGES-END -->
"""
    )


@pytest.mark.small
def test_new_minor_index_entry_precedes_existing_series() -> None:
    index = promote_new(INDEX_WITH_EXISTING).writes[INDEX_PAGE]

    assert index.index("-->\n- [2.4](2.4.md)") < index.index("- [2.3](2.3.md)")


INDEX_START = INDEX[INDEX.index("<!-- RELEASE-PAGES-START") : INDEX.index("No release")]
INDEX_END = "<!-- RELEASE-PAGES-END -->\n"
PLACEHOLDER = INDEX[INDEX.index("No release") : INDEX.index(INDEX_END)]


@pytest.mark.small
@pytest.mark.parametrize(
    ("index", "message"),
    [
        (INDEX_WITH_EXISTING.replace("2.3", "2.4"), r"already links to 2\.4\.md"),
        (INDEX.replace(INDEX_START, ""), "start must occur exactly once; found 0"),
        (INDEX + INDEX_START, "start must occur exactly once; found 2"),
        (INDEX.replace(INDEX_END, ""), "end must occur exactly once; found 0"),
        (INDEX + INDEX_END, "end must occur exactly once; found 2"),
        (INDEX_END + INDEX.replace(INDEX_END, ""), "START must precede END"),
        (INDEX + PLACEHOLDER, "placeholder must occur at most once"),
    ],
    ids=[
        "already-listed",
        "no-start",
        "second-start",
        "no-end",
        "second-end",
        "end-before-start",
        "second-placeholder",
    ],
)
def test_malformed_index_refuses(index: str, message: str) -> None:
    with pytest.raises(PromotionError, match=message):
        promote_new(index)


SUMMARY_START = "<!-- RELEASE-SUMMARY v2.4.0 START -->"
SUMMARY_END = "<!-- RELEASE-SUMMARY v2.4.0 END -->"


@pytest.mark.medium
@pytest.mark.parametrize(
    ("page", "message"),
    [
        (canonical() + canonical(), "exactly one complete START/END pair"),
        (canonical().replace(SUMMARY_END, ""), "exactly one complete START/END pair"),
        (
            canonical()
            .replace(SUMMARY_START, "@")
            .replace(SUMMARY_END, SUMMARY_START)
            .replace("@", SUMMARY_END),
            "START must precede END",
        ),
        (canonical().replace("Existing reviewed summary.", ""), "must not be empty"),
    ],
    ids=["second-block", "no-end", "end-before-start", "empty"],
)
def test_malformed_summary_of_the_target_refuses(
    tmp_path: Path, page: str, message: str
) -> None:
    write(tmp_path / "docs/releases/2.4.md", page)

    with pytest.raises(PromotionError, match=f"target summary.* {message}"):
        plan_promotion(tmp_path, "2.4.0")


@pytest.mark.medium
def test_target_summary_ignores_marker_examples_in_fenced_code(tmp_path: Path) -> None:
    fenced_example = f"""
```markdown
{SUMMARY_START}
Example text is not a second reviewed block.
{SUMMARY_END}
```
"""
    write(tmp_path / "docs/releases/2.4.md", canonical() + fenced_example)

    assert plan_promotion(tmp_path, "2.4.0").stage_paths == ()


@pytest.mark.small
def test_patch_section_is_inserted_before_patch_end() -> None:
    page = promote_patch("2.4.1-rc.1", canonical("v2.4.0"))

    assert "## v2.4.1\n" in page
    assert "### Credential rotation\n" in page
    assert page.index("## v2.4.1") < page.index("<!-- PATCH-RELEASES-END -->")
    assert "notes-range-end: 0123456789abcdef0123456789abcdef01234567" in page
    assert "notes-range-end: 1111111111111111111111111111111111111111" not in page


FRONT_MATTER = """---
description: "Release notes for the 2.4 series."
kind: how-to
---

"""


@pytest.mark.small
def test_new_minor_page_satisfies_the_docs_structure_check() -> None:
    # The structure check's W2 asks every published page for front matter,
    # and a release page is published (#759). Imported at run time so the
    # type check does not follow it into the script's own sys.path imports.
    structure = importlib.import_module("scripts.check_docs_structure")

    front = structure._front_matter(promote_new().writes[PAGE])
    assert front.get("description")
    assert front.get("kind") in structure.KINDS


@pytest.mark.small
def test_patch_promotion_keeps_the_page_front_matter() -> None:
    page = promote_patch("2.4.2", FRONT_MATTER + with_patch("v2.4.1"))

    assert page.startswith(FRONT_MATTER + "# 2.4\n")
    assert page.index("## v2.4.1") < page.index("## v2.4.2")


@pytest.mark.small
def test_front_matter_does_not_excuse_a_missing_title() -> None:
    with pytest.raises(PromotionError, match="title"):
        promote_patch("2.4.1", FRONT_MATTER + "Intro.\n\n" + canonical())


@pytest.mark.small
def test_next_watermark_must_be_standalone_metadata() -> None:
    watermark = "<!-- notes-range-end: 0123456789abcdef0123456789abcdef01234567 -->"

    with pytest.raises(PromotionError, match="watermark"):
        promote_patch(
            "2.4.1",
            canonical(),
            NEXT.replace(watermark, f"Inline example: {watermark}"),
        )


@pytest.mark.small
def test_extra_malformed_watermark_lookalike_refuses() -> None:
    with pytest.raises(PromotionError, match="watermark"):
        promote_patch(
            "2.4.1", canonical(), NEXT + "\n<!-- notes-range-end: not-a-commit -->\n"
        )


@pytest.mark.small
def test_malformed_backtick_opener_cannot_hide_extra_watermark() -> None:
    extra = "<!-- notes-range-end: 2222222222222222222222222222222222222222 -->"
    staged = NEXT + f"\n```markdown`invalid\n{extra}\n```\n"

    with pytest.raises(PromotionError, match="watermark"):
        promote_patch("2.4.1", canonical(), staged)


@pytest.mark.small
def test_fenced_only_canonical_watermark_refuses() -> None:
    watermark = "<!-- notes-range-end: 1111111111111111111111111111111111111111 -->"
    page = canonical().replace(watermark, "")
    page += f"\n```markdown\n{watermark}\n```\n"

    with pytest.raises(PromotionError, match="watermark"):
        promote_patch("2.4.1", page)


@pytest.mark.small
def test_fenced_watermark_example_survives_metadata_promotion() -> None:
    example = "<!-- notes-range-end: 2222222222222222222222222222222222222222 -->"
    staged = NEXT + f"\n```markdown\n{example}\n```\n"

    page = promote_patch("2.4.1", canonical(), staged)

    assert (
        page.count("<!-- notes-range-end: 0123456789abcdef0123456789abcdef01234567 -->")
        == 1
    )
    assert example in page
    assert "notes-range-end: 1111111111111111111111111111111111111111" not in page


@pytest.mark.small
@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_heading_conversion_ignores_fenced_code(fence: str) -> None:
    staged = NEXT + f"\n{fence}markdown\n## literal example\n{fence}\n"

    page = promote_patch("2.4.1", canonical("v2.4.0"), staged)

    assert "### Credential rotation" in page
    assert "## literal example" in page
    assert "### literal example" not in page


@pytest.mark.small
@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_heading_conversion_recognizes_three_space_indented_fences(fence: str) -> None:
    staged = NEXT + f"\n   {fence}markdown\n## literal example\n   {fence}\n"

    page = promote_patch("2.4.1", canonical("v2.4.0"), staged)

    assert "## literal example" in page
    assert "### literal example" not in page


@pytest.mark.small
@pytest.mark.parametrize(
    ("staged_heading", "promoted_heading"),
    [
        ("## Credential rotation", "### Credential rotation"),
        ("   ## Credential rotation", "   ### Credential rotation"),
        ("  ##\tCredential rotation", "  ###\tCredential rotation"),
        (" ## Credential rotation ##", " ### Credential rotation ##"),
    ],
)
def test_heading_conversion_preserves_commonmark_atx_indentation(
    staged_heading: str,
    promoted_heading: str,
) -> None:
    staged = NEXT.replace("## Credential rotation", staged_heading)

    page = promote_patch("2.4.1", canonical("v2.4.0"), staged)

    assert promoted_heading in page.splitlines()


@pytest.mark.small
def test_heading_conversion_leaves_the_deepest_level() -> None:
    page = promote_patch("2.4.1", canonical(), NEXT + "\n##### Five\n\n###### Six\n")

    assert "\n###### Five\n\n###### Six\n" in page


@pytest.mark.small
def test_patch_sections_remain_ascending_and_undated() -> None:
    page = promote_patch("2.4.2", with_patch("v2.4.1"))

    assert page.index("## v2.4.1") < page.index("## v2.4.2")
    assert "## v2.4.2 (" not in page


@pytest.mark.small
def test_indented_patch_sections_participate_in_order_validation() -> None:
    page = with_patch("v2.4.2").replace("## v2.4.2", "   ## v2.4.2 ###")

    with pytest.raises(PromotionError, match="ascending"):
        promote_patch("2.4.1", page)


@pytest.mark.small
def test_indented_patch_sections_participate_in_series_validation() -> None:
    page = with_patch("v9.9.1").replace("## v9.9.1", "  ## v9.9.1")

    with pytest.raises(PromotionError, match="canonical minor series"):
        promote_patch("2.4.2", page)


@pytest.mark.small
def test_out_of_order_patch_refuses() -> None:
    with pytest.raises(PromotionError, match="ascending"):
        promote_patch("2.4.1", with_patch("v2.4.2"))


@pytest.mark.small
def test_a_page_with_its_patches_out_of_order_refuses() -> None:
    page = with_patch("v2.4.2").replace(
        "<!-- PATCH-RELEASES-END -->", "## v2.4.1\n\n<!-- PATCH-RELEASES-END -->"
    )

    with pytest.raises(PromotionError, match="existing patch sections"):
        promote_patch("2.4.3", page)


@pytest.mark.small
def test_dated_patch_heading_refuses() -> None:
    with pytest.raises(PromotionError, match="undated"):
        promote_patch(
            "2.4.2", with_patch("v2.4.1").replace("## v2.4.1", "## v2.4.1 (2026-08-24)")
        )


@pytest.mark.small
@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_patch_order_ignores_fenced_heading_examples(fence: str) -> None:
    example = f"   {fence}markdown\n## v9.9.9\n   {fence}\n\n"
    page = with_patch("v2.4.1").replace(
        "<!-- PATCH-RELEASES-END -->",
        example + "<!-- PATCH-RELEASES-END -->",
    )

    promoted = promote_patch("2.4.2", page)

    assert promoted.index("## v2.4.1") < promoted.index("## v2.4.2")
    assert "## v9.9.9" in promoted


@pytest.mark.small
def test_malformed_backtick_opener_cannot_hide_patch_heading() -> None:
    example = "```markdown`invalid\n## v9.9.9\n```\n\n"
    page = with_patch("v2.4.1").replace(
        "<!-- PATCH-RELEASES-END -->",
        example + "<!-- PATCH-RELEASES-END -->",
    )

    with pytest.raises(PromotionError, match="patch headings"):
        promote_patch("2.4.2", page)


@pytest.mark.small
def test_tilde_fence_info_string_may_contain_backticks() -> None:
    example = "~~~markdown`valid\n## v9.9.9\n~~~\n\n"
    page = with_patch("v2.4.1").replace(
        "<!-- PATCH-RELEASES-END -->",
        example + "<!-- PATCH-RELEASES-END -->",
    )

    promoted = promote_patch("2.4.2", page)

    assert "## v9.9.9" in promoted


@pytest.mark.small
@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda text: text.replace("# Next release", "# Upcoming release", 1), "start"),
        (lambda text: text + "\n# Next release\n", "exactly once"),
        (
            lambda text: text.replace(
                "<!-- notes-range-end: 0123456789abcdef0123456789abcdef01234567 -->",
                "",
                1,
            ),
            "watermark",
        ),
        (
            lambda text: (
                text
                + "\n<!-- notes-range-end: 2222222222222222222222222222222222222222 -->\n"
            ),
            "watermark",
        ),
        (
            lambda text: text.replace("<!-- RELEASE-SUMMARY NEXT START -->", "", 1),
            "summary start",
        ),
        (
            lambda text: text + "\n<!-- RELEASE-SUMMARY NEXT START -->\n",
            "summary start",
        ),
        (
            lambda text: text.replace("<!-- RELEASE-SUMMARY NEXT END -->", "", 1),
            "summary end",
        ),
        (lambda text: text + "\n<!-- RELEASE-SUMMARY NEXT END -->\n", "summary end"),
        (
            lambda text: text.replace(
                "Operators can now rotate credentials without restarting the server.",
                "",
            ),
            "must not be empty",
        ),
        (
            lambda text: (
                text.replace("NEXT START", "@")
                .replace("NEXT END", "NEXT START")
                .replace("@", "NEXT END")
            ),
            "START must precede END",
        ),
    ],
    ids=[
        "no-start-heading",
        "second-start-heading",
        "no-watermark",
        "second-watermark",
        "no-summary-start",
        "second-summary-start",
        "no-summary-end",
        "second-summary-end",
        "empty-summary",
        "end-before-start",
    ],
)
def test_malformed_next_refuses(
    mutate: Callable[[str], str],
    message: str,
) -> None:
    with pytest.raises(PromotionError, match=message):
        promote_patch("2.4.1", canonical(), mutate(NEXT))


@pytest.mark.small
@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda text: text.replace("# 2.4", "# 2.4 release", 1), "canonical page"),
        (lambda text: text + "\n# 2.4\n", "canonical page"),
        (
            lambda text: text.replace(
                "<!-- notes-range-end: 1111111111111111111111111111111111111111 -->",
                "",
                1,
            ),
            "watermark",
        ),
        (
            lambda text: (
                text
                + "\n<!-- notes-range-end: 2222222222222222222222222222222222222222 -->\n"
            ),
            "watermark",
        ),
        (
            lambda text: text.replace("<!-- PATCH-RELEASES-START -->", "", 1),
            "patch start",
        ),
        (lambda text: text + "\n<!-- PATCH-RELEASES-START -->\n", "patch start"),
        (lambda text: text.replace("<!-- PATCH-RELEASES-END -->", "", 1), "patch end"),
        (lambda text: text + "\n<!-- PATCH-RELEASES-END -->\n", "patch end"),
        (
            lambda text: (
                text.replace("RELEASES-START", "@")
                .replace("RELEASES-END", "RELEASES-START")
                .replace("@", "RELEASES-END")
            ),
            "must precede END",
        ),
    ],
    ids=[
        "renamed-version-heading",
        "second-version-heading",
        "no-watermark",
        "second-watermark",
        "no-patch-start",
        "second-patch-start",
        "no-patch-end",
        "second-patch-end",
        "patch-end-before-start",
    ],
)
def test_malformed_canonical_page_refuses(
    mutate: Callable[[str], str],
    message: str,
) -> None:
    with pytest.raises(PromotionError, match=message):
        promote_patch("2.4.1", mutate(canonical()))


@pytest.mark.small
def test_a_page_that_exists_takes_no_new_minor_release() -> None:
    with pytest.raises(PromotionError, match=r"cannot accept a new \.0 release"):
        promote_patch("2.4.0", canonical())


@pytest.mark.medium
def test_apply_plan_writes_and_deletes_without_staging(tmp_path: Path) -> None:
    old = tmp_path / "old.md"
    new = tmp_path / "nested/new.md"
    write(old, "old\n")

    apply_plan(PromotionPlan(tmp_path, {new: "new\n"}, (old,), ()))

    assert new.read_bytes() == b"new\n"
    assert not old.exists()
    assert not (new.parent / ".new.md.tmp").exists()


@pytest.mark.medium
def test_a_write_that_fails_leaves_no_file_behind(tmp_path: Path) -> None:
    write(tmp_path / "file", "in the way\n")
    before = snapshot(tmp_path)
    writes = {tmp_path / "first.md": "new\n", tmp_path / "file" / "second.md": "new\n"}

    with pytest.raises(FileExistsError):
        apply_plan(PromotionPlan(tmp_path, writes, (), ()))

    assert snapshot(tmp_path) == before


@pytest.mark.medium
def test_patch_cli_applies_and_stages_only_release_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write(tmp_path / "docs/releases/2.4.md", canonical())
    write(tmp_path / "docs/releases/next.md", NEXT)
    write(tmp_path / "unrelated.txt", "committed\n")
    init_repository(tmp_path)
    write(tmp_path / "unrelated.txt", "unstaged\n")
    write(tmp_path / "untracked.txt", "untracked\n")
    monkeypatch.chdir(tmp_path)

    assert main(["2.4.1-rc.1"]) == 0

    assert cached_status(tmp_path) == [
        "M\tdocs/releases/2.4.md",
        "D\tdocs/releases/next.md",
    ]
    assert (tmp_path / "unrelated.txt").read_text(encoding="utf-8") == "unstaged\n"
    assert (
        subprocess.run(
            ["git", "diff", "--quiet", "--", "unrelated.txt"],
            cwd=tmp_path,
            check=False,
        ).returncode
        == 1
    )
    assert (tmp_path / "untracked.txt").read_text(encoding="utf-8") == "untracked\n"


@pytest.mark.medium
def test_new_series_cli_applies_and_stages_exact_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write(tmp_path / "docs/releases/next.md", NEXT)
    write(tmp_path / "docs/releases/index.md", INDEX)
    init_repository(tmp_path)
    monkeypatch.chdir(tmp_path)

    assert main(["2.4.0"]) == 0

    assert cached_status(tmp_path, detect_renames=False) == [
        "A\tdocs/releases/2.4.md",
        "M\tdocs/releases/index.md",
        "D\tdocs/releases/next.md",
    ]


@pytest.mark.medium
def test_existing_target_cli_is_a_noop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write(tmp_path / "docs/releases/2.4.md", canonical())
    init_repository(tmp_path)
    monkeypatch.chdir(tmp_path)

    assert main(["2.4.0-rc.2"]) == 0

    assert cached_status(tmp_path) == []
    assert "nothing to do" in capsys.readouterr().out


@pytest.mark.medium
def test_a_refusal_changes_and_stages_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write(tmp_path / "docs/releases/2.4.md", canonical() + "\n# 2.4\n")
    write(tmp_path / "docs/releases/next.md", NEXT)
    init_repository(tmp_path)
    before = snapshot(tmp_path)
    monkeypatch.chdir(tmp_path)

    assert main(["2.4.1"]) == 1

    assert "REFUSING: canonical page title must be" in capsys.readouterr().err
    assert snapshot(tmp_path) == before
    assert cached_status(tmp_path) == []


@pytest.mark.small
@pytest.mark.parametrize("arguments", [[], ["2.4.0", "2.4.1"]], ids=["none", "two"])
def test_the_command_takes_one_version(
    capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    assert main(arguments) == 2
    assert "usage: promote_release_notes.py VERSION" in capsys.readouterr().err


@pytest.mark.small
@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("```", ("`", 3)),
        ("   ````python", ("`", 4)),
        ("~~~ info with `ticks`", ("~", 3)),
        ("``", None),
        ("    ```", None),
        ("```py`thon", None),
        ("text ```", None),
        ("", None),
    ],
)
def test_opening_fence(line: str, expected: tuple[str, int] | None) -> None:
    """CommonMark opening fences, scanned without a regex (S8786, #785)."""
    assert _opening_fence(line) == expected
