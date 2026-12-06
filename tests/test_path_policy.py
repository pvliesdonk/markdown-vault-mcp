"""One canonical spelling per client path, and no ``..`` segments (#2605)."""

from __future__ import annotations

import contextlib
import logging
import re
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest
from fastmcp.exceptions import ToolError

from markdown_vault_mcp._path_policy import (
    PathPolicy,
    canonical_vault_path,
    is_canonical_vault_path,
)
from markdown_vault_mcp._transfer_sink import VaultTransferSink
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.vault_settings import VaultSettings
from markdown_vault_mcp.exceptions import DocumentNotFoundError, InvalidRequestError
from markdown_vault_mcp.facets.summarize import SummarizeFacet
from markdown_vault_mcp.managers.text_replace import ReplaceRequest
from markdown_vault_mcp.vault import Vault
from tests.conftest import wait_for_writer_drain

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path


# --- the canonical spelling ------------------------------------------------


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
        ("..foo/b...md", "..foo/b...md"),
        ("a\\b.md", "a\\b.md"),
    ],
)
def test_canonical_spelling(raw: str, canonical: str) -> None:
    assert canonical_vault_path(raw) == canonical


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


def test_policy_admits_the_canonical_spelling() -> None:
    policy = PathPolicy()
    missing = DocumentNotFoundError.note
    assert policy.admit_read("./a//b.md", missing=missing) == "a/b.md"
    assert policy.admit_write("./a//b.md") == "a/b.md"
    with pytest.raises(InvalidRequestError):
        policy.admit_read("sub/../z.md", missing=missing)
    with pytest.raises(InvalidRequestError):
        policy.admit_write("sub/../z.md")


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


def test_a_route_refusal_comes_before_the_not_found_answer() -> None:
    def refuse(path: str) -> None:
        raise InvalidRequestError(f"refused {path}")

    with pytest.raises(InvalidRequestError, match=re.escape("refused .obsidian/x")):
        PathPolicy().admit_read(
            ".obsidian/x", check=refuse, missing=DocumentNotFoundError.note
        )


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


def test_a_leading_slash_outside_the_vault_is_left_to_the_route(
    tmp_path: Path,
) -> None:
    policy = PathPolicy(tmp_path)
    assert policy.admit_read("/.obsidian/w.md", missing=DocumentNotFoundError.note) == (
        "/.obsidian/w.md"
    )
    assert not _closed_read(policy, "/.git/config")


def test_a_folded_route_judges_a_leading_slash_as_a_vault_folder(
    tmp_path: Path,
) -> None:
    policy = PathPolicy(tmp_path)
    assert _closed_read(policy, "/.obsidian/sub", folded=True)
    assert not _closed_read(policy, "/sub", folded=True)


def test_the_vaults_own_absolute_spelling_is_judged_by_its_real_location(
    tmp_path: Path,
) -> None:
    root = tmp_path / "vault"
    (root / "secret").mkdir(parents=True)
    policy = PathPolicy(root, no_access=["secret/**"])
    assert _closed_read(policy, f"{root}/secret/x.md")
    assert _closed_read(policy, f"{root}/.git/config")
    assert not _closed_read(policy, f"{root}/note.md")


def test_without_a_vault_root_a_leading_slash_is_judged_by_its_spelling() -> None:
    assert _closed_read(PathPolicy(), "/.obsidian/w.md")


# --- the vault's own absolute spelling (#2697) ----------------------------------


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


def test_a_folder_spelled_as_the_vaults_absolute_path_is_folded(
    tmp_path: Path,
) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    policy = PathPolicy(root)
    assert policy.fold_folder(f"{root}/open") == "open"
    assert policy.fold_folder(f"{root}//open/./") == "open/"
    assert policy.fold_folder(f"{root}") == ""
    assert policy.fold_folder("/elsewhere/open") == "/elsewhere/open"
    assert policy.fold_folder(f"{root}/../open") == f"{root}/../open"
    assert policy.fold_folder("open") == "open"
    assert PathPolicy().fold_folder(f"{root}/open") == f"{root}/open"


def test_a_write_refuses_the_vaults_absolute_spelling_of_a_closed_path(
    tmp_path: Path,
) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    policy = PathPolicy(root, no_access=["secret/**"])
    for path in ("secret/y.md", f"{root}/secret/y.md", f"{root}/secret"):
        with pytest.raises(InvalidRequestError, match="is closed to clients"):
            policy.admit_write(path)
    assert policy.admit_write(f"{root}/open/y.md") == f"{root}/open/y.md"
    # Outside the vault it is judged by its spelling, as before.
    assert policy.admit_write("/elsewhere/y.md") == "/elsewhere/y.md"
    with pytest.raises(InvalidRequestError, match="is closed to clients"):
        policy.admit_write("/secret/y.md")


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


def test_dot_dot_write_is_refused_and_writes_nothing(vault: Vault) -> None:
    with pytest.raises(InvalidRequestError, match=r"'sub/\.\./z\.md'"):
        vault.writer.write("sub/../z.md", "# Z\n")
    assert not (vault.source_dir / "z.md").exists()
    vault.index.reindex()
    assert "z.md" not in _listed(vault)


def test_read_reports_the_canonical_path(vault: Vault) -> None:
    note = vault.reader.read("./sub//a.md")
    assert note is not None
    assert note.path == "sub/a.md"


_DOT_DOT: dict[str, Callable[[Vault], Any]] = {
    "write": lambda v: v.writer.write("sub/../z.md", "# Z\n"),
    "edit": lambda v: v.writer.edit("sub/../note.md", "body", "text"),
    "append": lambda v: v.writer.append("sub/../note.md", "more"),
    "delete": lambda v: v.writer.delete("sub/../note.md"),
    "rename source": lambda v: v.writer.rename("sub/../note.md", "n.md"),
    "rename target": lambda v: v.writer.rename("note.md", "sub/../n.md"),
    "move_folder source": lambda v: v.writer.move_folder("sub/deep/..", "x"),
    "move_folder target": lambda v: v.writer.move_folder("sub", "x/../y"),
    "write_attachment": lambda v: v.writer.write_attachment("sub/../p.png", b"x"),
    "replace paths": lambda v: v.writer.preview_replace(
        ReplaceRequest(pattern="body", paths=("sub/../note.md",))
    ),
    "replace folders": lambda v: v.writer.apply_replace(
        ReplaceRequest(pattern="body", folders=("sub/..",)), "plan"
    ),
    "okf log repair": lambda v: v.writer.okf_preview_log_repair("sub/../log.md"),
    "okf apply log repair": lambda v: v.writer.okf_apply_log_repair(
        "sub/../log.md", etag="x"
    ),
    "okf index": lambda v: v.writer.okf_generate_index(folder="sub/.."),
    "okf seed log": lambda v: v.writer.okf_seed_log(folder="sub/.."),
    "okf index, backslash": lambda v: v.writer.okf_generate_index(folder="sub\\.."),
    "okf convert links": lambda v: v.writer.okf_convert_links(folder="sub/.."),
    "read": lambda v: v.reader.read("sub/../note.md"),
    "read_etag": lambda v: v.reader.read_etag("sub/../note.md"),
    "read_revision": lambda v: v.reader.read_revision("sub/../note.md", "HEAD"),
    "metadata": lambda v: v.reader.get_metadata("sub/../note.md"),
    "citations": lambda v: v.reader.inspect_citations("sub/../note.md"),
    "toc": lambda v: v.reader.get_toc("sub/../note.md"),
    "similar": lambda v: v.reader.get_similar("sub/../note.md"),
    "context": lambda v: v.reader.get_context("sub/../note.md"),
    "history": lambda v: v.reader.get_history("sub/../note.md"),
    "diff": lambda v: v.reader.get_diff("sub/../note.md"),
    "attachment_size": lambda v: v.reader.attachment_size("sub/../p.png"),
    "read_attachment": lambda v: v.reader.read_attachment("sub/../p.png"),
    "attachment bytes": lambda v: v.reader.read_attachment_bytes("sub/../p.png"),
    "backlinks": lambda v: v.graph.get_backlinks("sub/../note.md"),
    "outlinks": lambda v: v.graph.get_outlinks("sub/../note.md"),
    "connection source": lambda v: v.graph.get_connection_path(
        "sub/../note.md", "note.md"
    ),
    "connection target": lambda v: v.graph.get_connection_path(
        "note.md", "sub/../note.md"
    ),
    "neighborhood": lambda v: v.graph.get_neighborhood("sub/../note.md"),
    "fetch validation (note)": lambda v: v._validate_path("sub/../note.md"),
    "fetch validation (attachment)": lambda v: v._validate_attachment_path(
        "sub/../p.png"
    ),
}


@pytest.mark.parametrize("call", _DOT_DOT.values(), ids=_DOT_DOT.keys())
def test_dot_dot_is_refused_on_every_route(
    vault: Vault, call: Callable[[Vault], Any]
) -> None:
    with pytest.raises(InvalidRequestError, match="plain vault-relative path"):
        call(vault)


def test_history_without_a_path_is_still_whole_vault(vault: Vault) -> None:
    assert vault.reader.get_history(None) == []


def test_summarize_refuses_dot_dot() -> None:
    manager = MagicMock()
    facet = SummarizeFacet(summarize_mgr=manager, require_built=lambda: None)
    with pytest.raises(InvalidRequestError, match="plain vault-relative path"):
        facet.summarize(["note.md", "sub/../a.md"])
    manager.summarize.assert_not_called()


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


@pytest.mark.parametrize("kind", ["download", "upload"])
async def test_transfer_link_refuses_dot_dot(
    sink: VaultTransferSink, kind: str
) -> None:
    with _rejected("plain vault-relative path"):
        await sink.validate("sub/../note.md", kind)


async def test_transfer_link_handle_is_canonical(sink: VaultTransferSink) -> None:
    assert await sink.validate("./sub//a.md", "download") == "sub/a.md"
    assert await sink.validate("./new//up.md", "upload") == "new/up.md"


@pytest.fixture
def bundle_sink(vault: Vault) -> VaultTransferSink:
    config = ProjectConfig(source_dir=vault.source_dir, okf_mode="on")
    return VaultTransferSink(config, vault_provider=lambda: vault)


async def test_transfer_bundle_scope_refuses_dot_dot(
    bundle_sink: VaultTransferSink,
) -> None:
    with _rejected("plain vault-relative path"):
        await bundle_sink.validate("okf-bundle:sub/..", "download")


async def test_transfer_bundle_scope_is_canonical(
    bundle_sink: VaultTransferSink,
) -> None:
    assert await bundle_sink.validate("okf-bundle:./sub/.", "download") == (
        "okf-bundle:sub"
    )
    assert await bundle_sink.validate("okf-bundle:.", "download") == "okf-bundle"


# --- rows an earlier release stored under a `..` spelling ---------------------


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
    tmp_path: Path, path: str, real: str | None, closed: bool
) -> None:
    policy = PathPolicy(tmp_path)
    assert policy.closes_resolved(path, real) is closed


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
    import fnmatch

    from markdown_vault_mcp._path_policy import closed_patterns
    from markdown_vault_mcp.utils import glob_matcher

    patterns = (*closed_patterns(["private/**", "x[[]1].md"]), "*.tmp")
    expected = any(fnmatch.fnmatch(name, p) for p in patterns)
    assert glob_matcher(patterns)(name) is expected
    assert glob_matcher(())(name) is False
