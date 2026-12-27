"""Guards for the branch-protection posture the rulesets and workflows share.

`bootstrap.yml` applies `.github/rulesets/*.json` verbatim, and a required
check only works when the workflow behind it runs on the branches the
ruleset protects.  The two live in different files, so a change to one can
silently deadlock or unguard the other.  The posture asserted here:

- A pull request to `main` must be up to date with `main` before merging;
  no other branch ruleset requires that
  (`docs/contribute/repository-protection.md`).
- `integration/*` branches require `CI Success` alone, and `ci.yml` runs
  on pull requests to them and pushes to them, so an epic's child pull
  requests are gated without waiting on a domain check that never reports
  (`docs/contribute/integration-branches.md`).
- The release workflow never fires for a pull request merged into an
  integration branch.
- `main` and `integration/*` take a squash or a merge commit and no rebase
  merge, and the `Merge method` job of `ci.yml` checks on `main` alone
  which pull request a merge commit came from (#2936).
- On `main` the admin role bypasses the rules on a pull request only, so a
  direct push is refused for the owner too; the release branches and the
  release tags keep the bypass on a push (#2942).
- `integration/*` names no bypass: `main` is brought into an integration
  branch through a pull request from `sync/<epic>`.  Neither it nor
  `release/*` restricts creating a branch, which would then need a bypass
  (#2934).
- Every required status check names the GitHub Actions app as its source,
  so a status of the same name from another app or from a personal access
  token does not satisfy it (#2941).
- `.github/repository-settings.json` holds the repository's merge settings
  and `bootstrap.yml` applies it: the repository offers every merge method
  a ruleset allows, auto-merge is on, and a squash commit and a merge
  commit each take the title and the body of their pull request (#2935).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
RULESETS = REPO_ROOT / ".github" / "rulesets"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
SETTINGS = REPO_ROOT / ".github" / "repository-settings.json"
# The repository setting that offers each merge method a ruleset can allow.
SETTING_OF_METHOD = {
    "merge": "allow_merge_commit",
    "squash": "allow_squash_merge",
    "rebase": "allow_rebase_merge",
}
# `gh api /apps/github-actions --jq .id`
GITHUB_ACTIONS_APP_ID = 15368


def _branch_rulesets() -> list[Path]:
    return sorted(
        path
        for path in RULESETS.glob("*.json")
        if json.loads(path.read_text(encoding="utf-8"))["target"] == "branch"
    )


def _status_rule(ruleset: dict[str, Any]) -> dict[str, Any]:
    for rule in ruleset["rules"]:
        if rule["type"] == "required_status_checks":
            return dict(rule["parameters"])
    raise AssertionError(f"{ruleset['name']} has no required_status_checks rule")


def _triggers(workflow: str) -> dict[str, Any]:
    data = yaml.safe_load((WORKFLOWS / workflow).read_text(encoding="utf-8"))
    # PyYAML reads the bare key `on` as the boolean True.
    return dict(data.get("on", data.get(True)))


@pytest.mark.medium
def test_main_requires_up_to_date_branches() -> None:
    ruleset = json.loads((RULESETS / "protect-main.json").read_text(encoding="utf-8"))
    assert _status_rule(ruleset)["strict_required_status_checks_policy"] is True, (
        "protect-main must require pull requests to be up to date with main, "
        "so the tree CI tested is the tree that lands (#2790)"
    )


@pytest.mark.medium
@pytest.mark.parametrize(
    "path",
    [p for p in _branch_rulesets() if p.name != "protect-main.json"],
    ids=lambda p: p.name,
)
def test_other_branch_rulesets_do_not_require_up_to_date_branches(path: Path) -> None:
    ruleset = json.loads(path.read_text(encoding="utf-8"))
    assert _status_rule(ruleset)["strict_required_status_checks_policy"] is False, (
        f"{path.name} requires pull requests to be up to date with their base; "
        "only main does (#2790)"
    )


def test_integration_branches_require_ci_success_alone() -> None:
    ruleset = json.loads(
        (RULESETS / "protect-integration-branches.json").read_text(encoding="utf-8")
    )
    assert ruleset["conditions"]["ref_name"]["include"] == ["refs/heads/integration/**"]
    contexts = [c["context"] for c in _status_rule(ruleset)["required_status_checks"]]
    assert contexts == ["CI Success"]


@pytest.mark.parametrize("event", ["push", "pull_request"])
def test_ci_runs_on_integration_branches(event: str) -> None:
    branches = _triggers("ci.yml")[event]["branches"]
    assert "integration/**" in branches, (
        f"ci.yml's {event} trigger must cover integration/**: the ruleset "
        "requires CI Success there, which never reports otherwise"
    )


def test_release_ignores_integration_branches() -> None:
    data = yaml.safe_load((WORKFLOWS / "release.yml").read_text(encoding="utf-8"))
    guards = " ".join(str(job.get("if", "")) for job in data["jobs"].values())
    assert "github.event.repository.default_branch" in guards
    assert "startsWith(github.event.pull_request.base.ref, 'release/')" in guards
    assert "integration" not in guards


@pytest.mark.medium
@pytest.mark.parametrize(
    ("name", "methods"),
    [
        ("protect-main.json", ["merge", "squash"]),
        ("protect-integration-branches.json", ["merge", "squash"]),
        ("protect-release-branches.json", ["merge", "squash", "rebase"]),
    ],
)
def test_rulesets_allow_the_merge_methods_the_branch_takes(
    name: str, methods: list[str]
) -> None:
    ruleset = json.loads((RULESETS / name).read_text(encoding="utf-8"))
    (rule,) = (r for r in ruleset["rules"] if r["type"] == "pull_request")

    # A rebase merge puts every commit of a pull request on the branch under
    # its own subject, and the changelog on `main` is built from subjects.
    assert rule["parameters"]["allowed_merge_methods"] == methods


@pytest.mark.medium
@pytest.mark.parametrize(
    ("name", "mode"),
    [
        ("protect-main.json", "pull_request"),
        ("protect-release-branches.json", "always"),
        ("protect-release-tags.json", "always"),
        ("protect-integration-branches.json", None),
    ],
)
def test_only_the_admin_role_bypasses_and_not_on_integration_branches(
    name: str, mode: str | None
) -> None:
    ruleset = json.loads((RULESETS / name).read_text(encoding="utf-8"))
    admin = {"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": mode}

    # Every entry is compared, so a second actor that may push to `main`
    # fails here too.  `always` on `main` would let a push made by mistake
    # through; `pull_request` on the release two would stop the clean-up of
    # a spent release branch, and a tag ruleset cannot take that mode at all
    # (`docs/design/reference/github-rulesets.md`).  An integration branch
    # has no release flow to serve: an entry there would let a merge of
    # `main` land with no pull request (#2934).
    assert ruleset["bypass_actors"] == ([] if mode is None else [admin])


@pytest.mark.medium
@pytest.mark.parametrize(
    "name",
    ["protect-release-branches.json", "protect-integration-branches.json"],
)
def test_no_ruleset_restricts_creating_a_branch_of_its_pattern(name: str) -> None:
    ruleset = json.loads((RULESETS / name).read_text(encoding="utf-8"))

    # GitHub's `creation` rule leaves creating a matching branch to the
    # accounts with a bypass.  `integration/*` names none, so the rule there
    # would stop every new epic at its first step, and on `release/*` it
    # would tie cutting a stabilisation branch to the admin role.
    assert "creation" not in {rule["type"] for rule in ruleset["rules"]}


@pytest.mark.medium
def test_the_merge_method_check_runs_on_pushes_to_main_alone() -> None:
    data = yaml.safe_load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))
    job = data["jobs"]["merge-method"]

    # ci.yml also runs on pushes to integration/**, where a merge of main is
    # how the branch is kept current.
    assert job["if"] == "github.event_name == 'push' && github.ref == 'refs/heads/main'"
    assert "merge-method" in data["jobs"]["ci-success"]["needs"]


@pytest.mark.medium
def test_no_push_to_main_goes_without_a_ci_run() -> None:
    # The merge-method job reads the commits of its own push only, so a push
    # whose run is filtered out or cancelled is never read.
    data = yaml.safe_load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))
    push = data[True]["push"]  # PyYAML reads the key `on` as a boolean

    assert set(push) == {"branches"}
    assert "main" in push["branches"]
    assert data["concurrency"] == {
        "group": (
            "${{ github.workflow }}-${{ github.event_name == 'pull_request'"
            " && github.ref || github.sha }}"
        ),
        "cancel-in-progress": "${{ github.event_name == 'pull_request' }}",
    }


@pytest.mark.medium
def test_every_required_check_names_the_github_actions_app() -> None:
    checks = [
        (path.name, check)
        for path in sorted(RULESETS.glob("*.json"))
        for rule in json.loads(path.read_text(encoding="utf-8"))["rules"]
        if rule["type"] == "required_status_checks"
        for check in rule["parameters"]["required_status_checks"]
    ]

    # An entry without `integration_id` names no source for its check, and
    # anyone with write access can post a status under any name
    # (`docs/design/reference/github-rulesets.md`).  Both required checks are
    # jobs of workflows here, so the app is GitHub Actions for each.
    assert checks
    assert [
        (name, check["context"])
        for name, check in checks
        if check.get("integration_id") != GITHUB_ACTIONS_APP_ID
    ] == []


@pytest.mark.medium
def test_the_repository_offers_every_merge_method_a_ruleset_allows() -> None:
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    allowed = {
        method
        for path in _branch_rulesets()
        for rule in json.loads(path.read_text(encoding="utf-8"))["rules"]
        if rule["type"] == "pull_request"
        for method in rule["parameters"]["allowed_merge_methods"]
    }

    # A method the repository has switched off is not offered on a branch
    # whose ruleset allows it (`docs/design/reference/github-rulesets.md`,
    # "Merge methods").
    assert allowed
    assert {
        method: settings.get(SETTING_OF_METHOD[method]) for method in sorted(allowed)
    } == dict.fromkeys(sorted(allowed), True)


@pytest.mark.medium
def test_a_squash_commit_takes_the_title_and_body_of_its_pull_request() -> None:
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))

    # The changelog is built from the subjects on `main`, and a `Closes #N`
    # line reaches `main` in the squash commit's message.
    assert settings["squash_merge_commit_title"] == "PR_TITLE"
    assert settings["squash_merge_commit_message"] == "PR_BODY"


@pytest.mark.medium
def test_a_merge_commit_takes_the_title_and_body_of_its_pull_request() -> None:
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))

    # The changelog reads the subject of a merge commit on `main` as it reads
    # any other: `feat(okf)!: 024 okf-evidence (#2392)` is an entry of 7.0.0.
    assert settings["merge_commit_title"] == "PR_TITLE"
    assert settings["merge_commit_message"] == "PR_BODY"


@pytest.mark.medium
def test_auto_merge_is_on() -> None:
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))

    # Renovate merges its patch and minor updates through auto-merge
    # (`renovate.json`, `automerge`).
    assert settings["allow_auto_merge"] is True


@pytest.mark.medium
def test_bootstrap_applies_the_merge_settings_from_their_file() -> None:
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    data = yaml.safe_load((WORKFLOWS / "bootstrap.yml").read_text(encoding="utf-8"))
    runs = [
        step.get("run", "") for job in data["jobs"].values() for step in job["steps"]
    ]
    file = SETTINGS.relative_to(REPO_ROOT).as_posix()

    assert file in _triggers("bootstrap.yml")["push"]["paths"]
    assert [
        run for run in runs if f"--input {file}" in run and '-X PATCH "repos/' in run
    ] != []
    # A setting given on a command line as well would be reset by one step
    # and set by another, and a check against the file would not see it.
    assert [key for key in settings for run in runs if key in run] == []
