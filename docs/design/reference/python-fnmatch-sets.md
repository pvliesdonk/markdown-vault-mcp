---
type: Reference
title: Bracket sets in Python's fnmatch
description: How fnmatch finds the end of a bracket set, when "]", "-" and "!" are members of it, and what an unclosed "[" and a backwards range mean
subject_version: "CPython 3.11 to 3.14, Lib/fnmatch.py on the 3.11 and 3.14 branches as of 2026-12-30"
valid_for: "Python 3.x; re-research on a Python minor release that changes Lib/fnmatch.py"
generated:
  by: process:researching-references
  at: 2026-12-30T08:24:38+01:00
stale_after: 2027-12-30T00:00:00Z
status: stable
sources:
  - id: docs
    title: Python 3.14 documentation, fnmatch
    resource: https://docs.python.org/3.14/library/fnmatch.html
    accessed: 2026-12-30
  - id: src314
    title: CPython 3.14 branch, Lib/fnmatch.py, _translate
    resource: https://github.com/python/cpython/blob/3.14/Lib/fnmatch.py
    accessed: 2026-12-30
  - id: src311
    title: CPython 3.11 branch, Lib/fnmatch.py, translate
    resource: https://github.com/python/cpython/blob/3.11/Lib/fnmatch.py
    accessed: 2026-12-30
---

# Bracket sets in Python's fnmatch

The path policy rewrites the operator's `MARKDOWN_VAULT_MCP_NO_ACCESS`
patterns so that a plain `fnmatch` matches them in any letter case. To do that
it must read a bracket set exactly as `fnmatch` does. A set read differently
can match nothing, and the paths it names are then served (#3180).

## Scope

- Covers: where a bracket set ends, which characters in it are literal, and
  what an unclosed `[` and a backwards range mean.
- Does not cover: `*`, `?`, `os.path.normcase`, or the `glob` module.
- Depended on by: `packages/markdown-vault-core/src/markdown_vault_core/_path_policy.py` (`any_case_glob`),
  `docs/design/design.md`, the path admission section.

## Claims

### What the documentation says

- `[seq]` "matches any character in seq" and `[!seq]` "matches any character
  not in seq". The page does not say how `]`, `-` or an unclosed `[` is read.
  [source: docs]

### Where a set ends

- A `]` directly after `[` or `[!` is a member, and the next `]` ends the set.
  [source: src311] [source: src314]
  [pins: tests/test_client_dot_paths.py::test_bracket_patterns_match_in_any_case]
- A `[` whose set never ends is a literal `[`. [source: src311]
  [source: src314]
  [pins: tests/test_client_dot_paths.py::test_bracket_patterns_match_in_any_case]

### What a set holds

- Only `!` negates a set. A `^` in first place is escaped, so it is a member.
  [source: src311] [source: src314]
  [pins: tests/test_path_policy.py::test_a_bracket_pattern_closes_what_fnmatch_matches_in_any_case]
- A `-` first or last in a set is a member. Between two characters it makes a
  range. In `[a-c-e]` the second `-` is a member, because `c` already ends a
  range.
  [source: src311] [source: src314]
  [pins: tests/test_path_policy.py::test_a_bracket_pattern_closes_what_fnmatch_matches_in_any_case]
- A range that runs backwards, such as `z-a`, is removed. A set left empty
  matches nothing, and a negated one matches any character.
  [source: src311] [source: src314]
- When the removal of a backwards range leaves a `!` in first place, that `!`
  negates the set: `[z-a!q]` matches `x` and does not match `q`.
  [observed: `fnmatch.fnmatchcase` on Python 3.11.17 and 3.14.8]

## Where this project departs from the subject

`any_case_glob` treats the `!` in `[z-a!q]` as a member. The rewritten pattern
can then answer differently from `fnmatch` for a set in which a backwards range
is followed by `!` and a range starting there, such as `[z-a!-z]`. No sensible
pattern has that shape, so the rewrite does not copy it.

## Not covered

- Python 3.15: not checked.
