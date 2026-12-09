---
type: Reference
title: Test sizes, scopes and levels
description: What published testing practice says about classifying tests by size and scope, hermeticity, the mix of unit, integration and end-to-end tests, the level at which to test a behaviour, duplication across levels, larger tests, contract tests and end-to-end tests.
subject_version: "Software Engineering at Google (2020) ch. 11-14; martinfowler.com bliki and articles as of 2026-12; Google Testing Blog 2010 and 2015; Kent C. Dodds 2019-2021; Spotify Engineering 2018; J.B. Rainsberger 2009 (updated 2023); Bazel build and test encyclopedias as of 2026-12"
valid_for: "Published testing practice, 2010-2026"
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
  - id: swe-ch14
    title: "Software Engineering at Google, ch. 14 Larger Testing (Joseph Graves)"
    resource: https://abseil.io/resources/swe-book/html/ch14.html
    accessed: 2026-12-09
  - id: gtb-test-sizes
    title: "Test Sizes (Simon Stewart, Google Testing Blog, 2010-12-13)"
    resource: https://testing.googleblog.com/2010/12/test-sizes.html
    accessed: 2026-12-09
  - id: gtb-e2e-2015
    title: "Just Say No to More End-to-End Tests (Mike Wacker, Google Testing Blog, 2015-04-22) (read from a copy saved by the repository owner)"
    resource: https://testing.googleblog.com/2015/04/just-say-no-to-more-end-to-end-tests.html
    accessed: 2026-12-09
  - id: bazel-common-defs
    title: "Bazel Build Encyclopedia: Common definitions (size and timeout attributes; page lastModified 2026-10-20)"
    resource: https://bazel.build/reference/be/common-definitions
    accessed: 2026-12-09
  - id: bazel-test-encyclopedia
    title: "Bazel Test encyclopedia (page lastModified 2026-11-24)"
    resource: https://bazel.build/reference/test-encyclopedia
    accessed: 2026-12-09
  - id: fowler-test-pyramid
    title: "TestPyramid (Martin Fowler, bliki, 2012-05-01)"
    resource: https://martinfowler.com/bliki/TestPyramid.html
    accessed: 2026-12-09
  - id: fowler-unit-test
    title: "UnitTest (Martin Fowler, bliki, 2014-05-05)"
    resource: https://martinfowler.com/bliki/UnitTest.html
    accessed: 2026-12-09
  - id: fowler-integration-test
    title: "IntegrationTest (Martin Fowler, bliki, 2018-01-16, revised 2021-06-03)"
    resource: https://martinfowler.com/bliki/IntegrationTest.html
    accessed: 2026-12-09
  - id: fowler-contract-test
    title: "ContractTest (Martin Fowler, bliki, 2011-01-12)"
    resource: https://martinfowler.com/bliki/ContractTest.html
    accessed: 2026-12-09
  - id: fowler-test-shapes
    title: "On the Diverse And Fantastical Shapes of Testing (Martin Fowler, 2021-06-02)"
    resource: https://martinfowler.com/articles/2021-test-shapes.html
    accessed: 2026-12-09
  - id: vocke-pyramid
    title: "The Practical Test Pyramid (Ham Vocke, martinfowler.com, 2018-02-26)"
    resource: https://martinfowler.com/articles/practical-test-pyramid.html
    accessed: 2026-12-09
  - id: dodds-trophy
    title: "The Testing Trophy and Testing Classifications (Kent C. Dodds, 2021-06-03)"
    resource: https://kentcdodds.com/blog/the-testing-trophy-and-testing-classifications
    accessed: 2026-12-09
  - id: dodds-write-tests
    title: "Write tests. Not too many. Mostly integration. (Kent C. Dodds; page dated 2019-07-13)"
    resource: https://kentcdodds.com/blog/write-tests
    accessed: 2026-12-09
  - id: spotify-honeycomb
    title: "Testing of Microservices (André Schaffer, Rickard Dybeck, Spotify Engineering, 2018-01-11)"
    resource: https://engineering.atspotify.com/2018/01/testing-of-microservices
    accessed: 2026-12-09
  - id: rainsberger-scam
    title: "Beware the Integrated Tests Scam (was Integrated Tests Are a Scam) (J.B. Rainsberger, The Code Whisperer, 2009-04-05, updated 2023-04-26)"
    resource: https://blog.thecodewhisperer.com/permalink/integrated-tests-are-a-scam
    accessed: 2026-12-09
---

# Test sizes, scopes and levels

This reference records what published practice says about the kinds of
tests a suite contains: how Google classifies tests by size (resources) and
by scope (code verified), what hermeticity asks of every test, the competing
models for the mix of unit, integration and end-to-end tests, at which level
a behaviour should be tested and when the same behaviour may be tested twice,
and what larger, contract and end-to-end tests are for. How to write a single
unit test, test doubles and flaky tests are in the companion page
[`unit-test-design-and-doubles.md`](unit-test-design-and-doubles.md). Each
claim names its source and, after the marker, the section it was read in.
Quotes are verbatim.

## Scope

- Covers: test size and scope (Google), Bazel's size and timeout attributes,
  hermeticity, the pyramid, trophy and honeycomb mixes and the arguments for
  each, the level at which to test a behaviour, duplication across levels,
  integration and contract tests, larger and end-to-end tests, and where the
  sources disagree.
- Does not cover: how to write a unit test, test doubles, flaky tests (see the
  companion page), any particular test framework, CI configuration.
- Depended on by: No module depends on it; it records established practice as
  the basis for this project's test and CI guidance.

## Claims

### Test size (Google)

- Google classifies tests on two distinct dimensions: size, meaning "the resources that are required to run a test case", and scope, meaning "the specific code paths we are verifying". [source: swe-ch11] § Designing a Test Suite
- Size is determined "not by its number of lines of code, but by how it runs, what it is allowed to do, and how many resources it consumes." In brief, "small tests run in a single process, medium tests run on a single machine, and large tests run wherever they want". [source: swe-ch11] § Test Size
- Google sizes tests by resources rather than calling them "unit" or "integration" because "the most important qualities we want from our test suite are speed and determinism, regardless of the scope of the test." [source: swe-ch11] § Test Size
- Small tests must run in a single process, and "In many languages, we restrict this even further to say that they must run on a single thread"; no separate server process and no third-party program such as a database. [source: swe-ch11] § Small tests
- Small tests "aren't allowed to sleep, perform I/O operations, ... or make any other blocking calls" (footnote marker elided), so no network or disk access; such dependencies are replaced with test doubles. A footnote relaxes the disk rule: "Tests are allowed to access a filesystem if they use a hermetic, in-memory implementation." [source: swe-ch11] § Small tests, footnote 5
- Medium tests "can span multiple processes, use threads, and can make blocking calls, including network calls, to localhost", but may not call any other machine. The book calls network access to remote machines "far and away the biggest source of slowness and nondeterminism in most systems". [source: swe-ch11] § Medium tests
- Large tests remove the localhost restriction and are mostly reserved "for full-system end-to-end tests that are more about validating configuration than pieces of code", and for legacy components that cannot use test doubles. Teams "will frequently isolate their large tests from their small or medium tests, running them only during the build and release process". [source: swe-ch11] § Large tests
- Google has four sizes internally, small, medium, large and enormous; most of the book's descriptions of "large" apply to "enormous". [source: swe-ch11] footnote 4
- Google enforces sizes in tooling: for Java, a custom security manager fails any test tagged small that attempts a prohibited action such as opening a network connection. [source: swe-ch11] § Test sizes in practice
- The 2010 size table (small / medium / large) reads: network access No / localhost only / Yes; database No / Yes / Yes; file system access No / Yes / Yes; external systems No / Discouraged / Yes; multiple threads No / Yes / Yes; sleep statements No / Yes / Yes; system properties No / Yes / Yes; time limit 60 / 300 / 900+ seconds. [source: gtb-test-sizes] § table
- The 2010 post does not say whether its time limits apply per test case or per target; a commenter asked and the thread does not answer. [source: gtb-test-sizes] § table and comments
- The 2010 post maps sizes to scopes: "A Small test equates neatly to a unit test, a Large test to an end-to-end or system test". [source: gtb-test-sizes] § after the table
- Tests must run in any order, which "means that tests need high isolation --- you can't rely on some other test leaving data behind." [source: gtb-test-sizes] § closing paragraphs
- Google's large tests "have a default timeout of 15 minutes or 1 hour", and some run for hours or days. [source: swe-ch14] § What Are Larger Tests?

### Test size and timeout in Bazel

- Bazel's `size` attribute sets a test's assumed peak local resources and its default timeout: small 20 MB RAM, 1 CPU, short (1 minute); medium 100 MB, 1 CPU, moderate (5 minutes); large 300 MB, 1 CPU, long (15 minutes); enormous 800 MB, 1 CPU, eternal (60 minutes). The default size is "medium". [source: bazel-common-defs] § size
- Bazel maps sizes to scopes: "Unit tests are considered 'small', integration tests 'medium', and end-to-end tests 'large' or 'enormous'". [source: bazel-common-defs] § size
- Bazel applies the timeout per target, not per test case: "The timeout is for all tests in the BUILD target, not for each individual test." [source: bazel-common-defs] § size. The test encyclopedia agrees: "The whole test target (not individual methods or tests) is given a limited amount of time". [source: bazel-test-encyclopedia] § Role of the test runner
- The test encyclopedia gives the limits as short 60 s, moderate 300 s, long 900 s, eternal 3600 s. Size and timeout can be set independently. It recommends minimum durations (moderate 30 s, long 300 s, eternal 900 s), below which a test should declare a smaller timeout or size. [source: bazel-test-encyclopedia] § Role of the test runner

### Hermeticity

- Every test "should strive to be hermetic: a test should contain all of the information necessary to set up, execute, and tear down its environment." [source: swe-ch11] § Properties common to all test sizes
- Tests "should assume as little as possible about the outside environment, such as the order in which the tests are run", and should not rely on a shared database. [source: swe-ch11] § Properties common to all test sizes
- Ch. 13 names non-hermetic code as "A common cause of nondeterminism", and recommends a test double or a hermetic server instance whose life cycle the test controls. [source: swe-ch13] § Determinism

### Test scope and the recommended mix (Google)

- Narrow-scoped tests ("commonly called unit tests") validate a small part such as a class or method; medium-scoped ("integration tests") validate a few interacting components; large-scoped ones validate several distinct parts or emergent behaviour. [source: swe-ch11] § Test Scope
- Scope refers to the code "being validated, not the code that is being executed", and Google prefers "to keep the real dependencies in place when it is feasible to do so." [source: swe-ch11] § Test Scope
- Size and scope usually correlate but can diverge: a broad-scoped server-endpoint test can be small by doubling out-of-process dependencies, and a narrow UI-component test may need a browser and be medium. [source: swe-ch11] § Test Scope
- As "a very rough guideline", Google aims for about 80% narrow-scoped unit tests, 15% medium-scoped integration tests and 5% end-to-end tests, counted by test case. [source: swe-ch11] § Test Scope and Figure 11-3 caption
- Ch. 11 names two antipatterns: the "ice cream cone" (many end-to-end tests, few integration or unit tests) and the "hourglass" (many end-to-end and unit tests, few integration tests). The hourglass "occurs when tight coupling makes it difficult to instantiate individual dependencies in isolation." [source: swe-ch11] § Test Scope
- Larger tests "should not be viewed as a primary method for catching bugs" and act as sanity checks, while unit tests "cannot verify the interactions between components". [source: swe-ch11] § Test Scope
- Ch. 11 leaves the mix to context: a good suite blends sizes and scopes "appropriate to the local architectural and organizational realities." [source: swe-ch11] § Test Scope

### End-to-end tests and the feedback loop (Google Testing Blog, 2015)

- The post calls a strategy that "invests mostly in end-to-end tests" "one pervasive good idea that often fails in practice". Although end-to-end tests "do a better job of simulating real user scenarios, this advantage quickly becomes outweighed by all the disadvantages of the end-to-end feedback loop". [source: gtb-e2e-2015] § introduction; Unit Tests vs. End-to-End Tests
- Its worked example lists what went wrong with a nightly end-to-end suite: slow root-causing, partner and lab failures, smaller bugs hidden behind bigger ones, flakiness, and developers waiting until the next day to learn whether a fix worked. [source: gtb-e2e-2015] § Analysis
- "A failing test does not directly benefit the user"; a testing strategy is judged on how it enables developers to fix and prevent bugs, not only on how it finds them. [source: gtb-e2e-2015] § The True Value of Tests
- The ideal feedback loop is fast, reliable, and isolates failures. It is reached "By thinking smaller, not larger": unit tests first, for which "one tenth of a second is considered slow for unit tests". [source: gtb-e2e-2015] § Building the Right Feedback Loop; Think Smaller, Not Larger; Unit Tests
- "An integration test takes a small group of units, often two units, and tests their behavior as a whole"; the post prefers it over an end-to-end test that would detect the same integration bug. [source: gtb-e2e-2015] § Integration Tests
- "As a good first guess, Google often suggests a 70/20/10 split: 70% unit tests, 20% integration tests, and 10% end-to-end tests. The exact mix will be different for each team". [source: gtb-e2e-2015] § Testing Pyramid
- It names two antipatterns: the inverted pyramid or ice cream cone, and the hourglass, where a team "uses end-to-end tests where integration tests should be used". Its pyramid is "a simplified version of the testing pyramid from the opening keynote of the 2014 Google Test Automation Conference". [source: gtb-e2e-2015] § Testing Pyramid

### Distribution models: pyramid, trophy, honeycomb

- Fowler states the pyramid's essential point as "you should have many more low-level UnitTests than high level BroadStackTests running through a GUI." [source: fowler-test-pyramid] § opening
- Fowler credits the pyramid to Mike Cohn's 2009 book *Succeeding with Agile* ("Test Automation Pyramid"), first drawn with Lisa Crispin in 2003–4; Cohn's book itself was not read. [source: fowler-test-pyramid] § Etymology
- Fowler conditions the pyramid on cost: "If my high level tests are fast, reliable, and cheap to modify - then lower-level tests aren't needed." [source: fowler-test-pyramid] note 2
- Fowler says end-to-end, UI and customer-facing tests are "all orthogonal characteristics" that teams wrongly conflate. [source: fowler-test-pyramid] § body
- Vocke gives Cohn's layers as Unit Tests, Service Tests, User Interface Tests and keeps two rules from them: "Write tests with different granularity" and "The more high-level you get the fewer tests you should have". [source: vocke-pyramid] § The Test Pyramid
- Dodds presents the testing trophy (static, unit, integration, end-to-end) as "A general guide for the **return on investment**" of testing forms "with regards to testing JavaScript applications." [source: dodds-trophy] § embedded 2018 tweet
- Dodds's trophy definitions: unit tests test units "which either have no dependencies (collaborators) or which have those mocked for the test", and integration tests "test multiple units integrating with one another." [source: dodds-trophy] § body
- Dodds limits the trophy's scope: "think of it within the code of an individual codebase", considered "for monoliths not microservices or even serverless functions". His guiding principle is "The more your tests resemble the way your software is used, the more confidence they can give you." [source: dodds-trophy] § Conclusion
- Dodds advises spending "most (not all, mind you) of your effort" on integration tests, and says the biggest step toward more of them is "to stop mocking so much stuff." [source: dodds-write-tests] § Mostly integration; How to write more integration tests
- Spotify argues the pyramid "can be actively harmful" for microservices because "The biggest complexity in a Microservice is not within the service itself, but in how it interacts with others". [source: spotify-honeycomb] § Traditional test strategy
- Spotify's honeycomb says to "focus on Integration Tests, have a few Implementation Detail Tests and even fewer Integrated Tests (ideally none)." [source: spotify-honeycomb] § Microservices test strategy
- Spotify, citing Rainsberger's talk "Integrated Tests Are A Scam" (not checked), defines an integrated test as "A test that will pass or fail based on the correctness of another system." [source: spotify-honeycomb] § Integrated Tests
- Spotify's "integration tests" spin up the service's own database, start the service, and query its real API. Spotify accepts slower execution ("from milliseconds to a few seconds") and, in its event-consuming example, less precise failure location in return. [source: spotify-honeycomb] § Integration Tests
- Spotify keeps Implementation Detail Tests "for parts of the code that are naturally isolated and have an internal complexity of their own", such as log parsing, and treats the microservice as "our new Unit", which is why it avoids the term unit test for microservices. [source: spotify-honeycomb] § So, when to use Implementation Detail Tests?; Final Thoughts
- Fowler infers that honeycomb advocates mean solitary unit tests by "unit test" and sociable unit tests by "integration test" ("From this I infer"), which he says makes the dispute "moot". [source: fowler-test-shapes] § body
- Fowler's bigger objection is the one in Justin Searls's quote, also quoted by Dodds: percentage debates are "a distraction", and teams should write tests that "run quickly & reliably, and only fail for useful reasons." [source: fowler-test-shapes] § closing; [source: dodds-trophy] § body

### Integrated tests (Rainsberger)

- Rainsberger's article defines an integrated test as "any test whose result (pass or fail) depends on the correctness of the implementation of more than one piece of non-trivial behavior". [source: rainsberger-scam] § body
- His core claim: integrated tests "pose a significant risk to the health of your code base", because the code paths through a layered system multiply; his worked example needs "At least 10,000. Maybe a million." tests to cover them, so teams write a small fraction and get "a false sense of security". [source: rainsberger-scam] § body
- In a 2023 update he keeps the argument ("I still broadly agree with the content of this article") but no longer likes its style ("too abrasive and judgmental") and retitled the post "Beware the Integrated Tests Scam"; on 2010-03-01 he had changed "integration tests" to "integrated tests" in the text. [source: rainsberger-scam] § UPDATE preamble

### The level at which to test a behaviour, and duplication across levels

- Google encourages engineers "to always write the smallest possible test for a given piece of functionality." [source: swe-ch11] § Test Size
- Vocke's two rules: "If a higher-level test spots an error and there's no lower-level test failing, you need to write a lower-level test" and "Push your tests as far down the test pyramid as you can". [source: vocke-pyramid] § Avoid Test Duplication
- Vocke: "If you have tested all conditions confidently on a lower-level test, there's no need to keep a higher-level test in your test suite." But "If a higher-level test gives you more confidence that your application works correctly, you should have it", covering only "the part that the lower-level tests couldn't cover." [source: vocke-pyramid] § Avoid Test Duplication
- Fowler: before fixing a bug exposed by a high-level test, "you should replicate the bug with a unit test", because such a failure also means a missing or incorrect unit test. [source: fowler-test-pyramid] § closing
- A support library owned by one team but meant for general use should be tested directly; this "will usually create some redundancy in testing" with its users' tests, and "such redundancy can be valuable". [source: swe-ch12] § Test via Public APIs
- Vocke stages a pipeline by "speed and scope", not by test type, so fast narrow integration tests may run alongside unit tests. [source: vocke-pyramid] § Putting Tests Into Your Deployment Pipeline
- Google's "Beyoncé Rule" for what to test: "test everything that you don't want to break", including performance, accessibility, security and failure handling. [source: swe-ch11] § The Beyoncé Rule
- Google recommends measuring coverage "only ... from small tests to avoid coverage inflation". A coverage bar such as 80% tends to be treated "like a ceiling" rather than a floor. [source: swe-ch11] § A Note on Code Coverage
- Dodds calls mandated 100% coverage "a really bad idea" because of diminishing returns past "much beyond 70% (I made that number up... no science there)". [source: dodds-write-tests] § Not too many.

### Integration and contract tests

- Fowler distinguishes "narrow integration tests", which exercise only the code that talks to a separate service using test doubles, from "broad integration tests", which "require live versions of all services". A third usage: writers who define unit tests as solitary use "integration test" to mean sociable unit tests. [source: fowler-integration-test] § body
- Narrow integration tests plus contract tests can give confidence "without ever running tests against a real instance of that service"; any remaining end-to-end test is "only a final smoke test with a very limited range of paths tested." [source: fowler-integration-test] § body
- Fowler's contract tests "check that all the calls against your test doubles return the same results as a call to the external service would". They follow the external service's rhythm of change ("Often running just once a day is plenty"), and a failure "shouldn't necessarily break the build". [source: fowler-contract-test] § body
- Fowler also recommends moving to consumer-driven contracts by "letting the supplier team have copies of your contract tests so they can run them as part of their build pipeline". [source: fowler-contract-test] § body
- In ch. 13, contract tests are tests "against the API's public interface" run "against both the real implementation and the fake", and "they need to be run only by the owners of the fake". [source: swe-ch13] § Fakes Should Be Tested
- Vocke's consumer-driven contract tests: "consumers of an interface write tests that check the interface for all data they need", and "The providing team runs the CDC tests continuously and keeps them green". [source: vocke-pyramid] § Contract Tests
- Spotify says its integration-test fixtures "will also be the basis for when we take the leap to Consumer-driven Contract Based Testing (e.g. PACT)", a planned step; it does not say who would run them. [source: spotify-honeycomb] § Integration Tests

### Larger tests (SWE at Google ch. 14)

- "The primary reason larger tests exist is to address fidelity", which means how far "a test is reflective of the real behavior of the system under test". [source: swe-ch14] § Fidelity
- Ch. 14 lists gaps unit tests leave: unfaithful doubles, configuration issues, behaviour under load, unanticipated behaviours and inputs, and emergent behaviours (the "vacuum effect"). [source: swe-ch14] § Common Gaps in Unit Tests
- On mocks: the engineer writing the mock "usually did not write the thing being mocked and can be misinformed about its actual behavior", and "mocks become stale". [source: swe-ch14] § Unfaithful doubles
- "configuration changes are the number one reason for our major outages", and "Unit tests alone cannot verify this compatibility." [source: swe-ch14] § Configuration issues
- Larger tests are few because they often break the developer-friendly properties of reliable, fast and scalable, and they add ownership ("Without clear ownership, a test rots") and "standardization (or the lack thereof)" problems. [source: swe-ch14] § Why Not Have Larger Tests?
- "Even for integration tests, smaller is better—a handful of large tests is preferable to an enormous one". Ch. 14 suggests chaining pairwise integration tests through persisted outputs. [source: swe-ch14] § Tip: "The Smallest Possible Test"

## Disagreements between sources

- **Mix of levels.** Google's book (about 80/15/5 by count) and Vocke ("Write lots of small and fast unit tests") favour unit tests. Dodds favours integration tests for JavaScript in a single codebase. Spotify favours integration tests for microservices and says the pyramid "can be actively harmful" there. [source: swe-ch11] [source: vocke-pyramid] [source: dodds-write-tests] [source: dodds-trophy] [source: spotify-honeycomb]
- **Google's own ratio.** The 2015 Google Testing Blog post suggests 70/20/10 as "a good first guess" and adds "The exact mix will be different for each team". SWE ch. 11 (2020) gives about 80/15/5 as "a very rough guideline". [source: gtb-e2e-2015] [source: swe-ch11]
- **Definitions in the mix debate.** Fowler says the pyramid-versus-honeycomb discussion is "rendered opaque by the fact that it's not clear what people see as the difference between unit and integration tests", and infers that honeycomb advocates mean solitary unit and sociable unit tests (his inference, not their statement). Dodds's "unit" tests test units that have no collaborators or have them mocked. Spotify's "integration test" runs one service with its own real database, and its "unit" is the whole microservice. Google's "unit" is defined by public API scope and keeps real dependencies where feasible. [source: fowler-test-shapes] [source: dodds-trophy] [source: spotify-honeycomb] [source: swe-ch11] [source: swe-ch12]
- **"Integration test" has at least three meanings.** Fowler gives three: narrow, broad, and sociable unit tests. Vocke uses the narrow meaning, one integration point at a time, with doubles for separate services but real local databases and filesystems ("spin up a local MySQL database, test against a local ext4 filesystem"). Google uses medium scope, a few interacting components. Spotify separates "integration" from "integrated" tests. [source: fowler-integration-test] [source: vocke-pyramid] [source: swe-ch11] [source: spotify-honeycomb]
- **"Integrated test" wording.** Spotify, citing Rainsberger's talk, defines it by dependence on "another system"; Rainsberger's written article defines it by dependence on "more than one piece of non-trivial behavior". [source: spotify-honeycomb] [source: rainsberger-scam]
- **"Contract test" differs by source.** Fowler: periodically check doubles against the external service, outside the main pipeline, and move toward consumer-driven contracts the supplier runs. SWE ch. 13: one public-API suite run against both the real implementation and the fake, by the fake's owners. Vocke: consumer-driven contracts run continuously by the provider. Spotify names consumer-driven contracts (Pact) only as a planned next step. [source: fowler-contract-test] [source: swe-ch13] [source: vocke-pyramid] [source: spotify-honeycomb]
- **Redundancy across levels.** Vocke deletes higher-level tests whose conditions are covered lower down. Ch. 12 says redundancy between a support library's tests and its users' tests "can be valuable". Dodds says testing units together means "you often don't need to bother testing them in isolation". [source: vocke-pyramid] [source: swe-ch12] [source: dodds-write-tests]
- **Small test means unit test?** The 2010 blog says small "equates neatly to a unit test" and marks threads and file system access "No" for small tests; Bazel maps unit tests to small. The book treats size and scope as separate axes, allows an in-memory filesystem, and puts the single-thread rule at "many languages". [source: gtb-test-sizes] [source: bazel-common-defs] [source: swe-ch11]
- **Time limits.** The 2010 blog gives 60/300/900+ seconds for small/medium/large. Bazel uses 60/300/900/3600 s for short/moderate/long/eternal, the defaults for small/medium/large/enormous, and applies them to the whole test target. Ch. 14 says Google's large tests "have a default timeout of 15 minutes or 1 hour". [source: gtb-test-sizes] [source: bazel-common-defs] [source: bazel-test-encyclopedia] [source: swe-ch14]

## Where this project departs from the subject

Not assessed: this page records practice only.

## Not covered

- Mike Cohn's *Succeeding with Agile* (2009) was not read; the original pyramid layers and wording come here only through Fowler, Vocke and the SWE book.
- Rainsberger's talk "Integrated Tests Are A Scam", on which Spotify bases its definition, was not checked; only his written article was read.
- The opening keynote of GTAC 2014, which the 2015 post credits for its pyramid, was not read.
- Whether the 2010 blog's 60/300/900+ limits applied per test case or per target inside Google at the time is unsettled; Bazel answers this only for Bazel. Google-internal, non-Bazel limits were not found.
- No source read here gives empirical evidence that one distribution shape (80/15/5, 70/20/10, trophy, honeycomb) yields fewer defects than another. Dodds quotes Tim Bray that testing tenets are not "scientific knowledge"; Bray's article "Testing in the Twenties" was not read.
- "Test what can break" as a phrase was not found. The closest are Google's Beyoncé Rule and Vocke's advice against testing trivial code, which Vocke attributes to Kent Beck through a link that was not followed.
