---
type: Reference
title: CI pipeline design practice
description: What published continuous-integration practice and studies say about staging a pipeline, the commit stage and feedback time, presubmit versus postsubmit testing, test selection, version matrices, broken builds and flaky tests, with observed examples from five Python projects.
subject_version: "Fowler CI (2024), Continuous Delivery, DORA capabilities and SWE at Google as of 2026-12; Memon 2017, Machalica 2019, Hilton 2017"
valid_for: "Published CI practice, 2006–2026"
generated:
  by: process:researching-references
  at: 2026-12-09T15:47:00+00:00
stale_after: 2027-12-09T00:00:00+00:00
verified:
  - by: process:researching-references
    at: 2026-12-09T16:05:17+00:00
status: stable
sources:
  - id: fowler-ci
    title: 'Martin Fowler, "Continuous Integration" (revised 18 January 2024)'
    resource: https://martinfowler.com/articles/continuousIntegration.html
    accessed: 2026-12-09
  - id: fowler-nondet
    title: 'Martin Fowler, "Eradicating Non-Determinism in Tests" (14 April 2011)'
    resource: https://martinfowler.com/articles/nonDeterminism.html
    accessed: 2026-12-09
  - id: cd-patterns
    title: 'Jez Humble, continuousdelivery.com, "Patterns" (The Deployment Pipeline)'
    resource: https://continuousdelivery.com/implementing/patterns/
    accessed: 2026-12-09
  - id: cd-ci
    title: 'Jez Humble, continuousdelivery.com, "Continuous Integration"'
    resource: https://continuousdelivery.com/foundations/continuous-integration/
    accessed: 2026-12-09
  - id: dora-ci
    title: 'DORA, "Capabilities: Continuous integration"'
    resource: https://dora.dev/capabilities/continuous-integration/
    accessed: 2026-12-09
  - id: dora-tbd
    title: 'DORA, "Capabilities: Trunk-based development"'
    resource: https://dora.dev/capabilities/trunk-based-development/
    accessed: 2026-12-09
  - id: dora-test
    title: 'DORA, "Capabilities: Test automation"'
    resource: https://dora.dev/capabilities/test-automation/
    accessed: 2026-12-09
  - id: swe-23
    title: 'Software Engineering at Google, ch. 23 "Continuous Integration" (Rachel Tannenbaum)'
    resource: https://abseil.io/resources/swe-book/html/ch23.html
    accessed: 2026-12-09
  - id: swe-11
    title: 'Software Engineering at Google, ch. 11 "Testing Overview" (Adam Bender)'
    resource: https://abseil.io/resources/swe-book/html/ch11.html
    accessed: 2026-12-09
  - id: google-flaky
    title: 'John Micco, "Flaky Tests at Google and How We Mitigate Them", Google Testing Blog, 27 May 2016'
    resource: https://testing.googleblog.com/2016/05/flaky-tests-at-google-and-how-we.html
    accessed: 2026-12-09
  - id: memon-tap
    title: 'Memon et al., "Taming Google-Scale Continuous Testing", ICSE-SEIP 2017'
    resource: https://research.google.com/pubs/archive/45861.pdf
    accessed: 2026-12-09
  - id: meta-pts
    title: 'Machalica et al., "Predictive Test Selection", ICSE-SEIP 2019 (arXiv 1810.05286v2)'
    resource: https://arxiv.org/abs/1810.05286
    accessed: 2026-12-09
  - id: hilton-2017
    title: 'Hilton et al., "Trade-offs in Continuous Integration: Assurance, Security, and Flexibility", ESEC/FSE 2017'
    resource: https://dliu04.github.io/epiclab.github.io/publications/esecfse17-hilton.pdf
    accessed: 2026-12-09
  - id: gh-mq
    title: 'GitHub Docs, "Managing a merge queue"'
    resource: https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue
    accessed: 2026-12-09
  - id: pypa-removal
    title: 'packaging.python.org commit 6fb157d9, "chore: remove obsolete orphan pages" (2026-10-29)'
    resource: https://github.com/python/packaging.python.org/commit/6fb157d902b67a0c5d859ae66131c43418547e00
    accessed: 2026-12-09
  - id: pypa-dropping
    title: 'Python Packaging User Guide, "Dropping support for older Python versions"'
    resource: https://packaging.python.org/en/latest/guides/dropping-older-python-versions/
    accessed: 2026-12-09
  - id: devguide-versions
    title: 'Python devguide, "Status of Python versions"'
    resource: https://devguide.python.org/versions/
    accessed: 2026-12-09
  - id: spec-0
    title: 'Scientific Python, "SPEC 0 — Minimum Supported Dependencies"'
    resource: https://scientific-python.org/specs/spec-0000/
    accessed: 2026-12-09
  - id: ex-pip
    title: 'pypa/pip .github/workflows/ci.yml at 0d0a297457c2 '
    resource: https://github.com/pypa/pip/blob/0d0a297457c2/.github/workflows/ci.yml
    accessed: 2026-12-09
  - id: ex-hypothesis
    title: 'HypothesisWorks/hypothesis .github/workflows/main.yml and fuzz.yml at e7d91f161bb9 '
    resource: https://github.com/HypothesisWorks/hypothesis/tree/e7d91f161bb9/.github/workflows
    accessed: 2026-12-09
  - id: ex-numpy
    title: 'numpy/numpy .github/workflows/linux.yml at 560d551bcd56 '
    resource: https://github.com/numpy/numpy/tree/560d551bcd56/.github/workflows
    accessed: 2026-12-09
  - id: ex-attrs
    title: 'python-attrs/attrs .github/workflows/ci.yml at 024bf0140284 '
    resource: https://github.com/python-attrs/attrs/blob/024bf0140284/.github/workflows/ci.yml
    accessed: 2026-12-09
  - id: ex-pytest
    title: 'pytest-dev/pytest .github/workflows/test.yml at fbd7387aa9d5 '
    resource: https://github.com/pytest-dev/pytest/blob/fbd7387aa9d5/.github/workflows/test.yml
    accessed: 2026-12-09
---

# CI pipeline design practice

This reference records published continuous-integration practice: pipeline
stages and feedback time, what runs before and after a merge, test
selection, Python version support, broken builds and flaky tests. It ends
with five Python projects' pipelines as observed examples at pinned
commits, which are snapshots, not guidance.

## Scope

- Covers: the commit stage and later stages; feedback time; presubmit,
  postsubmit and land-time stages; culprit finding and broken builds; test
  selection; Python version support; flaky tests; observed pipelines of
  pip, Hypothesis, NumPy, attrs and pytest.
- Does not cover: GitHub Actions mechanics (see
  [github-actions-ci-mechanics.md](github-actions-ci-mechanics.md));
  branch up-to-date requirements, merge-queue availability and workflow
  branch filters (see
  [github-integration-branches.md](github-integration-branches.md)); test
  design and kinds of test.
- Depended on by: No module depends on it; it records established practice
  as the basis for this project's test and CI guidance.

## Claims

### Pipeline staging: the commit stage and later stages

- Fowler's deployment pipeline ("build pipeline or staged build") runs
  builds in sequence; a mainline commit triggers the first, "what I call the
  commit build." (Keep the Build Fast)
  [source: fowler-ci]
- Fowler's commit build runs localized unit tests "with slow services
  replaced by Test Doubles", "keeping within the ten minute guideline."
  (Keep the Build Fast) [source: fowler-ci]
- Fowler's second-stage build hits a real database and more end-to-end
  behaviour: "This suite might take a couple of hours to run." (Keep the
  Build Fast) [source: fowler-ci]
- A failing secondary build "may not have the same 'stop everything'
  quality", but is still fixed rapidly.
  (Keep the Build Fast) [source: fowler-ci]
- A slow secondary build "may not run after every commit. In that case it
  runs as often as it can, picking the last good build from the commit
  stage." (Keep the Build Fast) [source: fowler-ci]
- As far as possible "any later-stage failure leads to new tests in the
  commit build that would have caught the bug". (Keep the Build Fast)
  [source: fowler-ci]
- Humble's commit stage builds packages and runs unit tests and static
  code analysis, "optimized so that it takes only a few minutes to run."
  (The Deployment Pipeline) [source: cd-patterns]
- "If this initial commit stage fails, the problem must be fixed
  immediately—nobody should check in more work on a broken commit stage."
  (The Deployment Pipeline) [source: cd-patterns]
- "Every passing commit stage triggers the next step in the pipeline, which
  might consist of a more comprehensive set of automated tests." (The
  Deployment Pipeline) [source: cd-patterns]
- Humble's "Only build packages once" ensures the thing deployed "is the
  same thing we've tested throughout the deployment pipeline". (The Deployment Pipeline) [source: cd-patterns]
- "A set of automated tests is run both before and after the merge to
  validate that no regressions are introduced." [source: cd-ci]
- DORA lists as a CI pitfall tests that take more than "a few minutes" and
  names as one remedy to "split out longer-running tests into a separate
  build using the deployment pipeline pattern." (Common pitfalls)
  [source: dora-ci]
- With a deployment pipeline, developers have most work "validated in a
  matter of minutes, instead of days or weeks".
  [source: dora-test]

### Feedback time and the ten-minute build

- "For most projects, however, the XP guideline of a ten minute build is
  perfectly within reason." (Keep the Build Fast) [source: fowler-ci]
- Fowler advises teams to "take action as soon as we start going slower than
  the ten minute rule." (Introducing Continuous Integration)
  [source: fowler-ci]
- "Each commit should trigger a series of automated tests that provide
  feedback in a few minutes." (How to implement CI) [source: dora-ci]
- Tests "should not take more than a few minutes to run, with an upper limit
  of about 10 minutes according to DORA's research." (Common pitfalls)
  [source: dora-ci]
- "Developers should be able to get feedback from automated tests in less
  than ten minutes both on local workstations and from the continuous
  integration system." (How to implement automated testing)
  [source: dora-test]
- Unit tests should run "in a few minutes or less"; otherwise "developers
  will not want to run them frequently." [source: cd-ci]
- Meta: at diff time, "Ideally results of test suite should be delivered in
  no more than ten minutes." (§II-B, Diff-time) [source: meta-pts]
- Asked for the maximum acceptable CI build time, the most common answer in
  Hilton et al.'s Broad Survey "was also 10 minutes". (§4.1 Barriers, B2
  "Overly long build times", Figure 1) [source: hilton-2017]
- Hilton et al. conclude that "developers find it important to keep build
  times under 10 minutes." (§5.2 Implications) [source: hilton-2017]
- Pivotal developers in Hilton et al.'s Focused Survey reported builds that
  typically take "greater than 60 minutes", against a "5-10 minutes" average
  in the Broad Survey. (§5.3) [source: hilton-2017]
- At Google, with presubmit plus post-submit TAP, "the average wait time to
  submit a change is around 11 minutes, often run in the background."
  (CI at Google, TAP sidebar, Presubmit optimization) [source: swe-23]
- The wait for a change triggering 1,000 tests rather than 100 "can be
  tens of minutes on a busy day", which pushes engineers toward smaller
  changes. (TAP sidebar, Resource constraints) [source: swe-23]
- A TAP milestone "is typically cut every 45 minutes during peak development
  time", and Google "observed unacceptably large delays of up to 9 hours."
  (§I) [source: memon-tap]

### Presubmit, postsubmit and land-time stages

- Each Google team defines a presubmit: a fast subset, "often a project's
  unit tests", run before submission, "usually before it is sent for code
  review". (Presubmit optimization)
  [source: swe-23]
- "Empirically, a change that passes the presubmit has a very high
  likelihood (95%+) of passing the rest of the tests". (Presubmit
  optimization) [source: swe-23]
- After submission Google uses TAP "to asynchronously run all potentially
  affected tests, including larger and slower tests." (Presubmit
  optimization) [source: swe-23]
- Presubmit runs "only fast, reliable ones"; what it omits is caught
  post-submit at the cost of "some number of rollbacks." (Presubmit versus
  post-submit) [source: swe-23]
- On post-submit "you can accept longer times and some instability, as long
  as you have proper mechanisms to deal with it." (Presubmit versus
  post-submit) [source: swe-23]
- Google typically limits presubmit tests "to just those for the project
  where the change is happening" and does not "run unreliable tests on
  presubmit". (Presubmit versus post-submit) [source: swe-23]
- In the Takeout case study, end-to-end tests moved from "after nightly
  deploy" to "post-submit within two hours", which "cut the 'culprit set' by
  12 times." (CI Case Study: Google Takeout) [source: swe-23]
- Meta has four stages: optional pre-submit, diff-time tests on a master
  known to pass, land-time tests that act "as a gatekeeper", and
  stabilization "Once every few hours".
  (§II-B) [source: meta-pts]
- Changes landed in parallel can "pass when tested individually, even though
  they would cause test failures when rebased on top of each other."
  (§II-B, Land-time) [source: meta-pts]

### Batching, culprit finding and keeping mainline green

- TAP sees "more than one a second" changes, so it batches them, which
  "can obscure which change in the batch caused a test to break." (Culprit
  finding) [source: swe-23]
- TAP "automatically splits a failing batch up into individual changes and
  reruns the tests against each change in isolation"; developers also get
  tools to "binary search through a batch of changes". (Culprit finding)
  [source: swe-23]
- A stabilization batch can contain "a diff introducing a breakage and a
  following diff fixing the bug", and on failure "it is usually not
  immediately clear which of the diffs was a culprit". (§II-B,
  Stabilization) [source: meta-pts]
- Google has a cultural norm "that strongly discourages committing any new
  work on top of known failing tests." (Presubmit optimization)
  [source: swe-23]
- Each Google team's Build Cop chooses between a rollback ("the preferred
  solution") and a fix forward ("a riskier proposition"). (TAP sidebar)
  [source: swe-23]
- "TAP has recently been upgraded to automatically roll back changes when it
  has high confidence that they are the culprit." (Failure management)
  [source: swe-23]
- "Usually the best way to fix the build is to revert the latest commit from
  the mainline, taking the system back to the last-known good build." (Fix
  Broken Builds Immediately) [source: fowler-ci]
- "If the build can't be fixed in a few minutes, the change that caused the
  build to break should be identified and reverted." (Common pitfalls)
  [source: dora-ci]
- Humble's test of whether a team does CI includes "When the build is
  broken, is it typically fixed within 10 minutes?" (FAQ) [source: cd-ci]
- Fowler describes "Pending Head (also called Pre-tested, Delayed, or Gated
  Commit.)": commits wait on another branch and are "only migrated to the
  mainline after a green build." (Fix Broken Builds Immediately)
  [source: fowler-ci]
- Of pending head Fowler adds that "an effective team should rarely see a
  red mainline". (Fix Broken Builds Immediately) [source: fowler-ci]

### Test selection and test impact analysis

- TAP finds affected test targets from "reverse dependencies on changed
  source files" using "a reverse dependency graph"; milestones reached "as
  large as 4.2 million tests". (§I; §IV, Modeling Distance)
  [source: memon-tap]
- Of 5.5 million affected tests, "only 63K ever failed", and only 1.23% of
  executions found a breakage or a fix. (§I) [source: memon-tap]
- Targets "more than a distance of 10 (in terms of number of dependency
  edges) from the changed code hardly ever break." (§I) [source: memon-tap]
- The baseline selection at Meta is "to choose tests that transitively
  depend on modified code according to build dependencies". (§I)
  [source: meta-pts]
- Meta's predictive selection catches "over 95% of individual test failures"
  and, in the §I key results, "over 99.9% of faulty code changes".
  (Abstract; §I) [source: meta-pts]
- It "selects fewer than a third of the tests that would be selected on the
  basis of build dependencies" and halves the infrastructure cost of
  change-based testing. (§I) [source: meta-pts]
- Its limit: "approximate test selection is not conservative, in a sense
  that it has missed a portion of failing tests". (§III-A, Fig. 2 caption) [source: meta-pts]
- The model is retrained weekly and checked against a correctness
  criterion; on violation "the responsible team member is notified to
  investigate regression." (§IV-D Deployment Process) [source: meta-pts]
- The safety net behind selection is the stabilization stage, "a form of
  testing all diffs submitted in the past few hours in a batch"; diff- and
  land-time stages "cannot maintain the quality of the released product on
  their own". (§II-B; §III-A) [source: meta-pts]
- Google notes presubmit tests "can be restricted to certain scopes, or
  selected based on a model that predicts their likelihood of detecting a
  failure." (Why presubmit isn't enough) [source: swe-23]

### Which Python versions a library tests

- The Python Packaging User Guide's "Supporting multiple Python versions"
  guide was removed on 2026-10-29 among "four obsolete orphan guides"; its
  old URL returns 404. No other current PyPA page saying which versions to
  test was found, an absence that one source cannot prove.
  [source: pypa-removal]
- PyPA's guide on dropping versions covers "the Requires-Python
  attribute", not CI test selection.
  [source: pypa-dropping]
- On 2026-12-09 the devguide lists 3.14 and 3.15 as bugfix and 3.11 to 3.13
  as security releases; 3.10 reached end of life on 2026-10-01 and main is
  3.16. [source: devguide-versions]
- SPEC 0 (Scientific Python, not PyPA) recommends: "Support for Python
  versions be dropped 3 years after their initial release." (Description)
  [source: spec-0]

### Flaky tests: quarantine, reruns and ownership

- Non-deterministic tests "are useless" and "a virulent infection that can
  completely ruin your entire test suite." [source: fowler-nondet]
- "Place any non-deterministic test in a quarantined area. (But fix
  quarantined tests quickly.)" (Quarantine) [source: fowler-nondet]
- Quarantine limits can be numeric ("only allow 8 tests in quarantine") or
  temporal ("no longer than a week"). (Quarantine) [source: fowler-nondet]
- Google saw "a continual rate of about 1.5% of all test runs reporting a
  'flaky' result." [source: google-flaky]
- "About 84% of the transitions we observe from pass to fail involve a flaky
  test" (post-submit). [source: google-flaky]
- "Almost 16% of our tests have some level of flakiness associated with
  them." [source: google-flaky]
- Google's mitigations include automatic re-runs and a flaky marker that
  reports a failure "only if it fails 3 times in a row"; the marker
  "encourages developers to ignore flakiness in their own tests" and delays
  a real failure of a 15-minute test to 45 minutes. [source: google-flaky]
- Google's tool automatically quarantines highly flaky tests and files a
  bug, which "could easily mask a real race condition or some other bug".
  [source: google-flaky]
- Reruns are "trading CPU cycles for engineering time", but "rerunning a
  test is only delaying the need to address the root cause of flakiness."
  (Case Study: Flaky Tests Are Expensive) [source: swe-11]
- "As you approach 1% flakiness, the tests begin to lose value. At Google,
  our flaky rate hovers around 0.15%." (Case Study: Flaky Tests Are
  Expensive) [source: swe-11]
- Google runs a statistical "flake classification" at Google-wide level "so
  engineers don't need to figure this out for themselves". (Accessible and
  actionable feedback) [source: swe-23]
- "In particular, don't tolerate flaky tests." (Common pitfalls)
  [source: dora-test]
- When another group owns test automation, "the build pipeline stays broken
  until the responsible team fixes the tests." (Common pitfalls)
  [source: dora-test]
- Meta holds that "it is a responsibility of the continuous integration
  system to operate well in presence of flakiness"; to evaluate test
  selection it identifies flaky failures by retrying, and treats the result
  as a lower bound because retries "may not address all forms of
  flakiness". (§V) [source: meta-pts]
- Pivotal developers (Focused Survey, N=42) reported similar weekly counts
  of flaky and true failures, but at ">10 fails a week, there were twice as
  many flaky failures as true failures." (§5.3, Figure 6) [source: hilton-2017]

### Observed project examples

Workflow files read at the pinned commits on 2026-12-09: examples, not
guidance.

- Observed example, pip @ 0d0a297457c2: the `tests-unix` matrix (3.10 to
  3.15 plus 3.14t on ubuntu-latest and macos-latest, plus the oldest patch
  release of 3.10 to 3.14 on ubuntu-24.04 "to catch backport regressions")
  runs on push to main and release tags, a weekly Monday cron and manual
  dispatch, and on pull requests only when a job-level `dorny/paths-filter`
  step reports changed code or test files. [source: ex-pip]
- Observed example, pip @ 0d0a297457c2: `tests-unix` and `tests-windows` set
  `fail-fast: true`. [source: ex-pip]
- Observed example, pytest @ fbd7387aa9d5: one matrix of named
  OS × Python × extras jobs (py310 to py315, pypy3) with `fail-fast: false`
  and `timeout-minutes: 45`, testing the sdist a `package` job built;
  triggered by push and `pull_request`, with no schedule.
  [source: ex-pytest]
- Observed example, attrs @ 024bf0140284: the Python matrix comes from the
  built package's trove classifiers via
  `hynek/build-and-inspect-python-package`; triggers are `merge_group`, push
  to main, `pull_request` and manual dispatch; the tests run against the
  built wheel after `rm -rf src`, an instance of "only build packages once".
  [source: ex-attrs]
- Observed example, Hypothesis @ e7d91f161bb9: a fast `basic` stage (8 tasks
  on Python 3.14) runs first; the `req`, `nonreq` and `cross` jobs, covering
  3.11 to 3.15t, PyPy, dependency versions and Windows/macOS, declare
  `needs: [basic]`. A separate fuzzing workflow runs on a six-hourly cron
  ("Run every six hours, for six hours each time") or manual dispatch,
  never on pull requests. [source: ex-hypothesis]
- Observed example, NumPy @ 560d551bcd56: `linux.yml` runs a two-version
  `smoke_test` (3.13, 3.14t) first and every other job declares
  `needs: [smoke_test]`; six jobs (`debug`, `benchmark`, `sdist`,
  `array_api_tests`, `ml_dtypes_compat`, `custom_checks`) skip on push, and
  the `pull_request` trigger has a workflow-level `paths-ignore` for stubs,
  Markdown and reStructuredText. [source: ex-numpy]
- Observed example: pip, pytest, attrs and Hypothesis end with an
  `if: always()` job running `re-actors/alls-green` over its `needs`; pip
  and pytest comment that it "is only used for the branch protection". [source: ex-pip] [source: ex-pytest] [source: ex-attrs]
  [source: ex-hypothesis]
- Observed example: pip passes `allowed-skips` so jobs its path filter
  skipped count as passing; Hypothesis's `check-required` leaves `nonreq`
  out of its `needs`.
  [source: ex-pip] [source: ex-hypothesis]
- Observed example: all five set `cancel-in-progress: true`. Hypothesis
  and NumPy key the group on `github.head_ref || github.run_id`, so non-PR
  runs are never cancelled; attrs and pytest key pushes by ref, so a newer
  push to main cancels a running main build; pip keys on the pull-request
  number or SHA. [source: ex-pip] [source: ex-attrs]
  [source: ex-pytest] [source: ex-hypothesis] [source: ex-numpy]

## Disagreements between sources

- Commit-stage target: Fowler and DORA say about ten minutes
  [source: fowler-ci] [source: dora-ci]; Humble says "a few minutes"
  [source: cd-patterns] [source: cd-ci]; Google reports an 11-minute
  average submit wait [source: swe-23].
- Broken-build remedy: Fowler, DORA and Google prefer revert or rollback
  [source: fowler-ci] [source: dora-ci] [source: swe-23]. Fowler also allows
  a direct fix "if the cause of the problem is immediately obvious", while
  Google calls fixing forward "a riskier proposition".
- Gating before merge: Fowler presents pending head as optional
  [source: fowler-ci]; Google gates on presubmit only and accepts rollbacks
  [source: swe-23]; Meta gates at land time [source: meta-pts]; GitHub's
  merge queue tests each change on "the latest version of the target
  branch" plus the queue ahead of it [source: gh-mq].
- Flaky tests: Fowler says quarantine, then fix or "throw a
  non-deterministic test away" [source: fowler-nondet]; Google reruns and
  auto-quarantines, noting each can mask real bugs [source: google-flaky];
  DORA says not to tolerate them [source: dora-test]; a merge-queue setting
  "can be useful if you have intermittent test failures" [source: gh-mq].
- Review: Fowler calls pre-integration review "problematic for Continuous
  Integration" [source: fowler-ci]; Humble accepts GitHub flow "provided
  branches don't live longer than a day or so" [source: cd-ci].
- Humble states trunk-based development is not appropriate for open-source
  projects whose contributors work on forks (FAQ) [source: cd-ci]; DORA's
  trunk-based page makes no such exception [source: dora-tbd].

## Where this project departs from the subject

Not assessed: this page records practice only.

## Not covered

- No primary Fowler statement on automatic retries was found.
- PyPA has no current primary guidance on which Python versions a library
  should test in CI; SPEC 0 is from Scientific Python, not PyPA.
- DORA's "upper limit of about 10 minutes" cites a PDF that was not
  fetched. [unverified: the underlying survey method and data; reading
  DORA's linked research PDF would settle it]
- Google's figures date from 2016 (blog) and 2020 (book); none newer were
  fetched.
- No study was fetched that measures behaviour against actual build
  duration rather than survey opinion.
- Not researched, with the primary source to read: combining coverage
  across a matrix, as Hypothesis and attrs do (coverage.py, "Combining data
  files"); free-threaded 3.14t/3.15t as a matrix axis, as pip, NumPy and
  Hypothesis do (Python docs, "Python support for free threading"); testing
  the built artefact rather than the source tree, as attrs and pytest do
  (`hynek/build-and-inspect-python-package` README).
