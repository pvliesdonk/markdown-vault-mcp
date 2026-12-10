---
type: Reference
title: Unit test design, test doubles and flaky tests
description: What published testing practice says about what a unit test is, the properties a test should have (Kent Beck's Test Desiderata and programmer test principles), how to write unit tests that survive refactoring, when to use each kind of test double, and how flaky tests arise and are handled.
subject_version: "Software Engineering at Google (2020) ch. 11-13; martinfowler.com bliki and articles as of 2026-12; Google Testing Blog 2016; Kent Beck 2019; Ham Vocke 2018; Kent C. Dodds 2019"
valid_for: "Published testing practice, 2006-2026"
generated:
  by: process:researching-references
  at: 2026-12-09T15:47:00+00:00
stale_after: 2027-12-09T00:00:00+00:00
verified:
  - by: process:researching-references
    at: 2026-12-09T16:07:00+00:00
  - by: process:researching-references
    at: 2026-12-09T16:13:00+00:00
status: stable
sources:
  - id: swe-ch11
    title: "Software Engineering at Google, ch. 11 Testing Overview (Adam Bender)"
    resource: https://abseil.io/resources/swe-book/html/ch11.html
    accessed: 2026-12-09
  - id: swe-ch12
    title: "Software Engineering at Google, ch. 12 Unit Testing (Erik Kuefler)"
    resource: https://abseil.io/resources/swe-book/html/ch12.html
    accessed: 2026-12-09
  - id: swe-ch13
    title: "Software Engineering at Google, ch. 13 Test Doubles (Andrew Trenk, Dillon Bly)"
    resource: https://abseil.io/resources/swe-book/html/ch13.html
    accessed: 2026-12-09
  - id: beck-desiderata
    title: 'Kent Beck, "Test Desiderata" (Medium, 18 October 2019) (read from a copy saved by the repository owner)'
    resource: https://medium.com/@kentbeck_7670/test-desiderata-94150638a4b3
    accessed: 2026-12-09
  - id: beck-principles
    title: 'Kent Beck, "Programmer Test Principles" (Medium, 27 June 2019) (read from a copy saved by the repository owner)'
    resource: https://medium.com/@kentbeck_7670/programmer-test-principles-d01c064d7934
    accessed: 2026-12-09
  - id: test-desiderata
    title: "Test Desiderata (testdesiderata.com; property list with videos by Kent Beck and Kelly Sutton)"
    resource: https://testdesiderata.com/
    accessed: 2026-12-09
  - id: fowler-unit-test
    title: "UnitTest (Martin Fowler, bliki, 2014-05-05)"
    resource: https://martinfowler.com/bliki/UnitTest.html
    accessed: 2026-12-09
  - id: fowler-test-double
    title: "TestDouble (Martin Fowler, bliki, 2006-01-17)"
    resource: https://martinfowler.com/bliki/TestDouble.html
    accessed: 2026-12-09
  - id: fowler-mocks-arent-stubs
    title: "Mocks Aren't Stubs (Martin Fowler)"
    resource: https://martinfowler.com/articles/mocksArentStubs.html
    accessed: 2026-12-09
  - id: fowler-nondeterminism
    title: "Eradicating Non-Determinism in Tests (Martin Fowler, 2011-04-14)"
    resource: https://martinfowler.com/articles/nonDeterminism.html
    accessed: 2026-12-09
  - id: gtb-flaky-2016
    title: "Flaky Tests at Google and How We Mitigate Them (John Micco, Google Testing Blog, 2016-05-27)"
    resource: https://testing.googleblog.com/2016/05/flaky-tests-at-google-and-how-we.html
    accessed: 2026-12-09
  - id: vocke-pyramid
    title: "The Practical Test Pyramid (Ham Vocke, martinfowler.com, 2018-02-26)"
    resource: https://martinfowler.com/articles/practical-test-pyramid.html
    accessed: 2026-12-09
  - id: dodds-write-tests
    title: "Write tests. Not too many. Mostly integration. (Kent C. Dodds; page dated 2019-07-13)"
    resource: https://kentcdodds.com/blog/write-tests
    accessed: 2026-12-09
  - id: spotify-honeycomb
    title: "Testing of Microservices (André Schaffer, Rickard Dybeck, Spotify Engineering, 2018-01-11)"
    resource: https://engineering.atspotify.com/2018/01/testing-of-microservices
    accessed: 2026-12-09
---

# Unit test design, test doubles and flaky tests

This reference records what published practice says about the smallest
tests: what counts as a unit test, the properties a test should have and how
they trade off, how to write unit tests that change only when behaviour
changes, which test double to use when, and where flaky tests come from and
what to do with them. Test sizes and scopes, the mix of levels, integration,
contract and end-to-end tests are in the companion page
[`test-sizes-and-levels.md`](test-sizes-and-levels.md). Each claim names its
source and, after the marker, the section it was read in. Quotes are
verbatim.

## Scope

- Covers: definitions of a unit test (solitary and sociable), Kent Beck's
  test properties and programmer test principles, Google's unit-testing
  guidance (brittleness, public APIs, state over interactions, behaviours
  over methods, complete and concise tests, DAMP), test doubles (taxonomy,
  classical and mockist styles, Google's order of preference, fakes, stubs,
  interaction tests), flaky tests (rates, causes, quarantine), and where the
  sources disagree.
- Does not cover: test sizes and levels, the distribution of tests across
  levels, integration, contract and end-to-end tests (see the companion
  page), any particular test or mocking framework, property-based testing,
  coverage tooling.
- Depended on by: No module depends on it; it records established practice as
  the basis for this project's test and CI guidance.

## Claims

### What a unit test is

- Fowler calls "unit test" "very ill-defined". Its common elements are low level and small scope, written by programmers with their regular tools, and "significantly faster than other kinds of tests". [source: fowler-unit-test] § opening
- For Fowler the unit is situational ("the team decides what makes sense to be a unit"), and "However you define it doesn't really matter." [source: fowler-unit-test] § opening
- A solitary unit test replaces collaborators with test doubles; a sociable one uses real collaborators. The terms are Jay Fields's. [source: fowler-unit-test] § Solitary or Sociable?
- Fowler maps the styles to schools: "mockists insist upon solitary unit tests, while classicists prefer sociable tests"; he has "stayed with classic style". [source: fowler-unit-test] § Solitary or Sociable?
- Fowler rejects a fixed rule for external resources in unit tests: "If talking to the resource is stable and fast enough for you then there's no reason not to do it in your unit tests." [source: fowler-unit-test] § Solitary or Sociable?
- Fowler endorses what he calls Kent Beck's rule of thumb, in his own words: the commit suite "should run in no more than ten minutes". The underlying requirement is that suites run fast enough not to discourage frequent runs. [source: fowler-unit-test] § Speed
- Google defines a unit by its public API: "Units can be as small as an individual function or as broad as a set of several related packages/modules." [source: swe-ch12] § Test via Public APIs
- Ch. 12's rule of thumb: a helper class that exists only to support one or two classes "probably shouldn't be considered its own unit" and is tested through those classes. [source: swe-ch12] § Test via Public APIs

### Properties of a test (Beck, Test Desiderata)

- testdesiderata.com names no author; it credits its videos to "Kent Beck and Kelly Sutton" and links "The original Test Desiderata papers" to the two Medium posts on Kent Beck's account cited below. [source: test-desiderata] § intro and closing line
- Beck lists twelve properties of tests: isolated, composable, fast, inspiring, writable, readable, behavioral, structure-insensitive, automated, specific, deterministic, predictive. [source: beck-desiderata] § Properties
- Not every test needs every property, but "no property should be given up without receiving a property of greater value in return." [source: beck-desiderata] § introduction
- Beck opens with a tweet of his: "Tests should be coupled to the behavior of code and decoupled from the structure of code." [source: beck-desiderata] § introduction
- Isolated means "tests should return the same results regardless of the order in which they are run"; composable follows from it. [source: beck-desiderata] § Properties
- Behavioral means a test result changes when behaviour changes; structure-insensitive means it does not change "if the structure of the code changes." [source: beck-desiderata] § Properties
- Writable means "tests should be cheap to write relative to the cost of the code being tested." [source: beck-desiderata] § Properties
- Specific means "if a test fails, the cause of the failure should be obvious"; predictive means that if all tests pass, the code "should be suitable for production." [source: beck-desiderata] § Properties
- Programmer ("unit") tests: "Give up tests being predictive and inspiring for being writable, fast, and specific"; acceptance tests trade speed and specificity for readability by non-programmers. [source: beck-desiderata] § Combinations

### Programmer test principles (Beck)

- Programmer tests are "an oracle providing feedback coding-decision-by-coding-decision." [source: beck-principles] § Programmer Tests
- On speed, Beck names sub-second as one discontinuity, ten seconds as long enough to glance away, and a minute as "a context switch" that tempts programmers to run tests less often. [source: beck-principles] § Programmer Tests
- Beck says "I liked the Facebook policy of simply deleting non-deterministic tests" and adds: "If you don't want to lose coverage, change the design so it's testable and write the test again." [source: beck-principles] § Programmer Tests
- An assertion that one object sends given messages to another in order is "basically the world's clumsiest programming language syntax." [source: beck-principles] § Programmer Tests
- "We don't get paid for tests, we get paid for code that a) works and b) can be changed", so "all else equal, less effort on tests is better". [source: beck-principles] § Programmer Tests
- Tests should be cheap to change; a single behaviour change that turns "a pile of red tests" makes tests "a parking brake on change." [source: beck-principles] § Programmer Tests
- Beck's summary: programmer tests should minimise waiting, run reliably, predict deployability, respond to behaviour changes, not respond to structure changes, and be cheap to write, read and change; some of these conflict, and weighing them is the programmer's job. [source: beck-principles] § Summary
- Where a test cannot satisfy the principles, Beck's remedy is to "imagine the design of the software under test that would enable you to write a test satisfying the principles of programmer tests." [source: beck-principles] § Space

### Writing unit tests (SWE at Google ch. 11-12, Vocke)

- Ch. 12 defines a brittle test as one "that fails in the face of an unrelated change to production code that does not introduce any real bugs". [source: swe-ch12] § Preventing Brittle Tests
- "the ideal test is unchanging": refactorings, new features and bug fixes should not require changing existing tests; only behaviour changes should. [source: swe-ch12] § Strive for Unchanging Tests
- Ch. 12 calls testing through public APIs "By far the most important way" to avoid brittleness, because "change that breaks a test might also break a user." [source: swe-ch12] § Test via Public APIs
- Interaction tests "check how a system arrived at its result, whereas usually you should care only what the result is", which makes them more brittle than state tests. [source: swe-ch12] § Test State, Not Interactions
- "rather than writing a test for each method, write a test for each behavior"; a behaviour is "any guarantee that a system makes about how it will respond to a series of inputs while in a particular state." [source: swe-ch12] § Test Behaviors, Not Methods
- A test is complete "when its body contains all of the information a reader needs" and concise "when it contains no other distracting or irrelevant information." [source: swe-ch12] § Make Your Tests Complete and Concise
- Test code should often be DAMP ("Descriptive And Meaningful Phrases"); "A little bit of duplication is OK in tests so long as that duplication makes the test simpler and clearer." DAMP complements DRY rather than replacing it. [source: swe-ch12] § Tests and Code Sharing: DAMP, Not DRY
- Google "strongly discourage[s] the use of control flow statements like conditionals and loops in a test" because complex test flows can contain bugs themselves. [source: swe-ch11] § Properties common to all test sizes
- Vocke advises against testing trivial code: "You won't gain anything from testing simple getters or setters or other trivial implementations (e.g. without any conditional logic)." [source: vocke-pyramid] § What to Test?
- Vocke treats an urge to test a private method as a design signal, usually a class doing too much, to be fixed by splitting the class. [source: vocke-pyramid] § But I Really Need to Test This Private Method

### Test doubles

- Meszaros's taxonomy as given by Fowler: dummy ("passed around but never actually used"), fake (working shortcut implementation), stub ("canned answers"), spy (stub that records calls), mock ("pre-programmed with expectations"). [source: fowler-test-double] § body
- "only mocks insist upon behavior verification"; the other doubles usually use state verification, and Meszaros calls a stub that verifies behaviour a Test Spy. [source: fowler-mocks-arent-stubs] § The Difference Between Mocks and Stubs
- Classical TDD uses "real objects if possible and a double if it's awkward to use the real thing"; mockist TDD "will always use a mock for any object with interesting behavior". [source: fowler-mocks-arent-stubs] § Classical and Mockist Testing
- Mockist tests are "more coupled to the implementation of a method", and this coupling "interferes with refactoring". [source: fowler-mocks-arent-stubs] § Coupling Tests to Implementations
- Ch. 13 does not use the five-way taxonomy. It names "three primary techniques" for test doubles: faking, stubbing and interaction testing. [source: swe-ch13] § Techniques for Using Test Doubles
- Ch. 13's order of preference: "A real implementation should be preferred over a test double", and "A fake is often the ideal solution if a real implementation can't be used". [source: swe-ch13] § TL;DRs
- A real implementation "is preferred if it is fast, deterministic, and has simple dependencies", for example value objects and collections. [source: swe-ch13] § How to Decide When to Use a Real Implementation
- Google calls its preference "classical testing" and finds mockist testing "difficult to scale". [source: swe-ch13] § Real Implementations (last paragraph, before "Prefer Realism Over Isolation")
- Fakes should be owned by the owners of the real code: "the team that owns the real implementation should write and maintain a fake." Create a fake "only at the root of the code that isn't feasible for use in tests", for example for the database API rather than for each caller. [source: swe-ch13] § When Should Fakes Be Written?
- A fake needs fidelity to the real implementation's API contracts only "from the perspective of the test". It "must have its own tests", and should fail fast on unsupported paths. [source: swe-ch13] § The Fidelity of Fakes; Fakes Should Be Tested
- Stubbing suits forcing a specific return value or error. "each stubbed function should have a direct relationship with the test's assertions", and many stubs signal overuse or an over-complex system under test. [source: swe-ch13] § When Is Stubbing Appropriate?
- Interaction testing is warranted only when state testing is impossible, or when "Differences in the number or order of calls to a function would cause undesired behavior". If a unit test can only use interaction testing, Google suggests "supplementing your test suite with larger-scoped tests that do perform state testing". [source: swe-ch13] § When Is Interaction Testing Appropriate?

### Flaky tests

- Google defines a flaky result as one where a test "exhibits both a passing and a failing result with the same code". [source: gtb-flaky-2016] § body
- In 2016 Google reported "a continual rate of about 1.5% of all test runs" flaky, with "Almost 16% of our tests" having some flakiness and the insertion rate matching the fix rate; "about 84% of the transitions we observe from pass to fail involve a flaky test". [source: gtb-flaky-2016] § body
- Google's mitigations include re-running failures, a flaky marking that reports a failure only after three consecutive failures, and auto-quarantine, which "could easily mask a real race condition or some other bug". [source: gtb-flaky-2016] § body
- Ch. 11 says Google's flaky rate "hovers around 0.15%", tests lose value as flakiness nears 1%, and rerunning "is only delaying the need to address the root cause". [source: swe-ch11] § Case Study: Flaky Tests Are Expensive
- Fowler: a non-deterministic test "passes sometimes and fails sometimes, without any noticeable change in the code, tests, or environment", and broad-scope tests are especially prone. [source: fowler-nondeterminism] § introduction
- Once people ignore one flaky failure, "a failure in the healthy deterministic tests will get ignored too". [source: fowler-nondeterminism] § Why non-deterministic tests are a problem
- Fowler's quarantine advice: "Place any non-deterministic test in a quarantined area. (But fix quarantined tests quickly.)", with a cap such as 8 tests or one week. [source: fowler-nondeterminism] § Quarantine
- Fowler names five causes (lack of isolation, asynchronous behaviour, remote services, time, resource leaks) and prescribes: "Never use bare sleeps to wait for asynchonous responses: use a callback or polling." [source: fowler-nondeterminism] § contents; Asynchronous Behavior
- "Always wrap the system clock, so it can be easily substituted for testing." Fowler prefers rebuilding the starting state over clean-up because a broken clean-up surfaces as another test's failure. [source: fowler-nondeterminism] § Time; Lack of Isolation

## Disagreements between sources

- **Doubles for databases or filesystems in unit tests.** Vocke: avoid hitting databases, the filesystem or HTTP in unit tests. Google: small tests may not touch disk or network, except an in-memory filesystem, but scope and size are separate. Fowler: doubles for external resources are "a useful guideline" but not "an absolute rule". Spotify uses a real database in its main suite. [source: vocke-pyramid] [source: swe-ch11] [source: fowler-unit-test] [source: spotify-honeycomb]
- **Mocks and solitary tests.** Fowler and Google prefer classical, sociable tests, and Beck calls ordered-message assertions "the world's clumsiest programming language syntax". Vocke says "it's not important to decide if you go for solitary or sociable unit tests" and uses both. Dodds says each mock removes "all confidence in the integration". [source: fowler-unit-test] [source: swe-ch13] [source: beck-principles] [source: vocke-pyramid] [source: dodds-write-tests]
- **Google's flaky rate.** The 2016 blog reports about 1.5% of test runs; ch. 11 (2020 book) says about 0.15%. [source: gtb-flaky-2016] [source: swe-ch11]

## Where this project departs from the subject

Not assessed: this page records practice only.

## Not covered

- Beck's two Medium posts refuse automated fetches; the claims here were read from copies the repository owner saved on 2026-12-09; a later refute pass checked them against those copies, not against the live pages.
- Gerard Meszaros's *xUnit Test Patterns* (xunitpatterns.com) was not read; the five-way double taxonomy comes from Fowler's summary.
- The Kent Beck source Vocke links for "don't test trivial code" was not followed.
- Whether Google's flaky rate fell between 2016 and 2020, or the two figures use different denominators, is not settled by either source.
