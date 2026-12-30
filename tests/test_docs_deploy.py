"""Which documentation a deploy publishes, and when ``latest`` moves (#3196).

``scripts/deploy_docs.sh`` and the redeploy step of
``release-notes-publish.yml`` run here against a real ``gh-pages`` branch in a
local remote.  A stand-in for ``uv`` records the ``mike`` commands and the
commit they would build.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
DEPLOY = REPO_ROOT / "scripts" / "deploy_docs.sh"
NOTES_PUBLISH = REPO_ROOT / ".github" / "workflows" / "release-notes-publish.yml"

# Drops `run --no-sync --no-build`, records the rest with the checked-out tag,
# and takes its outcome from the next line of the file `outcomes`: `fail`, or
# success when the line says otherwise or the file is used up.
_UV = """#!/usr/bin/env bash
shift 3
echo "$(git describe --tags --exact-match 2>/dev/null) $*" >> "$SITE_LOG"
outcome="$(head -n 1 "$SITE_OUTCOMES")"
sed -i.bak 1d "$SITE_OUTCOMES"
if [ "$outcome" = fail ]; then
  [ -z "${SITE_ON_FAILURE:-}" ] || bash -c "$SITE_ON_FAILURE"
  exit 1
fi
"""


class Site:
    """A clone whose remote serves ``gh-pages``, and the deploys made from it."""

    def __init__(self, root: Path) -> None:
        self.work = root / "work"
        self._remote = root / "remote.git"
        self._log = root / "log"
        self._outcomes = root / "outcomes"
        self._outcomes.touch()
        self._log.touch()
        bin_dir = root / "bin"
        bin_dir.mkdir()
        uv = bin_dir / "uv"
        uv.write_text(_UV, encoding="utf-8")
        uv.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "SITE_LOG": str(self._log),
            "SITE_OUTCOMES": str(self._outcomes),
        }
        self._run("git", "init", "-q", "--bare", "-b", "main", str(self._remote))
        self._run("git", "clone", "-q", str(self._remote), str(self.work))
        self.git("switch", "-q", "-c", "main")
        (self.work / "docs" / "releases").mkdir(parents=True)

    def _run(self, *args: str, cwd: Path | None = None) -> str:
        return subprocess.run(
            args, cwd=cwd, env=self.env, check=True, capture_output=True, text=True
        ).stdout.strip()

    def git(self, *args: str) -> str:
        return self._run("git", *args, cwd=self.work)

    def tag(self, version: str) -> None:
        """Commit a notes page for ``version``'s series and tag the commit."""
        page = self.work / "docs" / "releases" / f"{version.rpartition('.')[0]}.md"
        page.write_text(f"{version}\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-q", "-m", version)
        self.git("tag", f"v{version}")

    def show(self, versions: dict[str, str], latest: str | None) -> None:
        """Make the published site hold ``versions`` (series to title)."""
        manifest = [
            {"version": v, "title": t, "aliases": ["latest"] if v == latest else []}
            for v, t in versions.items()
        ]
        self.publish(json.dumps(manifest))

    def publish(self, manifest: str) -> None:
        """Push ``manifest`` as the site's ``versions.json``."""
        blob = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            cwd=self.work,
            env=self.env,
            input=manifest,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        tree = subprocess.run(
            ["git", "mktree"],
            cwd=self.work,
            env=self.env,
            input=f"100644 blob {blob}\tversions.json\n",
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        commit = self.git("commit-tree", tree, "-m", "site")
        self.git("push", "-q", "-f", "origin", f"{commit}:refs/heads/gh-pages")

    def outcomes(self, *outcomes: str, then: str = "") -> None:
        """Set the next commands' outcomes; each ``fail`` also runs ``then``."""
        self._outcomes.write_text("\n".join([*outcomes, ""]), encoding="utf-8")
        self.env["SITE_ON_FAILURE"] = then

    def run(self, *command: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            command,
            cwd=self.work,
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def deploy(self, version: str) -> subprocess.CompletedProcess[str]:
        return self.run("bash", str(DEPLOY), version)

    @property
    def commands(self) -> list[str]:
        """The ``mike`` commands so far, each after the tag it ran on."""
        return self._log.read_text(encoding="utf-8").splitlines()


@pytest.fixture
def site(tmp_path: Path) -> Site:
    """An empty site and a clone with one release, v8.0.0."""
    site = Site(tmp_path)
    site.tag("8.0.0")
    return site


def _as_default(version: str, tag: str = "v8.0.0") -> list[str]:
    minor = version.rpartition(".")[0]
    return [
        f"{tag} mike deploy --push --update-aliases --title {version} {minor} latest",
        f"{tag} mike set-default --push latest",
    ]


@pytest.mark.medium
def test_the_first_release_becomes_the_default(site: Site) -> None:
    result = site.deploy("8.0.0")
    assert result.returncode == 0, result.stderr
    assert site.commands == _as_default("8.0.0")


@pytest.mark.medium
@pytest.mark.parametrize("version", ["8.0.0", "8.0.1", "8.1.0", "8.10.0", "10.0.0"])
def test_a_release_that_is_not_older_becomes_the_default(
    site: Site, version: str
) -> None:
    """The version the site already shows counts: a deploy may be repeated."""
    site.show({"unstable": "unstable (abc)", "8.0": "8.0.0", "7.1": "7.1.0"}, "8.0")
    assert site.deploy(version).returncode == 0
    assert site.commands == _as_default(version)


@pytest.mark.medium
def test_a_backport_leaves_the_default_alone(site: Site) -> None:
    site.show({"8.0": "8.0.0", "7.1": "7.1.0"}, "8.0")
    assert site.deploy("7.1.1").returncode == 0
    assert site.commands == ["v8.0.0 mike deploy --push --title 7.1.1 7.1"]


@pytest.mark.medium
def test_a_release_finished_late_does_not_replace_a_newer_patch(site: Site) -> None:
    """8.0.9 failed, 8.0.10 shipped, then 8.0.9 was finished by a re-run."""
    site.show({"8.0": "8.0.10"}, "8.0")
    result = site.deploy("8.0.9")
    assert result.returncode == 0
    assert "already shows 8.0.10" in result.stdout
    assert site.commands == []


@pytest.mark.medium
def test_a_refused_push_is_judged_again_on_the_site_as_it_is_now(site: Site) -> None:
    """Between two attempts another release deployed a newer series."""
    site.show({"8.1": "8.1.0"}, "8.1")
    newer = site.git("ls-remote", "origin", "refs/heads/gh-pages").split()[0]
    site.show({"7.1": "7.1.0"}, "7.1")
    site.outcomes("fail", then=f"git push -q -f origin {newer}:refs/heads/gh-pages")
    assert site.deploy("8.0.0").returncode == 0
    assert site.commands == [
        _as_default("8.0.0")[0],
        "v8.0.0 mike deploy --push --title 8.0.0 8.0",
    ]


@pytest.mark.medium
def test_three_failed_attempts_fail_the_job(site: Site) -> None:
    site.outcomes(*["fail"] * 9)
    result = site.deploy("8.0.0")
    assert result.returncode == 1
    assert "::error::" in result.stderr
    assert site.commands == _as_default("8.0.0")[:1] * 3


@pytest.mark.medium
def test_a_default_that_did_not_move_is_tried_again(site: Site) -> None:
    site.outcomes("ok", "fail")
    assert site.deploy("8.0.0").returncode == 0
    assert site.commands == _as_default("8.0.0") * 2


@pytest.mark.medium
def test_an_unreadable_site_is_not_taken_for_an_empty_one(site: Site) -> None:
    """An empty site gives ``latest`` to any release, a backport too."""
    site.publish("not json")
    assert site.deploy("7.1.1").returncode == 1
    assert site.commands == []


@pytest.mark.medium
@pytest.mark.parametrize("version", ["8.1.0-rc.1", "v8.1.0", "8.1"])
def test_only_a_stable_version_is_deployed(site: Site, version: str) -> None:
    result = site.deploy(version)
    assert result.returncode == 1
    assert "not a stable version" in result.stderr
    assert site.commands == []


def _refresh(site: Site, *pages: str) -> subprocess.CompletedProcess[str]:
    """Run the notes workflow's redeploy step for the changed ``pages``."""
    jobs = yaml.safe_load(NOTES_PUBLISH.read_text(encoding="utf-8"))["jobs"]
    (script,) = (
        step["run"] for step in jobs["publish"]["steps"] if step.get("id") == "redeploy"
    )
    listing = "".join(f"docs/releases/{page}.md\n" for page in pages)
    (site.work / "changed-pages.txt").write_text(listing, encoding="utf-8")
    return site.run("bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script)


@pytest.mark.medium
def test_a_notes_edit_keeps_the_release_the_site_shows(site: Site) -> None:
    """8.0.1 is tagged but was never published; an edit must not reveal it."""
    site.tag("8.0.1")
    site.show({"8.0": "8.0.0"}, "8.0")
    result = _refresh(site, "8.0")
    assert result.returncode == 0, result.stderr
    assert site.commands == ["v8.0.0 mike deploy --push --title 8.0.0 8.0"]
    assert site.git("status", "--porcelain", "--untracked-files=no") == ""


@pytest.mark.medium
def test_a_notes_edit_before_the_first_deploy_publishes_nothing(site: Site) -> None:
    site.tag("8.1.0")
    site.show({"8.0": "8.0.0"}, "8.0")
    result = _refresh(site, "8.1", "8.0")
    assert result.returncode == 0, result.stderr
    assert "::warning::the site has no documentation for 8.1 yet" in result.stdout
    assert site.commands == ["v8.0.0 mike deploy --push --title 8.0.0 8.0"]


@pytest.mark.medium
def test_a_notes_edit_fails_after_three_refused_pushes(site: Site) -> None:
    site.show({"8.0": "8.0.0"}, "8.0")
    site.outcomes(*["fail"] * 9)
    result = _refresh(site, "8.0")
    assert result.returncode == 1
    assert len(site.commands) == 3
