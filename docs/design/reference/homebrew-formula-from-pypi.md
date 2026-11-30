---
type: Reference
title: Homebrew formula from a PyPI sdist in a project tap
kind: reference
description: Tap naming and layout, installing and upgrading from a non-official tap, tap trust, PyPI's predictable sdist URL, and how a pip-in-a-venv formula departs from homebrew-core's Python rules.
subject_version: "Homebrew docs and brew main as read 2026-11-30 (Homebrew 7.0.18 observed); PyPI predictable URLs"
valid_for: "Homebrew 7.x; PyPI files.pythonhosted.org"
generated:
  by: process:researching-references
  at: 2026-11-30T21:00:00+00:00
stale_after: 2027-05-30T21:00:00+00:00
status: draft
sources:
  - id: brew-tap
    title: How to Create and Maintain a Tap
    resource: https://docs.brew.sh/How-to-Create-and-Maintain-a-Tap
    accessed: 2026-11-30
  - id: brew-tap-trust
    title: Tap Trust
    resource: https://docs.brew.sh/Tap-Trust
    accessed: 2026-11-30
  - id: brew-python
    title: Language-Specific Formulae, Python
    resource: https://docs.brew.sh/Language-Specific-Formulae
    accessed: 2026-11-30
  - id: brew-installer
    title: Homebrew/brew Library/Homebrew/formula_installer.rb (main)
    resource: https://github.com/Homebrew/brew/blob/main/Library/Homebrew/formula_installer.rb
    accessed: 2026-11-30
  - id: brew-api
    title: formulae.brew.sh JSON API, python@3.14 and python@3.15
    resource: https://formulae.brew.sh/api/formula/python@3.14.json
    accessed: 2026-11-30
  - id: pypi-urls
    title: PyPI docs, Integration guide, Predictable URLs
    resource: https://docs.pypi.org/api/
    accessed: 2026-11-30
  - id: sdist-format
    title: Source distribution format
    resource: https://packaging.python.org/en/latest/specifications/source-distribution-format/
    accessed: 2026-11-30
  - id: wheel-format
    title: Binary distribution format, Escaping and Unicode
    resource: https://packaging.python.org/en/latest/specifications/binary-distribution-format/
    accessed: 2026-11-30
  - id: issue-2660
    title: "markdown-vault-mcp #2660: install the CLI with Homebrew from a project tap"
    resource: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2660
    accessed: 2026-11-30
---

# Homebrew formula from a PyPI sdist in a project tap

How Homebrew finds, trusts, installs and upgrades a formula kept in a
project's own tap, and how PyPI serves the source archive that formula
points at. The formula is installed from `pvliesdonk/homebrew-tap`, rendered
from `packaging/homebrew/markdown-vault-mcp.rb.in` by
`scripts/render_homebrew_formula.py` in the Release workflow's
`publish-homebrew` job.

## Scope

- Covers: tap repository naming and the formula folder, the fully qualified
  install command, tap trust, upgrades, PyPI's predictable sdist URL and sdist
  file name, the Python formula rules homebrew-core applies and where this
  formula departs from them, and the "built, but you may encounter issues"
  message.
- Does not cover: submitting to homebrew-core, bottles (prebuilt binaries),
  casks, or Linuxbrew.
- Depended on by: `packaging/homebrew/markdown-vault-mcp.rb.in`,
  `scripts/render_homebrew_formula.py`, `.github/workflows/release.yml`
  (`publish-homebrew`), and the release section of
  [the design document](../design.md).

## Claims

### Tap layout and install command

- A tap hosted on GitHub should be a repository whose name starts with
  `homebrew-`, so the short `brew tap user/repository` form works; the guide's
  own example pushes a tap named `homebrew-tap`. [source: brew-tap]
- Homebrew looks for formulae in `Formula/`, then `HomebrewFormula/`, then
  the repository root, uses the first that exists and ignores the others;
  `Formula/` is the preferred place. [source: brew-tap]
  [pins: tests/test_release_flow_contract.py::test_homebrew_publish_gates_and_target]
- `brew install user/repository/formula` adds the tap automatically before
  installing, so the user needs no separate `brew tap`. [source: brew-tap]
- Homebrew updates a tap on every `brew update`, and `brew upgrade` upgrades
  an outdated formula from a tap the same way as a core formula.
  [source: brew-tap]

### Tap trust

- Since Homebrew 6.0.0, non-official taps need explicit trust by default,
  because loading a tap can run its Ruby code with the user's privileges.
  [source: brew-tap-trust]
- Installing a fully qualified name (`user/repository/formula`) trusts that
  one formula and nothing else in the tap, without a prompt. Installing by the
  short name needs `brew trust --formula user/repository/formula` first.
  [source: brew-tap-trust] [source: brew-tap]
- `brew trust --tap user/repository` trusts the whole tap; `brew untrust`
  revokes either form. The `HOMEBREW_REQUIRE_TAP_TRUST` and
  `HOMEBREW_NO_REQUIRE_TAP_TRUST` variables are deprecated.
  [source: brew-tap-trust]
- Whether `brew upgrade` upgrades a formula trusted through a fully qualified
  install without further trust. [unverified] The Tap Trust page does not
  mention upgrades; a `brew upgrade` after a new formula lands in the tap
  would settle it.

### Python formulae

- homebrew-core requires every Python dependency not provided by another
  formula to be declared as a `resource`, with its version and SHA-256 in the
  formula, and its pip helper installs with dependency resolution disabled.
  [source: brew-python]
- The standard layout is `virtualenv_install_with_resources`: a virtual
  environment under `libexec`, every resource installed into it, and the new
  commands linked into `bin`. [source: brew-python]
- homebrew-core's Python applications depend on its current versioned Python
  formula. On 2026-11-30 that is `python@3.15` (3.15.2, aliased `python3`),
  and `python@3.14` (3.14.10) is still published. [source: brew-python]
  [source: brew-api]
- This project's formula departs from both rules on purpose: it creates the
  venv itself with `python3.14` and lets pip resolve `markdown-vault-mcp[all]`
  from PyPI at install time, as the `.deb`/`.rpm` and `.mcpb` channels do. So
  two installs of one release can get different dependency versions, and the
  formula would not pass homebrew-core review. It stays on 3.14 until #2661.
  [source: issue-2660]
- With that formula, `brew install` of 7.1.0 finished in 32 seconds, the keg
  was 328 MB, and `brew test` passed. [observed: reporter of #2660 on an Apple
  M3 with Homebrew 7.0.18, from a local tap] [source: issue-2660]

### The "formula built, but you may encounter issues" message

- Homebrew prints "The formula built, but you may encounter issues using it
  or linking other formulae against it." after "Failed to fix install
  linkage", when any exception is raised while repairing the keg's dynamic
  linkage (`fix_dynamic_linkage`). [source: brew-installer]
- The #2660 install of 7.1.0 printed this message, and the CLI still ran.
  [source: issue-2660]
- Its cause for this formula. [unverified] A likely candidate is a native
  library inside a pip-installed wheel (such as `onnxruntime`) whose
  install names Homebrew cannot rewrite; `brew install --verbose` (or
  `--debug`) when the tap is seeded would show the exception.

### PyPI sdist URL and file name

- PyPI's predictable source URL is
  `https://files.pythonhosted.org/packages/source/{name[0]}/{name}/{filename}`,
  a redirect to the file's canonical hashed path, offered where querying the
  JSON API is impractical. [source: pypi-urls]
  [pins: tests/test_render_homebrew_formula.py::test_render_stable_formula]
- For 7.1.0,
  `packages/source/m/markdown-vault-mcp/markdown_vault_mcp-7.1.0.tar.gz`
  answers 302 to the hashed path named in #2660, which answers 200, and the
  JSON API lists that sdist with SHA-256 `65df7534…33c8a7`, the value in the
  reporter's formula. [observed: `curl -sSIL` on the URL and
  `GET https://pypi.org/pypi/markdown-vault-mcp/7.1.0/json`, 2026-11-30]
- An sdist file is named `{name}-{version}.tar.gz`, with the name normalized
  as for wheels: runs of `-`, `_` and `.` become `_`, lowercase. So the
  project `markdown-vault-mcp` ships `markdown_vault_mcp-X.Y.Z.tar.gz`.
  [source: sdist-format] [source: wheel-format]
  [pins: tests/test_render_homebrew_formula.py::test_reject_invalid_release]
