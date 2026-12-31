"""Guards for the knope release-PR flow's contract (fastmcp-server-template#406).

The only release-contract suite since the Phase-2 swap deleted
python-semantic-release together with its ``tests/test_release_contract.py``:
this file guards the knope flow, which the same swap armed by removing
``[tool.semantic_release]`` from ``pyproject.toml`` (an invariant asserted
below — the workflows' interlock step refuses if the block reappears).

The invariants mirror the retired PSR suite's intent, respecified for the
release-PR model:

- ``knope.toml`` and ``scripts/stamp_manifests.py`` are two halves of one
  mechanism — knope's ``versioned_files`` own the version in each
  ``pyproject.toml`` alone, the stamp Command owns the pins between the
  distributions and their ``uv.lock`` entries (every release, PEP
  440 canonical spelling — uv re-locks would rewrite a SemVer-spelled entry
  and break knope's version-agreement requirement) and the install-channel
  manifests (stable only), and a stamp declared in one half only must fail
  here rather than ship a stale file (the #325 failure shape, carried
  over).
- The stamp script is fail-loud and atomic (the markdown-vault-mcp#1083
  lesson: no warn-and-continue): a stable version moves every published
  pin, a pre-release moves ``uv.lock`` and the pins between the
  distributions and leaves the manifests byte-identical, and a missing or malformed pin exits non-zero naming the
  file.
- The promotion guard runs in two layers (release-vision D10): at prepare
  time between the prep commit and the push/PR steps (a drifted promotion
  never becomes a mergeable PR), and again BEFORE knope's Release step (a
  refusal must leave no tag behind).  It admits only release stamps plus
  ``docs/releases/**`` (migration M6).
- Committed pins may equal the last stable release OR the version the
  current diff prepares — a stable release PR is exactly the state the old
  tag-coupled asserts would reject, and under the release-PR model it must
  pass CI.  ``prepared`` counts only when it is itself a stable ``X.Y.Z``:
  an rc in ``pyproject.toml`` must never make an rc pin in the published
  manifests pass CI (the markdown-vault-mcp#1053 class).
- The prepare-time version guard judges a candidate by its stable base as
  well as its own tag: after ``vX.Y.Z`` ships from a branch, the default
  branch's next rc prepare computes the untagged ``X.Y.Z-rc.N+1``, and an
  exact-tag check let it through to fail later in the notes promotion
  (fastmcp-server-template#587).  The step's shell is executed here with
  ``knope`` and ``gh`` stubbed, so the refusal is asserted, not grepped.
- The port after a branch release (``scripts/port_bookkeeping.sh``) is
  exercised against a two-branch sandbox: the repository's newest stable
  merges its ancestry (a real merge commit, stamps moved, a page git
  merged cleanly kept as merged), an older backport — or one shipped
  while a newer stable's port is still open — ports files only, conflicts
  inside the release bookkeeping regenerate, a code conflict falls back to
  files only, a trunk mid-rc on a higher series keeps its own
  ``pyproject.toml``, a higher stable merged but not yet tagged keeps an
  older release in files mode, a re-run after the port merged does
  nothing, and a merge that fails without conflicts fails the job.  The
  invariant all of this protects — the stable knope would anchor on is the
  highest stable reachable — is asserted on every checkout with tags.
- Tags-absent behavior fails loudly only when the repo demonstrably has
  releases (``CHANGELOG.md`` carries version sections) while no tags are
  visible — the template#387 failure mode is a tag-less checkout of a
  tagged repo, not a tag-less repo; a fresh render keeps its skip.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml
from scripts.distributions import Distribution, load, release_files
from scripts.stamp_manifests import StampError
from scripts.stamp_manifests import main as stamp_main

REPO_ROOT = Path(__file__).resolve().parents[1]
KNOPE_TOML = REPO_ROOT / "knope.toml"
STAMPER = REPO_ROOT / "scripts" / "stamp_manifests.py"
GUARD = REPO_ROOT / "scripts" / "promotion_guard.sh"
PREPARE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release-prepare.yml"
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"
BUILD_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "build-release.yml"
PRE_RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "pre-release-check.yml"
NOTES_PUBLISH_WORKFLOW = (
    REPO_ROOT / ".github" / "workflows" / "release-notes-publish.yml"
)
DOCS_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "docs.yml"
UNSTABLE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "unstable.yml"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
COVERAGE_STATUS_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "coverage-status.yml"
PYPROJECT = REPO_ROOT / "pyproject.toml"
PLUGIN_JSON = Path(".claude-plugin/plugin/.claude-plugin/plugin.json")
MCP_JSON = Path(".claude-plugin/plugin/.mcp.json")


@pytest.mark.medium
def test_release_prepare_reports_on_packages() -> None:
    workflow = yaml.safe_load(PREPARE_WORKFLOW.read_text())
    steps = workflow["jobs"]["prepare"]["steps"]
    advisory = next(
        step
        for step in steps
        if "Warn about open ships-atomically" in step.get("name", "")
    )
    assert (
        'python3 scripts/package_milestones.py warn --repo "$REPO"' in advisory["run"]
    )
    assert "github.event.repository.default_branch" in advisory["if"]
    assert "Release milestone" in advisory["run"]  # legacy migration signal


@pytest.mark.medium
def test_release_closes_finished_packages() -> None:
    workflow = yaml.safe_load(RELEASE_WORKFLOW.read_text())
    steps = workflow["jobs"]["release"]["steps"]
    close = next(
        step
        for step in steps
        if step.get("name") == "Close finished package milestones"
    )
    assert "steps.release.outputs.is_prerelease != 'true'" in close["if"]
    assert (
        "github.event.pull_request.base.ref == github.event.repository.default_branch"
        in close["if"]
    )
    assert close["continue-on-error"] is True
    assert "secrets.RELEASE_TOKEN" in close["env"]["GH_TOKEN"]
    assert (
        'python3 scripts/package_milestones.py close --repo "$REPO" --version "$VERSION"'
        in close["run"]
    )
    resolve = next(i for i, step in enumerate(steps) if step.get("id") == "release")
    assert steps.index(close) > resolve


def _knope_config() -> dict[str, Any]:
    return tomllib.loads(KNOPE_TOML.read_text(encoding="utf-8"))


def _knope_workflow(name: str) -> dict[str, Any]:
    for workflow in _knope_config()["workflows"]:
        if workflow.get("name") == name:
            assert isinstance(workflow, dict)
            return workflow
    pytest.fail(f"knope.toml declares no workflow named {name!r}")


def _stamper_text() -> str:
    return STAMPER.read_text(encoding="utf-8")


@pytest.mark.medium
def test_knope_versions_each_project_and_nothing_else() -> None:
    """knope owns the version in every listed ``pyproject.toml``, nothing else.

    knope cannot read ``distributions.toml``, so its config repeats the paths.
    ``uv.lock`` must NOT be a versioned file: uv rewrites the self-version
    entry to the PEP 440 canonical spelling (``4.0.0rc1``) on any re-lock,
    and knope requires versioned files to agree with pyproject.toml's
    SemVer spelling (``4.0.0-rc.1``) — as a versioned file, every re-lock
    during an rc window would break the next ``PrepareRelease``.  The stamp
    script owns the lockfile entry instead (canonical spelling, every
    release), asserted behaviorally below.
    """
    projects = [d.project.as_posix() for d in load(REPO_ROOT / "distributions.toml")]
    assert _knope_config()["package"]["versioned_files"] == projects


@pytest.mark.medium
def test_knope_changelog_config_keeps_todays_section_titles() -> None:
    """``CHANGELOG.md`` stays the changelog; sections keep today's names.

    Order matters: knope renders sections in declaration order, and breaking
    changes must lead the changelog section and the release body.
    """
    package = _knope_config()["package"]
    assert package["changelog"] == "CHANGELOG.md"
    sections = [
        (str(s["name"]), list(s["types"])) for s in package["extra_changelog_sections"]
    ]
    assert sections == [
        ("Breaking Changes", ["major"]),
        ("Features", ["minor"]),
        ("Bug Fixes", ["patch"]),
    ]


@pytest.mark.medium
def test_prepare_workflow_invokes_the_stamp_script() -> None:
    """The invocation-coupling assert, knope edition.

    knope's ``versioned_files`` cover only ``pyproject.toml``; ``uv.lock``'s
    self-version entry and the install-channel manifests move via the stamp
    Command.  A stamp script that exists but is never invoked (or an
    invocation whose script is gone) ships a stale lockfile and manifests
    silently — exactly the #325 failure shape.
    """
    steps = _knope_workflow("prepare-release")["steps"]
    types = [step.get("type") for step in steps]
    assert "PrepareRelease" in types
    commands = [
        str(step.get("command", "")) for step in steps if step.get("type") == "Command"
    ]
    stamp_commands = [c for c in commands if "scripts/stamp_manifests.py" in c]
    assert stamp_commands, "prepare-release never invokes scripts/stamp_manifests.py"
    assert all("$version" in c for c in stamp_commands), (
        "the stamp Command must pass knope's $version"
    )
    assert STAMPER.is_file(), f"{STAMPER} is missing"
    # The stamp runs after PrepareRelease (which computes $version) and
    # before the commit Command that stages the release commit.
    prepare_idx = types.index("PrepareRelease")
    stamp_idx = next(
        i
        for i, step in enumerate(steps)
        if "scripts/stamp_manifests.py" in str(step.get("command", ""))
    )
    commit_idx = next(
        i
        for i, step in enumerate(steps)
        if "git commit" in str(step.get("command", ""))
    )
    assert prepare_idx < stamp_idx < commit_idx


@pytest.mark.medium
def test_prepare_promotes_notes_before_release_commit() -> None:
    text = KNOPE_TOML.read_text(encoding="utf-8")
    prepare = text[
        text.index('name = "prepare-release"') : text.index('name = "tag-release"')
    ]
    assert (
        prepare.index("scripts/stamp_manifests.py $version")
        < prepare.index("scripts/promote_release_notes.py $version")
        < prepare.index('git commit -m \\"chore: prepare release $version\\"')
    )


@pytest.mark.medium
def test_release_prepare_has_no_model_or_notes_bypass() -> None:
    text = PREPARE_WORKFLOW.read_text(encoding="utf-8")
    forbidden = (
        "CLAUDE_CODE_OAUTH_TOKEN",
        "anthropics/",
        "skip_notes",
        "full_redraft",
        "draft-notes",
        "gh pr ready --undo",
        "release-notes-draft",
    )
    assert not {token for token in forbidden if token in text}


@pytest.mark.medium
def test_hosted_release_notes_workflow_is_absent() -> None:
    assert not (REPO_ROOT / ".github" / "workflows" / "release-notes.yml").exists()


@pytest.mark.medium
def test_release_pr_body_assigns_freshness_to_reviewers() -> None:
    text = KNOPE_TOML.read_text(encoding="utf-8")
    assert "notes-range-end" in text
    assert "meaningful" in text
    assert "re-dispatch" in text
    assert "held as a DRAFT" not in text


@pytest.mark.medium
def test_prepare_workflow_runs_the_guard_between_commit_and_push() -> None:
    """The prepare-time half of the two-layer guard (release-vision D10).

    A drifted promotion must refuse at prepare time — after the prep commit
    exists (the guard reads the stamped pyproject version and diffs the
    last reachable rc against HEAD) and BEFORE the push and
    CreatePullRequest steps — so it never becomes a mergeable PR and no
    stamped branch is left behind.  The tag-release guard below stays as
    the backstop for drift landing between prepare and merge.
    """
    steps = _knope_workflow("prepare-release")["steps"]
    commands = [str(step.get("command", "")) for step in steps]
    guard_indices = [
        i for i, c in enumerate(commands) if "scripts/promotion_guard.sh" in c
    ]
    assert guard_indices, "prepare-release never invokes scripts/promotion_guard.sh"
    commit_idx = next(i for i, c in enumerate(commands) if "git commit" in c)
    push_idx = next(i for i, c in enumerate(commands) if "git push" in c)
    pr_idx = next(
        i for i, step in enumerate(steps) if step.get("type") == "CreatePullRequest"
    )
    assert commit_idx < guard_indices[0] < push_idx < pr_idx, (
        "the prepare-time guard must run after the prep commit and before "
        "the push/CreatePullRequest steps"
    )


@pytest.mark.medium
def test_tag_workflow_runs_the_guard_before_release() -> None:
    """Guard-before-Release ordering is load-bearing (release-vision D10).

    Tags are immutable: a same-source refusal that fired after tagging would
    recreate exactly the burned-tag failure class the redesign removes —
    this is the hard backstop behind the prepare-time gate above.
    """
    steps = _knope_workflow("tag-release")["steps"]
    guard_indices = [
        i
        for i, step in enumerate(steps)
        if "scripts/promotion_guard.sh" in str(step.get("command", ""))
    ]
    assert guard_indices, "tag-release never invokes scripts/promotion_guard.sh"
    release_idx = next(
        i for i, step in enumerate(steps) if step.get("type") == "Release"
    )
    assert guard_indices[0] < release_idx, (
        "the promotion guard must run BEFORE the Release step"
    )
    assert GUARD.is_file(), f"{GUARD} is missing"


@pytest.mark.medium
def test_pyproject_carries_no_semantic_release_block() -> None:
    """The PSR config block stays gone — the knope flow's arming condition.

    Both release workflows' interlock step refuses while a
    ``[tool.semantic_release]`` block exists, so its reappearance would not
    just resurrect dead config: it would turn every prepare dispatch and
    every release-PR merge into a refusal.  Two release models must never
    both be live (migration P1.0/P2).
    """
    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        data = tomllib.load(fh)
    assert "semantic_release" not in data.get("tool", {}), (
        "pyproject.toml carries [tool.semantic_release] — python-semantic-"
        "release was removed in the knope swap, and the release workflows' "
        "interlock refuses while the block exists"
    )


@pytest.mark.medium
def test_changelog_carries_the_insertion_flag() -> None:
    """``CHANGELOG.md`` keeps the ``<!-- version list -->`` insertion flag.

    Carried over from the retired PSR contract suite (template#350): the
    seeded changelog places machine-written version sections below this flag
    line, and the port-bookkeeping job in release.yml inserts a backported
    section directly beneath it.  If this project's CHANGELOG.md predates
    the flag, add the line once, by hand, where version sections should
    begin (typically after the intro prose).
    """
    flag = "<!-- version list -->"
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert flag in changelog, (
        f"CHANGELOG.md lacks the insertion flag — add this exact line once, "
        f"where version sections should be inserted: {flag}"
    )


@pytest.mark.medium
def test_promotion_guard_allows_only_release_metadata() -> None:
    """The guard's allowed set is release stamps + ``docs/releases/**`` (M6).

    Notes pages are release metadata like the changelog section: the notes PR
    for the release being promoted legitimately lands between rc and stable,
    and a stamps-only guard would burn an rc on a docs page.
    """
    stamps = release_files(load(REPO_ROOT / "distributions.toml"))
    assert {
        "pyproject.toml",
        "uv.lock",
        "CHANGELOG.md",
        "server.json",
        PLUGIN_JSON.as_posix(),
        MCP_JSON.as_posix(),
    } <= {path.as_posix() for path in stamps}
    text = GUARD.read_text(encoding="utf-8")
    assert "docs/releases/" in text, (
        "guard must admit docs/releases/** — notes merged during the rc "
        "window are part of the promotion diff (migration M6)"
    )
    assert ".vale/styles/config/vocabularies/" in text, (
        "guard must admit the Vale vocabulary subtree — notes PRs "
        "legitimately add accept.txt entries alongside the page (M6)"
    )


@pytest.mark.medium
def test_release_workflows_are_interlocked_on_the_psr_block() -> None:
    """Both GitHub workflows refuse if the PSR block reappears (P1.0/P2).

    During the additive phase this interlock kept the knope flow inert;
    since the Phase-2 swap deleted ``[tool.semantic_release]`` it always
    passes, and it stays as the permanent swap-completeness guard: two
    release models must never both be live, so a resurrected PSR block must
    make a dispatch or a merged release PR exit non-zero before any knope
    step runs.
    """
    for workflow in (PREPARE_WORKFLOW, RELEASE_WORKFLOW):
        text = workflow.read_text(encoding="utf-8")
        # Anchor on the interlock STEP's name, not on the first mention of
        # semantic_release (header comments mention it too, which would make
        # the ordering assert vacuous).
        step_name = "Refuse while python-semantic-release"
        assert step_name in text, f"{workflow.name}: interlock step missing"
        interlock = text.index(step_name)
        assert "exit 1" in text[interlock:], f"{workflow.name}: interlock does not fail"
        assert interlock < text.index("knope-dev/action"), (
            f"{workflow.name}: the interlock must run before knope is even installed"
        )
        assert "fetch-tags: true" in text, (
            f"{workflow.name}: knope's version computation and the promotion "
            "guard both need release tags in the checkout"
        )


@pytest.mark.medium
def test_release_workflow_binds_the_prep_head_to_the_base() -> None:
    """A merged prep PR only releases when its head matches its base.

    The job-level ``if`` can only prefix-match the head, so a step must
    compute the exact prep branch for the PR's base
    (``knope/prepare/<base with slashes as dashes>``) and hard-fail on a
    mismatch — a prep PR retargeted at a different base must never be
    treated as that base's release decision.  It runs before knope is
    installed, like the interlock.
    """
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    step_name = "Refuse a prep head that does not match the PR's base"
    assert step_name in text, "head-to-base binding step missing"
    idx = text.index(step_name)
    assert 'expected="knope/prepare/${BASE_REF//\\//-}"' in text, (
        "the step must derive the expected head from the PR's base with "
        "release-prepare.yml's exact slash-to-dash mapping"
    )
    assert "exit 1" in text[idx:], "the binding step does not fail on mismatch"
    assert idx < text.index("knope-dev/action"), (
        "the binding step must run before knope is even installed"
    )


@pytest.mark.medium
def test_prepare_collision_step_covers_tags_and_open_release_prs() -> None:
    """The prepare-time version check refuses tags AND open-PR reservations.

    A version is claimed by a repo-global tag or by another base's open
    release PR (merging it creates the tag) — the step must read each open
    ``knope/prepare/*`` PR's stamped ``pyproject.toml`` version (the same
    file release.yml derives the tag from — never the mutable PR title,
    whose retitling would silently drop a reservation), skip its own prep
    branch, and name ``override_version`` as a remedy.  The gh calls
    degrade to the tag-only check on API failure rather than failing the
    prepare.
    """
    text = PREPARE_WORKFLOW.read_text(encoding="utf-8")
    step_name = "Refuse a version that is already tagged or reserved"
    assert step_name in text, "version tag/reservation step missing"
    step = text[text.index(step_name) :]
    step = step[: step.index("- name:")] if "- name:" in step else step
    assert "gh pr list" in step, "no open-release-PR reservation query"
    assert 'startswith("knope/prepare/")' in step, (
        "the reservation query must filter to prep-branch heads"
    )
    assert "contents/pyproject.toml?ref=" in step, (
        "the reserved version must be read from each prep head's committed "
        "pyproject.toml, not from the mutable PR title"
    )
    assert "chore: prepare release " not in step, (
        "reservation parsing must not key on the mutable release-PR title"
    )
    assert '"$head" = "$PREP_BRANCH"' in step, (
        "the step must skip this dispatch's own prep branch"
    )
    assert "override_version" in step, "the refusals must name the override remedy"
    assert "%-rc.*" in step, (
        "the step must derive an rc's stable base — an exact-tag check lets an "
        "rc through when its stable already shipped from another branch (#587)"
    )
    assert "|| true" in step.split("gh pr list", 1)[1], (
        "the gh call must degrade to the tag-only check on API failure"
    )


_RESERVE_STEP = "Refuse a version that is already tagged or reserved"


def _reserve_step_script() -> str:
    """The reservation step's ``run:`` script, ready for a plain ``bash``.

    The one Actions expression inside the script is the channel flags
    passed to knope's dry run; bash would reject its literal dollar-brace
    opener as a bad substitution, and the stubbed ``knope`` ignores its
    flags anyway.
    """
    workflow = yaml.safe_load(PREPARE_WORKFLOW.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["prepare"]["steps"]
    step = next(s for s in steps if s.get("name") == _RESERVE_STEP)
    return re.sub(r"\$\{\{[^}]*\}\}", "", str(step["run"]))


@pytest.fixture
def reserve_sandbox(tmp_path: Path) -> Path:
    """A one-commit repo whose tags each test sets, plus a stub ``bin/``.

    The step is run HERE, never against this checkout: a downstream's real
    tags would otherwise leak into the collision check.
    """
    repo = tmp_path / "repo"
    repo.mkdir()

    def run(*args: str) -> None:
        subprocess.run(args, cwd=repo, check=True, capture_output=True)

    run("git", "init", "-q")
    run("git", "config", "user.email", "reserve@test")
    run("git", "config", "user.name", "reserve")
    (repo / "pyproject.toml").write_text(
        '[project]\nversion = "0.0.0"\n', encoding="utf-8"
    )
    run("git", "add", "-A")
    run("git", "commit", "-q", "-m", "seed")
    (tmp_path / "bin").mkdir()
    return repo


def _run_reserve_step(
    sandbox: Path,
    computed: str,
    *,
    reserved: dict[str, str] | None = None,
    prep_branch: str = "knope/prepare/main",
) -> tuple[subprocess.CompletedProcess[str], str]:
    """Run the real step against ``sandbox`` with ``knope`` and ``gh`` stubbed.

    ``computed`` is the version knope's dry run would print; ``reserved``
    maps other open prep heads to the version their committed
    ``pyproject.toml`` carries.  The ``gh`` stub answers the two calls the
    step makes — the open-PR head listing and the per-head file read —
    with the post-``--jq`` output the real CLI would produce.  Returns the
    completed process and whatever the step wrote to ``GITHUB_OUTPUT``.
    """
    bin_dir = sandbox.parent / "bin"
    knope = bin_dir / "knope"
    knope.write_text(
        f"#!/bin/sh\necho 'Would add the following to pyproject.toml: {computed}'\n",
        encoding="utf-8",
    )
    knope.chmod(0o755)
    heads = reserved or {}
    listing = "\n".join(f"    echo {shlex.quote(head)}" for head in heads) or "    :"
    reads = "\n".join(
        f"      *'ref={head}'*) printf '%s' 'version = \"{version}\"' | base64 ;;"
        for head, version in heads.items()
    )
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        "  pr)\n"
        f"{listing}\n"
        "    ;;\n"
        "  api)\n"
        '    case "$2" in\n'
        f"{reads}\n"
        "      *) exit 1 ;;\n"
        "    esac\n"
        "    ;;\n"
        "  *) exit 1 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    output = sandbox.parent / "github_output"
    output.write_text("", encoding="utf-8")
    env = {
        "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
        "HOME": str(sandbox.parent),
        "GITHUB_OUTPUT": str(output),
        "GITHUB_REF_NAME": "main",
        "PREP_BRANCH": prep_branch,
        "REPO": "example/project",
        "GH_TOKEN": "stub",
    }
    # `bash -e`: what Actions runs a `run:` script under when no `shell:`
    # is declared, so the step's exit status here is the step's on CI.
    completed = subprocess.run(
        ["bash", "-e", "-c", _reserve_step_script()],
        cwd=sandbox,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed, output.read_text(encoding="utf-8")


def _tag(sandbox: Path, *tags: str) -> None:
    for tag in tags:
        subprocess.run(
            ["git", "tag", tag], cwd=sandbox, check=True, capture_output=True
        )


@pytest.mark.medium
def test_reserve_step_refuses_an_exactly_tagged_version(
    reserve_sandbox: Path,
) -> None:
    """The original collision: the computed stable already carries a tag."""
    _tag(reserve_sandbox, "v4.1.0")
    result, output = _run_reserve_step(reserve_sandbox, "4.1.0")
    assert result.returncode != 0, result.stdout + result.stderr
    assert "v4.1.0 is already tagged" in result.stdout
    assert "override_version" in result.stdout
    assert "version=" not in output


@pytest.mark.medium
def test_reserve_step_refuses_an_rc_whose_stable_base_is_tagged(
    reserve_sandbox: Path,
) -> None:
    """An rc for an already-shipped version refuses at the guard (#587).

    After ``vX.Y.0`` ships from ``release/X.Y``, the default branch's
    stamps still read ``X.Y.0-rc.N`` and its next rc prepare computes
    ``X.Y.0-rc.N+1`` — a tag that does not exist, so an exact-tag check
    lets it through to fail one step later in the notes promotion with a
    message that never mentions the collision.  The guard must ask
    whether the rc's stable base is tagged, and refuse there with the
    remedies.
    """
    _tag(reserve_sandbox, "v4.1.0-rc.0", "v4.1.0")
    result, output = _run_reserve_step(reserve_sandbox, "4.1.0-rc.1")
    assert result.returncode != 0, (
        "an rc for an already-tagged stable passed the guard: "
        f"{result.stdout}{result.stderr}"
    )
    assert "v4.1.0 is already tagged" in result.stdout, result.stdout
    assert "override_version" in result.stdout, "the refusal must name the remedy"
    assert "version=" not in output


@pytest.mark.medium
def test_reserve_step_admits_an_rc_whose_stable_base_is_untagged(
    reserve_sandbox: Path,
) -> None:
    """The ordinary rc cycle — earlier rcs tagged, stable not — proceeds."""
    _tag(reserve_sandbox, "v4.0.0", "v4.1.0-rc.0")
    result, output = _run_reserve_step(reserve_sandbox, "4.1.0-rc.1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "version=4.1.0-rc.1" in output


@pytest.mark.medium
def test_reserve_step_refuses_an_rc_whose_stable_base_is_reserved(
    reserve_sandbox: Path,
) -> None:
    """An open stable release PR for ``X.Y.Z`` blocks an ``X.Y.Z-rc.N``.

    The reservation half compared exact versions too: a candidate and the
    stable it is a candidate for, in flight from different bases, would
    both pass, and with merge order uncontrolled the stable could land
    first, tagging the rc behind its own stable.
    """
    result, output = _run_reserve_step(
        reserve_sandbox,
        "4.1.0-rc.1",
        reserved={"knope/prepare/release-4.1": "4.1.0"},
    )
    assert result.returncode != 0, (
        f"an rc for a reserved stable passed the guard: {result.stdout}{result.stderr}"
    )
    assert "knope/prepare/release-4.1" in result.stdout, result.stdout
    assert "version=" not in output


@pytest.mark.medium
def test_reserve_step_refuses_a_stable_whose_rc_is_reserved(
    reserve_sandbox: Path,
) -> None:
    """The mirror image: an open rc PR for ``X.Y.Z`` blocks stable ``X.Y.Z``."""
    result, output = _run_reserve_step(
        reserve_sandbox,
        "4.1.0",
        reserved={"knope/prepare/main": "4.1.0-rc.1"},
        prep_branch="knope/prepare/release-4.1",
    )
    assert result.returncode != 0, (
        "a stable with an rc reserved elsewhere passed the guard: "
        f"{result.stdout}{result.stderr}"
    )
    assert "knope/prepare/main" in result.stdout, result.stdout
    assert "version=" not in output


@pytest.mark.medium
def test_reserve_step_admits_an_rc_of_another_series(
    reserve_sandbox: Path,
) -> None:
    """A reservation for a DIFFERENT series is no collision at all."""
    _tag(reserve_sandbox, "v4.0.0")
    result, output = _run_reserve_step(
        reserve_sandbox,
        "4.1.0-rc.0",
        reserved={"knope/prepare/release-4.0": "4.0.1"},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "version=4.1.0-rc.0" in output


@pytest.mark.medium
def test_prepare_concurrency_group_is_global() -> None:
    """The prepare job serializes globally — the reservation must be atomic.

    The version-reservation step reads the open release PRs BEFORE
    ``CreatePullRequest`` writes this run's own: with per-base buckets, two
    concurrent prepares on different bases computing the same version both
    pass the check and open two mergeable release PRs racing for one tag.
    One global bucket makes check-through-create atomic — the second
    prepare always sees the first's open PR.  release.yml's release job
    deliberately KEEPS per-base buckets (a backport must not serialise
    behind a trunk release); its mutable rolling channels are protected by
    their own publish-time rechecks, asserted below.
    """
    prepare = PREPARE_WORKFLOW.read_text(encoding="utf-8")
    match = re.search(r"concurrency:\n\s+group: (.+)\n", prepare)
    assert match, "release-prepare.yml declares no concurrency group"
    assert match.group(1).strip() == "release-prepare", (
        "the prepare concurrency group must be the fixed string "
        f"'release-prepare' (atomic cross-base reservation), got: {match.group(1)!r}"
    )
    release = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    assert "group: release-${{ github.event.pull_request.base.ref }}" in release, (
        "release.yml's release job must keep its per-base concurrency bucket"
    )


def _release_job_block(name: str) -> str:
    """The text of one top-level job in release.yml."""
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    start = text.index(f"\n  {name}:\n")
    following = re.compile(r"\n  [a-z][a-z-]*:\n").search(text, start + 1)
    return text[start : following.start() if following else len(text)]


@pytest.mark.medium
@pytest.mark.parametrize(
    ("job", "group"),
    [
        ("publish-docker", "release-rolling-docker"),
        ("publish-claude-plugin", "release-rolling-marketplace"),
        ("publish-registry", "release-rolling-registry"),
    ],
)
def test_mutable_channels_recheck_ordering_at_publish_time(
    job: str, group: str
) -> None:
    """Every mutable rolling channel rechecks tag ordering before writing.

    The release job's ordering outputs go stale the moment a concurrent
    stable on another base tags (release buckets are per base), and a stale
    publish finishing last would repoint a rolling channel at older
    content.  Each mutable channel therefore re-derives the answer inside
    its own publish job, serialized by a per-channel global concurrency
    group — the last writer always sees every earlier release's tag, so the
    channel converges to the true newest regardless of finish order.  The
    per-version channels (PyPI, GitHub-release assets, mcpb) stay
    mutex-free: their writes are immutable and unordered.
    """
    block = _release_job_block(job)
    assert f"group: {group}" in block, f"{job} lost its per-channel mutex"
    assert "cancel-in-progress: false" in block
    assert "id: recheck" in block, f"{job} lost its publish-time ordering recheck"
    assert "sort -V" in block, f"{job}'s recheck lost the version-ordered comparison"


@pytest.mark.medium
def test_docker_rolling_tags_gate_on_the_recheck_not_the_release_job() -> None:
    """The rolling-tag enables read the publish-time recheck's outputs.

    Wiring them back to ``needs.release.outputs`` would resurrect the stale
    ordering race the recheck exists to close, while leaving the recheck
    step green — exactly the silent-drift shape this suite guards against.
    """
    block = _release_job_block("publish-docker")
    for output in ("is_latest", "is_latest_minor", "is_latest_major", "is_newest_rc"):
        needle = "enable=${{ steps.recheck.outputs." + output + " == 'true' }}"
        assert needle in block, (
            f"the rolling-tag enable for {output} must read the recheck step"
        )
    assert "enable=${{ needs.release.outputs" not in block, (
        "no rolling-tag enable may read the release job's stale-able outputs"
    )


@pytest.mark.medium
def test_docker_rc_tag_is_ordering_gated_and_disjoint_from_latest() -> None:
    """An rc release repoints the rolling ``rc`` tag, and only that one.

    Before template#360 the rc-fed rolling tag was ``unstable`` and its
    enable was the bare ``prerelease`` flag — no ordering at all, so a
    backport rc repointed it backwards.  #360 retired the tag rather than
    fixing the gate, which left rcs with no rolling pointer whatsoever:
    ``edge`` follows ``main``, not a stabilisation branch, so "run the
    current candidate" had no answer.  ``rc`` restores the pointer *with*
    the ordering discipline ``latest`` already had.

    Two properties are asserted, both of which have been wrong in the past:

    1. The ``rc`` enable exists and reads the publish-time recheck.
    2. The two ordering families are disjoint — no stable rolling tag reads
       ``is_newest_rc`` and the ``rc`` tag reads nothing else — so a stable
       release can never move ``rc`` nor an rc move ``latest``.
    """
    block = _release_job_block("publish-docker")
    tag_lines = [
        line.strip()
        for line in block.splitlines()
        if line.strip().startswith("type=raw,")
    ]
    rc_lines = [line for line in tag_lines if line.startswith("type=raw,value=rc,")]
    assert len(rc_lines) == 1, (
        f"publish-docker must push exactly one rolling `rc` tag line, got: {rc_lines}"
    )
    assert "is_newest_rc" in rc_lines[0], (
        "the `rc` tag must be gated on the rc ordering output, not on the "
        f"bare prerelease flag (template#360's regression): {rc_lines[0]}"
    )
    for line in tag_lines:
        if line in rc_lines:
            continue
        assert "is_newest_rc" not in line, (
            f"a stable rolling tag must never follow the rc ordering: {line}"
        )
    for stable_output in ("is_latest", "is_latest_minor", "is_latest_major"):
        assert stable_output not in rc_lines[0], (
            f"the `rc` tag must not read {stable_output}: {rc_lines[0]}"
        )


@pytest.mark.medium
def test_rc_ordering_compares_base_versions_not_rc_tags() -> None:
    """The rc gate never version-sorts an rc tag against a stable tag.

    ``sort -V`` does not implement semver prerelease precedence: it orders
    ``v4.0.0`` BEFORE ``v4.0.0-rc.1``.  Ranking rcs among themselves is
    fine, but comparing an rc tag directly against a stable one silently
    inverts, and would let a leftover candidate of an already-released
    version keep ``rc`` ahead of ``latest``.  The gate therefore strips
    ``-rc.N`` and compares the BASE version — this asserts that stripping
    survives, because losing it produces no error, just a wrong tag.
    """
    block = _release_job_block("publish-docker")
    assert "${TAG%-rc.*}" in block, (
        "the rc ordering must compare the rc's base version against the "
        "newest stable; `sort -V` inverts if given the rc tag itself"
    )


# --- Everything is built and checked before the tag (#3194) ----------------
#
# In 5.0.0 a tool download failed after the tag: the version was tagged and
# announced, and no package was published (#1556).  These tests read the
# parsed workflows, so a reworded step cannot satisfy them.

_PUBLISHING_JOBS = (
    "publish-pypi-core",
    "publish-pypi",
    "publish-docker",
    "publish-github-assets",
    "publish-registry",
)

# What a job after the tag may run: these read a file or this repository, or
# upload to a channel.
_ACTIONS_AFTER_THE_TAG = {
    "actions/checkout",
    "actions/download-artifact",
    "docker/login-action",
    "docker/metadata-action",
    "pypa/gh-action-pypi-publish",
    "actions/attest-build-provenance",
    "actions/attest-sbom",
}


def _jobs(workflow: Path) -> dict[str, Any]:
    """Return a workflow's parsed jobs."""
    jobs: dict[str, Any] = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]
    return jobs


def _needs(job: dict[str, Any]) -> list[str]:
    """Return the jobs a job waits for, as a list."""
    needs = job.get("needs", [])
    return [needs] if isinstance(needs, str) else list(needs)


def _uses(job: dict[str, Any]) -> list[str]:
    """Return the actions a job's steps use, without their pins."""
    return [step["uses"].split("@")[0] for step in job["steps"] if "uses" in step]


def _artifact_inputs(jobs: dict[str, Any], action: str) -> list[dict[str, Any]]:
    """Return the inputs of every ``action`` step of ``jobs``."""
    return [
        step["with"]
        for job in jobs.values()
        for step in job.get("steps", [])
        if step.get("uses", "").startswith(f"{action}@")
    ]


def _output_reference(expression: str, scope: str) -> tuple[str, str]:
    """Split ``${{ <scope>.<owner>.outputs.<output> }}`` into owner and output."""
    match = re.fullmatch(
        rf"\$\{{\{{ {scope}\.([\w-]+)\.outputs\.([\w-]+) \}}\}}", expression
    )
    assert match, f"not one output of {scope}: {expression!r}"
    return match[1], match[2]


def _uploaded_under(output: str) -> str:
    """Follow an ID that the build hands over to the artifact it stands for."""
    build = yaml.safe_load(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    value = build[True]["workflow_call"]["outputs"][output]["value"]
    job_name, job_output = _output_reference(value, "jobs")
    job = build["jobs"][job_name]
    step_id, step_output = _output_reference(job["outputs"][job_output], "steps")
    assert step_output == "artifact-id"
    (upload,) = (step for step in job["steps"] if step.get("id") == step_id)
    assert upload["uses"].startswith("actions/upload-artifact@")
    return str(upload["with"]["name"])


@pytest.mark.medium
def test_the_tag_waits_for_the_checks_and_the_build() -> None:
    """Only the job that needs both the checks and the build may tag."""
    jobs = _jobs(RELEASE_WORKFLOW)
    assert jobs["build"]["uses"] == "./.github/workflows/build-release.yml"
    assert _needs(jobs["build"]) == ["check"]
    assert set(_needs(jobs["release"])) == {"check", "build"}
    taggers = [
        name
        for name, job in jobs.items()
        if any(
            "knope tag-release" in step.get("run", "") for step in job.get("steps", [])
        )
    ]
    assert taggers == ["release"]


@pytest.mark.medium
def test_jobs_before_the_tag_can_publish_nothing() -> None:
    """The checks and the build hold no write permission and no secret."""
    text = BUILD_WORKFLOW.read_text(encoding="utf-8")
    assert yaml.safe_load(text)["permissions"] == {"contents": "read"}
    assert "secrets." not in text
    for name, job in _jobs(BUILD_WORKFLOW).items():
        assert "permissions" not in job, f"{name} asks for permissions of its own"
    release = yaml.safe_load(RELEASE_WORKFLOW.read_text(encoding="utf-8"))
    assert release["permissions"] == {"contents": "read"}
    for name in ("check", "build"):
        assert "permissions" not in release["jobs"][name]
        assert "secrets" not in release["jobs"][name]
    assert "secrets." not in _release_job_block("check")


@pytest.mark.medium
def test_the_build_checks_out_the_commit_that_gets_the_tag() -> None:
    """Every job up to the tag names the merge commit; no tag exists yet."""
    merge_commit = "${{ github.event.pull_request.merge_commit_sha }}"
    release = _jobs(RELEASE_WORKFLOW)
    assert release["build"]["with"]["ref"] == merge_commit
    for jobs, names, ref in (
        (release, ("check", "release"), merge_commit),
        (_jobs(BUILD_WORKFLOW), tuple(_jobs(BUILD_WORKFLOW)), "${{ inputs.ref }}"),
    ):
        for name in names:
            for step in jobs[name]["steps"]:
                if step.get("uses", "").startswith("actions/checkout@"):
                    assert step["with"]["ref"] == ref, f"{name} builds something else"


@pytest.mark.medium
@pytest.mark.parametrize("name", _PUBLISHING_JOBS)
def test_publishing_jobs_build_and_fetch_nothing(name: str) -> None:
    """After the tag, a job takes the checked files and uploads them.

    A build, or a tool fetched from another site, can fail after the tag
    exists.  A new action here needs a decision: does it only upload?
    """
    job = _jobs(RELEASE_WORKFLOW)[name]
    assert "build" in _needs(job), f"{name} reads files the build job made"
    assert set(_uses(job)) <= _ACTIONS_AFTER_THE_TAG
    script = "\n".join(step.get("run", "") for step in job["steps"])
    fetches = r"\b(curl|wget|npm|npx|pip|uv|uvx|apt-get|docker build|buildx)\b"
    assert not re.search(fetches, script), f"{name} builds or fetches after the tag"


# --- What points at a release moves last (#3196) ----------------------------


@pytest.mark.medium
@pytest.mark.parametrize(
    ("pointer", "installed_from"),
    [
        ("publish-claude-plugin", {"publish-pypi"}),
        ("publish-registry", {"publish-pypi", "publish-docker"}),
        (
            "publish-docs",
            {"publish-pypi", "publish-docker", "publish-github-assets"},
        ),
    ],
)
def test_a_pointer_waits_for_what_it_names(
    pointer: str, installed_from: set[str]
) -> None:
    """A failed publish skips the job that would point people at it.

    Exactly these jobs: a backport skips the marketplace and the registry,
    and a job that needs a skipped one is skipped too.  A status function in
    the condition would run the job after a failure.
    """
    job = _jobs(RELEASE_WORKFLOW)[pointer]
    publishes = {name for name in _needs(job) if name.startswith("publish-")}
    assert publishes == installed_from
    assert "needs.release.outputs.is_prerelease == 'false'" in job["if"]
    assert not re.search(r"always\(|failure\(|cancelled\(", job["if"])


@pytest.mark.medium
def test_every_stable_release_deploys_its_docs_from_the_tag() -> None:
    """A backport updates its own series, from the code it released."""
    job = _jobs(RELEASE_WORKFLOW)["publish-docs"]
    assert "is_latest" not in job["if"]
    assert job["concurrency"] == {
        "group": "release-rolling-docs",
        "cancel-in-progress": False,
    }
    (checkout,) = (s for s in job["steps"] if "actions/checkout" in s.get("uses", ""))
    assert checkout["with"]["ref"] == "${{ needs.release.outputs.tag }}"
    assert job["steps"][-1]["run"] == 'bash scripts/deploy_docs.sh "$VERSION"'


@pytest.mark.medium
def test_no_workflow_starts_on_the_release_event() -> None:
    """The event fires when the tag exists, before anything is published."""
    for workflow in sorted(RELEASE_WORKFLOW.parent.glob("*.yml")):
        triggers = yaml.safe_load(workflow.read_text(encoding="utf-8"))[True]
        assert "release" not in triggers, f"{workflow.name} runs before the publishes"


@pytest.mark.medium
def test_the_docs_are_built_before_the_tag() -> None:
    """A page that breaks the strict build stops the release without a tag."""
    steps = _jobs(BUILD_WORKFLOW)["docs"]["steps"]
    assert steps[-1]["run"].endswith("mkdocs build --strict")


@pytest.mark.medium
def test_the_release_job_builds_nothing() -> None:
    """The job that tags installs its own tool before the tag, and no other."""
    job = _jobs(RELEASE_WORKFLOW)["release"]
    assert _uses(job) == ["actions/checkout", "knope-dev/action"]
    tag = next(
        i for i, s in enumerate(job["steps"]) if "knope tag-release" in s.get("run", "")
    )
    assert not any("uses" in step for step in job["steps"][tag:])


@pytest.mark.medium
def test_every_built_file_is_published_and_no_other() -> None:
    """The publish jobs download exactly what the build uploads.

    By ID, so that a file uploaded again under the same name is refused.  The
    two fetched by name are compared with a checksum before their first use.
    A lost output would be an empty ID, for which the action downloads every
    artifact of the run, so each one is followed back to its upload.
    """
    uploads = _artifact_inputs(_jobs(BUILD_WORKFLOW), "actions/upload-artifact")
    built = [upload["name"] for upload in uploads]
    assert len(built) == len(set(built))
    by_name, by_id = set(), set()
    for download in _artifact_inputs(
        _jobs(RELEASE_WORKFLOW), "actions/download-artifact"
    ):
        if "artifact-ids" in download:
            owner, output = _output_reference(download["artifact-ids"], "needs")
            assert owner == "build"
            assert output == f"{_uploaded_under(output)}-id"
            by_id.add(_uploaded_under(output))
        else:
            by_name.add(download["name"])
    assert by_name == {"docker-image", "mcp-publisher"}
    assert by_id == set(built) - by_name
    rehearsed = _artifact_inputs(
        _jobs(PRE_RELEASE_WORKFLOW), "actions/download-artifact"
    )
    assert {download["name"] for download in rehearsed} <= set(built)


@pytest.mark.medium
def test_the_checked_wheel_is_the_one_handed_over() -> None:
    """python-check reads by the ID that the publish jobs read by."""
    jobs = _jobs(BUILD_WORKFLOW)
    (download,) = _artifact_inputs(
        {"python-check": jobs["python-check"]}, "actions/download-artifact"
    )
    owner, output = _output_reference(download["artifact-ids"], "needs")
    assert owner in _needs(jobs["python-check"])
    assert jobs[owner]["outputs"][output] == (
        "${{ steps.upload-dist.outputs.artifact-id }}"
    )


def _pypi_jobs(jobs: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return the jobs that upload to PyPI."""
    return {
        name: job
        for name, job in jobs.items()
        if "pypa/gh-action-pypi-publish" in _uses({"steps": [], **job})
    }


def _pypi_problems(
    distributions: list[Distribution], jobs: dict[str, Any]
) -> list[str]:
    """Say where the PyPI jobs depart from the list."""
    taken = {
        name: "\n".join(step.get("run", "") for step in job["steps"])
        for name, job in _pypi_jobs(jobs).items()
    }
    job_of: dict[str, str] = {}
    problems = []
    for distribution in distributions:
        files = f"mv dist/{distribution.name.replace('-', '_')}-* upload/"
        uploading = [name for name, script in taken.items() if files in script]
        if len(uploading) != 1:
            problems.append(f"{distribution.name} is uploaded by {uploading}")
            continue
        job_of[distribution.name] = uploading[0]
        for dependency in distribution.depends_on:
            if job_of.get(dependency) not in _needs(jobs[uploading[0]]):
                problems.append(f"{distribution.name} does not wait for {dependency}")
    if set(taken) != set(job_of.values()):
        problems.append(f"{sorted(taken)} upload more than the list")
    return problems


@pytest.mark.medium
def test_each_distribution_has_its_pypi_job() -> None:
    distributions = load(REPO_ROOT / "distributions.toml")
    jobs = _jobs(RELEASE_WORKFLOW)
    assert _pypi_problems(distributions, jobs) == []
    for distribution in distributions:
        url = f"https://pypi.org/p/{distribution.name}"
        environments = [job["environment"] for job in _pypi_jobs(jobs).values()]
        assert {"name": "pypi", "url": url} in environments


@pytest.mark.small
@pytest.mark.parametrize(
    ("server_needs", "server_files", "problems"),
    [
        (["build", "core"], "s_server", []),
        (["build"], "s_server", ["s-server does not wait for s-core"]),
        (
            ["build", "core"],
            "s_core",
            [
                "s-core is uploaded by ['core', 'server']",
                "s-server is uploaded by []",
                "['core', 'server'] upload more than the list",
            ],
        ),
    ],
    ids=["library-first", "unordered", "wrong-files"],
)
def test_a_server_waits_for_its_library_on_pypi(
    server_needs: list[str], server_files: str, problems: list[str]
) -> None:
    """The rule itself, on a server and its library."""

    def job(needs: list[str], files: str) -> dict[str, Any]:
        return {
            "needs": needs,
            "steps": [
                {"run": f"mkdir upload\nmv dist/{files}-* upload/\n"},
                {"uses": "pypa/gh-action-pypi-publish@0"},
            ],
        }

    core = Distribution("s-core", Path("core/pyproject.toml"), (), (), ())
    server = Distribution("s-server", Path("pyproject.toml"), ("s-core",), (), ())
    jobs = {"core": job(["build"], "s_core"), "server": job(server_needs, server_files)}
    assert _pypi_problems([core, server], jobs) == problems


@pytest.mark.medium
def test_a_second_pypi_upload_refuses_other_contents() -> None:
    """PyPI itself accepts an identical file again; a skip would hide another.

    ``skip-existing`` compares file names only
    (``docs/design/reference/repeated-publishing.md``).
    """
    uploads = _artifact_inputs(_jobs(RELEASE_WORKFLOW), "pypa/gh-action-pypi-publish")
    assert uploads
    for upload in uploads:
        assert upload["packages-dir"] == "upload/"
        assert not {"skip-existing", "skip_existing"} & set(upload)


@pytest.mark.medium
def test_every_artifact_belongs_to_a_listed_distribution() -> None:
    """All but the wheels with their SBOM, and a tool that a publish job needs."""
    uploads = _artifact_inputs(_jobs(BUILD_WORKFLOW), "actions/upload-artifact")
    built = {upload["name"] for upload in uploads} - {"dist", "sbom", "mcp-publisher"}
    listed = [
        artifact
        for distribution in load(REPO_ROOT / "distributions.toml")
        for artifact in distribution.artifacts
    ]
    assert sorted(listed) == sorted(built)


@pytest.mark.medium
@pytest.mark.parametrize(
    ("workflow", "job", "out"),
    [(BUILD_WORKFLOW, "python", "dist"), (CI_WORKFLOW, "lint", "TEMP/publish-check")],
    ids=["release", "ci"],
)
def test_the_build_step_builds_every_listed_distribution(
    tmp_path: Path, workflow: Path, job: str, out: str
) -> None:
    """The step's own shell, with a ``uv`` that notes what it is asked for."""
    (step,) = (
        s for s in _jobs(workflow)[job]["steps"] if "uv build" in s.get("run", "")
    )
    assert step["shell"] == "bash", "without it a failed read of the list is lost"
    _list_a_server_and_its_library(tmp_path)
    (tmp_path / "scripts").mkdir()
    shutil.copy(STAMPER.with_name("distributions.py"), tmp_path / "scripts")
    _write(tmp_path, "bin/uv", '#!/bin/sh\necho "$*" >> uv-calls\n')
    (tmp_path / "bin" / "uv").chmod(0o755)

    def run() -> int:
        script = step["run"].split("bash scripts/check_publishable.sh")[0]
        return subprocess.run(
            ["bash", "-eo", "pipefail", "-c", script],
            cwd=tmp_path,
            env={
                "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
                "RUNNER_TEMP": "TEMP",
            },
            check=False,
            capture_output=True,
        ).returncode

    assert run() == 0
    calls = (tmp_path / "uv-calls").read_text(encoding="utf-8").splitlines()
    assert calls == [f"build --out-dir {out} lib", f"build --out-dir {out} ."]
    (tmp_path / "distributions.toml").unlink()
    assert run() != 0


@pytest.mark.medium
def test_build_uploads_survive_a_rerun_and_never_come_out_empty() -> None:
    """A re-run may replace its artifact, and a missing file fails the build."""
    uploads = [
        step["with"]
        for job in _jobs(BUILD_WORKFLOW).values()
        for step in job["steps"]
        if step.get("uses", "").startswith("actions/upload-artifact@")
    ]
    assert uploads
    for upload in uploads:
        assert upload["overwrite"] is True, upload["name"]
        assert upload["if-no-files-found"] == "error", upload["name"]


@pytest.mark.medium
def test_the_rehearsal_runs_the_build_a_release_runs() -> None:
    jobs = _jobs(PRE_RELEASE_WORKFLOW)
    assert jobs["build"]["uses"] == _jobs(RELEASE_WORKFLOW)["build"]["uses"]
    assert _needs(jobs["attach"]) == ["build"]
    assert jobs["attach"]["if"] == "inputs.publish_prerelease"


def _step_script(workflow: Path, job: str, step_id: str) -> str:
    """Return the shell of one step, found by its id."""
    (script,) = (
        step["run"]
        for step in _jobs(workflow)[job]["steps"]
        if step.get("id") == step_id
    )
    return str(script)


def _run_step(
    script: str, workdir: Path, stubs: dict[str, str], env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run a step's shell as Actions does, with stub commands first on PATH."""
    bin_dir = workdir / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, body in stubs.items():
        stub = bin_dir / name
        stub.write_text(f"#!/usr/bin/env bash\n{body}\n", encoding="utf-8")
        stub.chmod(0o755)
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
        cwd=workdir,
        env={
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_OUTPUT": str(workdir / "output"),
            **env,
        },
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.medium
@pytest.mark.parametrize(
    ("version", "is_prerelease"), [("9.1.0", "false"), ("9.1.0-rc.2", "true")]
)
def test_check_reads_the_version_the_release_pr_stamped(
    tmp_path: Path, version: str, is_prerelease: str
) -> None:
    (tmp_path / "pyproject.toml").write_text(f'[project]\nversion = "{version}"\n')
    result = _run_step(
        _step_script(RELEASE_WORKFLOW, "check", "version"),
        tmp_path,
        {"git": "exit 0"},
        {},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "output").read_text().splitlines() == [
        f"version={version}",
        f"is_prerelease={is_prerelease}",
    ]


@pytest.mark.medium
@pytest.mark.parametrize(
    "git",
    [
        pytest.param('echo "abc refs/tags/v9.1.0"', id="already-tagged"),
        pytest.param("exit 128", id="tags-cannot-be-listed"),
    ],
)
def test_check_refuses_before_a_second_build(tmp_path: Path, git: str) -> None:
    """A tagged version, or tags that cannot be read, stop before the build.

    "Re-run all jobs" on a release that was cut would otherwise build new
    files and publish them beside the first ones.
    """
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "9.1.0"\n')
    result = _run_step(
        _step_script(RELEASE_WORKFLOW, "check", "version"), tmp_path, {"git": git}, {}
    )
    assert result.returncode != 0
    assert not (tmp_path / "output").exists()


@pytest.mark.medium
def test_the_checked_digest_reaches_the_push() -> None:
    """The digest read from the archive is the one the push is compared with.

    An output lost on the way is an empty string, not an error, and it would
    fail every release after its tag.
    """
    build = yaml.safe_load(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    outputs = build[True]["workflow_call"]["outputs"]
    assert outputs["image-digest"]["value"] == "${{ jobs.docker.outputs.digest }}"
    assert build["jobs"]["docker"]["outputs"]["digest"] == (
        "${{ steps.archive.outputs.digest }}"
    )
    (push,) = (
        step
        for step in _jobs(RELEASE_WORKFLOW)["publish-docker"]["steps"]
        if step.get("id") == "push"
    )
    assert push["env"]["BUILT_DIGEST"] == "${{ needs.build.outputs.image-digest }}"


@pytest.mark.medium
@pytest.mark.parametrize("reported", ["", "sha256:other"])
def test_the_build_refuses_a_digest_that_is_not_the_archives(
    tmp_path: Path, reported: str
) -> None:
    result = _run_step(
        _step_script(BUILD_WORKFLOW, "docker", "archive"),
        tmp_path,
        {"skopeo": "printf manifest"},
        {"BUILT_DIGEST": reported, "RUNNER_TEMP": str(tmp_path)},
    )
    assert result.returncode != 0
    assert not (tmp_path / "output").exists()


@pytest.mark.medium
def test_the_build_hands_over_the_archives_digest(tmp_path: Path) -> None:
    digest = f"sha256:{hashlib.sha256(b'manifest').hexdigest()}"
    result = _run_step(
        _step_script(BUILD_WORKFLOW, "docker", "archive"),
        tmp_path,
        {"skopeo": "printf manifest"},
        {"BUILT_DIGEST": digest, "RUNNER_TEMP": str(tmp_path)},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "output").read_text() == f"digest={digest}\n"


# `inspect` prints the archive's index; `copy` records the tag it was asked to
# push and answers with $PUSHED as the digest.
_SKOPEO_STUB = """
if [ "$1" = inspect ]; then printf manifest; exit; fi
echo "${!#}" >> pushed-tags
while [ $# -gt 0 ]; do
  if [ "$1" = --digestfile ]; then printf '%s' "$PUSHED" > "$2"; fi
  shift
done
"""
_ARCHIVE_DIGEST = f"sha256:{hashlib.sha256(b'manifest').hexdigest()}"


def _push_image(workdir: Path, *, built: str, pushed: str) -> tuple[int, list[str]]:
    """Run publish-docker's push for two tags; return its exit code and pushes."""
    result = _run_step(
        _step_script(RELEASE_WORKFLOW, "publish-docker", "push"),
        workdir,
        {"skopeo": _SKOPEO_STUB},
        {"TAGS": "r/i:v9.1.0\nr/i:latest", "BUILT_DIGEST": built, "PUSHED": pushed},
    )
    log = workdir / "pushed-tags"
    return result.returncode, log.read_text().splitlines() if log.exists() else []


@pytest.mark.medium
def test_docker_pushes_the_built_image_under_every_tag(tmp_path: Path) -> None:
    code, tags = _push_image(tmp_path, built=_ARCHIVE_DIGEST, pushed=_ARCHIVE_DIGEST)
    assert code == 0
    assert tags == ["docker://r/i:v9.1.0", "docker://r/i:latest"]
    assert (tmp_path / "output").read_text() == f"digest={_ARCHIVE_DIGEST}\n"


@pytest.mark.medium
@pytest.mark.parametrize("built", ["", "sha256:other"])
def test_docker_pushes_nothing_when_the_archive_is_another(
    tmp_path: Path, built: str
) -> None:
    code, tags = _push_image(tmp_path, built=built, pushed=_ARCHIVE_DIGEST)
    assert code != 0
    assert tags == []


@pytest.mark.medium
def test_docker_stops_at_the_first_tag_that_got_another_image(tmp_path: Path) -> None:
    code, tags = _push_image(tmp_path, built=_ARCHIVE_DIGEST, pushed="sha256:other")
    assert code != 0
    assert tags == ["docker://r/i:v9.1.0"]
    assert not (tmp_path / "output").exists()


@pytest.mark.medium
def test_the_job_that_runs_the_wheel_hands_nothing_over() -> None:
    """Installing the wheel runs third-party code, away from the built files."""
    jobs = _jobs(BUILD_WORKFLOW)
    runners = [
        name
        for name, job in jobs.items()
        if any("uv pip install" in step.get("run", "") for step in job["steps"])
    ]
    assert runners == ["python-check"]
    script = "\n".join(step.get("run", "") for step in jobs["python-check"]["steps"])
    assert "--require-hashes" in script, "only the reviewed dependencies may run"
    assert "actions/upload-artifact" not in _uses(jobs["python-check"])


@pytest.mark.medium
def test_the_registry_tool_is_verified_where_it_is_used() -> None:
    """publish-registry holds an identity token, so it checks before it runs."""
    build = yaml.safe_load(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    output = build[True]["workflow_call"]["outputs"]["publisher-sha256"]
    assert output["value"] == "${{ jobs.registry-publisher.outputs.sha256 }}"
    (unpack,) = (
        step
        for step in _jobs(RELEASE_WORKFLOW)["publish-registry"]["steps"]
        if "tar xzf" in step.get("run", "")
    )
    assert unpack["env"]["SHA256"] == "${{ needs.build.outputs.publisher-sha256 }}"
    assert unpack["run"].index("sha256sum -c") < unpack["run"].index("tar xzf")


@pytest.mark.medium
def test_marketplace_bump_targets_the_only_loadable_manifest_path() -> None:
    """The catalog bump writes ``.claude-plugin/marketplace.json``.

    Claude Code reads the marketplace manifest from that path and nowhere
    else, so a bump written to a root-level ``marketplace.json`` succeeds,
    commits, and publishes nothing anyone can install — which is what this
    job did until template#383.  The failure is silent by construction, so
    the path is asserted rather than trusted.
    """
    block = _release_job_block("publish-claude-plugin")
    assert "MANIFEST: .claude-plugin/marketplace.json" in block, (
        "publish-claude-plugin must bump .claude-plugin/marketplace.json"
    )
    stray = [
        line
        for line in block.splitlines()
        if "marketplace.json" in line
        and ".claude-plugin/marketplace.json" not in line
        and not line.lstrip().startswith("#")
        and not line.lstrip().startswith("- name:")
    ]
    assert not stray, (
        f"no step may still operate on a bare root-level marketplace.json: {stray}"
    )


@pytest.mark.medium
def test_marketplace_bump_feeds_the_catalog_readme() -> None:
    """The bump refreshes the entry's prose and regenerates the catalog README.

    The catalog's README plugin list is generated from the manifest, so the
    ``description`` is not decoration — it is the generator's input, and this
    project is where its own blurb lives.  Two ways that silently degrades:
    trimming the upsert back to version+ref, which freezes every existing
    entry's prose at whatever it was when first appended; and dropping the
    generator call, which leaves the catalog's default branch describing a
    plugin set it no longer serves (the ``scholar-mcp`` class, invisible
    because nothing there fails).  Neither produces an error, so both are
    asserted here.
    """
    block = _release_job_block("publish-claude-plugin")
    assert ".description = $desc" in block, (
        "the upsert must refresh the entry's description, not only its pin — "
        "the catalog README is generated from it"
    )
    assert "scripts/gen_readme.py" in block, (
        "the bump must run the catalog's README generator, or the catalog's "
        "default branch goes stale after every release"
    )


@pytest.mark.medium
def test_publish_workflow_skips_release_pr_merges() -> None:
    """The release owns its own docs deploy (template#421).

    A release PR's merge changes ``docs/releases/`` and would trigger this
    workflow's redeploy before the release can be installed, putting a page
    about the new version into the previous release's docs.  Pushes whose head is a
    release-PR merge (the pinned squash subject) must be skipped wholesale.
    """
    publish = NOTES_PUBLISH_WORKFLOW.read_text(encoding="utf-8")
    assert "/pulls" in publish and 'startswith("knope/prepare/")' in publish, (
        "release-merge detection must be merge-strategy independent — the "
        "commits API associates the pushed head with its PR under squash, "
        "merge commit, and rebase alike"
    )
    assert "^chore: prepare release " in publish, (
        "the squash-subject check must remain as the degraded fallback for "
        "an API failure"
    )
    assert "pull-requests: read" in publish, (
        "the commits-to-PRs lookup needs the pull-requests read permission — "
        "a job-level permissions block zeroes everything unspecified, and "
        "without it the gate always degrades to the squash-only fallback"
    )
    gate_idx = publish.index("^chore: prepare release ")
    pages_idx = publish.index("Find changed release pages")
    assert gate_idx < pages_idx, "the gate must run before page detection"
    assert "steps.gate.outputs.skip != 'true'" in publish, (
        "page detection must be conditioned on the gate"
    )


@pytest.mark.medium
def test_notes_publish_ignores_next_only_changes() -> None:
    text = NOTES_PUBLISH_WORKFLOW.read_text(encoding="utf-8")
    pages = text[text.index("Find changed release pages") :]
    assert "next\\.md" in pages


@pytest.mark.medium
def test_next_notes_are_excluded_from_published_docs() -> None:
    """The staging page reaches neither the site nor llms.txt.

    `exclude_docs` keeps it off the site, and the llms.txt hook skips every
    page `exclude_docs` matches, so no llms.txt pattern needs to leave it
    out (#714).
    """
    text = (REPO_ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    config = yaml.safe_load(text)
    assert "releases/next.md" in config["exclude_docs"].split()
    assert "scripts/llmstxt_sections_hook.py" in config["hooks"]
    assert "releases/*.md" not in text


@pytest.mark.medium
def test_pending_marker_machinery_is_gone() -> None:
    """No deferred body upgrade, no default-branch overlay at release time.

    The page lives in the tagged tree, so release.yml composes the body —
    summary block and deep link — from the local checkout at publish time,
    docs deploys build the tag as-is, and the publish workflow only
    redeploys docs when a released page is edited later.  Any reappearance
    of the marker or the overlay means the post-hoc model is creeping
    back.
    """
    marker = "release-notes-pending"
    for workflow in (RELEASE_WORKFLOW, NOTES_PUBLISH_WORKFLOW, DOCS_WORKFLOW):
        assert marker not in workflow.read_text(encoding="utf-8"), (
            f"{workflow.name} resurrects the {marker} marker"
        )
    release = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    assert "RELEASE-SUMMARY" in release, (
        "the release body must take its summary from the page in the tag"
    )
    docs = DOCS_WORKFLOW.read_text(encoding="utf-8")
    assert "Overlay release-notes pages" not in docs, (
        "the release-deploy overlay is dead — the tag is the source of truth"
    )
    publish = NOTES_PUBLISH_WORKFLOW.read_text(encoding="utf-8")
    assert "--notes-file" not in publish, (
        "the publish workflow must not rewrite release bodies any more — "
        "its jobs are the release-merge gate and the docs redeploy for "
        "later page edits"
    )


@pytest.mark.medium
def test_rc_release_body_reads_the_stable_summary_marker() -> None:
    """RC bodies find the stable marker written into the tagged page."""
    release = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    assert 'marker_tag="v${ver%%-*}"' in release, (
        "the body step must normalise the tag to the stable version before "
        "the marker lookup — the skill keys the summary block on vX.Y.Z"
    )
    assert 'awk -v tag="$marker_tag"' in release, (
        "the summary extraction must search with the normalised marker tag, "
        "not the literal (possibly -rc.N) release tag"
    )


@pytest.mark.medium
def test_composing_the_release_body_again_changes_nothing(tmp_path: Path) -> None:
    """A re-run of the release job finds a body that is already composed."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    body = tmp_path / "body"
    body.write_text("## Features\n\n- knope's own section\n", encoding="utf-8")
    script = _step_script(RELEASE_WORKFLOW, "release", "body")
    gh = 'if [ "$2" = view ]; then cat body; else cp "$5" body; fi'
    env = {"TAG": "v9.1.0", "IS_PRERELEASE": "false", "REPO": "o/r"}

    first = _run_step(script, tmp_path, {"gh": gh}, env)
    assert first.returncode == 0, first.stdout + first.stderr
    composed = body.read_text(encoding="utf-8")
    assert "knope's own section" in composed
    assert composed.count("CHANGELOG.md") > 0

    second = _run_step(script, tmp_path, {"gh": gh}, env)
    assert second.returncode == 0, second.stdout + second.stderr
    assert body.read_text(encoding="utf-8") == composed


@pytest.mark.medium
def test_rc_release_body_links_the_live_unstable_docs() -> None:
    """An rc's release page links docs that exist when it is published.

    rcs deploy no versioned docs, so the only live pages for unreleased
    code are the rolling ``unstable`` version docs.yml deploys on every
    push to main (template#668).  The site root would be the previous
    stable's ``latest``.
    """
    release = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    prerelease_branch = release.split("# rcs deploy no versioned docs", 1)[1]
    prerelease_branch = prerelease_branch.split("            else\n", 1)[0]
    unstable_link = r"Documentation.*\.github\.io/[^/\s]+/unstable/"
    assert re.search(unstable_link, prerelease_branch), (
        "the rc body's Documentation line must link the rolling unstable docs"
    )
    docs = DOCS_WORKFLOW.read_text(encoding="utf-8")
    assert "mike deploy --push unstable" in docs, (
        "the rc body links /unstable/, so docs.yml must keep deploying it"
    )


PORT = REPO_ROOT / "scripts" / "port_bookkeeping.sh"


@pytest.mark.medium
def test_port_bookkeeping_carries_the_notes_page() -> None:
    """A branch-cut stable's page reaches the default branch like the changelog.

    The pages for all releases accumulate on the default branch (the docs
    site reads them there); a release cut from release/X.Y lands its page
    on that branch only, so the port must carry it over alongside the
    changelog section.  The logic lives in ``scripts/port_bookkeeping.sh``;
    the workflow step only invokes it.
    """
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    port = text[text.index("port-bookkeeping:") :]
    assert "scripts/port_bookkeeping.sh" in port, (
        "the port-bookkeeping job no longer runs the port script"
    )
    script = PORT.read_text(encoding="utf-8")
    assert 'page="docs/releases/${minor}.md"' in script, (
        "the port script no longer stages the release-notes page"
    )
    assert "released-page.md" in script
    assert "RELEASE-PAGES-START" in script and "index-entry.md" in script, (
        "a first-of-minor branch cut must port its index ENTRY too — by "
        "insertion, never wholesale copy (a backport branch's index "
        "predates newer minors on the default branch)"
    )


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


def _commit(repo: Path, message: str) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


def _write(repo: Path, relative: str, text: str) -> None:
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _list_a_server_and_its_library(repo: Path) -> None:
    """A ``distributions.toml`` of two: ``sandbox-pkg`` needs ``sandbox-lib``."""
    _write(
        repo,
        "distributions.toml",
        '[[distribution]]\nname = "sandbox-lib"\nproject = "lib/pyproject.toml"\n'
        "depends-on = []\nmanifests = []\nartifacts = []\n\n"
        '[[distribution]]\nname = "sandbox-pkg"\nproject = "pyproject.toml"\n'
        'depends-on = ["sandbox-lib"]\n'
        f'manifests = ["server.json", "{PLUGIN_JSON}", "{MCP_JSON}"]\n'
        "artifacts = []\n",
    )


def _stamp_projects(repo: Path, version: str, extra: str = "") -> None:
    """Both projects at *version*, the server pinned to the library at it."""
    _write(
        repo,
        "lib/pyproject.toml",
        f'[project]\nname = "sandbox-lib"\nversion = "{version}"\n{extra}',
    )
    _write(
        repo,
        "pyproject.toml",
        f'[project]\nname = "sandbox-pkg"\nversion = "{version}"\n{extra}'
        f'dependencies = ["sandbox-lib=={_canonical(version)}"]\n',
    )


def _canonical(version: str) -> str:
    return version.replace("-rc.", "rc")


def _lock_both(repo: Path, version: str) -> None:
    _write(
        repo,
        "uv.lock",
        f'[[package]]\nname = "sandbox-lib"\nversion = "{version}"\n\n'
        f'[[package]]\nname = "sandbox-pkg"\nversion = "{version}"\n\n'
        '[[package]]\nname = "other-dep"\nversion = "0.5.0"\n',
    )


def _insert_changelog_section(repo: Path, heading: str, body: str) -> None:
    path = repo / "CHANGELOG.md"
    text = path.read_text(encoding="utf-8")
    flag = "<!-- version list -->\n"
    text = text.replace(flag, f"{flag}\n## {heading}\n\n{body}\n", 1)
    path.write_text(text, encoding="utf-8")


# Long enough for git's rename detection to pair the staging file with a
# page promoted from it (the hazard `-X no-renames` exists for).
STAGED_NOTES = "".join(f"line {i} of the staged notes\n" for i in range(1, 9))


def _seed_trunk(repo: Path) -> None:
    """Seed ``v4.0.0`` and the cut point ``v4.1.0-rc.0`` on ``main``."""
    _list_a_server_and_its_library(repo)
    _stamp_projects(repo, "4.0.0")
    _lock_both(repo, "4.0.0")
    shutil.copy(REPO_ROOT / "server.json", repo / "server.json")
    for manifest in (PLUGIN_JSON, MCP_JSON):
        (repo / manifest).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO_ROOT / manifest, repo / manifest)
    (repo / "scripts").mkdir()
    for script in (STAMPER, STAMPER.with_name("distributions.py")):
        shutil.copy(script, repo / "scripts" / script.name)
    _write(
        repo,
        "CHANGELOG.md",
        "# Changelog\n\n<!-- version list -->\n\n"
        "## 4.0.0 (2026-01-01)\n\n### Features\n\n- seed\n",
    )
    _write(
        repo,
        "docs/releases/index.md",
        "# Releases\n\n<!-- RELEASE-PAGES-START -->\n"
        "- [4.0](4.0.md) — first\n<!-- RELEASE-PAGES-END -->\n",
    )
    _write(repo, "docs/releases/4.0.md", "# 4.0\n\nfirst\n")
    _write(repo, "docs/releases/next.md", "# Next release\n\n" + STAGED_NOTES)
    _write(repo, "module.py", "VALUE = 1\n")
    _commit(repo, "chore: seed")
    _git(repo, "tag", "v4.0.0")
    _write(repo, "a.py", "A = 1\n")
    _commit(repo, "feat: a")
    _stamp_projects(repo, "4.1.0-rc.0")
    _lock_both(repo, "4.1.0rc0")
    _write(repo, "docs/releases/4.1.md", "# 4.1\n\nnotes for 4.1\n")
    (repo / "docs" / "releases" / "next.md").unlink()
    _insert_index_entry(repo, "- [4.1](4.1.md) — fix\n")
    _commit(repo, "chore: prepare release 4.1.0-rc.0")
    _git(repo, "tag", "v4.1.0-rc.0")
    # A fix landed on trunk after the cut, cherry-picked to the branch
    # below: the same patch on both sides, so never "branch-only".
    _write(repo, "c.py", "C = 'fixed'\n")
    _commit(repo, "fix: c")


def _prepare_stable(repo: Path, version: str, date: str, entry: str) -> None:
    """A stable prepare commit as knope + the stamper would leave it."""
    _stamp_projects(repo, version)
    subprocess.run(
        [sys.executable, "scripts/stamp_manifests.py", version],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    _insert_changelog_section(
        repo, f"{version} ({date})", f"### Bug Fixes\n\n- {entry}"
    )
    _commit(repo, f"chore: prepare release {version}")
    _git(repo, "tag", f"v{version}")


def _insert_index_entry(repo: Path, entry: str) -> None:
    index = repo / "docs" / "releases" / "index.md"
    index.write_text(
        index.read_text(encoding="utf-8").replace(
            "<!-- RELEASE-PAGES-START -->\n",
            "<!-- RELEASE-PAGES-START -->\n" + entry,
            1,
        ),
        encoding="utf-8",
    )


def _cut_release_branches(repo: Path) -> None:
    """``release/4.1`` (fix + stable ``v4.1.0``) and ``release/4.0`` (``v4.0.1``).

    The 4.1 stable prepare appends the stable's section to the ``4.1.md``
    page the rc.0 prepare on trunk had already promoted, the way the notes
    promoter leaves the tree.
    """
    _git(repo, "switch", "-q", "-c", "release/4.1", "v4.1.0-rc.0")
    _git(repo, "cherry-pick", "main")
    _write(repo, "b.py", "B = 'fixed'\n")
    _commit(repo, "fix: b")
    _write(repo, "docs/releases/4.1.md", "# 4.1\n\nnotes for 4.1\n\n## v4.1.0\n\nb\n")
    _prepare_stable(repo, "4.1.0", "2026-02-01", "b")

    _git(repo, "switch", "-q", "-c", "release/4.0", "v4.0.0")
    _write(repo, "d.py", "D = 1\n")
    _commit(repo, "fix: d")
    _write(repo, "docs/releases/4.0.md", "# 4.0\n\nfirst\n\n## v4.0.1\n\nd\n")
    _prepare_stable(repo, "4.0.1", "2026-03-01", "d")
    _git(repo, "switch", "-q", "main")


def _stub_gh(tmp_path: Path) -> None:
    """A ``gh`` that records its argv and answers the calls the port makes.

    The open-PR count is always 0; the merged-release-PR listing prints
    whatever ``merged-release-prs`` next to the stub holds (one merge
    commit per line, empty by default), so a test can stage a release
    whose PR merged but whose tag has not appeared.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "gh-calls.log"
    merged = tmp_path / "merged-release-prs"
    merged.write_text("", encoding="utf-8")
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
        'case "$*" in\n'
        f"  *'--state merged'*) cat {shlex.quote(str(merged))} ;;\n"
        "  'pr list'*) echo 0 ;;\n"
        "  'pr create'*) echo https://example.invalid/pr/1 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)


@pytest.fixture
def port_sandbox(tmp_path: Path) -> Path:
    """A clone of a bare ``origin`` holding a trunk and two release branches.

    Trunk (``main``) carries the seed stable ``v4.0.0``, the cut point
    ``v4.1.0-rc.0`` (whose prepare promoted ``next.md`` into ``4.1.md``
    and inserted the index entry) and one fix after it, ``fix: c``.
    ``release/4.1`` continues from the cut with that fix cherry-picked,
    a branch-only fix (``b.py``) and the stable ``v4.1.0`` prepare commit —
    stamps via the real stamper, the changelog section, the stable's
    section appended to the page.  ``release/4.0`` branches from
    ``v4.0.0`` with a backport ``v4.0.1``.  Tests move ``main`` as the
    scenario needs and run the real port script from the clone, whose
    ``HEAD`` is ``main`` with nothing after the cut; the port branch it
    pushes is read back from ``origin``.  ``gh`` is a stub recording its
    argv to ``gh-calls.log``.  ``HEAD`` is ``main`` at ``fix: c``.
    """
    origin = tmp_path / "origin.git"
    origin.mkdir()
    _git(origin, "init", "-q", "--bare", "-b", "main")
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "port@test")
    _git(repo, "config", "user.name", "port")
    _git(repo, "remote", "add", "origin", str(origin))
    _seed_trunk(repo)
    _cut_release_branches(repo)
    _git(repo, "push", "-q", "origin", "--all")
    _git(repo, "push", "-q", "origin", "--tags")
    _stub_gh(tmp_path)
    return repo


def _run_port(repo: Path, tag: str, base: str) -> subprocess.CompletedProcess[str]:
    """Run the real port script from the clone for the release ``tag``."""
    merge_sha = _git(repo, "rev-parse", tag + "^{commit}").strip()
    env = {
        "PATH": f"{repo.parent / 'bin'}:{os.environ.get('PATH', '')}",
        "HOME": str(repo.parent),
        "TAG": tag,
        "VERSION": tag[1:],
        "MERGE_SHA": merge_sha,
        "BASE": base,
        "DEFAULT": "main",
        "REPO": "example/project",
        "GH_TOKEN": "stub",
    }
    return subprocess.run(
        ["bash", str(PORT)],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _ported(repo: Path, tag: str, path: str) -> str:
    """A file's content on the pushed port branch, read from ``origin``."""
    return _git(repo.parent / "origin.git", "show", f"knope/port/{tag}:{path}")


def _port_has_ancestor(repo: Path, tag: str) -> bool:
    origin = repo.parent / "origin.git"
    return (
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", tag, f"knope/port/{tag}"],
            cwd=origin,
            check=False,
            capture_output=True,
        ).returncode
        == 0
    )


def _port_parent_count(repo: Path, tag: str) -> int:
    origin = repo.parent / "origin.git"
    line = _git(origin, "rev-list", "--parents", "-n", "1", f"knope/port/{tag}")
    return len(line.split()) - 1


def _pr_body(repo: Path) -> str:
    log = (repo.parent / "gh-calls.log").read_text(encoding="utf-8")
    assert "pr create" in log, log
    return log[log.index("pr create") :]


def _ported_version(repo: Path, tag: str) -> str:
    """The one version of the ported set: both projects, the pin, the lock."""
    server = tomllib.loads(_ported(repo, tag, "pyproject.toml"))["project"]
    library = tomllib.loads(_ported(repo, tag, "lib/pyproject.toml"))["project"]
    version = server["version"]
    assert isinstance(version, str)
    assert library["version"] == version
    assert server["dependencies"] == [f"sandbox-lib=={_canonical(version)}"]
    lock = tomllib.loads(_ported(repo, tag, "uv.lock"))["package"]
    locked = {p["name"]: p["version"] for p in lock if p["name"] != "other-dep"}
    assert set(locked.values()) == {_canonical(version)}, locked
    return version


@pytest.mark.medium
def test_port_merges_the_ancestry_of_the_newest_stable(port_sandbox: Path) -> None:
    """The #588 case: trunk's stamps still read rc, the branch shipped stable.

    The port is a real merge of the release commit, so the next Release
    Prepare on trunk anchors on ``v4.1.0``; the stamps move to 4.1.0; the
    section is carried once; the page is the released one; and the PR body
    says the PR must merge as a merge commit.
    """
    repo = port_sandbox
    _write(repo, "b.py", "B = 'fixed'\n")
    _commit(repo, "fix: b")
    result = _run_port(repo, "v4.1.0", "release/4.1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ancestry mode" in result.stdout, result.stdout
    assert _port_has_ancestor(repo, "v4.1.0"), "the port carries no ancestry"
    assert _port_parent_count(repo, "v4.1.0") == 2, "the port is not a merge commit"
    changelog = _ported(repo, "v4.1.0", "CHANGELOG.md")
    assert changelog.count("## 4.1.0") == 1, changelog
    assert _ported_version(repo, "v4.1.0") == "4.1.0"
    server = json.loads(_ported(repo, "v4.1.0", "server.json"))
    assert server["version"] == "4.1.0", "the manifests were not stamped"
    assert _ported(repo, "v4.1.0", "docs/releases/4.1.md") == _git(
        repo, "show", "v4.1.0:docs/releases/4.1.md"
    )
    assert "merge commit" in _pr_body(repo)


@pytest.mark.medium
def test_port_copies_files_for_an_older_backport(port_sandbox: Path) -> None:
    """A backport below trunk's highest stable ports files, never ancestry.

    knope anchors on the first stable tag it meets walking the log in date
    order, so a later-dated older release merged into trunk would become
    the anchor and drag trunk's next version and range backwards.  The
    section still lands in release order, above the newer stable's.
    """
    repo = port_sandbox
    _write(repo, "b.py", "B = 'fixed'\n")
    _commit(repo, "fix: b")
    _git(repo, "merge", "-q", "--no-ff", "-m", "chore: port v4.1.0", "v4.1.0")
    _git(repo, "push", "-q", "origin", "main")
    result = _run_port(repo, "v4.0.1", "release/4.0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "files mode" in result.stdout, result.stdout
    assert not _port_has_ancestor(repo, "v4.0.1"), "an older backport was merged"
    assert _port_parent_count(repo, "v4.0.1") == 1
    changelog = _ported(repo, "v4.0.1", "CHANGELOG.md")
    assert changelog.count("## 4.0.1") == 1, changelog
    assert changelog.index("## 4.0.1") < changelog.index("## 4.1.0"), (
        "the backport section must sit above the newer stable's (release order)"
    )
    assert _ported_version(repo, "v4.0.1") == "4.1.0", "stamps moved backwards"
    assert "newer stable" in _pr_body(repo)


@pytest.mark.medium
def test_port_regenerates_conflicts_inside_the_release_bookkeeping(
    port_sandbox: Path,
) -> None:
    """Conflicts in stamps and notes resolve from trunk's side, then re-apply.

    Trunk moved the changelog top, appended to the ``4.1.md`` page where
    the branch's stable prepare also appended, wrote fresh staging notes
    for the next minor, and edited both projects next to the version
    line.  Every conflict is in the regenerable set: trunk's side wins,
    the section is re-inserted, the conflicted page is replaced by the
    released copy (the files-mode contract), the version is re-stamped,
    the new ``next.md`` survives, and the ancestry still lands.
    """
    repo = port_sandbox
    _insert_changelog_section(repo, "4.0.1 (2026-03-01)", "### Bug Fixes\n\n- d")
    _write(repo, "docs/releases/4.1.md", "# 4.1\n\nnotes for 4.1\n\n## trunk\n\nx\n")
    _write(repo, "docs/releases/next.md", "# Next release\n\nnotes for 4.2\n")
    _stamp_projects(repo, "4.1.0-rc.0", 'description = "moved on trunk"\n')
    _commit(repo, "chore: trunk moves")
    result = _run_port(repo, "v4.1.0", "release/4.1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "regenerating" in result.stdout, result.stdout
    assert _port_has_ancestor(repo, "v4.1.0"), "the port carries no ancestry"
    changelog = _ported(repo, "v4.1.0", "CHANGELOG.md")
    assert changelog.count("## 4.1.0") == 1 and changelog.count("## 4.0.1") == 1
    assert _ported(repo, "v4.1.0", "docs/releases/4.1.md") == _git(
        repo, "show", "v4.1.0:docs/releases/4.1.md"
    ), "a conflicted page must be replaced by the released copy"
    assert "notes for 4.2" in _ported(repo, "v4.1.0", "docs/releases/next.md")
    assert _ported_version(repo, "v4.1.0") == "4.1.0"
    for project in ("pyproject.toml", "lib/pyproject.toml"):
        assert "moved on trunk" in _ported(repo, "v4.1.0", project)


@pytest.mark.medium
def test_port_keeps_trunk_edits_to_a_cleanly_merged_page(port_sandbox: Path) -> None:
    """A page git merged without conflict is not overwritten by the released copy.

    Trunk reworded the page's heading after the cut while the branch's
    stable prepare appended its section at the end: hunks two unchanged
    lines apart (adjacent hunks would conflict), a clean 3-way merge, and
    both must survive on the port branch.
    """
    repo = port_sandbox
    _write(repo, "docs/releases/4.1.md", "# 4.1 polished\n\nnotes for 4.1\n")
    _commit(repo, "docs: polish 4.1 notes")
    result = _run_port(repo, "v4.1.0", "release/4.1")
    assert result.returncode == 0, result.stdout + result.stderr
    page = _ported(repo, "v4.1.0", "docs/releases/4.1.md")
    assert "polished" in page and "## v4.1.0" in page, page


@pytest.mark.medium
def test_port_copies_files_for_a_backport_shipped_out_of_order(
    port_sandbox: Path,
) -> None:
    """A backport shipped while a newer stable's port is still open ports files.

    Only ``v4.0.0`` is reachable from trunk (``v4.1.0``'s port PR has not
    merged), but ``v4.1.0`` exists in the repository, so ``v4.0.1`` is not
    the newest stable and must not be merged: once both ports landed, the
    later-dated ``v4.0.1`` would be knope's anchor.
    """
    repo = port_sandbox
    result = _run_port(repo, "v4.0.1", "release/4.0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "files mode" in result.stdout, result.stdout
    assert not _port_has_ancestor(repo, "v4.0.1"), "an out-of-order backport merged"
    assert _ported_version(repo, "v4.0.1") == "4.1.0-rc.0", "stamps moved"
    assert _ported(repo, "v4.0.1", "CHANGELOG.md").count("## 4.0.1") == 1


@pytest.mark.medium
def test_port_keeps_trunk_stamps_when_trunk_is_mid_rc_on_a_higher_series(
    port_sandbox: Path,
) -> None:
    """Trunk at ``4.2.0-rc.0`` receiving ``v4.1.0`` keeps its own pyproject.

    The ancestry still lands and the manifests move to the newest stable,
    but moving ``pyproject.toml`` and ``uv.lock`` back to 4.1.0 would reset
    knope's pre-release counter and recompute the already-tagged rc.
    """
    repo = port_sandbox
    _stamp_projects(repo, "4.2.0-rc.0")
    _lock_both(repo, "4.2.0rc0")
    _insert_changelog_section(repo, "4.2.0-rc.0 (2026-02-10)", "### Features\n\n- z")
    _commit(repo, "chore: prepare release 4.2.0-rc.0")
    _git(repo, "tag", "v4.2.0-rc.0")
    _git(repo, "push", "-q", "origin", "main", "--tags")
    result = _run_port(repo, "v4.1.0", "release/4.1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ancestry mode" in result.stdout and "mid-rc" in result.stdout, result.stdout
    assert _port_has_ancestor(repo, "v4.1.0")
    assert _ported_version(repo, "v4.1.0") == "4.2.0-rc.0", "pyproject moved back"
    server = json.loads(_ported(repo, "v4.1.0", "server.json"))
    assert server["version"] == "4.1.0", "manifests must name the newest stable"
    changelog = _ported(repo, "v4.1.0", "CHANGELOG.md")
    assert changelog.index("## 4.1.0") < changelog.index("## 4.2.0-rc.0")


@pytest.mark.medium
def test_port_stops_when_it_cannot_read_the_list(port_sandbox: Path) -> None:
    """Without it the port would restamp nothing and still open its PR."""
    repo = port_sandbox
    (repo / "distributions.toml").unlink()
    _commit(repo, "chore: lose the list")
    result = _run_port(repo, "v4.1.0", "release/4.1")
    assert result.returncode != 0
    assert "distributions.toml" in result.stderr
    assert not (repo.parent / "gh-calls.log").exists()


@pytest.mark.medium
def test_port_fails_loudly_when_the_merge_fails_without_conflicts(
    port_sandbox: Path,
) -> None:
    """A merge git refuses outright is never papered over as a port.

    An untracked ``b.py`` in the checkout makes git refuse the merge
    before producing conflicts; the job must exit non-zero with git's
    diagnostic rather than commit a single-parent "port" that claims an
    ancestry.
    """
    repo = port_sandbox
    _write(repo, "b.py", "B = 'untracked'\n")
    result = _run_port(repo, "v4.1.0", "release/4.1")
    assert result.returncode != 0, result.stdout + result.stderr
    assert "failed without conflicts" in result.stdout, result.stdout
    assert "knope/port/v4.1.0" not in _git(
        repo.parent / "origin.git", "branch", "--list", "knope/port/*"
    ), "a failed merge must push no port branch"


@pytest.mark.medium
def test_port_keeps_trunk_notes_when_the_release_promoted_the_staging_file(
    port_sandbox: Path,
) -> None:
    """A branch cut before any rc promotes ``next.md`` itself; trunk's survives.

    Relative to the merge base the release deleted ``next.md`` and added a
    similar ``4.2.md``, while trunk rewrote ``next.md`` for its next
    series.  With rename detection on, git pairs the deletion with the new
    page and merges trunk's notes INTO the released page while the staging
    file vanishes; the port merges with ``-X no-renames`` so the deletion
    is a modify/delete conflict resolved from trunk's side instead.
    """
    repo = port_sandbox
    _git(repo, "switch", "-q", "-c", "release/4.2", "v4.1.0-rc.0~1")
    _write(
        repo, "docs/releases/4.2.md", "# 4.2\n\n" + STAGED_NOTES + "\n## v4.2.0\n\ne\n"
    )
    (repo / "docs" / "releases" / "next.md").unlink()
    _insert_index_entry(repo, "- [4.2](4.2.md) — e\n")
    _prepare_stable(repo, "4.2.0", "2026-04-01", "e")
    _git(repo, "switch", "-q", "main")
    _write(repo, "docs/releases/next.md", "# Next release\n\nnotes for 4.3\n")
    _commit(repo, "docs: stage 4.3 notes")
    _git(repo, "push", "-q", "origin", "--all")
    _git(repo, "push", "-q", "origin", "--tags")
    result = _run_port(repo, "v4.2.0", "release/4.2")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _port_has_ancestor(repo, "v4.2.0")
    assert "notes for 4.3" in _ported(repo, "v4.2.0", "docs/releases/next.md"), (
        "trunk's staging notes were merged away as a rename"
    )
    assert _ported(repo, "v4.2.0", "docs/releases/4.2.md") == _git(
        repo, "show", "v4.2.0:docs/releases/4.2.md"
    )


@pytest.mark.medium
def test_port_copies_files_while_a_higher_stable_is_in_flight(
    port_sandbox: Path,
) -> None:
    """A higher release merged but not yet tagged still counts as newer.

    Two releases from different bases can overlap: ``v4.1.0``'s release PR
    merged first but its tag job is still running when ``v4.0.1`` tags and
    ports.  Its future tag will point at a commit dated before
    ``v4.0.1``'s, so an ancestry port of ``v4.0.1`` would leave the
    later-dated older release as knope's anchor once both land.  The port
    reads the merged release PRs and takes files mode.
    """
    repo = port_sandbox
    merged_sha = _git(repo, "rev-parse", "release/4.1").strip()
    (repo.parent / "merged-release-prs").write_text(merged_sha + "\n", encoding="utf-8")
    _git(repo, "tag", "-d", "v4.1.0")
    _git(repo, "push", "-q", "origin", ":refs/tags/v4.1.0")
    result = _run_port(repo, "v4.0.1", "release/4.0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "in flight" in result.stdout and "files mode" in result.stdout, result.stdout
    assert not _port_has_ancestor(repo, "v4.0.1"), (
        "an older release merged its ancestry"
    )
    assert "in flight" in _pr_body(repo)


@pytest.mark.medium
def test_port_falls_back_on_a_conflict_in_another_release_page(
    port_sandbox: Path,
) -> None:
    """Only the release's own page, the index and the staging file regenerate.

    Both sides edited an OLDER minor's page: nothing in the port could
    regenerate it, so resolving it from trunk's side would silently drop
    the branch's edit while recording the ancestry as merged.  It is a
    code conflict: files-only fallback, the page named in the body.
    """
    repo = port_sandbox
    _git(repo, "switch", "-q", "-c", "release/4.2", "v4.1.0-rc.0~1")
    _write(repo, "docs/releases/4.0.md", "# 4.0\n\nfirst, per the branch\n")
    _commit(repo, "docs: branch backfills 4.0 notes")
    _write(repo, "docs/releases/4.2.md", "# 4.2\n\nnotes for 4.2\n\n## v4.2.0\n\ne\n")
    _insert_index_entry(repo, "- [4.2](4.2.md) — e\n")
    _prepare_stable(repo, "4.2.0", "2026-04-01", "e")
    _git(repo, "switch", "-q", "main")
    _write(repo, "docs/releases/4.0.md", "# 4.0\n\nfirst, per trunk\n")
    _commit(repo, "docs: trunk backfills 4.0 notes")
    _git(repo, "push", "-q", "origin", "--all")
    _git(repo, "push", "-q", "origin", "--tags")
    result = _run_port(repo, "v4.2.0", "release/4.2")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "falling back" in result.stdout + result.stderr, result.stdout
    assert not _port_has_ancestor(repo, "v4.2.0"), "another page's conflict was merged"
    assert "docs/releases/4.0.md" in _pr_body(repo)


@pytest.mark.medium
def test_port_does_nothing_when_the_release_is_already_reachable(
    port_sandbox: Path,
) -> None:
    """A re-run after the port merged touches nothing: the release is all there."""
    repo = port_sandbox
    _write(repo, "b.py", "B = 'fixed'\n")
    _commit(repo, "fix: b")
    _git(repo, "merge", "-q", "--no-ff", "-m", "chore: port v4.1.0", "v4.1.0")
    _git(repo, "push", "-q", "origin", "main")
    result = _run_port(repo, "v4.1.0", "release/4.1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "nothing to port" in result.stdout, result.stdout
    assert "knope/port/v4.1.0" not in _git(
        repo.parent / "origin.git", "branch", "--list", "knope/port/*"
    )


@pytest.mark.medium
def test_port_falls_back_to_files_on_a_code_conflict(port_sandbox: Path) -> None:
    """A conflict outside the bookkeeping is never resolved by the job.

    The merge is aborted, the files-only port opens as before, and the PR
    body names the conflicting file and the branch-only commits so a
    human lands the ancestry by hand.
    """
    repo = port_sandbox
    _write(repo, "b.py", "B = 'different'\n")
    _commit(repo, "fix: b differently")
    result = _run_port(repo, "v4.1.0", "release/4.1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "falling back" in result.stdout + result.stderr, result.stdout
    assert not _port_has_ancestor(repo, "v4.1.0"), "a code conflict was merged"
    assert _ported(repo, "v4.1.0", "CHANGELOG.md").count("## 4.1.0") == 1
    assert _ported_version(repo, "v4.1.0") == "4.1.0-rc.0", "stamps ported"
    body = _pr_body(repo)
    assert "b.py" in body and "fix: b" in body and "merge commit" in body, body
    assert "fix: c" not in body, "a cherry-picked-identical commit is not branch-only"


@pytest.mark.medium
def test_port_merges_ancestry_when_trunk_has_not_moved(port_sandbox: Path) -> None:
    """Trunk exactly at the cut still gets a merge commit, not a fast-forward."""
    _git(port_sandbox, "reset", "-q", "--hard", "v4.1.0-rc.0")
    result = _run_port(port_sandbox, "v4.1.0", "release/4.1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _port_has_ancestor(port_sandbox, "v4.1.0")
    assert _port_parent_count(port_sandbox, "v4.1.0") == 2, (
        "--no-ff must hold: a fast-forward would leave no port commit to review"
    )


def _run_guard(workdir: Path) -> subprocess.CompletedProcess[str]:
    """Run the real promotion guard against ``workdir``."""
    return subprocess.run(
        ["bash", str(GUARD)],
        cwd=workdir,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def guard_sandbox(tmp_path: Path) -> Path:
    """A tagged repo promoting stable 9.9.9 over its rc.1.

    One commit holding two projects (already stamped stable — the guard
    reads the version being promoted from the root one), their list and a
    source file, tagged as the rc; tests then land post-rc commits and run
    the guard.
    """

    def run(*args: str) -> None:
        subprocess.run(args, cwd=tmp_path, check=True, capture_output=True)

    run("git", "init", "-q")
    run("git", "config", "user.email", "guard@test")
    run("git", "config", "user.name", "guard")
    _list_a_server_and_its_library(tmp_path)
    _stamp_projects(tmp_path, "9.9.9")
    (tmp_path / "module.py").write_text("VALUE = 1\n", encoding="utf-8")
    run("git", "add", "-A")
    run("git", "commit", "-q", "-m", "rc state")
    run("git", "tag", "v9.9.9-rc.1")
    return tmp_path


@pytest.mark.medium
def test_promotion_guard_admits_the_stamps_of_every_distribution(
    guard_sandbox: Path,
) -> None:
    _stamp_projects(guard_sandbox, "9.9.9", 'description = "restamped"\n')
    _write(guard_sandbox, "lib/pyproject.toml", '[project]\nname = "sandbox-lib"\n')
    _commit(guard_sandbox, "chore: prepare release 9.9.9")
    result = _run_guard(guard_sandbox)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "2 changed file(s)" in result.stdout


@pytest.mark.medium
def test_promotion_guard_refuses_a_changed_list(guard_sandbox: Path) -> None:
    """What the set consists of is source: a change to it needs a new rc."""
    listed = guard_sandbox / "distributions.toml"
    listed.write_text(listed.read_text(encoding="utf-8") + "# x\n", encoding="utf-8")
    _commit(guard_sandbox, "chore: change the set")
    changed = _run_guard(guard_sandbox)
    assert changed.returncode != 0
    assert "distributions.toml" in changed.stderr


@pytest.mark.medium
def test_promotion_guard_stops_when_it_cannot_read_the_list(
    guard_sandbox: Path,
) -> None:
    """Without a list it knows no stamps, so even an empty diff is refused."""
    (guard_sandbox / "distributions.toml").unlink()
    result = _run_guard(guard_sandbox)
    assert result.returncode != 0
    assert "distributions.toml" in result.stderr


@pytest.mark.medium
def test_promotion_guard_admits_a_notes_page_after_the_rc(
    guard_sandbox: Path,
) -> None:
    """A ``docs/releases/`` page landing between rc and stable passes (M6)."""
    notes = guard_sandbox / "docs" / "releases" / "9.9.md"
    notes.parent.mkdir(parents=True)
    notes.write_text("# 9.9\n", encoding="utf-8")
    subprocess.run(
        ["git", "add", "-A"], cwd=guard_sandbox, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "commit", "-q", "-m", "docs: notes"],
        cwd=guard_sandbox,
        check=True,
        capture_output=True,
    )
    result = _run_guard(guard_sandbox)
    assert result.returncode == 0, result.stderr


@pytest.mark.medium
def test_promotion_guard_sees_both_sides_of_a_rename(guard_sandbox: Path) -> None:
    """A file MOVED into an allowed subtree still refuses the promotion.

    With git's default rename detection, ``git diff --name-only`` reports
    only the destination path — so relocating source content into
    ``docs/releases/`` would read as an allowed notes change while the
    promotion silently deletes the source path.  The guard disables rename
    detection so the delete side is judged on its own.
    """
    releases = guard_sandbox / "docs" / "releases"
    releases.mkdir(parents=True)
    subprocess.run(
        ["git", "mv", "module.py", "docs/releases/module.py"],
        cwd=guard_sandbox,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "commit", "-q", "-m", "sneaky move"],
        cwd=guard_sandbox,
        check=True,
        capture_output=True,
    )
    result = _run_guard(guard_sandbox)
    assert result.returncode != 0, (
        "the guard admitted a rename out of the source tree: "
        f"{result.stdout}{result.stderr}"
    )
    assert "module.py" in result.stderr, "the refusal must name the vanished path"


def _run_stamper(workdir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run the real stamp script against ``workdir``."""
    return subprocess.run(
        [sys.executable, str(STAMPER), *args],
        cwd=workdir,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def stamp_sandbox(tmp_path: Path) -> Path:
    """A minimal repo root the stamper can rewrite without touching this repo.

    ``server.json`` and the plugin manifests are copied verbatim so the tests exercise the
    real manifest shapes.  ``pyproject.toml`` is a stand-in that must come
    through byte-identical (knope's sole versioned file, never the
    stamper's); ``uv.lock`` is a stand-in self-package entry the stamper
    rewrites, seeded with a dependency block of a different name to prove
    the rewrite targets the self entry alone.  ``git init`` gives the
    script's staging step a real index.
    """
    shutil.copy(REPO_ROOT / "server.json", tmp_path / "server.json")
    _write(
        tmp_path,
        "distributions.toml",
        '[[distribution]]\nname = "sandbox-pkg"\nproject = "pyproject.toml"\n'
        "depends-on = []\n"
        f'manifests = ["server.json", "{PLUGIN_JSON}", "{MCP_JSON}"]\n'
        "artifacts = []\n",
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "sandbox-pkg"\nversion = "1.2.3"\n', encoding="utf-8"
    )
    (tmp_path / "uv.lock").write_text(
        "[[package]]\n"
        'name = "sandbox-pkg"\n'
        'version = "1.2.3"\n'
        "\n"
        "[[package]]\n"
        'name = "other-dep"\n'
        'version = "0.5.0"\n',
        encoding="utf-8",
    )
    for manifest in (PLUGIN_JSON, MCP_JSON):
        (tmp_path / manifest).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO_ROOT / manifest, tmp_path / manifest)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    return tmp_path


def _lock_text(sandbox: Path) -> str:
    return (sandbox / "uv.lock").read_text(encoding="utf-8")


@pytest.mark.medium
def test_stable_version_stamps_every_published_pin(stamp_sandbox: Path) -> None:
    """A stable version moves every install-channel pin plus the lockfile."""
    before_pyproject = (stamp_sandbox / "pyproject.toml").read_bytes()

    result = _run_stamper(stamp_sandbox, "9.9.9")
    assert result.returncode == 0, result.stderr

    server = json.loads((stamp_sandbox / "server.json").read_text(encoding="utf-8"))
    assert server["version"] == "9.9.9"
    pypi = [p for p in server["packages"] if p.get("registryType") == "pypi"]
    assert pypi and all(p["version"] == "9.9.9" for p in pypi)
    oci = [p for p in server["packages"] if p.get("registryType") == "oci"]
    assert oci and all(p["identifier"].endswith(":v9.9.9") for p in oci)

    plugin = json.loads((stamp_sandbox / PLUGIN_JSON).read_text(encoding="utf-8"))
    assert plugin["version"] == "9.9.9"
    mcp = json.loads((stamp_sandbox / MCP_JSON).read_text(encoding="utf-8"))
    pins = [
        arg
        for server_cfg in mcp.values()
        for arg in server_cfg.get("args", [])
        if "==" in arg
    ]
    assert pins and all(pin.endswith("==9.9.9") for pin in pins)

    # The self entry moves; the dependency entry and pyproject.toml (knope's
    # versioned file) must come through untouched.
    lock = _lock_text(stamp_sandbox)
    assert 'name = "sandbox-pkg"\nversion = "9.9.9"' in lock
    assert 'name = "other-dep"\nversion = "0.5.0"' in lock
    assert (stamp_sandbox / "pyproject.toml").read_bytes() == before_pyproject

    # knope commits what is staged, and stages its own two files itself.  The
    # guard and the port go by the declared list, so the two must agree.
    declared = release_files(load(stamp_sandbox / "distributions.toml"))
    staged = _git(stamp_sandbox, "diff", "--cached", "--name-only").split()
    stamped = {*staged, "pyproject.toml", "CHANGELOG.md"}
    assert {path.as_posix() for path in declared} == stamped


@pytest.mark.medium
def test_docker_cache_export_cannot_fail_a_build() -> None:
    """Every gha cache export is best-effort, never a build gate.

    The Release workflow runs on pull_request closed, whose Actions cache
    token has no writable scopes — a plain ``cache-to: type=gha`` then
    hard-fails an otherwise successful image build (the v4.0.0-rc.2
    regression).  The unstable channel gets the same treatment: the cache
    is an optimization, never a correctness input.
    """
    for workflow in (BUILD_WORKFLOW, UNSTABLE_WORKFLOW):
        text = workflow.read_text(encoding="utf-8")
        assert "cache-to: type=gha,mode=max,ignore-error=true" in text, (
            f"{workflow.name} lost the best-effort cache export"
        )
        assert "cache-to: type=gha,mode=max\n" not in text, (
            f"{workflow.name} carries a cache export that can fail the build"
        )


@pytest.mark.medium
def test_edge_waits_for_a_green_ci_run_on_main() -> None:
    """``edge`` is published only after CI passed on main (#2789).

    The channel used to run on every push to main, racing CI, and published
    ``edge`` from two red commits.  It now triggers on the completed CI run,
    by the CI workflow's own ``name:`` (a rename would otherwise stop
    ``edge`` without an error), and its gate admits only a successful run of
    a push.
    """
    unstable = yaml.safe_load(UNSTABLE_WORKFLOW.read_text(encoding="utf-8"))
    ci_name = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))["name"]
    triggers = unstable[True]  # PyYAML reads the bare `on:` key as True
    assert "push" not in triggers, "edge must not race CI on push"
    run = triggers["workflow_run"]
    assert run["workflows"] == [ci_name]
    assert run["types"] == ["completed"]
    assert run["branches"] == ["main"]
    gate = unstable["jobs"]["resolve"]["if"]
    for clause in (
        "github.event.workflow_run.conclusion == 'success'",
        "github.event.workflow_run.event == 'push'",
    ):
        assert clause in gate, f"the resolve gate lost: {clause}"
    # A run that cannot publish must not share the queue: in one shared
    # group it would displace a waiting green publish.
    group = unstable["concurrency"]["group"]
    assert "github.event.workflow_run.conclusion == 'success'" in group
    assert "github.run_id" in group
    assert unstable["concurrency"]["cancel-in-progress"] is False


@pytest.mark.medium
def test_edge_builds_the_resolved_commit_everywhere() -> None:
    """Every ``edge`` artifact is built from the one resolved commit.

    Under ``workflow_run`` ``github.sha`` is the default branch's tip, not
    the commit CI tested, so nothing may fall back to it: each checkout pins
    the resolver's output, the image's revision label is stamped from it,
    and the build uses the checked-out path, not the git context.
    """
    unstable = yaml.safe_load(UNSTABLE_WORKFLOW.read_text(encoding="utf-8"))
    resolved = "${{ needs.resolve.outputs.sha }}"
    for name, job in unstable["jobs"].items():
        if name == "resolve":
            continue
        assert job.get("needs") == "resolve", f"{name} must build what resolve picks"
        checkouts = [
            step
            for step in job["steps"]
            if str(step.get("uses", "")).startswith("actions/checkout@")
        ]
        assert checkouts, f"{name} has no checkout"
        for step in checkouts:
            assert step.get("with", {}).get("ref") == resolved, (
                f"{name} checks out something other than the resolved commit"
            )
    steps = {s.get("name"): s for s in unstable["jobs"]["docker-edge"]["steps"]}
    labels = steps["Extract metadata (tags, labels)"]["with"]["labels"]
    assert f"org.opencontainers.image.revision={resolved}" in labels
    assert steps["Build and push Docker image"]["with"]["context"] == "."


@pytest.mark.medium
def test_edge_resolver_never_falls_back_to_an_unverified_commit(
    tmp_path: Path,
) -> None:
    """The resolver skips red commits and fails rather than guess.

    ``scripts/edge_commit.sh`` picks the newest first-parent commit whose CI
    push run succeeded.  A stub ``gh`` stands in for the runs listing.
    """
    if shutil.which("git") is None:
        pytest.skip("git not available")
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        ).stdout.strip()

    git("init", "-q", "-b", "main")
    shas = []
    for i in range(3):
        git("commit", "-q", "--allow-empty", "-m", f"c{i}")
        shas.append(git("rev-parse", "HEAD"))
    old_green, red, newest_red = shas

    bindir = tmp_path / "bin"
    bindir.mkdir()
    listing = tmp_path / "green.txt"
    gh = bindir / "gh"
    gh.write_text(f'#!/bin/sh\ncat "{listing}"\n', encoding="utf-8")
    gh.chmod(0o755)
    env["PATH"] = f"{bindir}{os.pathsep}{env['PATH']}"
    env["GH_REPO"] = "owner/repo"
    script = REPO_ROOT / "scripts" / "edge_commit.sh"

    def resolve(*extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(script), "HEAD", *extra],
            capture_output=True,
            text=True,
            env=env,
            cwd=repo,
        )

    listing.write_text(f"{old_green}\n", encoding="utf-8")
    assert resolve().stdout.strip() == old_green
    assert resolve(red).stdout.strip() == red, "the trigger's own green sha counts"

    listing.write_text("", encoding="utf-8")
    result = resolve()
    assert result.returncode == 1
    assert result.stdout == ""
    assert "::error::" in result.stderr
    assert newest_red not in result.stdout


@pytest.mark.medium
@pytest.mark.parametrize("name", ["publish-pypi-core", "publish-pypi"])
def test_pypi_publishes_prereleases_too(name: str) -> None:
    """The PyPI jobs run for rcs, gated on ``released`` alone.

    The .mcpb bundle is a pointer to PyPI, not a self-contained bundle:
    ``packaging/mcpb/pyproject.toml.in`` pins ``<pkg>[all]==<version>`` and
    the manifest launches ``uvx --from`` that same spec.  While rcs were
    held back from PyPI, every rc bundle packed, validated and uploaded
    green and then failed at install time in front of the tester —
    ``no version of <pkg>[all]==X.Y.ZrcN`` — so the candidate could not be
    tested through the channel the candidate exists to test.

    Re-gating this job on ``is_prerelease`` would restore that, silently:
    the release stays green and only a human installing the bundle finds
    out.  Hence the assertion on the gate rather than on an artifact.

    Exposure is bounded by the resolver, not by this gate: PEP 440 keeps
    pre-releases out of a resolve unless the requirement pins one or
    ``--pre`` is passed.  The surfaces that would show a candidate to
    everyone are the rolling ones, and those are asserted stable-gated by
    the marketplace/registry/docs tests elsewhere in this suite.
    """
    block = _release_job_block(name)
    assert "if: needs.release.outputs.released == 'true'\n" in block, (
        f"{name} must gate on released alone"
    )
    assert "is_prerelease" not in block, (
        f"{name} must not skip prereleases — an rc that never reaches "
        "PyPI ships an uninstallable .mcpb bundle"
    )


# The publisher runs `twine check` before upload, and twine learned
# `Metadata-Version: 2.5` in 7.0.0.  v1.14.2 is the first release bundling
# it; v1.14.0 and v1.14.1 both ship twine 6.1.0.
_PUBLISHER_TWINE7_FLOOR = (1, 14, 2)


def _hatchling_requirement(project: Path = PYPROJECT) -> str:
    """The single hatchling entry in ``[build-system] requires``."""
    data = tomllib.loads(project.read_text(encoding="utf-8"))
    requires = data["build-system"]["requires"]
    hatchling = [
        r for r in requires if r.split("[")[0].strip().lower().startswith("hatchling")
    ]
    assert len(hatchling) == 1, (
        f"expected exactly one hatchling requirement, got: {requires!r}"
    )
    return str(hatchling[0])


@pytest.mark.medium
def test_build_backend_is_bounded_at_the_minor() -> None:
    """hatchling carries a floor AND a ceiling that binds at the next minor.

    The metadata version hatchling emits and the twine the publisher bundles
    are one invariant across two files.  Left unpinned, this side moves on
    hatchling's release schedule rather than on anyone's decision: 1.32
    started emitting ``Metadata-Version: 2.5``, the pinned publisher's twine
    refused it, and `publish-pypi` broke for every project at once, at
    release time, stable and candidate alike (template#479).

    The ceiling has to bind at the MINOR, because that is where the metadata
    version moves — 1.27 took it to 2.4, 1.32 took it to 2.5.  A ``<2``
    ceiling would have stopped neither; it reads like a guard and holds
    nothing.  Patch releases stay open so bug fixes flow; crossing a minor
    is a deliberate edit, paired with a publisher that accepts what the new
    minor emits.
    """
    requirement = _hatchling_requirement()
    floor = re.search(r">=\s*(\d+)\.(\d+)", requirement)
    ceiling = re.search(r"<\s*(\d+)\.(\d+)", requirement)
    assert floor is not None, (
        f"hatchling needs a >= floor, got: {requirement!r} — an unbounded "
        "backend picks up a new metadata version on its own schedule"
    )
    assert ceiling is not None, (
        f"hatchling needs a < ceiling, got: {requirement!r} — without one, "
        "the next metadata bump breaks publish-pypi in every project at once"
    )
    major, minor = int(floor.group(1)), int(floor.group(2))
    expected = (major, minor + 1)
    actual = (int(ceiling.group(1)), int(ceiling.group(2)))
    assert actual == expected, (
        f"hatchling ceiling must bind at the next minor "
        f"(<{expected[0]}.{expected[1]}), got: {requirement!r}. "
        "Metadata versions move on hatchling minors, so a looser ceiling "
        "lets the next bump through unnoticed."
    )


@pytest.mark.medium
def test_every_distribution_is_built_with_the_root_pin() -> None:
    """One publisher takes every wheel, so one bound holds for all of them."""
    projects = [d.project for d in load(REPO_ROOT / "distributions.toml")]
    pins = {_hatchling_requirement(REPO_ROOT / project) for project in projects}
    assert pins == {_hatchling_requirement()}


@pytest.mark.medium
def test_mcpb_build_backend_matches_the_root_pin() -> None:
    """``packaging/mcpb/pyproject.toml.in`` pins the same hatchling as the root.

    Renovate bumps the root ``[build-system]`` pin but does not read the
    ``.in`` file, which also pins this package as ``${VERSION}`` (#2259).
    This fails the bump's pull request until the bundle's copy follows.
    """
    text = (REPO_ROOT / "packaging" / "mcpb" / "pyproject.toml.in").read_text(
        encoding="utf-8"
    )
    pins = re.findall(r'"(hatchling[<>=!~ ][^"]*)"', text)
    assert pins == [_hatchling_requirement()], (
        f"packaging/mcpb/pyproject.toml.in pins {pins!r}; the root "
        f"pyproject.toml pins {_hatchling_requirement()!r}. Make them match."
    )


@pytest.mark.medium
def test_pypi_publisher_understands_current_metadata() -> None:
    """The pinned publisher is new enough to accept what the backend emits.

    gh-action-pypi-publish runs ``twine check`` on every file before upload,
    using the twine it bundles.  Below v1.14.2 that is twine 6.1.0, which
    rejects a 2.5 wheel with "'2.5' is not a valid metadata version" — the
    upload never starts, so nothing reaches PyPI and no version is burned,
    but no release publishes either.

    Asserted on the version comment beside the SHA because that is what a
    human reads when bumping.  Upstream states the floor in its own
    requirements: "v7 is needed to support metadata v2.5 including PEP 794".
    """
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    pinned = re.search(
        r"pypa/gh-action-pypi-publish@([0-9a-f]{40})\s*#\s*v(\d+)\.(\d+)\.(\d+)",
        text,
    )
    assert pinned is not None, (
        "release.yml must pin gh-action-pypi-publish to a 40-char SHA with a "
        "trailing version comment — the comment is the only readable record "
        "of which twine the publisher bundles"
    )
    version = (int(pinned.group(2)), int(pinned.group(3)), int(pinned.group(4)))
    assert version >= _PUBLISHER_TWINE7_FLOOR, (
        f"gh-action-pypi-publish v{version[0]}.{version[1]}.{version[2]} bundles "
        "twine < 7, which rejects Metadata-Version 2.5; v1.14.2 or newer is "
        "required or publish-pypi fails on every release"
    )


@pytest.mark.medium
def test_github_assets_attach_to_prereleases_too() -> None:
    """publish-github-assets runs for rcs, gated on ``released`` alone.

    The files go to the version's own GitHub release, a per-version immutable
    channel, and a candidate's testers install from it: the plugin zip is the
    only marketplace-free way to load a plugin, and an rc's .deb/.rpm
    installs the wheels attached to the same release.  The marketplace and
    registry entries are what stays stable-only.
    """
    block = _release_job_block("publish-github-assets")
    assert "if: needs.release.outputs.released == 'true'\n" in block, (
        "publish-github-assets must gate on released alone"
    )
    assert "is_prerelease" not in block
    postinstall = (REPO_ROOT / "packaging" / "scripts" / "postinstall.sh").read_text(
        encoding="utf-8"
    )
    for distribution in load(REPO_ROOT / "distributions.toml"):
        wheel = f"{distribution.name.replace('-', '_')}-${{canonical}}-py3-none-any.whl"
        assert f"${{release}}/{wheel}" in postinstall
    assert "*-rc.*" in postinstall and "releases/download" in postinstall, (
        "an rc package's postinstall must install the wheels from the"
        " version's own GitHub release: the .deb/.rpm candidate then"
        " installs from the same immutable per-version channel it shipped"
        " in, independently of whether that rc's PyPI publish landed"
    )


@pytest.mark.medium
def test_plugin_zip_is_built_by_the_shared_composite_everywhere() -> None:
    """Every caller packs the zip through .github/actions/build-plugin-zip.

    Two workflows produce this artifact: the build that a release and its
    rehearsal share, and the rolling edge channel.  The composite keeps edge
    from drifting from what a real release executes.  An inlined `zip -r` in
    either would pack an archive nothing had vendored or verified.
    """
    for workflow in (BUILD_WORKFLOW, UNSTABLE_WORKFLOW):
        text = workflow.read_text(encoding="utf-8")
        assert "uses: ./.github/actions/build-plugin-zip" in text, (
            f"{workflow.name} must build the plugin zip through the shared composite"
        )


@pytest.mark.medium
def test_plugin_zip_vendors_the_wheel_rather_than_pinning_pypi() -> None:
    """The packed zip launches from ${CLAUDE_PLUGIN_ROOT}, not from an index.

    This is the property that makes the asset worth having.  The marketplace
    entry is a thin PyPI pointer and stays that way; the zip is thick, so it
    installs at a version PyPI has never seen — every rc, and the constant
    ``0.0.0-dev`` edge build that no publishing policy could ever serve.

    Asserted on the scripts rather than on a built artifact because the
    failure is silent: a zip whose ``--from`` still names a PyPI version
    packs, uploads and installs fine from a stable tag, and fails only for
    whoever tries the candidate.
    """
    action = (REPO_ROOT / ".github" / "actions" / "build-plugin-zip").resolve()
    vendor = (action / "vendor.py").read_text(encoding="utf-8")
    verify = (action / "verify.py").read_text(encoding="utf-8")
    assert "CLAUDE_PLUGIN_ROOT" in vendor, (
        "vendor.py must repin --from onto the vendored wheel"
    )
    assert "CLAUDE_PLUGIN_ROOT" in verify, "verify.py must assert the repin happened"
    # Both scripts refuse rather than warn: a half-vendored zip is worse than
    # no zip, because it looks installable right up until launch.
    assert "VendorError" in vendor and "raise" in vendor
    assert "VerifyError" in verify and "raise" in verify


@pytest.mark.medium
@pytest.mark.parametrize(
    ("version", "canonical"),
    [("9.9.9-rc.1", "9.9.9rc1"), ("9.9.9-rc.12", "9.9.9rc12")],
)
def test_prerelease_stamps_only_the_lockfile_in_canonical_spelling(
    stamp_sandbox: Path, version: str, canonical: str
) -> None:
    """Pre-releases move ``uv.lock`` alone — in PEP 440 canonical spelling.

    The published manifests stay byte-identical (their pins name artifacts
    PyPI/registry/marketplace never publish for an rc), while the lockfile
    entry is stamped canonically so a later ``uv lock`` run rewrites
    nothing — uv canonicalizes ``-rc.N`` to ``rcN``, which as a knope
    versioned file used to break the next prepare.
    """
    before = {
        path: (stamp_sandbox / path).read_bytes()
        for path in ("server.json", "pyproject.toml")
    }
    before[str(PLUGIN_JSON)] = (stamp_sandbox / PLUGIN_JSON).read_bytes()
    before[str(MCP_JSON)] = (stamp_sandbox / MCP_JSON).read_bytes()

    result = _run_stamper(stamp_sandbox, version)
    assert result.returncode == 0, result.stderr
    assert "pre-release" in result.stdout

    lock = _lock_text(stamp_sandbox)
    assert f'name = "sandbox-pkg"\nversion = "{canonical}"' in lock
    assert version not in lock, "the SemVer spelling must not reach uv.lock"
    for path, content in before.items():
        assert (stamp_sandbox / path).read_bytes() == content, f"{path} was touched"
    staged = _git(stamp_sandbox, "diff", "--cached", "--name-only")
    assert staged == "uv.lock\n", "knope's release commit takes what is staged"


@pytest.mark.medium
def test_stable_restamps_a_legacy_spelled_lock_entry(stamp_sandbox: Path) -> None:
    """A lock entry in either spelling is simply restamped.

    Covers both the canonical spelling a ``uv lock`` run leaves behind
    (``1.2.3rc4``) and whatever a legacy SemVer-spelled entry carries — the
    rewrite matches the entry by name, not by its current version.
    """
    lock_path = stamp_sandbox / "uv.lock"
    lock_path.write_text(
        _lock_text(stamp_sandbox).replace('version = "1.2.3"', 'version = "1.2.3rc4"'),
        encoding="utf-8",
    )
    result = _run_stamper(stamp_sandbox, "9.9.9")
    assert result.returncode == 0, result.stderr
    assert 'name = "sandbox-pkg"\nversion = "9.9.9"' in _lock_text(stamp_sandbox)


@pytest.mark.medium
def test_lockfile_without_the_self_entry_refuses_loudly(stamp_sandbox: Path) -> None:
    """A lockfile missing the self-package entry fails the release."""
    (stamp_sandbox / "uv.lock").write_text(
        '[[package]]\nname = "other-dep"\nversion = "0.5.0"\n', encoding="utf-8"
    )
    result = _run_stamper(stamp_sandbox, "9.9.9")
    assert result.returncode != 0
    assert "uv.lock" in result.stderr
    assert "sandbox-pkg" in result.stderr, "the refusal must name the missing entry"


@pytest.mark.medium
def test_missing_manifest_refuses_loudly(stamp_sandbox: Path) -> None:
    """No warn-and-continue: a missing manifest fails the release."""
    (stamp_sandbox / "server.json").unlink()
    result = _run_stamper(stamp_sandbox, "9.9.9")
    assert result.returncode != 0
    assert "server.json" in result.stderr


@pytest.mark.small
@pytest.mark.parametrize(
    "version", ["9.9.9.dev1", "v9.9.9", "9.9.9-beta.1", "9.9", "../9.9.9", "9.9.9\n"]
)
def test_the_stamper_takes_only_the_versions_the_release_flow_emits(
    version: str,
) -> None:
    """knope hands it ``X.Y.Z`` or ``X.Y.Z-rc.N``; the rest is refused (#694)."""
    with pytest.raises(StampError, match=r"neither X\.Y\.Z nor X\.Y\.Z-rc\.N"):
        stamp_main(["stamp_manifests.py", version])


@pytest.mark.medium
def test_a_refused_version_changes_no_file(stamp_sandbox: Path) -> None:
    files = [stamp_sandbox / "uv.lock", stamp_sandbox / "server.json"]
    before = [f.read_bytes() for f in files]

    result = _run_stamper(stamp_sandbox, "9.9.9-beta.1")

    assert result.returncode == 1
    assert "REFUSING to stamp: version '9.9.9-beta.1'" in result.stderr
    assert [f.read_bytes() for f in files] == before


@pytest.mark.medium
def test_unstampable_oci_pin_refuses_and_names_the_file(stamp_sandbox: Path) -> None:
    """An OCI identifier without a ``:v<tag>`` suffix refuses, atomically."""
    server_path = stamp_sandbox / "server.json"
    server = json.loads(server_path.read_text(encoding="utf-8"))
    for pkg in server["packages"]:
        if pkg.get("registryType") == "oci":
            pkg["identifier"] = pkg["identifier"].rsplit(":", 1)[0]
    server_path.write_text(
        json.dumps(server, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    before = server_path.read_bytes()

    result = _run_stamper(stamp_sandbox, "9.9.9")
    assert result.returncode != 0
    assert "server.json" in result.stderr
    assert ":v" in result.stderr, "the refusal must name the missing pattern"
    # Atomic refusal: the file on disk is untouched by the failed run.
    assert server_path.read_bytes() == before


@pytest.mark.small
@pytest.mark.parametrize("arguments", [[], [""]], ids=["none", "empty"])
def test_stamper_without_a_version_argument_refuses(
    capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    """The version is knope's ``$version``; running without one is an error."""
    assert stamp_main(["stamp_manifests.py", *arguments]) == 1
    assert "usage: stamp_manifests.py <version>" in capsys.readouterr().err


def _git_tags(*extra_args: str) -> list[str] | None:
    """``v*`` release tags in this repo, or ``None`` without git.

    A freshly generated project is not yet a git repository and has no tags,
    so callers skip there rather than failing.
    """
    try:
        completed = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "tag", "--list", *extra_args],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return [t for t in completed.stdout.split() if re.match(r"^v\d", t)]


def _release_tags() -> list[str] | None:
    """All ``v*`` tags fetched into this checkout, reachable or not."""
    return _git_tags()


def _reachable_stable_tags() -> list[str] | None:
    """Stable ``vX.Y.Z`` tags reachable from HEAD (``--merged``).

    Reachability is the load-bearing scope for the pins invariant: on a
    ``release/X.Y`` backport branch the repo-global newest stable belongs to
    a LATER series, and pinning against it would turn CI red on a branch
    whose manifests correctly sit at its own series' stable.
    """
    tags = _git_tags("--merged", "HEAD")
    if tags is None:
        return None
    return [t for t in tags if re.fullmatch(r"v\d+\.\d+\.\d+", t)]


def _published_pins() -> dict[str, str]:
    """Version each committed published-manifest currently pins."""
    pins: dict[str, str] = {}
    server = json.loads((REPO_ROOT / "server.json").read_text(encoding="utf-8"))
    pins["server.json version"] = str(server["version"])
    for pkg in server.get("packages", []):
        if pkg.get("registryType") == "pypi":
            pins[f"server.json pypi {pkg.get('identifier', '')}"] = str(pkg["version"])
    plugin = json.loads((REPO_ROOT / PLUGIN_JSON).read_text(encoding="utf-8"))
    pins["plugin.json version"] = str(plugin["version"])
    mcp = json.loads((REPO_ROOT / MCP_JSON).read_text(encoding="utf-8"))
    for server_cfg in mcp.values():
        for arg in server_cfg.get("args", []):
            if isinstance(arg, str) and "==" in arg:
                pins[f".mcp.json pin {arg}"] = arg.split("==", 1)[1]
    return pins


# A freshly rendered project, before its first release, carries seed
# versions rather than a coherent one: `server.json` is seeded 0.1.0 (to
# match `pyproject.toml`) while the plugin pair
# is seeded 0.0.0. They are placeholders, not a claim about a
# release, so the pin assertions below do not apply to that state.
_SEED_PINS = frozenset({"0.0.0", "0.1.0"})


def _is_pre_release_state(pins: dict[str, str]) -> bool:
    """Whether *pins* are all still placeholders, so no pin rule applies.

    Keyed on **every** pin being a seed value, not on `server.json`'s
    top-level one alone (#472).  Keying it on a single pin meant a mixed
    state — one manifest reseeded to its placeholder by a `copier update`
    while the rest sit at a real released version — skipped the whole
    assertion instead of failing it.  That mixed state is the one most worth
    catching: these are published surfaces, so a placeholder among them
    tells the MCP registry or the marketplace a version that was never
    released.

    Pure, and separate from the IO, so the decision is exercised by the unit
    tests below even in a freshly rendered project where the assertions that
    consume it skip.
    """
    return bool(pins) and all(ver in _SEED_PINS for ver in pins.values())


def _lockstep_violation(pins: dict[str, str]) -> str | None:
    """A message naming the disagreeing pins, or `None` when they agree."""
    distinct = sorted(set(pins.values()))
    if len(distinct) <= 1:
        return None
    return (
        "committed manifests must all pin the same version, but they "
        f"disagree ({', '.join(distinct)}): "
        + ", ".join(f"{where} = {ver}" for where, ver in sorted(pins.items()))
    )


def _pins_or_skip() -> dict[str, str]:
    """The committed pins, skipping a project that has not released yet."""
    pins = _published_pins()
    if _is_pre_release_state(pins):
        pytest.skip("initial placeholder versions, before the first stable release")
    return pins


@pytest.mark.medium
def test_committed_pins_agree_with_each_other() -> None:
    """Every committed manifest pins the same version.

    `AGENTS.md`'s "Manifest version lockstep" rule is that `server.json`,
    the Claude plugin `plugin.json` and its `.mcp.json` all carry
    one version, and `scripts/stamp_manifests.py` moves them together.  The
    neighbouring test checks each pin against the *release history*, which
    is the stronger check in most states but admits two values during a
    release PR — the last stable and the version being prepared — so a
    half-stamped tree, some manifests moved and some not, satisfies it while
    violating lockstep (#472).

    This asserts the rule directly and needs no tag visibility to do it, so
    it still bites on the shallow checkouts where the history-scoped test
    skips.
    """
    violation = _lockstep_violation(_pins_or_skip())
    assert violation is None, violation


@pytest.mark.small
class TestPinRuleLogic:
    """The pin rules on synthetic pin maps.

    The two assertions above read this repo's real manifests, so in a
    freshly rendered project they skip — correctly, but that would leave the
    logic they encode shipping untested in every downstream until its first
    release. These exercise the decisions directly.
    """

    def test_a_fresh_render_is_a_pre_release_state(self) -> None:
        """Seeds deliberately differ from each other: `server.json` is
        seeded to match `pyproject.toml` (0.1.0),
        the plugin pair to 0.0.0. All are placeholders, so this
        must read as pre-release rather than as a lockstep violation."""
        assert _is_pre_release_state(
            {"server.json version": "0.1.0", "plugin.json version": "0.0.0"}
        )

    def test_a_reseeded_manifest_beside_a_released_one_is_not(self) -> None:
        """The #472 gap. A `copier update` reseeds one manifest while the
        project sits at a real release; keying the skip on `server.json`
        alone let this pass unexamined."""
        assert not _is_pre_release_state(
            {"server.json version": "0.1.0", "plugin.json version": "1.9.0"}
        )
        # ...and in the other direction, which is the reported instance:
        # server.json released, its own pypi package pin left at the seed.
        assert not _is_pre_release_state(
            {"server.json version": "1.9.0", "server.json pypi x": "0.1.0"}
        )

    def test_no_pins_at_all_is_not_a_pre_release_state(self) -> None:
        """An empty map means the collector found nothing to check, which is
        a broken collector rather than a project before its first release —
        `all()` over an empty iterable would call it pre-release and skip."""
        assert not _is_pre_release_state({})

    def test_agreeing_pins_pass(self) -> None:
        assert (
            _lockstep_violation(
                {"server.json version": "1.9.0", "plugin.json version": "1.9.0"}
            )
            is None
        )

    def test_disagreeing_pins_are_named_in_the_message(self) -> None:
        """A half-stamped release PR: some manifests moved to the prepared
        version, some still at the last stable. Both values are admissible
        to the history-scoped test, so only lockstep catches it."""
        violation = _lockstep_violation(
            {"server.json version": "1.9.0", "plugin.json version": "2.0.0"}
        )
        assert violation is not None
        # The message has to name which pin is which — a bare "they
        # disagree" leaves the reader diffing four files by hand.
        assert "server.json version = 1.9.0" in violation
        assert "plugin.json version = 2.0.0" in violation


def _knope_anchor_tag() -> str | None:
    """The stable tag knope anchors on from this checkout's ``HEAD``.

    knope 0.23.0 takes the first STABLE tag it meets walking ``git log`` in
    its default order — reverse commit date, children before parents — so
    rc tags never anchor and, among stables neither of which descends from
    the other, the later-dated one wins.
    """
    try:
        completed = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "log", "--format=%D", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    for line in completed.stdout.splitlines():
        for ref in line.split(", "):
            name = ref.removeprefix("tag: ")
            if ref != name and re.fullmatch(r"v\d+\.\d+\.\d+", name):
                return name
    return None


@pytest.mark.medium
def test_reachable_stables_anchor_on_the_highest() -> None:
    """The stable knope would anchor on IS the highest stable reachable.

    Every Release Prepare on this branch computes its version and its
    changelog range from that anchor.  The port after a branch release
    keeps the invariant by merging only the repository's newest stable's
    ancestry (``scripts/port_bookkeeping.sh``); a hand merge of an older
    release's ancestry — or two overlapping releases whose ports both
    merged — breaks it, and the next release here would compute from the
    wrong stable.  This runs on every PR's merge preview, so a port PR
    that would break it cannot merge.
    """
    stable_tags = _reachable_stable_tags()
    if not stable_tags:
        pytest.skip("no stable release tags reachable from this checkout's HEAD")
    highest = max(stable_tags, key=lambda t: tuple(int(p) for p in t[1:].split(".")))
    anchor = _knope_anchor_tag()
    assert anchor == highest, (
        f"knope would anchor the next release on {anchor}, but the highest "
        f"stable reachable from HEAD is {highest}: an older release's ancestry "
        "was merged after the newer one's. The next Release Prepare here "
        "computes from the wrong stable; re-dispatch it with override_version "
        "until a newer stable is released from this branch."
    )


@pytest.mark.medium
def test_committed_pins_name_the_last_stable_or_the_prepared_version() -> None:
    """Pins equal the last stable release OR the version this diff prepares.

    The release-PR intermediate state is the load-bearing half: on a stable
    release PR every pin already names the version being prepared (which has
    no tag yet), and that PR must pass CI — merging it is the release.  A
    tag-coupled "pins must name a released tag" assert would reject exactly
    that state.  Outside a release PR, pins sit at the last stable and
    ``pyproject.toml`` agrees.

    "Last stable" is REACHABILITY-scoped (highest stable tag reachable from
    HEAD), not repo-global: on a ``release/X.Y`` backport branch older than
    the newest stable, the manifests correctly pin that series' own stable,
    and a repo-global comparison would make the branch unmergeable.

    ``prepared`` widens the allowed set ONLY when it is itself a stable
    ``X.Y.Z``: on an rc release PR ``pyproject.toml`` carries the rc
    version, and admitting it would let an rc pin in the published
    manifests pass CI — naming a version PyPI, the registry, and the
    marketplace never publish (the markdown-vault-mcp#1053 class the
    stamper's rc skip exists to prevent).
    """
    pins = _pins_or_skip()
    stable_tags = _reachable_stable_tags()
    if not stable_tags:
        # Tag visibility itself is guarded by the changelog-coupled test
        # below; without reachable stable tags there is no "last stable" to
        # pin (also the shallow-checkout case, where reachability cannot be
        # computed).
        pytest.skip("no stable release tags reachable from this checkout's HEAD")
    last_stable = max(
        (t.removeprefix("v") for t in stable_tags),
        key=lambda v: tuple(int(part) for part in v.split(".")),
    )
    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        prepared = str(tomllib.load(fh)["project"]["version"])
    allowed = {last_stable}
    if re.fullmatch(r"\d+\.\d+\.\d+", prepared):
        allowed.add(prepared)
    bad = {where: ver for where, ver in pins.items() if ver not in allowed}
    assert not bad, (
        f"committed pins must name the last reachable stable ({last_stable}) "
        f"or the stable version this diff prepares ({prepared}), but these "
        "do neither: "
        + ", ".join(f"{where} = {ver}" for where, ver in sorted(bad.items()))
    )


@pytest.mark.medium
@pytest.mark.parametrize(
    ("workflow", "label"),
    [
        (CI_WORKFLOW, "ci.yml (own-branch path)"),
        (COVERAGE_STATUS_WORKFLOW, "coverage-status.yml (fork-PR fallback)"),
    ],
)
def test_every_coverage_patch_poster_posts_under_all_outcomes(
    workflow: Path, label: str
) -> None:
    """Both posters of ``coverage/patch`` report something, always.

    Listing ``coverage/patch`` in a ruleset's ``required_status_checks`` makes
    it a required context.  A required check that never reports does not turn a pull request
    red — it leaves it waiting forever on a status that is not coming, and the
    only exits are an admin bypass or a ruleset edit.  So "post an ``error``"
    and "post nothing" are not equivalent failure modes, and the difference is
    invisible in a green run.

    Two workflows can post this context: `ci.yml` for own-branch pull requests
    and `coverage-status.yml` for fork ones, where the read-only fork token
    forces the `workflow_run` detour.  They drifted once (#476): `ci.yml`
    treated always-report as an invariant while the fallback skipped its
    posting step whenever the artifact download failed.  Asserted rather than
    documented, because the two halves live in different files and nothing
    else couples them.
    """
    text = workflow.read_text(encoding="utf-8")
    poster = text.index("name: Post coverage/patch status")
    # Look only at the posting step, not the whole workflow: `always()`
    # elsewhere in the file would satisfy a naive substring check.
    step = text[poster : poster + 2000]
    assert "always()" in step, (
        f"{label}: the coverage/patch posting step must run under all outcomes"
    )
    # ...and it must carry a fallback state, or `always()` only guarantees the
    # step runs, not that it posts a usable status.
    assert "'error'" in step or '"error"' in step, (
        f"{label}: the posting step must default to an `error` state when the "
        "coverage result is missing"
    )


@pytest.mark.medium
def test_release_tags_are_visible_when_the_changelog_records_releases() -> None:
    """Fail loudly on a tag-less checkout of a repo that HAS releases.

    The template#387 failure mode: CI checks out without tags, every
    tag-coupled assert silently skips, and the suite green-lights states it
    never examined.  ``CHANGELOG.md`` version sections are the
    tag-independent witness that releases exist; when they do, at least one
    ``v*`` tag must be visible — ``ci.yml``'s checkouts fetch tags for
    exactly this.  A fresh render (no version sections) keeps its skip, so
    template-ci's smoke gate stays green.
    """
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    if not re.search(r"(?m)^## v?\d+\.\d+\.\d+", changelog):
        pytest.skip("CHANGELOG.md records no releases yet — fresh project")
    tags = _release_tags()
    assert tags, (
        "CHANGELOG.md records releases but no v* tags are visible — this "
        "checkout was made without tags (add fetch-tags: true, template#387), "
        "or the repository lost its release tags"
    )


# --- server.json registry constraints ------------------------------------
#
# `publish-registry` is the LAST job of a release and the only place the MCP
# Registry's limits are enforced.  A description over 100 characters passes
# every earlier gate, publishes PyPI / Docker / the plugin, and then fails the
# registry entry alone (scholar-mcp v1.9.1).  The template's `copier copy`
# validator guards the initial answer; this guards later hand edits to
# `server.json`, which copier never re-checks.

MCP_REGISTRY_DESCRIPTION_MAX = 100


@pytest.mark.medium
def test_server_json_description_fits_the_registry_cap() -> None:
    server = json.loads((REPO_ROOT / "server.json").read_text(encoding="utf-8"))
    description = server["description"]
    assert description.strip(), "server.json description is empty"
    assert len(description) <= MCP_REGISTRY_DESCRIPTION_MAX, (
        f"server.json description is {len(description)} chars; the MCP registry "
        f"caps it at {MCP_REGISTRY_DESCRIPTION_MAX} and publish-registry — the "
        f"last job of a release — would fail with 422 (#481). Shorten it here, "
        f"in pyproject.toml, plugin.json and release.yml's PLUGIN_DESC."
    )
