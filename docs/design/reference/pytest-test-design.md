---
type: Reference
title: pytest test-suite design
description: What pytest, its xdist, randomly, timeout and syrupy plugins, and Google's testing guidance say about laying out, isolating, parametrizing, asserting in and speeding up a Python test suite.
subject_version: "pytest 9.2.0; pytest-xdist 3.8.0; pytest-randomly 5.1.0; pytest-timeout main-branch README (PyPI 2.4.0); syrupy 7.0.4; Software Engineering at Google ch. 11-12; Python 3.14 docs"
valid_for: "pytest 9.x, pytest-xdist 3.x, pytest-randomly 5.x, pytest-timeout 2.x, syrupy 7.x"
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
  - id: pytest-gip
    title: "pytest: Good Integration Practices"
    resource: https://docs.pytest.org/en/stable/explanation/goodpractices.html
    accessed: 2026-12-09
  - id: pytest-importmodes
    title: "pytest: pytest import mechanisms and sys.path/PYTHONPATH"
    resource: https://docs.pytest.org/en/stable/explanation/pythonpath.html
    accessed: 2026-12-09
  - id: pytest-anatomy
    title: "pytest: Anatomy of a test"
    resource: https://docs.pytest.org/en/stable/explanation/anatomy.html
    accessed: 2026-12-09
  - id: pytest-fixtures
    title: "pytest: How to use fixtures"
    resource: https://docs.pytest.org/en/stable/how-to/fixtures.html
    accessed: 2026-12-09
  - id: pytest-fixref
    title: "pytest: Fixtures reference"
    resource: https://docs.pytest.org/en/stable/reference/fixtures.html
    accessed: 2026-12-09
  - id: pytest-param
    title: "pytest: How to parametrize fixtures and test functions"
    resource: https://docs.pytest.org/en/stable/how-to/parametrize.html
    accessed: 2026-12-09
  - id: pytest-exparam
    title: "pytest: Parametrizing tests (examples)"
    resource: https://docs.pytest.org/en/stable/example/parametrize.html
    accessed: 2026-12-09
  - id: pytest-subtests
    title: "pytest: How to use subtests"
    resource: https://docs.pytest.org/en/stable/how-to/subtests.html
    accessed: 2026-12-09
  - id: pytest-mark
    title: "pytest: How to mark test functions with attributes"
    resource: https://docs.pytest.org/en/stable/how-to/mark.html
    accessed: 2026-12-09
  - id: pytest-skip
    title: "pytest: How to use skip and xfail to deal with tests that cannot succeed"
    resource: https://docs.pytest.org/en/stable/how-to/skipping.html
    accessed: 2026-12-09
  - id: pytest-ref
    title: "pytest: API Reference (configuration options and command-line flags)"
    resource: https://docs.pytest.org/en/stable/reference/reference.html
    accessed: 2026-12-09
  - id: pytest-flaky
    title: "pytest: Flaky tests"
    resource: https://docs.pytest.org/en/stable/explanation/flaky.html
    accessed: 2026-12-09
  - id: pytest-usage
    title: "pytest: How to invoke pytest"
    resource: https://docs.pytest.org/en/stable/how-to/usage.html
    accessed: 2026-12-09
  - id: pytest-tmppath
    title: "pytest: How to use temporary directories and files in tests"
    resource: https://docs.pytest.org/en/stable/how-to/tmp_path.html
    accessed: 2026-12-09
  - id: pytest-monkeypatch
    title: "pytest: How to monkeypatch/mock modules and environments"
    resource: https://docs.pytest.org/en/stable/how-to/monkeypatch.html
    accessed: 2026-12-09
  - id: pytest-warnings
    title: "pytest: How to capture warnings"
    resource: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
    accessed: 2026-12-09
  - id: pytest-assert
    title: "pytest: How to write and report assertions in tests"
    resource: https://docs.pytest.org/en/stable/how-to/assert.html
    accessed: 2026-12-09
  - id: pytest-logging
    title: "pytest: How to manage logging"
    resource: https://docs.pytest.org/en/stable/how-to/logging.html
    accessed: 2026-12-09
  - id: pytest-capture
    title: "pytest: How to capture stdout/stderr output"
    resource: https://docs.pytest.org/en/stable/how-to/capture-stdout-stderr.html
    accessed: 2026-12-09
  - id: pytest-cache
    title: "pytest: How to re-run failed tests and maintain state between test runs"
    resource: https://docs.pytest.org/en/stable/how-to/cache.html
    accessed: 2026-12-09
  - id: xdist-dist
    title: "pytest-xdist: Running tests across multiple CPUs"
    resource: https://pytest-xdist.readthedocs.io/en/stable/distribution.html
    accessed: 2026-12-09
  - id: xdist-howto
    title: "pytest-xdist: How-tos"
    resource: https://pytest-xdist.readthedocs.io/en/stable/how-to.html
    accessed: 2026-12-09
  - id: xdist-limits
    title: "pytest-xdist: Known limitations"
    resource: https://pytest-xdist.readthedocs.io/en/stable/known-limitations.html
    accessed: 2026-12-09
  - id: randomly
    title: "pytest-randomly README (main branch)"
    resource: https://github.com/pytest-dev/pytest-randomly/blob/main/README.rst
    accessed: 2026-12-09
  - id: timeout
    title: "pytest-timeout README (main branch)"
    resource: https://github.com/pytest-dev/pytest-timeout/blob/main/README.rst
    accessed: 2026-12-09
  - id: syrupy
    title: "syrupy README (main branch)"
    resource: https://github.com/syrupy-project/syrupy/blob/main/README.md
    accessed: 2026-12-09
  - id: swe-ch11
    title: "Winters, Manshreck, Wright (eds.), Software Engineering at Google, ch. 11 Testing Overview"
    resource: https://abseil.io/resources/swe-book/html/ch11.html
    accessed: 2026-12-09
  - id: swe-ch12
    title: "Winters, Manshreck, Wright (eds.), Software Engineering at Google, ch. 12 Unit Testing"
    resource: https://abseil.io/resources/swe-book/html/ch12.html
    accessed: 2026-12-09
  - id: py-cmdline
    title: "Python documentation: Command line and environment (-X importtime)"
    resource: https://docs.python.org/3/using/cmdline.html
    accessed: 2026-12-09
---

# pytest test-suite design

This reference records what pytest's own documentation, the documentation of
the pytest-xdist, pytest-randomly, pytest-timeout and syrupy plugins, and
Google's published testing guidance say about how a Python test suite should
be laid out, isolated, parametrized, asserted in and kept fast. It records
practice, not this project's choices. Property-based testing, coverage and
mutation testing are in
[`python-property-and-coverage-testing.md`](python-property-and-coverage-testing.md).

## Scope

- Covers: test layout and import modes; fixtures, scopes and teardown;
  `tmp_path`, `monkeypatch`, `caplog` and `capsys`; assertions on exceptions,
  floats, warnings and snapshots; warnings as errors; parametrization and
  subtests; markers, skip and xfail; isolation, test order and pytest-xdist;
  per-test timeouts; the cache-driven re-run flags; test speed; test
  structure and naming.
- Does not cover: Hypothesis, coverage measurement, diff coverage and mutation
  testing (see the companion page); `unittest`-style suites; async test
  plugins; mocking libraries beyond `monkeypatch`.
- Depended on by: No module depends on it; it records established practice as
  the basis for this project's test and CI guidance.

## Claims

### Layout and import modes

- pytest describes a tests directory outside the application code as "often
  a good idea", one of two layouts it presents; it lets tests run against an
  installed or editable-installed package (section "Tests outside
  application code"). [source: pytest-gip]
- For new projects pytest recommends `--import-mode=importlib`; the default
  stays `prepend` "for historical reasons" (section "Choosing an import
  mode"). [source: pytest-gip]
- pytest says "Generally, but especially if you use the default import mode
  prepend, it is strongly suggested to use a src layout", because the layout
  "prevents a lot of common pitfalls". Separately, under `prepend` test files
  are imported as top-level modules and "must have unique names" (section
  "Choosing an import mode"). [source: pytest-gip]
- Adding `__init__.py` files to make same-named test modules work under
  `prepend` makes the local package importable in place of the installed
  one: "pytest prepends the root of the repository to sys.path, which adds
  the side-effect that now mypkg is also importable." [source: pytest-gip]
- Under `importlib`, "Test modules can't import each other" and helper modules
  in the tests directories are not importable; the docs put such helpers with
  the application code and fixtures in `conftest.py`. [source: pytest-importmodes]
- The maintainers no longer plan to change the default: `importlib` "has its
  own set of drawbacks so the default will remain prepend for the foreseeable
  future." [source: pytest-importmodes]
- `testpaths` exists to "speed up test collection and to avoid picking up
  undesired tests by accident". [source: pytest-ref]
- pytest 9.0 added a `strict` option that turns on `strict_config`,
  `strict_markers`, `strict_parametrization_ids` and `strict_xfail`, and
  future strictness options too; the docs advise enabling it only with a
  pinned pytest or a wish to adopt new strictness options as they arrive
  (section "Using pytest's strict mode"). [source: pytest-gip] [source: pytest-ref]

### Fixtures

- The scopes are `function` (default), `class`, `module`, `package` and
  `session`; each fixture is destroyed at the end of its scope, a `package`
  fixture after the last test of the package, sub-packages included (section
  "Fixture scopes"). [source: pytest-fixtures]
- The docs present a broader scope as a speed measure: a module-scoped
  fixture is made "to only be invoked once per test module ... thus saving
  time." [source: pytest-fixtures]
- A fixture may request fixtures of its own or a broader scope, never a
  narrower one: "A session-scoped fixture could not use a module-scoped one".
  [source: pytest-fixtures]
- pytest caches one instance of a fixture at a time, so a parametrized
  fixture may run more than once within its scope. [source: pytest-fixtures]
- Yield fixtures are labelled "(recommended)" over `addfinalizer`; teardown
  code follows the `yield`, and teardowns run in reverse order of setup.
  [source: pytest-fixtures]
- If a yield fixture raises before it yields, its own teardown does not run,
  but every fixture that already set up is still torn down (section "Handling
  errors for yield fixture"). [source: pytest-fixtures]
- The documented safe structure is "limiting fixtures to only making one
  state-changing action each, and then bundling them together with their
  teardown code". [source: pytest-fixtures]
- Tests should "clean up after themselves so they don't mess with any other
  tests" (section "Teardown/Cleanup"). [source: pytest-fixtures]
- Autouse fixtures run first within their scope, and fixtures an autouse
  fixture requests "effectively become autouse fixtures themselves for the
  tests that the real autouse fixture applies to". [source: pytest-fixref]
- A "factory as fixture" returns a function, so one test can create several
  instances, and the fixture can still clean up everything the factory made.
  [source: pytest-fixtures]
- Fixtures in a `conftest.py` are available to every test in that directory
  without imports; a nested directory's `conftest.py` adds to its parents'.
  [source: pytest-fixref]
- Projects that provide fixtures usually do so through entry points; for a
  project without them, define `pytest_plugins` in the top `conftest.py`.
  Importing fixtures into a test module is "not recommended" because "this
  behavior might change/stop working in future versions." [source: pytest-fixtures]

### Temporary files, patching and captured output

- `tmp_path` gives each test function its own temporary directory as a
  `pathlib.Path`; pytest keeps the directories of the last 3 runs, tunable
  with `tmp_path_retention_count` and `tmp_path_retention_policy`.
  [source: pytest-tmppath]
- `tmp_path_factory` is session-scoped and builds directories from any
  fixture, for data computed once per session. `tmpdir`/`tmpdir_factory` are
  the legacy `py.path` forms: "These days, it is preferred to use tmp_path and
  tmp_path_factory." [source: pytest-tmppath]
- A `--basetemp` directory "will be cleared blindly before each test run" and
  keeps no earlier runs; under pytest-xdist pytest sets a per-run base
  directory for the workers itself. [source: pytest-tmppath]
- `monkeypatch` sets or deletes attributes, mapping items and environment
  variables, prepends to `sys.path` and changes directory; "All modifications
  will be undone after the requesting test function or fixture has finished."
  [source: pytest-monkeypatch]
- pytest warns against patching builtins such as `open` ("it might break
  pytest's internals") and says to patch the reference the code uses: "if your
  module does from os import getcwd, patch mymodule.getcwd rather than
  os.getcwd." [source: pytest-monkeypatch]
- For code you control, the same page calls explicit, injectable dependencies
  "a safer long-term pattern" than global patching, and `monkeypatch.context()`
  limits an unavoidable stdlib patch to one block. [source: pytest-monkeypatch]
- pytest captures log records of level WARNING and above and shows them per
  failed test. `caplog.set_level` and `caplog.at_level` change a level for
  the test ("restored automatically at the end of the test"), and
  `caplog.records`, `caplog.text` and `caplog.record_tuples` expose what was
  logged. [source: pytest-logging]
- `caplog.records` holds only the current phase's records; `caplog.get_records(when)`
  reads setup or call records, for example from a fixture's teardown. If a
  test reconfigures the root logger (`logging.config.dictConfig`), caplog's
  handler can be removed and nothing is captured. [source: pytest-logging]
- `capsys.readouterr()` snapshots captured stdout and stderr as `out` and
  `err` and keeps capturing; `capfd` captures at the file-descriptor level,
  which also catches output that subprocesses and libraries write directly
  to the operating-system streams. A capture fixture works
  even under `-s`. [source: pytest-capture]

### Assertions

- `pytest.raises` matches the exception type or any subclass, so an exact
  type needs an extra `excinfo.type is ...` check. `match=` is applied with
  `re.search()` to the exception's string form and its PEP 678 notes.
  [source: pytest-assert]
- For exception groups pytest provides `pytest.RaisesGroup` and
  `pytest.RaisesExc`; `excinfo.group_contains()` cannot show that a group
  holds no other exceptions. [source: pytest-assert]
- pytest prefers `pytest.raises` "for cases where you are testing exceptions
  your own code is deliberately raising, which is the majority of cases", and
  `xfail(raises=...)` for documenting unfixed bugs or bugs in dependencies.
  [source: pytest-assert]
- `pytest.approx` replaces hand-written tolerances for floats and works with
  scalars, lists, dictionaries and NumPy arrays. [source: pytest-assert]
- `pytest.warns(Category, match=...)` fails the test when the warning is not
  raised; `pytest.deprecated_call()` checks for `DeprecationWarning`,
  `PendingDeprecationWarning` or `FutureWarning`. [source: pytest-warnings]
- syrupy is a pytest snapshot plugin for tests "which assert immutability of
  computed results" (`assert x == snapshot`). Snapshots are written with
  `--snapshot-update` into a `__snapshots__` directory that "should be
  committed along with your test code", and a missing snapshot fails the test.
  [source: syrupy]
- By default syrupy also fails the suite on unused snapshots;
  `--snapshot-warn-unused` downgrades that to a warning, and
  `--snapshot-update` deletes them. [source: syrupy]

### Warnings as errors

- `-W error::UserWarning` turns a warning category into an error, and the
  `filterwarnings` option does the same from configuration, for example
  `error` followed by `ignore` entries; when several entries match, the last
  one wins. [source: pytest-warnings]
- The two filter forms differ: in `filterwarnings` the message is a
  regular expression that must match the start of the warning, while in `-W`
  it is a literal prefix. [source: pytest-warnings]
- `@pytest.mark.filterwarnings` (or a module-level `pytestmark`) scopes a
  filter to a test, class or module; mark filters take precedence over `-W`
  and the configuration option. [source: pytest-warnings]
- pytest shows `DeprecationWarning` and `PendingDeprecationWarning` from user
  code and third-party libraries by default, as PEP 565 recommends, and configures no filters if
  `PYTHONWARNINGS` or the interpreter's `-W` is set. [source: pytest-warnings]
- pytest 9.1 added `--max-warnings` / `max_warnings`: a run whose tests all
  pass but whose warning count exceeds the limit exits with code 6, which the
  docs call "useful for gradually ratcheting down warnings". [source: pytest-warnings]

### Parametrize and subtests

- `@pytest.mark.parametrize` defines "multiple sets of arguments and fixtures
  at the test function or class" (page intro); its typical use checks "that a
  certain input leads to an expected output" (section "@pytest.mark.parametrize:
  parametrizing test functions"). [source: pytest-param]
- Parameter values are passed without copying: "the mutations will be
  reflected in subsequent test case calls." [source: pytest-param]
- pytest generates an ID for each parameter set; IDs work with `-k` and name
  the failing case, and `ids=` (a list or a function) overrides them.
  [source: pytest-exparam]
- With `strict_parametrization_ids = true` (default false) duplicate IDs are
  an error; otherwise pytest appends 0, 1 and so on. [source: pytest-ref]
- `indirect=True` hands the values to a fixture of the same name before the
  test runs. [source: pytest-exparam]
- Stacked `parametrize` decorators produce "all combinations" of their
  values. [source: pytest-param]
- pytest 9.0 added subtests (experimental) as "an alternative to
  parametrization, particularly useful when the exact parametrization values
  are not known at collection time." [source: pytest-subtests]

### Markers, skip and xfail

- pytest warns about an unregistered mark "in order to avoid silently doing
  something surprising due to mistyped names"; marks are registered under
  `markers` or in `pytest_configure`. [source: pytest-mark]
- With `strict_markers` (default false) unregistered marks are errors, both
  on tests and in `-m` expressions. [source: pytest-ref]
- "Marks can only be applied to tests, having no effect on fixtures."
  [source: pytest-mark]
- A skip means the test passes only under some condition; an xfail means "you
  expect a test to fail for some reason", such as an unimplemented feature or
  an unfixed bug. [source: pytest-skip]
- Neither XFAIL nor XPASS fails the suite by default; `strict=True` or the
  `strict_xfail` option (default false) makes an unexpected pass fail it.
  pytest 9.0 renamed `xfail_strict` to `strict_xfail` and keeps the old name
  as an alias. [source: pytest-skip] [source: pytest-ref]
- `xfail(raises=...)` narrows the expected failure; any other exception is a
  regular failure. [source: pytest-skip]
- pytest calls non-strict xfail a quarantine: "This could be considered like a
  manual quarantine, and is rather dangerous to use permanently."
  [source: pytest-flaky]

### Isolation, test order and pytest-xdist

- "a flaky test indicates that the test relies on some system state that is
  not being appropriately controlled". [source: pytest-flaky]
- Flakiness that appears under pytest-xdist "can indicate a test is reliant
  on test ordering", and "Tests that modify global state typically cannot be
  run in parallel." [source: pytest-flaky]
- pytest lists rerun plugins as a mitigation, and randomization plugins
  (pytest-random-order, pytest-randomly) as a way to "expose tests with state
  problems". [source: pytest-flaky]
- Google: tests should be hermetic and "should assume as little as possible
  about the outside environment, such as the order in which the tests are
  run." [source: swe-ch11]
- pytest-randomly shuffles by module, then class, then function, and prints a
  base seed that `--randomly-seed=<n>` or `--randomly-seed=last` (which needs
  the cacheprovider) replays. [source: randomly]
- pytest-randomly resets `random.seed()` before each test's setup, call and
  teardown, from the base seed, the test ID and a per-phase offset; it
  reseeds factory boy, Faker, Model Bakery, NumPy's legacy state and
  Polyfactory at the start of every test when installed. [source: randomly]
- Its stated aim is to reduce "surprising inter-test dependencies"; it cites
  Zhang et al. (ISSTA 2014) that "dependent tests do exist in practice".
  [source: randomly]
- pytest-randomly works with pytest-xdist and is disabled with
  `-p no:randomly`; shuffling (`--randomly-dont-reorganize`) and reseeding
  (`--randomly-dont-reset-seed`) can each be turned off. [source: randomly]
- `-n auto` starts one worker per physical core and `-n logical` one per
  logical core (needs psutil, else it falls back to `auto`). [source: xdist-dist]
- `--dist` modes: `load` (default, no order guarantee); `loadscope` (a module
  or class per worker, "useful if you have expensive module-level or
  class-level fixtures"); `loadfile`; `loadgroup` (by `xdist_group` mark);
  `worksteal` (rebalances uneven durations); `no`. [source: xdist-dist]
- Each worker runs its own session, so a session-scoped fixture "will execute
  the fixture code more than once, which breaks expectations"; the documented
  workaround is a `FileLock` in a directory from `tmp_path_factory`.
  [source: xdist-howto]
- xdist exposes `worker_id` (`"master"` without xdist),
  `PYTEST_XDIST_WORKER`, `PYTEST_XDIST_WORKER_COUNT` and `testrun_uid`, which
  tells test runs apart, for example to give each test run its own database. [source: xdist-howto]
- Every worker must collect the same tests in the same order; parametrizing
  from a `set` can break this, and the fix is a list or `sorted(...)`.
  [source: xdist-limits]
- Under xdist, `-s` does not show worker output and `--pdb` is disabled.
  [source: xdist-limits]

### Hangs and timeouts

- pytest-timeout is meant "to catch excessively long test durations like
  deadlocked or hanging tests", not for "precise timings or performance
  regressions", and says timeouts should be "a last resort, not an expected
  failure mode". [source: timeout]
- No test times out by default. A timeout is set, from low to high priority,
  by the `timeout` option, `PYTEST_TIMEOUT`, `--timeout`, or
  `@pytest.mark.timeout(n)`; `0` disables it. It covers fixture setup and
  teardown unless `timeout_func_only` is set. [source: timeout]
- The `signal` method (default where SIGALRM exists) fails the test and lets
  the run continue, but interferes with code that uses SIGALRM; the `thread`
  method "will always work" but ends the whole process, skipping teardown and
  JUnit XML output. Both print thread stacks to stderr. [source: timeout]
- `--session-timeout` is cooperative, checked after each test, so "A session
  timeout is not enough to ensure that a test-suite is guaranteed to finish";
  the README recommends pairing it with a per-test timeout. [source: timeout]

### Iteration and speed

- `--lf` re-runs only the last failures, `--ff` runs them first, `--nf` runs
  new tests first, and `--sw` stops at the first failure and resumes from it
  next time; all rely on the cacheprovider plugin and `.pytest_cache`, which
  `--cache-clear` empties. [source: pytest-cache]
- `--durations=N --durations-min=S` lists the N slowest test durations above S
  seconds, hiding those under 0.005 s unless `-vv`; the option reference
  reports setup and call durations separately. [source: pytest-usage] [source: pytest-ref]
- `python -X importtime` (or `PYTHONPROFILEIMPORTTIME=1`) prints each import's
  self and cumulative time; `importtime=2`, added in Python 3.14, also
  reports already-loaded modules. [source: py-cmdline]
- Google classifies tests by size (how a test runs and what it may do) as well
  as scope, preferring size "because the most important qualities we want
  from our test suite are speed and determinism, regardless of the scope".
  Small tests run in one process and may not sleep, do I/O or make other
  blocking calls, so they don't "have access to the main sources of test
  slowness or nondeterminism". [source: swe-ch11]
- Google reports that tests lose value as flakiness nears 1% (its own rate is
  about 0.15%), and that "rerunning a test is only delaying the need to
  address the root cause of flakiness." [source: swe-ch11]

### Test structure and naming

- pytest splits a test into Arrange, Act, Assert and Cleanup; Act is "the
  singular, state-changing action that kicks off the behavior we want to
  test". [source: pytest-anatomy]
- Google: test behaviours, not methods; "Each test should cover only a single
  behavior, and the vast majority of unit tests require only one "when" and
  one "then" block." [source: swe-ch12]
- Name tests after the behaviour: "if you need to use the word 'and' in a
  test name, there's a good chance that you're actually testing multiple
  behaviors". [source: swe-ch12]
- The same chapter recommends testing through public APIs, testing state
  rather than interactions, keeping logic out of tests, and DAMP over DRY in
  test code. [source: swe-ch12]

### Disagreements between sources

- Import mode: pytest recommends `importlib` for new projects
  [source: pytest-gip], while its import-mechanism page lists the mode's
  drawbacks and keeps `prepend` the default [source: pytest-importmodes].
- Reruns: pytest lists rerun plugins as a mitigation for flaky tests and
  calls permanent non-strict xfail dangerous [source: pytest-flaky]; Google
  says reruns only delay fixing the root cause [source: swe-ch11].

## Where this project departs from the subject

Not assessed: this page records practice only.

## Not covered

- The fixtures reference cautions: "Be careful with autouse, though, as an
  autouse fixture will automatically execute for every test that can reach
  it, even if they don't request it." No fetched page frames autouse as a
  speed cost. [source: pytest-fixref]
- No pytest page on profiling collection time beyond `testpaths`, and no
  official "keep unit tests fast" guidance; speed guidance here comes from
  `--durations`, `-X importtime` and Google.
- Async test plugins (pytest-asyncio, anyio), rerun plugins' own docs, and
  `unittest.mock` were not researched.
- pytest-timeout and syrupy were read from their main-branch READMEs; the
  pytest-timeout README lists changes newer than the 2.4.0 release PyPI
  served, so only long-standing behaviour is recorded.
