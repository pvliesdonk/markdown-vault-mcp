---
type: Reference
title: Python property-based, coverage and mutation testing
description: What Hypothesis, coverage.py, pytest-cov, diff-cover, mutmut and Cosmic Ray document, and what Google's published coverage and mutation-testing studies report, about property-based tests, coverage measurement and gates, and mutation testing in Python.
subject_version: "Hypothesis 6.170.35; coverage.py 7.18.0; pytest-cov 7.1.0; diff-cover main-branch README (PyPI 12.0.0); mutmut 3.10.0; Cosmic Ray 8.9.0; Google studies 2018-2021 and Testing Blog 2020"
valid_for: "Hypothesis 6.x, coverage 7.x, pytest-cov 7.x, diff-cover 12.x, mutmut 3.x"
generated:
  by: process:researching-references
  at: 2026-12-09T15:47:00+00:00
stale_after: 2027-06-09T00:00:00+00:00
verified:
  - by: process:researching-references
    at: 2026-12-09T16:06:00+00:00
  - by: process:researching-references
    at: 2026-12-09T16:13:00+00:00
status: stable
sources:
  - id: hyp-settings
    title: "Hypothesis: Configuring test settings (tutorial)"
    resource: https://hypothesis.readthedocs.io/en/latest/tutorial/settings.html
    accessed: 2026-12-09
  - id: hyp-api
    title: "Hypothesis: API reference (settings, HealthCheck, database, reproduce_failure)"
    resource: https://hypothesis.readthedocs.io/en/latest/reference/api.html
    accessed: 2026-12-09
  - id: hyp-replay
    title: "Hypothesis: Replaying failed tests (tutorial)"
    resource: https://hypothesis.readthedocs.io/en/latest/tutorial/replaying-failures.html
    accessed: 2026-12-09
  - id: hyp-count
    title: "Hypothesis: How many times will Hypothesis run my test?"
    resource: https://hypothesis.readthedocs.io/en/latest/explanation/test-case-count.html
    accessed: 2026-12-09
  - id: hyp-domain
    title: "Hypothesis: Domain and distribution"
    resource: https://hypothesis.readthedocs.io/en/latest/explanation/domain.html
    accessed: 2026-12-09
  - id: hyp-flaky
    title: "Hypothesis: Flaky failures (tutorial)"
    resource: https://hypothesis.readthedocs.io/en/latest/tutorial/flaky.html
    accessed: 2026-12-09
  - id: hyp-hc
    title: "Hypothesis: Suppress a health check everywhere (how-to)"
    resource: https://hypothesis.readthedocs.io/en/latest/how-to/suppress-healthchecks.html
    accessed: 2026-12-09
  - id: hyp-stateful
    title: "Hypothesis: Stateful tests"
    resource: https://hypothesis.readthedocs.io/en/latest/stateful.html
    accessed: 2026-12-09
  - id: maciver-what
    title: "David R. MacIver, What is Property Based Testing? (2016-05-14)"
    resource: https://hypothesis.works/articles/what-is-property-based-testing/
    accessed: 2026-12-09
  - id: maciver-start
    title: "David R. MacIver, Getting started with Hypothesis (2016-04-15)"
    resource: https://hypothesis.works/articles/getting-started-with-hypothesis/
    accessed: 2026-12-09
  - id: maciver-encdec
    title: "David R. MacIver, The Encode/Decode invariant (2016-04-16)"
    resource: https://hypothesis.works/articles/encode-decode-invariant/
    accessed: 2026-12-09
  - id: maciver-oracle
    title: "David R. MacIver, Testing performance optimizations (2016-04-29)"
    resource: https://hypothesis.works/articles/testing-performance-optimizations/
    accessed: 2026-12-09
  - id: lange-incremental
    title: "Jonathan M. Lange, Evolving toward property-based testing with Hypothesis (2016-06-05)"
    resource: https://hypothesis.works/articles/incremental-property-based-testing/
    accessed: 2026-12-09
  - id: cov-index
    title: "coverage.py documentation home"
    resource: https://coverage.readthedocs.io/en/latest/
    accessed: 2026-12-09
  - id: cov-branch
    title: "coverage.py: Branch coverage measurement"
    resource: https://coverage.readthedocs.io/en/latest/branch.html
    accessed: 2026-12-09
  - id: cov-excl
    title: "coverage.py: Excluding code from coverage.py"
    resource: https://coverage.readthedocs.io/en/latest/excluding.html
    accessed: 2026-12-09
  - id: cov-config
    title: "coverage.py: Configuration reference"
    resource: https://coverage.readthedocs.io/en/latest/config.html
    accessed: 2026-12-09
  - id: pytestcov-config
    title: "pytest-cov: Configuration"
    resource: https://pytest-cov.readthedocs.io/en/latest/config.html
    accessed: 2026-12-09
  - id: pytestcov-xdist
    title: "pytest-cov: Distributed testing (xdist)"
    resource: https://pytest-cov.readthedocs.io/en/latest/xdist.html
    accessed: 2026-12-09
  - id: pytestcov-changelog
    title: "pytest-cov: Changelog"
    resource: https://pytest-cov.readthedocs.io/en/latest/changelog.html
    accessed: 2026-12-09
  - id: ned-flaws
    title: "Ned Batchelder (coverage.py author), Flaws in coverage measurement (2007-10-30)"
    resource: https://nedbatchelder.com/blog/200710/flaws_in_coverage_measurement.html
    accessed: 2026-12-09
  - id: gtb-coverage
    title: "Arguelles, Ivanković, Bender, Code Coverage Best Practices, Google Testing Blog (2020-08-07)"
    resource: https://testing.googleblog.com/2020/08/code-coverage-best-practices.html
    accessed: 2026-12-09
  - id: ivankovic2019
    title: "Ivanković, Petrović, Just, Fraser, Code Coverage at Google, ESEC/FSE 2019, doi:10.1145/3338906.3340459 (Google Research PDF)"
    resource: https://storage.googleapis.com/gweb-research2023-media/pubtools/5172.pdf
    accessed: 2026-12-09
  - id: swe-ch11
    title: "Winters, Manshreck, Wright (eds.), Software Engineering at Google, ch. 11 Testing Overview"
    resource: https://abseil.io/resources/swe-book/html/ch11.html
    accessed: 2026-12-09
  - id: diffcover
    title: "diff-cover README (main branch)"
    resource: https://github.com/Bachmann1234/diff_cover/blob/main/README.rst
    accessed: 2026-12-09
  - id: petrovic2018
    title: "Petrović, Ivanković, State of Mutation Testing at Google, ICSE-SEIP 2018, doi:10.1145/3183519.3183521"
    resource: https://research.google.com/pubs/archive/46584.pdf
    accessed: 2026-12-09
  - id: petrovic2021
    title: "Petrović, Ivanković, Fraser, Just, Practical Mutation Testing at Scale: A view from Google (arXiv:2102.11378v2, 2021)"
    resource: https://arxiv.org/abs/2102.11378
    accessed: 2026-12-09
  - id: mutmut
    title: "mutmut documentation"
    resource: https://mutmut.readthedocs.io/en/latest/
    accessed: 2026-12-09
  - id: cosmicray
    title: "Cosmic Ray documentation home"
    resource: https://cosmic-ray.readthedocs.io/en/latest/
    accessed: 2026-12-09
---

# Python property-based, coverage and mutation testing

This reference records what the Hypothesis, coverage.py, pytest-cov,
diff-cover, mutmut and Cosmic Ray documentation say, and what Google's
published coverage and mutation-testing studies report, about three ways of
judging whether tests are strong enough: generating inputs (property-based
and stateful testing), measuring which code the tests run (line, branch and
diff coverage), and checking whether the tests notice changed code (mutation
testing). It records practice, not this project's choices. Test layout,
fixtures, isolation and pytest plugins are in
[`pytest-test-design.md`](pytest-test-design.md).

## Scope

- Covers: Hypothesis example counts, profiles, the example database,
  `@example`, health checks, flakiness, strategy domains and stateful
  testing; what property-based testing is and where to start; coverage.py
  branch coverage, exclusions and `fail_under`; pytest-cov with pytest-xdist;
  diff coverage; what Google reports about coverage targets; mutation testing
  at Google and in mutmut and Cosmic Ray.
- Does not cover: fuzzing engines, HypoFuzz and alternative Hypothesis
  backends, coverage dynamic contexts, and the empirical literature on
  coverage and fault detection (see "Not covered").
- Depended on by: No module depends on it; it records established practice as
  the basis for this project's test and CI guidance.

## Claims

### Hypothesis: how many examples, and profiles

- "By default, Hypothesis will stop after generating 100 test cases."
  [source: hyp-settings] [source: hyp-api]
- Hypothesis can run fewer cases than `max_examples` (search space exhausted,
  or a bug found) or more (inputs rejected by `assume()` or `.filter()`, or
  too large); a test rejecting half its inputs runs "roughly 200 times".
  [source: hyp-count]
- The default suits a suite "regularly executed locally or on a CI server";
  for one-off runs "running tens of thousands of test cases is quite
  reasonable as Hypothesis may miss uncommon bugs with default settings".
  [source: hyp-api]
- There are two built-in profiles, `default` and `ci`; `ci` is active when
  the `CI` environment variable is set to any value, and some vendor CI
  variables are also detected (section "Built-in profiles"). [source: hyp-api]
- Relative to `default`, the `ci` profile sets `derandomize=True`,
  `deadline=None`, `database=None`, `print_blob=True` and suppresses
  `HealthCheck.too_slow`; in `default` the deadline is 200 ms.
  [source: hyp-api]
- Custom profiles are made with `settings.register_profile` and chosen with
  `settings.load_profile`, conventionally in `conftest.py`, from an
  environment variable or the `--hypothesis-profile` option. [source: hyp-settings]
- `derandomize=True` seeds generation from a hash of the test, so each run
  tests the same cases; the docs pair it with "running quick deterministic
  tests on every commit, and a longer non-deterministic nightly testing run."
  Its default is False, or True on CI. [source: hyp-api]

### Hypothesis: replaying failures

- Failing inputs are saved by default to a `DirectoryBasedExampleDatabase`
  under `.hypothesis/examples` and replayed first next time; the `ci` profile
  turns the database off. [source: hyp-api] [source: hyp-replay]
- "We therefore recommend against relying on the database for the correctness
  of your tests. If you want to ensure an input is run every time, use
  @example." [source: hyp-replay]
- `@example` inputs run first, do not count towards `max_examples` and are
  not shrunk; adding one is the documented way to reproduce a reported
  failure. [source: hyp-api] [source: hyp-replay]
- The database can be shared by committing `.hypothesis/examples/`, but that
  "only makes sense if you also pin to an exact version of Hypothesis", and
  the docs "would usually recommend implementing a shared database with a
  network datastore"; a `GitHubArtifactDatabase` replays CI failures locally
  and must be wrapped in `ReadOnlyDatabase`. [source: hyp-api]
- `@reproduce_failure` is temporary: it "will error if used on a different
  Hypothesis version than it was created for." [source: hyp-api]

### Hypothesis: health checks and flakiness

- "A health check is a proactive warning, not an error." "With the exception
  of HealthCheck.function_scoped_fixture and HealthCheck.differing_executors,
  all health checks warn about performance problems, not correctness errors."
  [source: hyp-api]
- A function-scoped pytest fixture used by an `@given` test runs once for the
  whole test, not once per input; per-input state is reset inside the test,
  "typically using an appropriate context manager". [source: hyp-api]
- "We strongly recommend that you suppress health checks as you encounter
  them, rather than using a blanket suppression." [source: hyp-hc]
- `too_slow` fires on slow generation because "Hypothesis generates 100 (by
  default) inputs per test execution"; the docs manage cost "with the phases
  or max_examples settings rather than weakening the test." [source: hyp-api]
  [source: hyp-domain]
- Hypothesis raises an exception on detected flakiness and treats it as "a
  fatal error": the database relies on determinism, and flakiness makes
  debugging and exploration harder. Only the sequence of Hypothesis API calls
  and the pass/fail outcome must be deterministic. [source: hyp-flaky]
- Its listed sources of flakiness include global state and "filesystem or
  database state which isn't reset between inputs". [source: hyp-flaky]

### Hypothesis: choosing properties

- Prefer the most general strategy and narrow it only after real slowdowns:
  "Far better to find bugs slowly, than not find them at all"; users control
  the domain of inputs, not their distribution. [source: hyp-domain]
- MacIver defines property-based testing as "the construction of tests such
  that, when these tests are fuzzed, failures in the test reveal problems with
  the system under test that could not have been revealed by direct fuzzing";
  he is "on the fence" about the last clause. [source: maciver-what]
- MacIver's suggested first test checks "The software shouldn't crash. Or
  sometimes, it should only crash in defined ways.", then adds assertions.
  [source: maciver-start]
- Good targets have a fully defined specification: round-trips ("Encoding and
  then decoding should be exactly the same as doing nothing") and comparing an
  optimised implementation with a simple reference. [source: maciver-encdec]
  [source: maciver-oracle]
- A Hypothesis article evolves existing example-based tests step by step
  into property tests, "not by sitting down and thinking about the properties
  of our software in the abstract". [source: lange-incremental]

### Hypothesis: stateful testing

- In stateful testing "Hypothesis instead tries to generate not just data but
  entire tests": you define primitive actions and it searches for sequences
  that fail. For simpler cases "a standard test with @given might be enough".
  [source: hyp-stateful]
- A `RuleBasedStateMachine` chains `@rule` methods in one run; `Bundle`s carry
  values produced by one rule into later rules. The documented example runs
  each operation against the real implementation and a simple in-memory model
  and asserts they agree. [source: hyp-stateful]
- `@precondition` is preferred over `assume()` inside rules, so inapplicable
  rules are skipped before running; `@invariant()` runs after every step;
  `@initialize` rules run exactly once before normal rules. [source: hyp-stateful]
- Rules "generally cannot take arguments from other sources such as fixtures
  or pytest.mark.parametrize"; `stateful_step_count` sets steps per run.
  [source: hyp-stateful]

### Coverage measurement

- coverage.py: "Coverage measurement is typically used to gauge the
  effectiveness of tests. It can show which parts of your code are being
  exercised by tests, and which are not." [source: cov-index]
- `[run] branch` defaults to False. Branch coverage records which destinations
  of each line were taken; a line that missed one is a "partial branch", and
  "The coverage percentage for a file is the actual executions divided by the
  execution opportunities." [source: cov-config] [source: cov-branch]
- A `# pragma: no cover` line is excluded, with the whole clause it
  introduces; excluded code still runs and is recorded, only reports omit it.
  An excluded side of a conditional stops it counting as a branch, and
  `# pragma: no branch` marks a branch partial by design. [source: cov-excl]
  [source: cov-branch]
- Since 7.10 lines holding only `...` and `if TYPE_CHECKING:` branches are
  excluded by default. `[report] exclude_also` adds regexes to the defaults,
  while the older `exclude_lines` "completely overwrites" them; "Be careful
  not to over-match." [source: cov-excl]
- `[report] fail_under` exits with status 2 when total coverage is below it,
  compared at the greater of `[report] precision` and the number of decimal
  places in the threshold; "A setting of 100 will fail any value
  under 100, regardless of the number of decimal places of precision."
  [source: cov-config]
- pytest-cov adds `--cov`, `--cov-branch`, `--cov-report` (`term-missing`,
  `xml`, `lcov` and others) and `--cov-fail-under`; it overrides coverage's
  `parallel` option, and `--cov=pkg` overrides `[run] source`.
  [source: pytestcov-config]
- With pytest-xdist in `load` mode pytest-cov reports "the combined coverage
  of all workers". [source: pytestcov-xdist]
- pytest-cov 7.0 "Dropped support for subprocesses measurement"; the
  migration is coverage's `[run] patch = subprocess`. pytest-cov 7.1.0 made
  the total consistent across report options, which had made
  `--cov-fail-under` behave differently. [source: pytestcov-changelog]

### What coverage does and does not show

- The coverage.py author lists what statement coverage misses (path
  combinations, data-driven code, hidden conditionals, tests that check
  nothing): "100% test coverage doesn't really mean much." [source: ned-flaws]
- Google's coverage authors: coverage is "a lossy and indirect metric" that
  "does not guarantee that the covered lines or branches have been tested
  correctly, it just guarantees that they have been executed by a test."
  [source: gtb-coverage]
- They give no "ideal code coverage number" for every product; 60% is
  "acceptable", 75% "commendable" and 90% "exemplary". [source: gtb-coverage]
- "What's not covered is more meaningful than what is covered": they advise
  reviewing uncovered lines in code review over chasing a number, and warn
  that teams "may start treating your target like a checkbox".
  [source: gtb-coverage]
- For frequently changed code they call per-commit goals of 99% reasonable
  and 90% a good lower bound, project-wide goals above 90% "most likely not
  worth it", and support gating on total, new-code or delta coverage.
  [source: gtb-coverage]
- *Software Engineering at Google*: coverage "only measures that a line was
  invoked, not what happened as a result"; a bar such as 80% gets treated
  "like a ceiling"; measure it from small tests "to avoid coverage
  inflation". [source: swe-ch11]
- Ivanković et al. report no codebase-wide threshold at Google: projects opt
  into five levels, levels 3-5 setting project/changelist thresholds of
  60/70, 75/80 and 90/90 (§4.2, Table 2). [source: ivankovic2019]
- "For every changelist, code coverage is computed automatically", but only
  in projects that opt in with `enable_coverage=true`, as computation "is not
  mandatory across Google". Of 3000 developers surveyed, 512 (17%) answered;
  45% used changelist coverage often or very often when authoring, 40% when
  reviewing (§3, §4.1, §4.4). [source: ivankovic2019]
- Of 286 open-text answers, 60% were positive, 16% negative, 24% neutral
  (Table 3); safety-critical projects add mutation testing, "a more rigorous
  adequacy criterion" (§4.2). [source: ivankovic2019]

### Diff coverage

- diff-cover reports "the percentage of new or modified lines that are
  covered by tests", from a coverage XML or LCov report and `git diff`,
  by default against `origin/main` with `...` range notation.
  [source: diffcover]
- `--fail-under=N` exits non-zero below N%; with several reports a line is
  covered if any report covers it. The README describes line coverage only.
  [source: diffcover]

### Mutation testing

- Mutation testing is "widely considered the strongest test criterion in
  terms of finding the most faults", with cost as the obstacle (Abstract).
  [source: petrovic2018]
- Google mutates only covered lines in the change, at most one mutant per
  line, suppresses mutants in "arid" nodes such as logging, and shows
  survivors as code-review findings (§3); with developer feedback, mutant
  usefulness rose "from 20% to 80%" (§1). [source: petrovic2018]
- Developers first judged 85% of mutants unproductive; feedback-based
  suppression raised productive mutants "from 15% to 89%" (§1).
  [source: petrovic2021]
- The authors raise the possibility that tests written only to kill
  unproductive mutants "would even have a negative impact because their
  change-detector nature ... violates testing best practices and causes
  brittle tests and false alarms" (§1). [source: petrovic2021]
- Cosmic Ray: "while coverage only tells you if a line of code is executed,
  mutation testing will determine if your tests actually check the behavior
  of your code." [source: cosmicray]
- mutmut 3 mutates code inside functions (mutmut 2 for code outside them),
  runs only the tests that reach each mutated function (lines on Python
  3.12+), and reports a mutant no test reaches as "no tests". [source: mutmut]
- mutmut skips code marked `# pragma: no mutate` (section "Disabling mutation
  on specific code"), can mutate only covered lines with
  `mutate_only_covered_lines`, and `disable_mutation_types` drops mutants
  equivalent in context. [source: mutmut]

### Disagreements between sources

- Coverage targets: per-commit 90-99% goals and coverage gates are endorsed
  [source: gtb-coverage]; an 80% bar becomes a ceiling [source: swe-ch11];
  Google enforces no codebase-wide threshold [source: ivankovic2019].
  diff-cover's "If you touch a line of code, that line should be covered"
  reads as 100% on changed lines; that is this page's reading, not the
  README's words [source: diffcover].
- 100%: Batchelder calls it "The ultimate goal" and in the same post says it
  "doesn't really mean much" [source: ned-flaws]; Google says chasing it gives a
  "false sense of security" with "logarithmic" gains [source: gtb-coverage].
- Database in CI: the `ci` profile disables it, the database docs describe
  sharing CI failures and committing the directory (with an exact pin)
  [source: hyp-api], and the tutorial advises against relying on it for
  correctness [source: hyp-replay].
- Replay phase: the tutorial says saved failures are retried "(in
  Phase.explain)" [source: hyp-replay], while the API reference defines
  `Phase.reuse` as "Running test cases from the database which previously
  failed" [source: hyp-api].
- Fuzzing: MacIver calls a crash-only random-input test a good start
  [source: maciver-start] and elsewhere says it "probably doesn't count" as
  property-based testing [source: maciver-what].

## Where this project departs from the subject

Not assessed: this page records practice only.

## Not covered

- coverage.py dynamic contexts, `coverage combine` beyond pytest-cov, and
  branch-aware diff coverage were not researched.
- HypoFuzz, alternative Hypothesis backends and `hypothesis.extra` modules
  were not researched.
- Empirical work on coverage and fault detection (Inozemtseva and Holmes,
  ICSE 2014) and on mutant–real-fault coupling (Just et al., FSE 2014) is
  cited by the Google papers but was not fetched.
- Cosmic Ray beyond its landing page, and mutmut's CI and exit-code
  semantics, were not researched.
- Ivanković et al. (2019) was read from the Google Research PDF; the ACM DL
  copy returned 403.
