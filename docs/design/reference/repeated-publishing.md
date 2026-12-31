---
type: Reference
title: Publishing the same release a second time
description: What PyPI, twine, the PyPI publish action, the MCP Registry, GitHub releases, workflow artifacts and knope do when a release job runs again for a version that is partly published.
subject_version: "gh-action-pypi-publish 1.14.3, twine 7.0.0, knope 0.23.0, mcp-publisher 1.7.6; PyPI and GitHub as of 2026-12-30"
valid_for: "the versions pinned in release.yml and knope 0.23; PyPI and GitHub as read 2026-12"
generated:
  by: process:researching-references
  at: 2026-12-30T18:02:37+00:00
verified:
  - by: process:researching-references
    at: 2026-12-30T18:03:10+00:00
stale_after: 2027-06-30T00:00:00+00:00
status: stable
sources:
  - id: warehouse
    title: PyPI (warehouse), forklift/legacy.py, at commit 7dc15104
    resource: https://github.com/pypi/warehouse/blob/7dc151045aed016c70239bed93aee5b565e17406/warehouse/forklift/legacy.py
    accessed: 2026-12-30
  - id: warehouse-tests
    title: PyPI (warehouse), tests/unit/forklift/test_legacy.py, at commit 7dc15104
    resource: https://github.com/pypi/warehouse/blob/7dc151045aed016c70239bed93aee5b565e17406/tests/unit/forklift/test_legacy.py
    accessed: 2026-12-30
  - id: twine
    title: twine 7.0.0, commands/upload.py and repository.py
    resource: https://github.com/pypa/twine/tree/7.0.0/twine
    accessed: 2026-12-30
  - id: publish-action
    title: gh-action-pypi-publish 1.14.3, twine-upload.sh, requirements and README
    resource: https://github.com/pypa/gh-action-pypi-publish/tree/7245906fb61fa33a13554f9d5fb856fe61758086
    accessed: 2026-12-30
  - id: gh-rerun
    title: 'GitHub Docs, "Re-running workflows and jobs"'
    resource: https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs
    accessed: 2026-12-30
  - id: upload-artifact
    title: actions/upload-artifact README, at commit cf430e03
    resource: https://github.com/actions/upload-artifact/blob/cf430e030ddbb5b0abf93d22962f4752f3646cd9/README.md
    accessed: 2026-12-30
  - id: download-artifact
    title: actions/download-artifact, src/download-artifact.ts, at commit 9000827c
    resource: https://github.com/actions/download-artifact/blob/9000827ccba6bdab643e8b6fd33ac0654aef8333/src/download-artifact.ts
    accessed: 2026-12-30
  - id: mcp-registry
    title: MCP Registry 1.7.6, service/registry_service.go, database/database.go and commands/publish.go
    resource: https://github.com/modelcontextprotocol/registry/tree/v1.7.6
    accessed: 2026-12-30
  - id: knope
    title: knope 0.23.0, step/releases/mod.rs and integrations/git.rs
    resource: https://github.com/knope-dev/knope/tree/knope/v0.23.0/crates/knope/src
    accessed: 2026-12-30
  - id: gh-release-upload
    title: GitHub CLI manual, gh release upload
    resource: https://cli.github.com/manual/gh_release_upload
    accessed: 2026-12-30
---

# Publishing the same release a second time

A release whose publishing stopped halfway is finished by re-running its
failed jobs ([release north star](../release-north-star.md), "When publishing
stops halfway"). This page records what each place does when it gets a file or
a version it already has.

## Scope

- Covers: a repeated upload to PyPI, to the MCP Registry and to a GitHub
  release; what a re-run keeps; how an artifact is addressed; a repeated
  `knope tag-release`.
- Does not cover: a first upload, trusted publishing, container registries.
- Depended on by: `.github/workflows/release.yml`,
  `.github/workflows/build-release.yml` and
  `docs/contribute/release-process.md`, "When a release fails".

## Claims

### PyPI

- A file whose name, SHA-256 and BLAKE2 digest all match one that PyPI has is
  answered with HTTP 200, and nothing changes. [source: warehouse]
  [source: warehouse-tests]
- The same name with other contents is refused with HTTP 400, "File already
  exists". So is a name whose file was deleted. [source: warehouse]
- The check for an identical file runs before the one that refuses a closed
  release, and before attestations are read. [source: warehouse]
- `twine upload --skip-existing` goes by the file name. It skips a file when
  the project's JSON lists that name for the version, and also when the
  upload is refused with a 400 that says "already exist". It does not compare
  contents. [source: twine]
- The publish action passes `--skip-existing` only when its `skip-existing`
  input is set. [source: publish-action]
  [pins: tests/test_release_flow_contract.py::test_a_second_pypi_upload_refuses_other_contents]

- "[I]nvoking `pypi-publish` more than once in the same job is not considered
  supported." [source: publish-action]
  [pins: tests/test_release_flow_contract.py::test_each_distribution_has_its_pypi_job]

### A re-run on GitHub Actions

- A run, or its failed jobs, can be re-run "up to 30 days after its initial
  run". [source: gh-rerun]
- Re-running failed jobs also re-runs the jobs that depend on them. "Jobs that
  aren't included keep their outputs from the previous attempt, which the
  newly run jobs can use." [source: gh-rerun]
- An artifact that is overwritten gets "a new ID, the previous one will no
  longer exist". [source: upload-artifact]
- `download-artifact` fails when it finds none of the IDs it was given. When
  it finds only some of them, it warns. With an empty ID and no name it
  downloads every artifact of the run. [source: download-artifact]
  [pins: tests/test_release_flow_contract.py::test_every_built_file_is_published_and_no_other]

### The other places

- `gh release upload --clobber` deletes an asset of the same name and uploads
  the new one. "If the upload fails, the original assets will be lost", so a
  failed upload has to be run again. [source: gh-release-upload]
- The MCP Registry refuses a version it already has: "invalid version: cannot
  publish duplicate version". `mcp-publisher publish` then fails.
  [source: mcp-registry]
- `knope tag-release` does nothing and succeeds when the newest version tag
  reachable from the checked-out commit is the version in `pyproject.toml`.
  It sends no request to GitHub. [source: knope] [observed: knope 0.23.0 with
  this repository's `knope.toml` in sandbox repositories, with no network: a
  tagged stable, a tagged candidate and a tagged promotion exit 0; an untagged
  version tries to reach GitHub and fails]

## Where this project departs from the subject

Nowhere. `skip-existing` is left unset on purpose: PyPI's own answer already
passes over an identical file, and refuses one with other contents.

## Not covered

- PyPI's 200 for an identical file was read in its source and tests, not
  observed from this repository. The first re-run of `publish-pypi` after a
  partial upload will show it.
