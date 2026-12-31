"""The folder conventions: which files apply to a path, and what they say.

``ConventionsResolver`` reads its files from the disk and takes no other way
to get them, so every test that reads one is medium.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.conventions import (
    _MAX_ENTRY_CHARS,
    _MAX_READ_CHARS,
    ConventionEntry,
    ConventionsResolver,
)
from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.vault import Vault, VaultSettings

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

LOGGER = "markdown_vault_core.conventions"

NESTED = {
    "AGENTS.md": "Root rules.",
    "Resources/AGENTS.md": "Resource rules.",
    "Resources/CRA.md": "# CRA",
    "Resources/Regulations/EU/gdpr.md": "# GDPR",
    "Projects/plan.md": "# Plan",
}

WITH_BOTH_NAMES = {
    "_conventions.md": "Root, old",
    "Notes/.conventions.md": "Notes, new",
    "Notes/_conventions.md": "Notes, old",
    "Notes/Empty/Deep/_conventions.md": "Deep, old",
}


def _write(root: Path, files: Mapping[str, str | bytes]) -> None:
    """Write *files* under *root*, with their folders."""
    for name, content in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = content.encode() if isinstance(content, str) else content
        target.write_bytes(raw)


def _resolver(
    root: Path,
    files: Mapping[str, str | bytes],
    filename: str = "AGENTS.md",
    exclude_patterns: list[str] | None = None,
) -> ConventionsResolver:
    """A resolver over *files*, written under *root*."""
    _write(root, files)
    return ConventionsResolver(root, filename, exclude_patterns=exclude_patterns)


def _logged(caplog: pytest.LogCaptureFixture, event: str) -> list[object]:
    """The path of each *event* the resolver logged."""
    return [
        record.args[0]
        for record in caplog.records
        if record.name == LOGGER
        and record.msg.startswith(event)
        and isinstance(record.args, tuple)
    ]


@pytest.mark.medium
class TestWhichFilesApply:
    def test_those_from_the_root_down_to_the_folder(self, tmp_path: Path) -> None:
        assert _resolver(tmp_path, NESTED).for_path("Resources/CRA.md") == [
            ConventionEntry("", "AGENTS.md", "Root rules."),
            ConventionEntry("Resources", "Resources/AGENTS.md", "Resource rules."),
        ]

    @pytest.mark.parametrize(
        ("path", "folders"),
        [
            ("", [""]),
            ("inbox.md", [""]),
            ("Projects/plan.md", [""]),
            ("Resources", ["", "Resources"]),
            ("Resources/Regulations/EU/gdpr.md", ["", "Resources"]),
            ("\\Resources\\CRA.md", ["", "Resources"]),
            ("/Resources/", ["", "Resources"]),
        ],
        ids=["root", "root-note", "none-here", "folder", "deep", "backslash", "slash"],
    )
    def test_a_folder_without_one_adds_nothing(
        self, tmp_path: Path, path: str, folders: list[str]
    ) -> None:
        entries = _resolver(tmp_path, NESTED).for_path(path)
        assert [entry.folder for entry in entries] == folders

    def test_a_vault_without_any_has_none(self, tmp_path: Path) -> None:
        assert _resolver(tmp_path, {}).for_path("notes/a.md") == []

    def test_one_that_is_not_utf_8_leaves_the_others(self, tmp_path: Path) -> None:
        files = {"AGENTS.md": b"Root rules.", "Resources/AGENTS.md": b"caf\xe9"}
        entries = _resolver(tmp_path, files).for_path("Resources/CRA.md")
        assert [entry.folder for entry in entries] == [""]

    def test_a_folder_by_that_name_leaves_the_others(self, tmp_path: Path) -> None:
        files = {"AGENTS.md": "Root rules.", "Resources/AGENTS.md/a.md": "# A"}
        entries = _resolver(tmp_path, files).for_path("Resources/CRA.md")
        assert [entry.folder for entry in entries] == [""]


@pytest.mark.small
class TestWithoutReadingAFile:
    @pytest.mark.parametrize(
        ("path", "message"),
        [("../outside/note.md", "traversal"), ("sub/a\x00.md", "NUL")],
    )
    def test_a_path_outside_the_vault_or_with_a_nul_is_refused(
        self, absent_dir: Path, path: str, message: str
    ) -> None:
        """The NUL is in the note's name, which its folder no longer shows."""
        resolver = ConventionsResolver(absent_dir, "AGENTS.md")
        with pytest.raises(InvalidRequestError, match=message):
            resolver.for_path(path)

    def test_switched_off_there_are_none(self, absent_dir: Path) -> None:
        resolver = ConventionsResolver(absent_dir, None)
        assert (resolver.enabled, resolver.filename) == (False, None)
        assert resolver.for_path("Resources/CRA.md") == []
        assert resolver.list_folders() == []

    def test_switched_on_it_names_its_file(self, absent_dir: Path) -> None:
        resolver = ConventionsResolver(absent_dir, "AGENTS.md")
        assert (resolver.enabled, resolver.filename) == (True, "AGENTS.md")

    def test_a_vault_that_is_not_there_yet_lists_none(self, absent_dir: Path) -> None:
        assert ConventionsResolver(absent_dir, "AGENTS.md").list_folders() == []


@pytest.mark.medium
class TestWhatAnEntrySays:
    @pytest.mark.parametrize(
        ("raw", "content"),
        [
            (b"---\ndescription: d\n---\n\nRules.\n", "Rules."),
            # A BOM hid the block, so its YAML reached the agent (#1407).
            (b"\xef\xbb\xbf---\ntitle: C\n---\nRules.", "Rules."),
            (b"---\n: bad: [yaml\n---\nRules.\n", "---\n: bad: [yaml\n---\nRules."),
            # The JSON handler fails with an error of its own (#1408).
            (b"{\n  not json,\n}\nRules.\n", "{\n  not json,\n}\nRules."),
        ],
        ids=["yaml", "bom", "invalid-yaml", "invalid-json"],
    )
    def test_the_body_or_everything_when_the_frontmatter_is_invalid(
        self, tmp_path: Path, raw: bytes, content: str
    ) -> None:
        (entry,) = _resolver(tmp_path, {"AGENTS.md": raw}).for_path("")
        assert entry.content == content

    def test_up_to_the_limit_it_is_whole(self, tmp_path: Path) -> None:
        text = "x" * _MAX_ENTRY_CHARS
        (entry,) = _resolver(tmp_path, {"AGENTS.md": text}).for_path("")
        assert entry.content == text

    def test_the_limit_leaves_a_long_instruction_file_whole(
        self, tmp_path: Path
    ) -> None:
        """200 lines is what Claude Code advises for such a file (#1722)."""
        text = "\n".join(f"- Rule {i}: " + "w" * 70 for i in range(200))
        (entry,) = _resolver(tmp_path, {"AGENTS.md": text}).for_path("")
        assert entry.content == text

    def test_past_the_limit_it_is_cut_and_says_where_the_rest_is(
        self, tmp_path: Path
    ) -> None:
        files = {"Resources/AGENTS.md": "x" * (_MAX_ENTRY_CHARS + 1)}
        (entry,) = _resolver(tmp_path, files).for_path("Resources")
        assert entry.content == (
            "x"
            * _MAX_ENTRY_CHARS
            + f"\n… [truncated at {_MAX_ENTRY_CHARS} characters; "
            "read Resources/AGENTS.md for the rest]"
        )

    def test_a_cut_is_logged_once_for_each_file(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        long = "x" * (_MAX_ENTRY_CHARS + 1)
        files = {"AGENTS.md": long, "Resources/AGENTS.md": long}
        resolver = _resolver(tmp_path, files)
        with caplog.at_level("WARNING", logger=LOGGER):
            resolver.for_path("Resources")
            resolver.for_path("Resources/CRA.md")
        assert _logged(caplog, "conventions_truncated") == list(files)

    def test_a_huge_file_is_not_read_to_its_end(self, tmp_path: Path) -> None:
        """Its last byte is not UTF-8, which reading it would trip over."""
        huge = b"x" * (_MAX_READ_CHARS * 4) + b"\xff"
        (entry,) = _resolver(tmp_path, {"AGENTS.md": huge}).for_path("")
        assert entry.content.startswith("x" * _MAX_ENTRY_CHARS + "\n… [truncated")


@pytest.mark.medium
class TestListFolders:
    def test_the_folders_with_a_file_in_order(self, tmp_path: Path) -> None:
        files = {"Z/AGENTS.md": "z", "A/B/AGENTS.md": "b", **NESTED}
        assert _resolver(tmp_path, files).list_folders() == [
            "",
            "A/B",
            "Resources",
            "Z",
        ]

    def test_a_dot_folder_is_left_out(self, tmp_path: Path) -> None:
        files = {**NESTED, ".obsidian/AGENTS.md": "x", "A/.b/AGENTS.md": "x"}
        assert _resolver(tmp_path, files).list_folders() == ["", "Resources"]

    @pytest.mark.parametrize("pattern", ["Resources/**", "Resources/AGENTS.md"])
    def test_an_excluded_folder_or_file_is_left_out(
        self, tmp_path: Path, pattern: str
    ) -> None:
        """The walk skips an excluded folder; it does not match a single file."""
        resolver = _resolver(tmp_path, NESTED, exclude_patterns=[pattern])
        assert resolver.list_folders() == [""]


@pytest.mark.medium
class TestTheDefaultNameAndItsPredecessor:
    """``_conventions.md`` stands in for ``.conventions.md`` where that is absent."""

    def test_each_folder_falls_back_on_its_own(self, tmp_path: Path) -> None:
        resolver = _resolver(tmp_path, WITH_BOTH_NAMES, ".conventions.md")
        entries = resolver.for_path("Notes/Empty/Deep/note.md")
        assert [(entry.path, entry.content) for entry in entries] == [
            ("_conventions.md", "Root, old"),
            ("Notes/.conventions.md", "Notes, new"),
            ("Notes/Empty/Deep/_conventions.md", "Deep, old"),
        ]
        assert resolver.list_folders() == ["", "Notes", "Notes/Empty/Deep"]

    def test_the_old_name_is_logged_once_for_each_folder(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        resolver = _resolver(tmp_path, WITH_BOTH_NAMES, ".conventions.md")
        with caplog.at_level("WARNING", logger=LOGGER):
            resolver.for_path("Notes/Empty/Deep/a.md")
            resolver.for_path("Notes/Empty/Deep/b.md")
        assert _logged(caplog, "conventions_legacy_filename_deprecated") == [
            "_conventions.md",
            "Notes/Empty/Deep/_conventions.md",
        ]

    def test_the_old_name_by_choice_is_not_deprecated(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        resolver = _resolver(tmp_path, {"_conventions.md": "Rules"}, "_conventions.md")
        with caplog.at_level("WARNING", logger=LOGGER):
            assert [entry.content for entry in resolver.for_path("")] == ["Rules"]
        assert _logged(caplog, "conventions_legacy_filename_deprecated") == []

    def test_another_name_has_no_predecessor(self, tmp_path: Path) -> None:
        assert _resolver(tmp_path, {"_conventions.md": "Old"}).for_path("") == []

    @pytest.mark.parametrize(
        ("new", "contents"), [(b"", [""]), (b"\xff", [])], ids=["empty", "unreadable"]
    )
    def test_a_new_file_that_says_nothing_still_counts(
        self, tmp_path: Path, new: bytes, contents: list[str]
    ) -> None:
        files = {".conventions.md": new, "_conventions.md": "Old"}
        entries = _resolver(tmp_path, files, ".conventions.md").for_path("")
        assert [entry.content for entry in entries] == contents


@pytest.mark.medium
def test_a_vault_keeps_its_conventions_out_of_its_index(tmp_path: Path) -> None:
    """The vault hands its settings to the resolver and to its index."""
    files = {".conventions.md": "Rules.", "note.md": "# Note", "Old/a.md": "# A"}
    _write(tmp_path, {**files, "Old/.conventions.md": "Old rules."})
    settings = VaultSettings(exclude_patterns=["Old/**"])
    vault = Vault(source_dir=tmp_path, settings=settings)
    try:
        vault.index.build_index()
        assert vault.reader.stats().document_count == 1
        assert vault.exclude_patterns == settings.effective_exclude_patterns()
        assert vault.conventions.list_folders() == [""]
        assert [e.content for e in vault.conventions.for_path("note.md")] == ["Rules."]
    finally:
        vault.close()


@pytest.mark.medium
def test_a_vault_without_conventions_excludes_nothing(tmp_path: Path) -> None:
    vault = Vault(source_dir=tmp_path, settings=VaultSettings(conventions_file=None))
    try:
        assert vault.exclude_patterns is None
        assert not vault.conventions.enabled
    finally:
        vault.close()
