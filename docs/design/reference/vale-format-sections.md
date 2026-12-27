---
type: Reference
title: Which styles Vale applies to a file
description: How Vale matches the sections of .vale.ini against a file, which section's BasedOnStyles wins when several match, and what an empty BasedOnStyles does.
subject_version: "Vale 3.14.2 (the version pinned in CI and pre-commit) and Vale 3.33.1; Vale's documentation as read on 2026-12-27"
valid_for: "Vale 3.x"
generated:
  by: process:researching-references
  at: 2026-12-27T08:58:40+00:00
stale_after: 2027-06-27T00:00:00+00:00
verified:
  - by: process:researching-references
    at: 2026-12-27T09:16:16+00:00
status: stable
sources:
  - id: vale-ini
    title: ".vale.ini (Vale documentation, topics)"
    resource: https://docs.vale.sh/topics/.vale.ini
    accessed: 2026-12-27
  - id: vale-basedonstyles
    title: "BasedOnStyles (Vale documentation, configuration keys)"
    resource: https://docs.vale.sh/keys/basedonstyles
    accessed: 2026-12-27
  - id: vale-ignoredpaths
    title: "IgnoredPaths (Vale documentation, configuration keys)"
    resource: https://docs.vale.sh/keys/ignoredpaths
    accessed: 2026-12-27
---

# Which styles Vale applies to a file

This page records how Vale decides which styles run on a file, as far as the sections of `.vale.ini` depend on it. It was written for #3006: the one section `[*.md]` put the docs styles on every Markdown file, the agent skills included, in any run outside pre-commit and CI.

## Scope

- Covers: how a section header is matched against a file, which `BasedOnStyles` a file gets when several sections match, what an empty `BasedOnStyles` does, and the `IgnoredPaths` key as far as it would replace such a section.
- Does not cover: conditional sections, rule-level settings, or the `--glob` option of a run, which pre-commit and CI use to leave out the internal docs.
- Depended on by: `.vale.ini` (the sections `[*.md]` and `[**/{.agents,.claude}/skills/**]`).

## Claims

### Matching a section

- "A section header is a glob matched against a file's path as Vale was given it." [source: vale-ini] ("Sections")
- A header without a leading `**/` therefore matches a file named by a relative path and misses the same file named by an absolute path. [observed: 2026-12-27, a section `[.agents/skills/**]` with an empty `BasedOnStyles`, Vale 3.14.2 and 3.33.1; `vale .agents/skills/releasing/SKILL.md` reported no alert and `vale "$PWD/.agents/skills/releasing/SKILL.md"` reported the alerts of `[*.md]`]
- `[**/{.agents,.claude}/skills/**]` matches a skill file by its relative path, by its absolute path, and through the symlink under `.claude/skills/`. [observed: 2026-12-27, the three paths of `releasing/SKILL.md`, each with Vale 3.14.2 and with 3.33.1, no alert]
- It does not match when Vale runs from inside the skill directory, because the path given then holds no `skills/` segment. [observed: 2026-12-27, `cd .agents/skills/releasing && vale --output=line SKILL.md | wc -l` gave 89 with Vale 3.14.2 and 125 with 3.33.1, the counts of `[*.md]`; from `docs/`, `vale ../.agents/skills/releasing/SKILL.md` gave none]

### Several sections for one file

- "Sections are read in the order written, and a file that matches more than one takes all of them." [source: vale-ini] ("Sections")
- "When several sections match a file, the last one written takes it: its `BasedOnStyles` replaces the others rather than adding to them." [source: vale-basedonstyles] ("More than one section") [pins: tests/test_vale_config.py::test_no_style_applies_to_an_agent_skill]

### An empty `BasedOnStyles`

- "An empty `BasedOnStyles` clears everything a file inherited from earlier sections, the rule settings as well as the styles." The page marks this "Requires Vale v3.22.0 or later", and adds: "`NONE` is the spelled-out form of an empty value, and requires Vale v3.24.0 or later." [source: vale-basedonstyles] ("Starting over")
- "A file left with no rule to run isn't read at all." [source: vale-basedonstyles] ("Starting over")
- Vale 3.14.2, which is older than both, also reports no alert for a file whose last matching section holds `BasedOnStyles =` with nothing after it, and `vale ls-config` exits 0 on that configuration. [observed: 2026-12-27, with the binary pre-commit builds from tag `v3.14.2`] [pins: tests/test_vale_config.py::test_no_style_applies_to_an_agent_skill]
- Under Vale 3.14.2 the empty value drops the styles alone. A rule that an earlier matching section switches on by name still runs; under Vale 3.33.1 it does not, as the documentation says. [observed: 2026-12-27, a scratch project with `write-good.Weasel = YES` in `[*.md]` and the empty skills section last; a skill file with two weasel words gave 2 alerts with Vale 3.14.2 and none with 3.33.1] In this project's `[*.md]` the one rule-level setting is `Vale.Terms = NO`, which switches a rule off.
- With the skills section last, the files outside it keep their alerts: `CONTRIBUTING.md` 10 and 13, `AGENTS.md` 61 and 62, `REVIEW.md` 13 and 15, under Vale 3.14.2 and 3.33.1, the same counts as without the section. Under Vale 3.14.2, `docs/` (without `docs/design`, `docs/decisions` and `docs/superpowers`) and `README.md` report none. [observed: 2026-12-27, `vale --output=line <file> | wc -l`]

### `IgnoredPaths`

- "`IgnoredPaths` lists globs for files and directories Vale never lints. It requires Vale v3.29.0 or later." [source: vale-ignoredpaths]
- The key is "Relative to the file that sets it, and wins over every section." [source: vale-ini] ("Core settings")
- With `IgnoredPaths = .agents/skills/**`, Vale 3.33.1 reports no alert for a skill file given by a relative or an absolute path. Vale 3.14.2 reads the same configuration without an error (`vale ls-config` exits 0) and lints the file as if the key were absent. [observed: 2026-12-27, the scratch project above]

## Where this project departs from the subject

Nowhere. The skills section stands in for `IgnoredPaths` until the pinned Vale knows that key (#1573).

## Not covered

- A list of patterns in one header (`[a, b]`). The one header here uses brace alternation.
