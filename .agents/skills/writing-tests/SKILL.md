---
name: writing-tests
description: >-
  Use before writing, changing or deleting a test, fixture or conftest under tests/: the level at which to test a behaviour, what a small test may use and which shared fake replaces each kind of I/O, test doubles, time, parametrize and property tests, regression tests for bug fixes, test isolation, and what the coverage gate is for. Applies alongside any test-first workflow: that workflow decides when you write a test, this skill decides its shape.
---

# Writing tests

Write the smallest test that checks one behaviour: at the lowest level that
can observe it, in one process and one thread, with shared fakes in place of
I/O. The decisions behind these rules are in `docs/design/design.md`
§ Testing Strategy; the external practice is in
`docs/design/reference/test-sizes-and-levels.md` and
`docs/design/reference/unit-test-design-and-doubles.md`.

## 1. Choose the level

- Test each condition of a behaviour once, at the lowest level that can
  observe it: normally the module, class or function that owns the
  behaviour.
- Before adding a test, search `tests/` for one that already asserts the same
  condition at a lower level. If one exists, do not add a higher-level copy.
- Test a unit through the interface it offers its callers, including units in
  modules whose names start with `_`. Never assert on another unit's private
  attributes (such as `vault._coordinator._fts`), and never patch the unit's
  own private helpers.
- A test that builds a `Vault` checks wiring between units: one test per
  wiring path, not one per condition.
- An MCP tool test (through the fastmcp `Client`) or a CLI test checks only
  what exists at that layer: the tool or command is registered and reachable,
  its argument validation, the shape of its payload or output, and how each
  outcome maps to a result or an error.

## 2. Make the test small

A small test runs in one process and one thread. It does not sleep, start a
subprocess, open a socket, or touch the disk except through an in-memory
stand-in. Write a small test unless the behaviour under test is itself the
I/O.

- Mark every test you add or change with its size: `@pytest.mark.small`,
  `@pytest.mark.medium` or `@pytest.mark.large`.
- A test marked `small` fails when it starts a subprocess, opens a network
  socket, starts a thread, calls `time.sleep`, or opens, lists or changes a
  file outside code and installed packages, `tmp_path` included. When it
  fails, replace the I/O with a double, or mark the test `medium` if the I/O
  is the behaviour.
- Pass the unit content, not paths: a unit that parses or transforms text
  takes `str` or `bytes` in its test.
- Replace each kind of I/O with the shared double in `tests/fixtures/`:

  | I/O | Shared double |
  |-----|---------------|
  | a version-control engine | `tests.fixtures.exchange.FakeExchange` to pull and push, which passes `tests/fixtures/exchange_contract.py`; `tests.fixtures.recording.FakeRecorder` to record a write, which passes `tests/fixtures/recording_contract.py` |
  | a document store (the keyword index) | the real index in memory, `SqliteKeywordBackend().open(None)` from `markdown_vault_core.stores.sqlite_keyword`; its class passes `tests/fixtures/store_contract.py` |
  | a vector store | the real store in memory, `NumpySidecarBackend().open(None, identity)` from `markdown_vault_core.stores.numpy_sidecar`, which passes `tests/fixtures/vector_store_contract.py` |
  | an embedding provider | `tests.fixtures.embedding_provider.MockEmbeddingProvider`, which passes `tests/fixtures/embedding_provider_contract.py` |
  | vault files (read, write, move, list) | `tests.fixtures.vault_files.MemoryFiles`, passed through the unit's `VaultFiles` seam; it passes `tests/fixtures/vault_files_contract.py` with `DiskFiles` |
  | a path the unit only carries and never opens | the `absent_dir` fixture (`tests/fixtures/paths.py`), in place of `tmp_path`, which creates a folder |
  | the vault behind an MCP tool | the `stub_tools` fixture, `tests/fixtures/stub_tools.py`: the registered tools behind a real `Client`, over a stub vault whose answers the test sets |
  | the clock or a wait | `tests.fixtures.clock.FakeClock`, through the unit's `clock` parameter (`markdown_vault_core._clock.Clock`), which passes `tests/fixtures/clock_contract.py`; or a `threading.Event` the test sets |
  | a timer or delayed callback | `tests.fixtures.scheduler.FakeScheduler`, through the unit's `scheduler` parameter (`markdown_vault_core._scheduler.Scheduler`), which passes `tests/fixtures/scheduler_contract.py`; `advance()` runs what falls due on the test's thread |

- When the shared fake does not exist yet, add it to `tests/fixtures/` and run
  it through the real implementation's contract suite in the same PR. Never
  define a fake inside a single test file.
- Do not build a `Vault` to test a unit: a `Vault` starts its writer thread,
  which makes the test medium.
- When the unit reaches I/O directly, give it a seam (a constructor argument
  or parameter for the collaborator) and pass the double through it. When the
  seam is more than a local change, write the test at medium size and name
  the missing seam in the PR body.
- A small test finishes in under 100 ms. A slower one is doing hidden I/O or
  work that belongs in a different test; when the work is the point, as in an
  exhaustive sweep, mark the slow cases `medium` and keep the fast ones small
  with `sized_lengths` from `tests/fixtures/sizes.py`.

Write a medium test only when the behaviour is the I/O itself: git commands,
a real SQLite file, the writer thread's concurrency, a localhost server.
Tests that need the Docker PostgreSQL fixture or a browser are large.
`tests/fixtures/large_tests.py` marks them `large` when they request
`postgres_server` or `postgres_schema`, or are marked `browser`. A test that
reaches PostgreSQL or Docker any other way (`getfixturevalue`, a direct
`docker` call) must mark itself `large`: pull requests leave large tests out.

## 3. Test doubles

Use the first that fits:

1. The real collaborator, when it runs in-process without I/O.
2. The shared fake from `tests/fixtures/`.
3. A stub that returns canned values, when no fake fits.
4. An interaction assertion (`assert_called_once_with` and the like), only
   when the call itself is the behaviour under test.

Pass doubles in through the unit's constructor or parameters. Use
`monkeypatch.setattr` on project code only when no seam exists, and then name
the missing seam in the PR body.

## 4. Time

- Never call `time.sleep` in a test. Wait on an `Event`, a future or a
  condition with a timeout.
- Never assert on elapsed wall-clock time. Assert on the observable outcome,
  or inject a clock and assert on what it was asked.
- An asyncio deadline, timeout or sleep runs on the real event loop: mark
  its test `medium`, keep the waits short, and end them on an `Event` or a
  future where you can. There is no virtual loop time (#2889).
- The one exception is a regression test for a cost defect, such as a
  quadratic scan, whose only observable is the time it takes. Bound the time
  generously, far from both the defect's cost and the fixed code's, mark the
  test `medium`, and say why in a comment beside the marker.

## 5. Cases: parametrize and property tests

- Give each parametrized case a different branch or class of input to reach.
  Drop a case that repeats another case's branch.
- Parametrize independent axes separately. Stack `parametrize` decorators
  only for axes that interact, and say how they interact in a comment.
- Use a Hypothesis property test when the behaviour holds over a whole input
  space: a round-trip, idempotence, or agreement with a reference
  implementation. Keep `max_examples` at Hypothesis's default unless the test
  breaks the speed budget; write a cap as `max_examples=examples(n)` from
  `tests/fixtures/hypothesis_budget.py`, so the `Property tests` run on `main`
  scales it tenfold. Add each failing input Hypothesis finds, in CI or in that
  run, as an `@example(...)` on the test.

## 6. Bug fixes

- Every bug fix adds a regression test, at the lowest level that reproduces
  the bug. Run it once against the unfixed code and see it fail.
- When a higher-level test exposes a bug that no lower-level test caught, add
  the lower-level test.

## 7. Isolation

- Leave no state behind: set environment variables with `monkeypatch`, and
  write files under `tmp_path` in medium tests only. Never change module-level
  globals, the working directory or logging configuration without restoring
  them in the fixture's teardown.
- Stop what the test starts: close a store or a `Vault` in the fixture's
  teardown. A test that leaves a `threading.Timer` running gets an error at
  teardown.
- Write every test to pass in any order and on parallel workers
  (`uv run pytest -n logical`). Runs shuffle test order: reproduce an
  order-dependent failure with `--randomly-seed=<n>`, the seed printed in the
  header of a run without `-q`. Pass `-p no:randomly` only to an inner pytest
  run whose order the test itself asserts.
- Every warning fails a run, except `ResourceWarning` until #2839 is fixed.
  Fix the cause of a warning; filter one only with a `filterwarnings` mark
  that names its reason.
- Put a fixture used by more than one test module in `tests/fixtures/`.
- When a test proves flaky, file a bug for it and mark it
  `@pytest.mark.quarantine(issue=<number>)`: runs leave it out, and CI's
  weekly scheduled run still runs it. Fix the test or delete it to close that
  issue; until then its behaviour is unchecked on pull requests.

## 8. Coverage

The 80% patch-coverage gate is a floor. Meet it with tests that would fail if
the behaviour broke, never with tests that only execute lines. When changed
lines stay uncovered, say why in the PR body.

## 9. Existing tests

Most of the existing suite predates these rules. Bring every test you add or
change to them. Leave untouched tests to the migration batches of #2797.

`tests/migrated_subsystems.toml` lists the subsystems already migrated. In
their test files every test must carry a size marker, or collection fails,
and their source files' patch coverage counts small tests only. A migration
batch adds its subsystem to that list in the same pull request.
