"""Skills served over MCP (SEP-2640): what the server advertises and serves."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import MCPError
from fastmcp.skills import SkillsClientExtension

from markdown_vault_mcp._skills import (
    SKILLS_ROOT,
    disable_skills,
    register_skills,
    skill_file_uris,
)
from markdown_vault_mcp.config import ProjectConfig
from tests.server_factory import make_server

_WORKFLOW_URI = "skill://vault-workflow/SKILL.md"
_OKF_URI = "skill://okf-spec/SKILL.md"
_OKF_DIR = SKILLS_ROOT / "okf-spec"

# SPEC.md at open-knowledge-format/open-knowledge-format@527e81aff5, as the git
# blob id that commit's tree lists for it, so anyone can check it against
# `gh api repos/open-knowledge-format/open-knowledge-format/git/trees/527e81aff5`.
_OKF_COMMIT = "527e81aff55992be21507e97004286789126f88c"
_OKF_SPEC_BLOB = "0dc3f7aa0fc710e588ba918eb115935d41eb2943"

# Claude's scan limits on a served skill (reference/claude-mcp-client.md).
_MAX_FILE_BYTES = 100_000
_MAX_SKILL_BYTES = 400_000


@pytest.fixture
def server() -> FastMCP:
    """A server that offers the skills and nothing else."""
    mcp = FastMCP("skills")
    register_skills(mcp)
    return mcp


def _skills_client(server: FastMCP) -> Client:
    """A client that negotiates the skills extension, as Claude does."""
    return Client(server, extensions=[SkillsClientExtension()])


def _git_blob_id(data: bytes) -> str:
    return hashlib.sha1(
        b"blob %d\0" % len(data) + data, usedforsecurity=False
    ).hexdigest()


@pytest.mark.small
async def test_skills_list_names_the_bundled_skills(server: FastMCP) -> None:
    async with _skills_client(server) as client:
        skills = await client.list_skills()
    by_uri = {s.uri: s for s in skills}
    assert sorted(by_uri) == [_OKF_URI, _WORKFLOW_URI]
    assert by_uri[_WORKFLOW_URI].frontmatter.name == "vault-workflow"
    assert by_uri[_OKF_URI].frontmatter.name == "okf-spec"
    assert all(s.frontmatter.description for s in skills)


@pytest.mark.small
async def test_skill_file_reads_back_byte_for_byte(server: FastMCP) -> None:
    async with _skills_client(server) as client:
        skill = await client.read_skill(_WORKFLOW_URI)
    on_disk = (SKILLS_ROOT / "vault-workflow" / "SKILL.md").read_bytes()
    assert skill.name == "vault-workflow"
    assert skill.files["SKILL.md"] == on_disk


@pytest.mark.small
async def test_okf_skill_serves_the_spec_beside_its_licence(server: FastMCP) -> None:
    async with _skills_client(server) as client:
        skill = await client.read_skill(_OKF_URI)
    assert sorted(skill.files) == ["LICENSE.md", "PROVENANCE.md", "SKILL.md", "SPEC.md"]
    assert skill.files["SPEC.md"] == (_OKF_DIR / "SPEC.md").read_bytes()


@pytest.mark.small
async def test_a_skill_goes_with_the_feature_it_belongs_to(server: FastMCP) -> None:
    disable_skills(server, {"okf"})
    async with _skills_client(server) as client:
        skills = await client.list_skills()
        with pytest.raises(MCPError):
            await client.get_skill(_OKF_URI)
    assert [s.uri for s in skills] == [_WORKFLOW_URI]


@pytest.mark.small
async def test_a_hidden_skill_leaves_no_file_behind(server: FastMCP) -> None:
    """A client without the skills extension sees the files as resources."""
    async with Client(server) as client:
        before = {str(r.uri) for r in await client.list_resources()}
    disable_skills(server, {"okf"})
    async with Client(server) as client:
        after = {str(r.uri) for r in await client.list_resources()}
        for uri in skill_file_uris("okf-spec"):
            with pytest.raises(MCPError):
                await client.read_resource(uri)
    assert _OKF_URI in before
    assert after == {uri for uri in before if not uri.startswith("skill://okf-spec/")}


@pytest.mark.small
def test_skill_file_uris_cover_every_file_and_the_manifest() -> None:
    assert skill_file_uris("okf-spec") == {
        f"skill://okf-spec/{name}"
        for name in ("LICENSE.md", "PROVENANCE.md", "SKILL.md", "SPEC.md", "_manifest")
    }


@pytest.mark.small
async def test_disable_skills_leaves_skills_of_other_features_alone(
    server: FastMCP,
) -> None:
    disable_skills(server, {"summarize"})
    async with _skills_client(server) as client:
        skills = await client.list_skills()
    assert sorted(s.uri for s in skills) == [_OKF_URI, _WORKFLOW_URI]


@pytest.mark.medium
@pytest.mark.usefixtures("restore_logging_topology")
@pytest.mark.parametrize(
    ("okf_mode", "offered"),
    [("auto", [_OKF_URI, _WORKFLOW_URI]), ("off", [_WORKFLOW_URI])],
)
async def test_the_server_offers_the_okf_skill_unless_okf_is_off(
    vault_path: Path, okf_mode: str, offered: list[str]
) -> None:
    server = make_server(config=ProjectConfig(source_dir=vault_path, okf_mode=okf_mode))
    async with _skills_client(server) as client:
        skills = await client.list_skills()
    assert sorted(s.uri for s in skills) == offered


@pytest.mark.small
def test_plugin_only_skills_stay_out_of_the_package() -> None:
    """vault-setup repairs a server that is down; vault-summarize needs the
    plugin's vault-mapper agent. Neither can be served by the server."""
    served = sorted(p.parent.name for p in SKILLS_ROOT.glob("*/SKILL.md"))
    assert served == ["okf-spec", "vault-workflow"]


@pytest.mark.small
@pytest.mark.parametrize(
    "folder", sorted(p.parent for p in SKILLS_ROOT.glob("*/SKILL.md"))
)
def test_served_skill_fits_claudes_scan_limits(folder: Path) -> None:
    sizes = [p.stat().st_size for p in folder.rglob("*") if p.is_file()]
    assert max(sizes) <= _MAX_FILE_BYTES
    assert sum(sizes) <= _MAX_SKILL_BYTES


@pytest.mark.small
def test_bundled_okf_spec_is_the_pinned_upstream_revision() -> None:
    """SPEC.md is OKF 0.3 exactly as upstream ships it at the pinned commit.

    A failure means the file changed without a deliberate move to another OKF
    version: a new SPEC.md, PROVENANCE.md, this pin and
    docs/design/reference/okf-v0.3.md move together, in a server release.
    """
    spec = (_OKF_DIR / "SPEC.md").read_bytes()
    assert _git_blob_id(spec) == _OKF_SPEC_BLOB
    assert spec.startswith(b"# Open Knowledge Format (OKF)\n\n**Version 0.3**\n")


@pytest.mark.small
def test_okf_provenance_names_the_version_commit_and_licence() -> None:
    provenance = (_OKF_DIR / "PROVENANCE.md").read_text(encoding="utf-8")
    assert "Version 0.3" in provenance
    assert set(re.findall(r"[0-9a-f]{40}", provenance)) == {_OKF_COMMIT}
    assert "Apache License, Version 2.0" in provenance
    licence = (_OKF_DIR / "LICENSE.md").read_text(encoding="utf-8")
    assert "Apache License" in licence
    assert "Version 2.0, January 2004" in licence


@pytest.mark.medium  # Reads a page of the documentation.
def test_okf_provenance_matches_the_v03_reference() -> None:
    """The commit served is the one the v0.3 reference page records."""
    reference = (
        Path(__file__).parents[1] / "docs" / "design" / "reference" / "okf-v0.3.md"
    ).read_text(encoding="utf-8")
    match = re.search(r"SPEC\.md at commit ([0-9a-f]{7,40})", reference)
    assert match is not None
    assert _OKF_COMMIT.startswith(match.group(1))
