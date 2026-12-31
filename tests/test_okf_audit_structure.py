"""The OKF audit reports nested bundle roots and index-excluded files (#1442).

A bundle root inside the bundle is a structural problem, "reported … and
never resolved one way silently" (OKF north star). The notes the exclude
settings keep out of search are counted in a section of their own, kept apart
from conformance: "Local exclusion is not OKF … nothing about the bundle may
rest on them."
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

import pytest
from fastmcp import Client

from markdown_vault_core.okf import OkfFinding, OkfRetrievalPolicy, audit_bundle
from markdown_vault_core.source_probe import FileContentEnumerator
from markdown_vault_core.vault import Vault, VaultSettings
from tests.conftest import _parse_tool_data, wait_for_mcp_writer_drain
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from markdown_vault_core.types import ContentListing

_FILES = {
    "index.md": '---\nokf_version: "0.3"\ntitle: Bundle\n---\n# Bundle\n',
    "a.md": "---\ntype: Note\n---\n# A\n",
    "guides/index.md": "# Guides\n",
    "inner/index.md": '---\nokf_version: "0.3"\ntitle: Inner\n---\n# Inner\n',
    "inner/b.md": "---\ntype: Note\n---\n# B\n",
    "drafts/c.md": "---\ntype: Note\n---\n# C\n",
    "drafts/d.md": "# D\n",
    "drafts/e.md": "---\ntype: [unclosed\n---\n# E\n",
}


def _write(root: Path) -> None:
    for rel, text in _FILES.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    vault_root = tmp_path / "vault"
    _write(vault_root)
    return vault_root


def _vault(root: Path, excludes: list[str]) -> Vault:
    vault = Vault(
        source_dir=root,
        settings=VaultSettings(read_only=False, exclude_patterns=excludes),
    )
    vault.index.build_index()
    return vault


@pytest.fixture
def vault(root: Path) -> Iterator[Vault]:
    col = _vault(root, ["drafts/**"])
    try:
        yield col
    finally:
        col.close()


@pytest.mark.medium
def test_reports_a_bundle_root_inside_the_bundle(vault: Vault) -> None:
    report = vault.reader.okf_validate()
    assert report.nested_bundle_roots == OkfFinding(1, ("inner/index.md",))
    # The same file still breaks §8, as a folder index carrying frontmatter.
    assert report.index_frontmatter == OkfFinding(1, ("inner/index.md",))


@pytest.mark.medium
def test_counts_the_notes_the_exclude_settings_keep_out_of_search(
    vault: Vault,
) -> None:
    report = vault.reader.okf_validate()
    assert report.retrieval_policy == OkfRetrievalPolicy(
        index_excluded=OkfFinding(3, ("drafts/c.md", "drafts/d.md", "drafts/e.md"))
    )


@pytest.mark.medium
def test_the_exclude_settings_never_change_conformance(root: Path) -> None:
    excluded = _vault(root, ["drafts/**"])
    plain = _vault(root, [])
    try:
        with_excludes = excluded.reader.okf_validate()
        without = plain.reader.okf_validate()
    finally:
        excluded.close()
        plain.close()
    assert without.retrieval_policy.index_excluded == OkfFinding(0, ())
    assert (
        dataclasses.replace(with_excludes, retrieval_policy=without.retrieval_policy)
        == without
    )


@pytest.mark.medium
def test_a_dot_path_is_neither_audited_nor_counted(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    _write(root)
    (root / ".wip").mkdir()
    (root / ".wip" / "index.md").write_text("---\ntitle: W\n---\n", encoding="utf-8")
    col = Vault(
        source_dir=root,
        settings=VaultSettings(
            read_only=False, exclude_patterns=[".wip/**"], no_access_patterns=[".git"]
        ),
    )
    try:
        col.index.build_index()
        report = col.reader.okf_validate()
        assert report.nested_bundle_roots.examples == ("inner/index.md",)
        assert report.retrieval_policy.index_excluded == OkfFinding(0, ())
    finally:
        col.close()


@pytest.mark.medium
def test_examples_are_capped(root: Path) -> None:
    report = audit_bundle(
        root,
        example_cap=1,
        content=FileContentEnumerator(root).list_content,
        is_index_excluded=lambda path: path.startswith("drafts/"),
    )
    assert report.retrieval_policy.index_excluded == OkfFinding(3, ("drafts/c.md",))


@pytest.mark.medium
def test_without_an_exclude_rule_nothing_is_excluded(root: Path) -> None:
    report = audit_bundle(root, content=FileContentEnumerator(root).list_content)
    assert report.retrieval_policy.index_excluded == OkfFinding(0, ())
    assert report.nested_bundle_roots.count == 1


@pytest.mark.medium
async def test_the_tool_reports_both_sections(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(root))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_EXCLUDE", "drafts/**")
    async with Client(make_server()) as client:
        await wait_for_mcp_writer_drain(client)
        report = _parse_tool_data(await client.call_tool("okf_validate", {}))
    assert report["nested_bundle_roots"] == {
        "count": 1,
        "examples": ["inner/index.md"],
    }
    assert report["retrieval_policy"] == {
        "index_excluded": {
            "count": 3,
            "examples": ["drafts/c.md", "drafts/d.md", "drafts/e.md"],
        }
    }


@pytest.mark.medium
def test_an_audit_over_a_partial_walk_says_it_is_incomplete(
    vault: Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    # "Unavailable, never empty": a folder the walk could not read is not a
    # clean bill of health for what it holds.
    assert vault.reader.okf_validate().complete is True
    real_list = vault._content.list_content

    def incomplete(**kwargs: object) -> ContentListing:
        return dataclasses.replace(real_list(**kwargs), complete=False)  # type: ignore[arg-type]

    monkeypatch.setattr(vault._content, "list_content", incomplete)
    report = vault.reader.okf_validate()
    assert report.complete is False
    assert report.conformant_notes > 0


@pytest.mark.medium
def test_a_new_empty_vault_is_audited_completely(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    col = Vault(source_dir=root, settings=VaultSettings(read_only=False))
    try:
        col.index.build_index()
        assert col.reader.okf_validate().complete is True
    finally:
        col.close()


@pytest.mark.small
def test_a_missing_vault_folder_is_not_audited_completely(absent_dir: Path) -> None:
    assert audit_bundle(absent_dir).complete is False
