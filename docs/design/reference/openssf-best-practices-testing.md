---
type: Reference
title: OpenSSF Best Practices badge criteria on tests, CI and warnings
description: What the OpenSSF Best Practices badge (passing, silver and gold) requires of a project's automated tests, test policy, continuous integration, coverage, warnings and dynamic analysis, read from the criteria's source files.
subject_version: "best-practices-badge criteria.yml at 880f1cb (2026-06-25) and config/locales/en.yml at 5ea0f48 (2026-09-13)"
valid_for: "OpenSSF Best Practices badge criteria as published 2026-12"
generated:
  by: process:researching-references
  at: 2026-12-10T14:44:52+00:00
stale_after: 2027-06-10T00:00:00+00:00
verified:
  - by: process:researching-references
    at: 2026-12-10T14:44:52+00:00
status: stable
sources:
  - id: ossf-criteria-yml
    title: 'ossf/best-practices-badge, criteria/criteria.yml (levels, MUST/SHOULD/SUGGESTED, N/A rules), commit 880f1cb'
    resource: https://github.com/ossf/best-practices-badge/blob/880f1cb943a815f4418980391360d47e707321fa/criteria/criteria.yml
    accessed: 2026-12-10
  - id: ossf-criteria-en
    title: 'ossf/best-practices-badge, config/locales/en.yml (criterion text and details), commit 5ea0f48'
    resource: https://github.com/ossf/best-practices-badge/blob/5ea0f484ea2e4d56a8149c490b4d109d18e85f28/config/locales/en.yml
    accessed: 2026-12-10
  - id: ossf-criteria-site
    title: 'OpenSSF Best Practices, "Criteria" pages for passing, silver and gold'
    resource: https://www.bestpractices.dev/en/criteria
    accessed: 2026-12-10
---

# OpenSSF Best Practices badge criteria on tests, CI and warnings

The OpenSSF Best Practices badge (formerly the CII badge) is a self-certified
checklist at three levels: passing, silver and gold. This page records the
criteria that concern automated tests, the test policy, continuous
integration, coverage, warnings and dynamic analysis, quoted from the badge
project's own source files: `criteria.yml` holds each criterion's level and
category, and `en.yml` holds its text. The published criteria pages render
the same text.

## Scope

- Covers: the criteria named `test*`, `tests_*`, `automated_integration_testing`,
  `regression_tests_added50`, `warnings*`, `dynamic_analysis`,
  `dynamic_analysis_enable_assertions`, `installation_development_quick` and
  `coding_standards*`.
- Does not cover: the badge's licence, documentation, security, governance,
  release and review criteria, or how the self-assessment form is filled in.
- Depended on by: the testing section of `docs/design/design.md` and the
  contribution instructions in `CONTRIBUTING.md`, which state the test policy.

## Claims

### Levels and categories

- Each criterion belongs to one level: `0` (passing), `1` (silver) or `2`
  (gold), and is MUST, SHOULD or SUGGESTED. Some criteria allow "N/A" with or
  without a required justification. [source: ossf-criteria-yml]
- A higher level can restate a passing criterion with a stronger category:
  `tests_documented_added` and `warnings_strict` are SUGGESTED at passing
  and MUST at silver; `test_invocation` is SHOULD at passing and MUST at
  gold; `test_continuous_integration` is SUGGESTED at passing and MUST at
  gold; `dynamic_analysis` is SUGGESTED at passing and MUST at gold.
  [source: ossf-criteria-yml] [source: ossf-criteria-en]

### Passing

- `test` (MUST): "The project MUST use at least one automated test suite
  that is publicly released as FLOSS". It "MUST clearly show or document how
  to run the test suite(s) (e.g., via a continuous integration (CI) script or
  via documentation in files such as BUILD.md, README.md, or
  CONTRIBUTING.md)." [source: ossf-criteria-en]
- `test_invocation` (SHOULD): "A test suite SHOULD be invocable in a standard
  way for that language." [source: ossf-criteria-en]
- `test_most` (SUGGESTED): "the test suite cover most (or ideally all) the
  code branches, input fields, and functionality." [source: ossf-criteria-en]
- `test_continuous_integration` (SUGGESTED): "continuous integration (where
  new or changed code is frequently integrated into a central code repository
  and automated tests are run on the result)." [source: ossf-criteria-en]
- `test_policy` (MUST): "a general policy (formal or not) that as major new
  functionality is added to the software produced by the project, tests of
  that functionality should be added to an automated test suite." The
  details accept a policy kept "even by word of mouth". [source: ossf-criteria-en]
- `tests_are_added` (MUST): "evidence that the test_policy for adding tests
  has been adhered to in the most recent major changes". The details say
  "Perfection is not required". [source: ossf-criteria-en]
- `tests_documented_added` (SUGGESTED): the test policy is "documented in the
  instructions for change proposals." [source: ossf-criteria-en]
- `warnings` (MUST): "enable one or more compiler warning flags, a "safe"
  language mode, or use a separate "linter" tool", where a FLOSS tool
  exists. `warnings_fixed` (MUST): "The project MUST address warnings"; the
  details allow "typically less than 1 warning per 100 lines or less than 10
  warnings". [source: ossf-criteria-en]
- `warnings_strict` (SUGGESTED): "be maximally strict with warnings ...
  where practical." [source: ossf-criteria-en]
- `dynamic_analysis` (SUGGESTED): "at least one dynamic analysis tool be
  applied to any proposed major production release of the software before its
  release." The details accept a tool that "needs to vary the inputs in some
  way to look for various kinds of problems or be an automated test suite
  with at least 80% branch coverage", and name fuzzing tools as examples.
  [source: ossf-criteria-en]
- `dynamic_analysis_enable_assertions` (SUGGESTED): "a configuration for at
  least some dynamic analysis (such as testing or fuzzing) which enables many
  assertions." [source: ossf-criteria-en]

### Silver

- `tests_documented_added` (MUST): "The project MUST include, in its
  documented instructions for change proposals, the policy that tests are to
  be added for major new functionality." [source: ossf-criteria-en]
- `test_policy_mandated` (MUST): "a formal written policy that as major new
  functionality is added, tests for the new functionality MUST be added to an
  automated test suite." [source: ossf-criteria-en]
- `regression_tests_added50` (MUST): "add regression tests to an automated
  test suite for at least 50% of the bugs fixed within the last six months."
  [source: ossf-criteria-en]
- `automated_integration_testing` (MUST): "An automated test suite MUST be
  applied on each check-in to a shared repository for at least one branch.
  This test suite MUST produce a report on test success or failure."
  [source: ossf-criteria-en]
- `test_statement_coverage80` (MUST): "at least 80% statement coverage if
  there is at least one FLOSS tool that can measure this criterion". The
  details: "meeting this criterion is not a guarantee that the test suite is
  thorough, instead, failing to meet this criterion is a strong indicator of
  a poor test suite." [source: ossf-criteria-en]
- `warnings_strict` (MUST): "Projects MUST be maximally strict with warnings
  in the software produced by the project, where practical." [source: ossf-criteria-en]
- `installation_development_quick` (MUST): "a way for potential developers
  to quickly install all the project results and support environment
  necessary to make changes, including the tests and test environment",
  "performed with a commonly-used convention." [source: ossf-criteria-en]
- `coding_standards` (MUST) and `coding_standards_enforced` (MUST): identify
  the style guides for the primary languages, require contributions to comply,
  and "automatically enforce" them where a FLOSS tool exists; exceptions "MUST
  be rare and documented in the code at their locations". [source: ossf-criteria-en]

### Gold

- `test_invocation` (MUST): "A test suite MUST be invocable in a standard way
  for that language." [source: ossf-criteria-en]
- `test_continuous_integration` (MUST): the details say that "In most cases
  this means that each developer who works full-time on the project
  integrates at least daily." [source: ossf-criteria-en]
- `test_statement_coverage90` (MUST): "at least 90% statement coverage".
  `test_branch_coverage80` (MUST): "at least 80% branch coverage". Both
  apply "if there is at least one FLOSS tool that can measure this criterion".
  [source: ossf-criteria-en]
- `dynamic_analysis` (MUST): "apply at least one dynamic analysis tool to any
  proposed major production release ... before its release."
  [source: ossf-criteria-en]
- `dynamic_analysis_enable_assertions` (SHOULD): "include many run-time
  assertions in the software it produces and check those assertions during
  dynamic analysis." [source: ossf-criteria-en]

### What the criteria measure

- The coverage criteria ask for "FLOSS automated test suite(s) that
  provide" a given coverage, measured over the suites as a whole. None of them restricts the measure to one kind of
  test or to changed lines. [source: ossf-criteria-en]
- The test-policy criteria concern "major new functionality". They say
  nothing about the size or level of the tests added. [source: ossf-criteria-en]

## Where this project departs from the subject

Not assessed: this page records the criteria only. The project's test policy
is in `docs/design/design.md` § Testing Strategy.

## Not covered

- How a self-assessment is filed on bestpractices.dev, and whether this project
  holds a badge: no badge link was found in `README.md` or `docs/` on
  2026-12-10.
- The badge's newer "baseline" criteria (`baseline_criteria.yml` in the same
  repository) were not read.
