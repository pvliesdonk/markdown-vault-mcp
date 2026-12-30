"""One canonical spelling per client path, and no ``..`` segments (#2605)."""

from __future__ import annotations

import contextlib
import fnmatch
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from fastmcp.exceptions import ToolError
from hypothesis import given
from hypothesis import strategies as st

from markdown_vault_mcp._path_policy import (
    PathPolicy,
    canonical_vault_path,
    is_canonical_vault_path,
    real_vault_path,
)
from markdown_vault_mcp._transfer_sink import VaultTransferSink
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.vault_settings import VaultSettings
from markdown_vault_mcp.exceptions import DocumentNotFoundError, InvalidRequestError
from markdown_vault_mcp.facets.summarize import SummarizeFacet
from markdown_vault_mcp.vault import Vault
from tests.conftest import wait_for_writer_drain

if TYPE_CHECKING:
    from collections.abc import Iterator


# --- the canonical spelling ------------------------------------------------


@pytest.mark.small
@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        ("a.md", "a.md"),
        ("./a//b.md", "a/b.md"),
        ("a/./b.md", "a/b.md"),
        ("sub//deep///n.md", "sub/deep/n.md"),
        ("sub/", "sub/"),
        ("sub/.", "sub/"),
        ("a.md/.", "a.md/"),
        (".", ""),
        ("./", ""),
        ("", ""),
        ("/a.md", "/a.md"),
        ("//a.md", "/a.md"),
        ("/", "/"),
        ("..foo/b...md", "..foo/b...md"),
        ("a\\b.md", "a\\b.md"),
    ],
)
def test_canonical_spelling(raw: str, canonical: str) -> None:
    assert canonical_vault_path(raw) == canonical


@pytest.mark.small
@pytest.mark.parametrize(
    "raw",
    ["sub/../z.md", "../x.md", "..", "a/..", "./a/../b", "sub\\..", "a\\..\\b.md"],
)
def test_parent_segment_is_refused(raw: str) -> None:
    with pytest.raises(InvalidRequestError) as exc:
        canonical_vault_path(raw)
    message = str(exc.value)
    assert repr(raw) in message
    assert "vault-relative" in message


@pytest.mark.small
def test_policy_admits_the_canonical_spelling() -> None:
    policy = PathPolicy()
    missing = DocumentNotFoundError.note
    assert policy.admit_read("./a//b.md", missing=missing) == "a/b.md"
    assert policy.admit_write("./a//b.md") == "a/b.md"
    with pytest.raises(InvalidRequestError):
        policy.admit_read("sub/../z.md", missing=missing)
    with pytest.raises(InvalidRequestError):
        policy.admit_write("sub/../z.md")


@pytest.mark.small
@pytest.mark.parametrize("path", ["sub/a\x00.md", "/sub/a\x00.md"])
def test_a_nul_byte_is_left_for_the_route_to_refuse(
    absent_dir: Path, path: str
) -> None:
    """Looking it up on disk would raise a plain ``ValueError`` (#1636)."""
    policy = PathPolicy(absent_dir)
    assert policy.admit_read(path, missing=DocumentNotFoundError.note) == path
    assert policy.admit_write(path) == path
    assert policy.admit_folder_move(path, "to") == (path, "to")
    assert policy.admit_folder_move("from", path) == ("from", path)


@pytest.mark.small
def test_a_closed_read_gets_the_routes_own_answers() -> None:
    policy = PathPolicy()
    seen: list[str] = []

    def check(path: str) -> None:
        seen.append(path)

    with pytest.raises(
        DocumentNotFoundError, match=re.escape("Attachment not found: '.git/x'")
    ):
        policy.admit_read(
            "./.git//x", check=check, missing=DocumentNotFoundError.attachment
        )
    assert seen == [".git/x"]


@pytest.mark.small
def test_a_route_refusal_comes_before_the_not_found_answer() -> None:
    def refuse(path: str) -> None:
        raise InvalidRequestError(f"refused {path}")

    with pytest.raises(InvalidRequestError, match=re.escape("refused .obsidian/x")):
        PathPolicy().admit_read(
            ".obsidian/x", check=refuse, missing=DocumentNotFoundError.note
        )


@pytest.mark.small
def test_an_open_read_runs_neither_answer() -> None:
    def refuse(path: str) -> None:
        raise AssertionError(path)

    assert (
        PathPolicy().admit_read("a/x", check=refuse, missing=DocumentNotFoundError.note)
        == "a/x"
    )


# --- a leading '/' is judged where the route resolves it (#2696) -------------


def _closed_read(policy: PathPolicy, path: str, *, folded: bool = False) -> bool:
    try:
        policy.admit_read(path, missing=DocumentNotFoundError.note, folded=folded)
    except DocumentNotFoundError:
        return True
    return False


@pytest.mark.small
def test_a_leading_slash_outside_the_vault_is_left_to_the_route(
    absent_dir: Path,
) -> None:
    policy = PathPolicy(absent_dir)
    assert policy.admit_read("/.obsidian/w.md", missing=DocumentNotFoundError.note) == (
        "/.obsidian/w.md"
    )
    assert not _closed_read(policy, "/.git/config")


@pytest.mark.small
def test_a_folded_route_judges_a_leading_slash_as_a_vault_folder(
    absent_dir: Path,
) -> None:
    policy = PathPolicy(absent_dir)
    assert _closed_read(policy, "/.obsidian/sub", folded=True)
    assert not _closed_read(policy, "/sub", folded=True)
    # This pattern, unlike the default ones, matches only from the vault root.
    policy = PathPolicy(no_access=["secret/**"])
    assert _closed_read(policy, "/secret/sub", folded=True)


@pytest.mark.small
def test_the_vaults_own_absolute_spelling_is_judged_by_its_real_location(
    absent_dir: Path,
) -> None:
    root = absent_dir / "vault"
    policy = PathPolicy(root, no_access=["secret/**"])
    assert _closed_read(policy, f"{root}/secret/x.md")
    assert _closed_read(policy, f"{root}/.git/config")
    assert not _closed_read(policy, f"{root}/note.md")


@pytest.mark.small
def test_without_a_vault_root_a_leading_slash_is_judged_by_its_spelling() -> None:
    assert _closed_read(PathPolicy(), "/.obsidian/w.md")
    assert PathPolicy().admit_write("/x.md") == "/x.md"


@pytest.mark.medium
def test_another_name_for_the_vault_does_not_open_a_closed_path(
    tmp_path: Path,
) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    (tmp_path / "alias").symlink_to(root, target_is_directory=True)
    policy = PathPolicy(root, no_access=["secret/**"])
    closed, served = (f"{tmp_path}/alias/{name}/x.md" for name in ("secret", "open"))
    assert _closed_read(policy, closed)
    with pytest.raises(InvalidRequestError, match="is closed to clients"):
        policy.admit_write(closed)
    assert not _closed_read(policy, served)
    assert policy.admit_write(served) == served


@pytest.mark.small
def test_the_real_location_of_the_vault_root_is_empty(absent_dir: Path) -> None:
    assert real_vault_path(absent_dir, ".") == ""
    assert real_vault_path(absent_dir, "a/x.md") == "a/x.md"
    assert real_vault_path(absent_dir, "..") is None


# --- the vault's own absolute spelling (#2697) ----------------------------------


@pytest.mark.medium
def test_the_vault_spelling_strips_the_root_as_configured_and_as_resolved(
    tmp_path: Path,
) -> None:
    (tmp_path / "real").mkdir()
    real = (tmp_path / "real").resolve()
    (tmp_path / "link").symlink_to(real, target_is_directory=True)
    policy = PathPolicy(tmp_path / "link")
    assert policy.vault_spelling(f"{tmp_path}/link/sub/x.md") == "sub/x.md"
    assert policy.vault_spelling(f"{real}/sub/") == "sub/"
    assert policy.vault_spelling(f"{real}") == ""
    assert policy.vault_spelling(f"{tmp_path}/realm/x.md") == f"{tmp_path}/realm/x.md"
    assert policy.vault_spelling("/elsewhere/x.md") == "/elsewhere/x.md"
    assert policy.vault_spelling("sub/x.md") == "sub/x.md"
    assert PathPolicy().vault_spelling(f"{real}/x.md") == f"{real}/x.md"


@pytest.mark.small
def test_a_vault_at_the_file_system_root_has_a_vault_spelling() -> None:
    assert PathPolicy(Path("/")).vault_spelling("/sub/x.md") == "sub/x.md"


@pytest.mark.small
def test_a_folder_spelled_as_the_vaults_absolute_path_is_folded(
    absent_dir: Path,
) -> None:
    root = absent_dir / "vault"
    policy = PathPolicy(root)
    assert policy.fold_folder(f"{root}/open") == "open"
    assert policy.fold_folder(f"{root}//open/./") == "open/"
    assert policy.fold_folder(f"{root}") == ""
    assert policy.fold_folder("/elsewhere/open") == "/elsewhere/open"
    assert policy.fold_folder("/elsewhere//open") == "/elsewhere//open"
    assert policy.fold_folder(f"{root}/../open") == f"{root}/../open"
    assert policy.fold_folder(f"{root}\\..\\open") == f"{root}\\..\\open"
    assert policy.fold_folder("open") == "open"
    assert PathPolicy().fold_folder(f"{root}/open") == f"{root}/open"


@pytest.mark.small
def test_a_write_refuses_the_vaults_absolute_spelling_of_a_closed_path(
    absent_dir: Path,
) -> None:
    root = absent_dir / "vault"
    policy = PathPolicy(root, no_access=["secret/**"])
    for path in ("secret/y.md", f"{root}/secret/y.md", f"{root}/secret"):
        with pytest.raises(InvalidRequestError, match="is closed to clients"):
            policy.admit_write(path)
    assert policy.admit_write(f"{root}/open/y.md") == f"{root}/open/y.md"
    # Outside the vault it is judged by its spelling, as before.
    assert policy.admit_write("/elsewhere/y.md") == "/elsewhere/y.md"
    with pytest.raises(InvalidRequestError, match="is closed to clients"):
        policy.admit_write("/secret/y.md")


@pytest.mark.small
def test_the_refusal_names_the_argument_and_the_path() -> None:
    policy = PathPolicy(no_access=["secret/**"])
    with pytest.raises(InvalidRequestError, match=r"^Path 'secret/a' is closed"):
        policy.admit_write("secret//a")
    with pytest.raises(InvalidRequestError, match=r"^old_dir 'secret/a' is closed"):
        policy.admit_folder_move("secret/a", "to")
    with pytest.raises(InvalidRequestError, match=r"^new_dir 'secret/b' is closed"):
        policy.admit_folder_move("from", "secret/b")


# --- the vault routes --------------------------------------------------------


@pytest.fixture
def vault(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "vault"
    (root / "sub" / "deep").mkdir(parents=True)
    (root / "note.md").write_text("# Note\n\nbody\n", encoding="utf-8")
    (root / "sub" / "a.md").write_text("# A\n\nsee [[note]]\n", encoding="utf-8")
    col = Vault(
        source_dir=root,
        settings=VaultSettings(read_only=False, attachment_extensions=["png"]),
    )
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


def _listed(vault: Vault) -> list[str]:
    return sorted(doc.path for doc in vault.reader.list_documents())


def _indexed(vault: Vault) -> list[str]:
    return sorted(row["path"] for row in vault._fts.list_notes())


@pytest.mark.medium
@pytest.mark.parametrize(
    ("spelling", "canonical"), [("./z.md", "z.md"), ("sub//./z.md", "sub/z.md")]
)
def test_write_indexes_one_canonical_row(
    vault: Vault, spelling: str, canonical: str
) -> None:
    result = vault.writer.write(spelling, "# Z\n")
    wait_for_writer_drain(vault)
    assert result.path == canonical
    vault.index.reindex()
    assert _listed(vault).count(canonical) == 1
    assert spelling not in _listed(vault)


@pytest.mark.medium
def test_dot_dot_write_is_refused_and_writes_nothing(vault: Vault) -> None:
    with pytest.raises(InvalidRequestError, match=r"'sub/\.\./z\.md'"):
        vault.writer.write("sub/../z.md", "# Z\n")
    assert not (vault.source_dir / "z.md").exists()
    vault.index.reindex()
    assert "z.md" not in _listed(vault)


@pytest.mark.medium
def test_read_reports_the_canonical_path(vault: Vault) -> None:
    note = vault.reader.read("./sub//a.md")
    assert note is not None
    assert note.path == "sub/a.md"


@pytest.mark.small
def test_summarize_refuses_dot_dot() -> None:
    manager = MagicMock()
    facet = SummarizeFacet(summarize_mgr=manager, require_built=lambda: None)
    with pytest.raises(InvalidRequestError, match="plain vault-relative path"):
        facet.summarize(["note.md", "sub/../a.md"])
    manager.summarize.assert_not_called()


@pytest.mark.small
def test_summarize_passes_canonical_paths() -> None:
    manager = MagicMock()
    facet = SummarizeFacet(summarize_mgr=manager, require_built=lambda: None)
    facet.summarize(["./sub//a.md"])
    assert manager.summarize.call_args.args[0] == ["sub/a.md"]


# --- transfer links ------------------------------------------------------------


@contextlib.contextmanager
def _rejected(match: str) -> Iterator[None]:
    with pytest.raises(ToolError, match=match) as exc:
        yield
    assert exc.value.log_level == logging.INFO


@pytest.fixture
def sink(vault: Vault) -> VaultTransferSink:
    config = ProjectConfig(
        source_dir=vault.source_dir, read_only=False, attachment_extensions=("png",)
    )
    return VaultTransferSink(config, vault_provider=lambda: vault)


@pytest.mark.medium
@pytest.mark.parametrize("kind", ["download", "upload"])
async def test_transfer_link_refuses_dot_dot(
    sink: VaultTransferSink, kind: str
) -> None:
    with _rejected("plain vault-relative path"):
        await sink.validate("sub/../note.md", kind)


@pytest.mark.medium
async def test_transfer_link_handle_is_canonical(sink: VaultTransferSink) -> None:
    assert await sink.validate("./sub//a.md", "download") == "sub/a.md"
    assert await sink.validate("./new//up.md", "upload") == "new/up.md"


@pytest.fixture
def bundle_sink(vault: Vault) -> VaultTransferSink:
    config = ProjectConfig(source_dir=vault.source_dir, okf_mode="on")
    return VaultTransferSink(config, vault_provider=lambda: vault)


@pytest.mark.medium
async def test_transfer_bundle_scope_refuses_dot_dot(
    bundle_sink: VaultTransferSink,
) -> None:
    with _rejected("plain vault-relative path"):
        await bundle_sink.validate("okf-bundle:sub/..", "download")


@pytest.mark.medium
async def test_transfer_bundle_scope_is_canonical(
    bundle_sink: VaultTransferSink,
) -> None:
    assert await bundle_sink.validate("okf-bundle:./sub/.", "download") == (
        "okf-bundle:sub"
    )
    assert await bundle_sink.validate("okf-bundle:.", "download") == "okf-bundle"


# --- rows an earlier release stored under a `..` spelling ---------------------


@pytest.mark.medium
def test_reindex_drops_a_legacy_dot_dot_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    root = tmp_path / "vault"
    (root / "sub").mkdir(parents=True)
    (root / "note.md").write_text("# Note\n\nbody\n", encoding="utf-8")
    (root / "sub" / "a.md").write_text("# A\n\nsee [[note]]\n", encoding="utf-8")
    settings = VaultSettings(read_only=False, index_path=tmp_path / "index.db")
    with monkeypatch.context() as old_release:
        # v7.1.0 indexed a client's spelling through the manager route, and
        # did not yet leave dot paths out of the index (#2602).
        old_release.setattr("markdown_vault_mcp.vault.closed_patterns", lambda *_a: ())
        before = Vault(source_dir=root, settings=settings)
        before.index.build_index()
        before._doc_mgr.write("sub/../z.md", "# Z\n\nsee [[note]]\n")
        wait_for_writer_drain(before)
        assert "sub/../z.md" in _indexed(before)
        before.close()
    vault = Vault(source_dir=root, settings=settings)
    try:
        vault.index.use_existing_index()
        with caplog.at_level(logging.INFO):
            vault.index.reindex()
        assert _indexed(vault) == _listed(vault) == ["note.md", "sub/a.md", "z.md"]
        backlinks = {link.source_path for link in vault.graph.get_backlinks("note.md")}
        assert backlinks == {"sub/a.md", "z.md"}
        # A `..` segment is a dot segment, so the exclusion purge reaches the
        # row first (#2602); the non-canonical purge (#2605) covers the rest.
        purged = [
            r.args
            for r in caplog.records
            if r.msg
            in (
                "reindex_purged_non_canonical count=%d",
                "reindex_purged_stale_excluded count=%d",
            )
        ]
        assert purged == [(1,)]
        vault.index.reindex()
        assert _listed(vault) == ["note.md", "sub/a.md", "z.md"]
    finally:
        vault.close()


@pytest.mark.small
@pytest.mark.parametrize(
    ("path", "canonical"),
    [
        ("z.md", True),
        ("a/b.md", True),
        ("a\\..\\b.md", True),
        ("sub/../z.md", False),
        ("./z.md", False),
        ("a//b.md", False),
        ("a/./b.md", False),
    ],
)
def test_is_canonical_vault_path(path: str, canonical: bool) -> None:
    assert is_canonical_vault_path(path) is canonical


@pytest.mark.small
@pytest.mark.parametrize(
    ("path", "real", "closed"),
    [
        ("notes/a.md", "notes/a.md", False),
        ("notes/a.md", None, False),
        (".git/config", None, True),
        ("link.md", ".obsidian/workspace.md", True),
        ("link.md", "notes/a.md", False),
    ],
)
def test_closes_resolved_judges_the_spelling_and_the_given_real_location(
    absent_dir: Path, path: str, real: str | None, closed: bool
) -> None:
    policy = PathPolicy(absent_dir)
    assert policy.closes_resolved(path, real) is closed


@pytest.mark.small
@pytest.mark.parametrize(
    "name",
    [
        "a.md",
        ".obsidian",
        "notes/.git/x",
        "notes/x.GIT",
        ".Git/config",
        "private/",
        "private/deep/x.md",
        "Private/x.md",
        "x[1].md",
        "",
    ],
)
def test_glob_matcher_answers_as_fnmatch_does(name: str) -> None:
    from markdown_vault_mcp._path_policy import closed_patterns
    from markdown_vault_mcp.utils import glob_matcher

    patterns = (*closed_patterns(["private/**", "x[[]1].md"]), "*.tmp")
    expected = any(fnmatch.fnmatch(name, p) for p in patterns)
    assert glob_matcher(patterns)(name) is expected
    assert glob_matcher(())(name) is False


# Medium: Hypothesis reads files of its own.
@pytest.mark.medium
@given(
    st.sampled_from(["[", "[!"]),
    # No "!" here: fnmatch negates the set when an empty range precedes one.
    st.text(alphabet="][-^aBz_", min_size=1, max_size=6),
)
def test_a_bracket_pattern_closes_what_fnmatch_matches_in_any_case(
    opening: str, rest: str
) -> None:
    pattern = opening + rest
    policy = PathPolicy(no_access=[pattern])
    reference = re.compile(fnmatch.translate(pattern), re.IGNORECASE)
    names = [*"[]!-^_abyzABYZ5", pattern, pattern.swapcase()]
    assert [n for n in names if policy.closes(n)] == [
        n for n in names if reference.match(n)
    ]
