# Contribute

These pages are for whoever changes the project, including the agent working on a contributor's behalf. The rules for issues and pull requests, and where a fix belongs, are in `CONTRIBUTING.md`; `AGENTS.md` carries the conventions and the gates every pull request passes; the skills under `.agents/skills/` carry the task procedures. `SECURITY.md` says how to report a vulnerability privately, and the [security model](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/security-model/index.md) is the page such a report argues against.

## Local development

The pull-request gate, the same commands CI runs:

```
uv sync --all-extras --all-groups                    # dev and docs tooling
uv run pre-commit install                            # hooks, once per clone
uv run pytest -n logical -x -q                       # tests, parallel
uv run ruff check --fix . && uv run ruff format .    # lint and format
uv run mypy src/ tests/                              # type-check
```

On a pull request, CI runs the tests on Python 3.11 and 3.14 in parallel, leaving out the large tests: the Docker PostgreSQL and browser tests (`uv run pytest -n logical -m "not quarantine and not large"` reproduces that selection). A release pull request runs the PostgreSQL tests, and so does the 3.14 run of a pull request that changes the PostgreSQL store; every run after merge does too. The browser tests (the configuration generator on the built docs site and the served vault app) run in the separate `Browser tests` job, part of `CI Success`: after merge, and on a pull request that is a release or changes what they cover (`BROWSER_PATHS` in `scripts/test_selection.py`). To run them locally, install Chromium with `uv run playwright install chromium`, build the site with `uv run mkdocs build`, then run `uv run pytest -m browser`. A push to `main`, `release/**` or `integration/**`, a manual dispatch and a weekly scheduled run test on 3.11 through 3.14 in parallel, so a failure that only 3.12 or 3.13 shows appears after merge and is fixed forward. The weekly `Python next` workflow runs the tests on 3.15 (Actions tab, or dispatch it by hand). When a scheduled run of a workflow fails on `main`, or a `Property tests` run after a merge to `main` fails, the `Scheduled failure` workflow opens an issue labelled `ci` for that workflow and adds a comment for each further failure. The next successful run closes the issue. 3.14 also collects branch coverage and enforces the 80% total and patch coverage thresholds. To reproduce that run: `uv run --python 3.14 pytest -n logical --cov --cov-report=xml --durations=20`. The source files of a subsystem listed in `tests/migrated_subsystems.toml` are the exception: their patch coverage counts small tests only, from a second run, `uv run --python 3.14 pytest -n logical -m "small and not quarantine" --cov --cov-report=xml:coverage-small.xml --cov-fail-under=0`, which CI makes when a pull request changes one of those files. `-n logical` runs one [pytest-xdist](https://pytest-xdist.readthedocs.io/en/stable/distribution.html) worker per logical CPU, and pytest-cov combines the workers' coverage into one report.

A full run leaves about 380,000 files in pytest's temporary directory, and pytest keeps the last three runs. Where `/tmp` is a `tmpfs` that caps its file count, two runs at once can reach the cap and fail with `OSError: [Errno 28] No space left on device`. Give a concurrent run its own directory with `--basetemp=/tmp/<name>` and delete it afterwards.

### Moving a clone

`uv sync` writes `.venv/bin/*` scripts with absolute shebangs. After moving the repository, `uv run pytest` fails with `ModuleNotFoundError: No module named 'fastmcp'`. Recreate the environment:

```
rm -rf .venv
uv sync --all-extras --all-groups
```

## GitHub secrets

The workflows read two required repository secrets and one optional token. Configure them under **Settings → Secrets and variables → Actions**, or with `gh secret set`:

| Secret                    | Used by                                                                                       | How to generate                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| ------------------------- | --------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `RELEASE_TOKEN`           | `release-prepare.yml`, `release.yml`, `renovate.yml`, `bootstrap.yml`, `protection-check.yml` | A fine-grained personal access token from <https://github.com/settings/personal-access-tokens/new> with `contents: write`, `pull_requests: write` and `administration: write` (bootstrap applies the repository rulesets, the merge settings, the security settings and the About block; the weekly protection check reads the first two back). It must belong to a repository admin: the `main`, release-branch and tag rulesets grant bypass to the admin role, and the tag and GitHub release that knope creates after a release pull request merges rely on it. Scoped to this repository. |
| `SONAR_TOKEN`             | `ci.yml`                                                                                      | <https://sonarcloud.io>: after importing the repository, open **Administration → Analysis Method**. Turn Automatic Analysis off first, because SonarQube Cloud refuses a CI scan while it is on; choosing GitHub Actions then shows the token. Until the secret exists, CI skips the scan.                                                                                                                                                                                                                                                                                                     |
| `CLAUDE_CODE_OAUTH_TOKEN` | `claude.yml`, `claude-code-review.yml`                                                        | Optional. Run `claude setup-token` locally; configure it only for `@claude` and the automatic review. Only an `@claude` mention written by the repository owner starts a run; on a pull request from a contributor that run reads and comments only. The automatic review runs once, when the owner opens a pull request ready or marks it ready; without the secret it leaves a notice on the pull request and passes.                                                                                                                                                                        |

```
gh secret set RELEASE_TOKEN
gh secret set SONAR_TOKEN
# Optional: enables @claude and the automatic review.
gh secret set CLAUDE_CODE_OAUTH_TOKEN
```

`GITHUB_TOKEN` is provided by GitHub; nothing to configure. Dependency updates come from Renovate (`renovate.yml`), which reuses `RELEASE_TOKEN`, maintains `uv.lock` and merges patch and minor bumps once `CI Success` is green. `bootstrap.yml` applies the merge settings in `.github/repository-settings.json`, auto-merge among them, and the rulesets under `.github/rulesets/`. It also turns on private vulnerability reporting and Dependabot alerts, and it fills the repository's About block from `pyproject.toml` on the first push; [repository protection](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/contribute/repository-protection/index.md) has the per-branch posture. Renovate also updates GitHub Actions, keeping each pinned to a commit SHA. It opens `hatchling` build-backend bumps as pull requests that never merge on their own: the Lint job checks that the pinned PyPI publisher accepts the new metadata version, and `packaging/mcpb/pyproject.toml.in` takes the same bump by hand.

## The other pages here

- [Documentation structure](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/contribute/docs-structure/index.md): where documentation goes and who owns it.
- [Release process](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/contribute/release-process/index.md): how a release is cut and what it publishes.
- [Repository protection](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/contribute/repository-protection/index.md): rulesets, required checks and bypass.
- [Integration branches](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/contribute/integration-branches/index.md): which work runs on one, and how it reaches `main`.
- [The states of work](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/contribute/work-states/index.md): how to recognise each state of work, and when an issue is ready to build.
