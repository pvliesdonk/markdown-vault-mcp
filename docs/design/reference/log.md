# Reference research log

## 2026-12-31

- Updated: [How GitHub stacks pull requests](github-stacks.md) for #3266, from
  GitHub's product documentation at 4810584f and the merge of stack 3261:
  auto-merge covers a stack, bypass covers its lowest pull request, and a moved
  trunk asks for a rebase, whose commits are signed. The claims cited
  to the extension's FAQ were compared with that documentation; the others stay
  those of 2026-12-26 and 2026-12-27. Next review: 2027-06-26.
- Updated: [What GitHub and GitLab do after a failed webhook delivery](webhook-delivery-failures.md)
  for #3238: the handler now answers before it pulls, as both hosts advise. No
  claim about the hosts changed.
- Added: [What GitHub and GitLab do after a failed webhook delivery](webhook-delivery-failures.md)
  for #3209, from GitHub's documentation and GitLab's documentation and source
  at 85d5eb1a. Next review: 2027-06-30.
- Updated: [Python packaging boundaries](python-packaging-boundaries.md) for
  #2019, with which uv versions take a release candidate that only another
  package requires. Observed; the page's other claims keep their dates.
- Updated: [Python frontmatter serialization and mapping order](python-frontmatter-pyyaml.md)
  for #3071, from the installed python-frontmatter 1.3.0: a block that is not a
  mapping is dropped without an error.

## 2026-12-30

- Updated: [Publishing the same release a second time](repeated-publishing.md)
  and [GitHub Actions CI mechanics](github-actions-ci-mechanics.md) for #3186:
  the publish action more than once in a job, and the order of matrix jobs.
- Updated: [Python frontmatter serialization and mapping order](python-frontmatter-pyyaml.md)
  for #2951, from the locked source distributions: which property names
  python-frontmatter's `Post` cannot take. The older claims were read again in
  PyYAML 6.0.5, which replaced 6.0.3. Next review: 2027-06-30.
- Updated: [Python packaging boundaries](python-packaging-boundaries.md) for
  #3186, with what uv 0.14.0 does with an exact pin between two members of a
  workspace. Observed, not read in uv's documentation; the page's other claims
  stay those of 2026-11-03.
- Added: [Publishing the same release a second time](repeated-publishing.md)
  for #3195, from the source of PyPI, twine, knope and the MCP Registry and
  from GitHub's documentation. Observed: knope's repeated `tag-release`.
- Updated: [CommonMark and GitHub Flavored Markdown](commonmark-gfm.md) for
  #3206, from the markdown-it-py 4.4.0 changelog: the time a crafted tag took
  before 4.4.0, and which whitespace a tag may hold. Both observed on 3.0.0 and
  4.4.0. The page's other observations stay those of 3.0.0.
- Updated: [FastMCP 4 protocol and server behaviour](fastmcp-4.md) for #3203,
  from PrefectHQ/fastmcp#7785: from 4.2.12 on, the server refuses to ask for
  input the client did not declare. Observed: both refusals' texts, on 4.2.11
  and 4.2.12, and the error code on 4.2.12.
- Updated: [GitHub planning objects](github-planning-objects.md) for #3191, with
  what fastmcp-server-template#910 found: `state_reason` and `merged_at` on
  listed members, and a filtered listing that missed members the milestone
  counted. Observed there on 2026-12-05, not repeated here.
- Added: [Bracket sets in Python's fnmatch](python-fnmatch-sets.md) for #3180,
  from the documentation and `Lib/fnmatch.py` of Python 3.11 and 3.14.
  Next review: 2027-12-30.

## 2026-12-27

- Updated: [GitHub repository rulesets, as the protection files use them](github-rulesets.md)
  after bootstrap run 52145250825 applied the epic's files from `main`.
  Observed with `GET` calls only: `protect-main` reads
  `pull_requests_only` for the owner and `protect-integration-branches`
  reads `never`. Observed too: an update with an empty bypass list removed
  the admin entry and the read endpoint returns the empty list. Observed as
  well: the update endpoint took the app id on each required check. The
  script of #2935 reports no difference. Still unverified: a direct push
  to `main` by the owner. Still unverified too: the first run of the weekly
  workflow with `RELEASE_TOKEN`.
  Next review: 2027-06-27.
- Updated: [How GitHub stacks pull requests](github-stacks.md) with the merge
  of stack 2973 into an integration branch. Observed: 23 squash commits in
  20 seconds with every base kept. Observed too: the issues its bodies name
  closed only when the merge commit of #3019 reached `main`. Observed as
  well: each rule suite of that merge names a two-parent commit with the
  tree of the squash commit. Unverified: why a suite names that commit.
  Next review: 2027-06-26.
- Corrected: [claude-code-action: how a run ends, subprocess isolation and the action's commits](claude-code-action-run.md)
  named `AGENTS.md` for the rule on a verdict. That rule is in
  `docs/contribute/work-states.md` since #2985.
- Updated: [GitHub repository rulesets, as the protection files use them](github-rulesets.md)
  for the weekly check of #2935. Added "Comparing the live state with the
  files". Observed with `GET` calls only: the files on `main` match the live
  state, and the files of the epic's branch differ from it in nine places.
  Observed too: a bootstrap run whose last `PATCH` named the About fields
  left `allow_auto_merge` on. Observed as well: a request without a token
  gets a ruleset without its bypass list. Unverified: what the read
  endpoint returns for an empty bypass list.
  Next review: 2027-06-27.
- Updated: [GitHub repository rulesets, as the protection files use them](github-rulesets.md)
  for #2935. `.github/repository-settings.json` holds the repository's
  merge settings. Read: GitHub's REST reference for repositories. Added
  under "Merge methods": the settings that offer each method and
  auto-merge with their defaults. Added too: the values the default
  title and message of a squash commit and of a merge commit take.
  Observed: the live repository reads the eight values the file states. Unverified: that a `PATCH` leaves a setting it
  does not name as it was.
  Next review: 2027-06-27.
- Updated: [GitHub repository rulesets, as the protection files use them](github-rulesets.md)
  for #2934. `protect-integration-branches.json` names no bypass actor.
  Read: GitHub's page of available rules and its REST references for
  rules and for rule suites. Observed in the rule suites of the past
  month: each of four integration branches was created with every rule
  passing, and each of six direct pushes of a merge of `main` was let
  through on the bypass. Corrected: the response schema does describe
  `current_user_can_bypass`. Unverified: that an update with an empty
  `bypass_actors` removes the admin entry, that a branch can still be
  created once it has, and that **Update branch** is then refused.
  Next review: 2027-06-27.
- New: [Which styles Vale applies to a file](vale-format-sections.md) for
  #3006. `.vale.ini` gains a last section that takes the agent skills out.
  Read: Vale's documentation for `.vale.ini` and for `BasedOnStyles`.
  Read too: its page for `IgnoredPaths`. Observed with Vale 3.14.2 and
  3.33.1: an empty `BasedOnStyles` in the last matching section leaves a
  file without alerts, a header needs a leading `**/` to match an absolute
  path, and a run from inside a skill directory is not matched. Vale 3.14.2
  keeps a rule an earlier section switched on by name, and it ignores
  `IgnoredPaths` without an error.
  Next review: 2027-06-27.
- New: [How Vale resolves and installs style packages](vale-style-packages.md)
  for #2939. `.vale.ini` named three packs by bare name, and a fresh
  checkout received a `proselint` release the pinned Vale refuses. Read:
  Vale's documentation for the `Packages` key and the package library's
  `library.json`. Observed: a bare name maps to the `releases/latest`
  download of the pack. Vale 3.14.2 exits 2 on `proselint` v0.4.0, v0.4.1
  and v0.4.2 and loads v0.3.4, `Google` v0.7.2 and v0.8.0, `write-good`
  v0.4.1 and v0.5.2. Not covered: which Vale release first loads
  `proselint` 0.4.
  Next review: 2027-06-27.
- New: [Which pull request GitHub lists for a commit](github-commit-pull-requests.md)
  for #2936. `scripts/check_merge_method.py` decides from this answer
  whether a merge commit on `main` is allowed. Read: GitHub's REST
  reference for commits and for pull requests. Observed on four merge
  commits of `main`: the list holds the pull request merged as the commit
  and no open one, and it is empty for a merge made by hand. Unverified:
  that a deleted fork shows as a `null` head repository.
  Next review: 2027-06-27.
- New: [GitHub repository rulesets, as the protection files use them](github-rulesets.md)
  for #2936. The page follows the one in the work-lifecycle kit
  (`pvliesdonk/claude-plugins` at 1d27c2c) written on 2026-12-17. Each
  claim kept from it was read again in GitHub's REST reference and its two
  ruleset guides. Each observation was made again on this repository's
  four live rulesets with read-only calls. One claim changed its marker:
  the kit's page had it as unverified that a status from any poster
  satisfies a required check that names no app. It now follows from
  GitHub's page of available rules taken with the `integration_id`
  parameter and cites both. Added here: the allowed merge methods of the
  pull request rule and the admin role's id as GraphQL returns it. Added
  too: which branch names a pattern matches and what the list and update
  endpoints return and take. `refs/heads/integration/**` does not match a
  branch name with a second slash after the prefix. The REST reference is
  at API version 2026-03-10 while `gh` calls version 2022-11-28. Left out:
  the kit's claims on code scanning merge protection because no ruleset
  here uses that rule. Left out too: its claim on the `allow_update_branch`
  setting with the source it cited because nothing here sets it. The
  up-to-date requirement stays on the integration-branches page.
  Next review: 2027-06-27.
- Updated: [Pull request size and review effectiveness](pull-request-size.md)
  for #2929. The page now follows the copy in the work-lifecycle kit
  (`pvliesdonk/claude-plugins` at 1d27c2c). That copy was ported from this
  page. The kit's log has its refute pass of 2026-12-16: the sources read
  and the corrections made. Kept from this repository's page: the scope
  paragraph and the list of dependents. The words "this project's own
  history" stay too where the kit's copy names the repository it was
  written in. On 2026-12-27 a second agent read the claims that differ from
  the October page against their sources again. Two were out of reach:
  Graphite's post still returns 404 and the sentence on Graphite's guides
  names no source. Four claims of the kit's copy did not match and are
  corrected here. One is on SmartBear's page. The kit's copy said it gives
  none of the Cisco study's figures; it gives three of them and leaves out
  the study's size and duration. The others are on Kudrjavets 2022. The
  medians that "differ by approximately two times" are those with and
  without outliers. The sentence on "orders of magnitude" and the finding
  on size and time to merge now carry the paper's own words. The kit's copy
  still has those four (`pvliesdonk/claude-plugins` issue 64). The
  SmartBear and Kudrjavets sources have the new access date because every
  claim citing them was read again; the other sources keep 2026-12-16. Not
  read again: the claims that did not change and what Claude Code's page
  said in October. The page is now `stable`. The kit promoted it after its
  pass and the page's account of the rule's revision on 2026-10-21 is the
  project report the October entry waited for. Next review: 2027-06-16.
- Updated: [GitHub and git behaviour behind integration branches](github-integration-branches.md)
  for #2368. The page said a closing keyword in a child pull request "links
  the issue"; GitHub's page says no link is created, and two open children
  confirm it. GitHub's page was read again for this section only, so only
  that source has a new access date. New claims: a keyword in a commit
  message closes the issue when the commit reaches the default branch, and
  this repository's squash commits carry the pull request body. The merge
  of `integration/028-git-contracts` (#2730) shows both end to end. A
  keyword counts where the sentence says the issue stays open, and with a
  colon after it: GitHub's page gives the colon form, and a commit of
  2026-08-31 on `main` closed an issue that way. Unverified: the same after
  a rebase of the integration branch, and what a squash of the final pull
  request would lose. The page's other sections were not read again, and
  its review date stays 2027-03-26.

## 2026-12-26

- New: [pre-commit and the refs of a push](pre-commit-pre-push.md) for #2937.
  The sources are git's own manual page for hooks, pre-commit's
  documentation, and four files of pre-commit 4.7.0 downloaded at the tag
  and compared with the installed package. The observations come from a
  throwaway clone in which a configured hook and a legacy hook each printed
  what they were given. One agent wrote the claims and ran the refute pass.
  A search found every cited quotation and name in the sources. How
  pre-commit behaves when it is set up through git's configuration instead
  of a hook script is marked unverified. The review of the pull request
  asked about versions below the locked one: `hook_impl.py` at 3.0.0, the
  floor in `pyproject.toml`, was compared with 4.7.0 function by function.
  Next review: 2027-06-26.
- Updated: [How GitHub stacks pull requests](github-stacks.md) for #2933.
  Stack 2973 is the first one here whose trunk is an integration branch.
  Linking it left the bottom pull request's base alone and started CI on the
  upper one. Three claims gained that observation. One claim is new: the
  bottom pull request got no new run. What remains uncovered is the merge of
  such a stack.
- New: [How GitHub stacks pull requests](github-stacks.md), for #2932. The
  sources are a downloaded copy of the `gh-stack` documentation and of three
  source files of the extension at the commit its default branch had that
  day (80b6d6e). The observations are this repository's own two cases. One
  is the unlinked chain #2688 and #2689, whose upper merge never reached
  `main`. The other is stack 2947, linked with the extension and merged
  whole. The work-lifecycle kit's page (`pvliesdonk/claude-plugins` at
  1d27c2c) gave the questions; every claim was read again in the sources. One agent wrote the claims and
  ran the refute pass, in the same session, and a search found all 40 cited
  quotations and section names. A second agent then read every sourced
  claim against its source; five claims that a source supported only in
  part were narrowed or given the source that carries them, and one
  behaviour of git was added: `git rebase --update-refs` leaves out a
  branch checked out in another worktree. The review of the pull request
  (#2968) then had the claim on `link --base` split in two, one for a
  list of pull requests and one for a stack number. The REST calls that create, extend and
  dissolve a stack were not made here, and no partial merge has been seen:
  both are marked unverified. A stack on an integration branch is not
  covered yet.
  Next review: 2027-06-26.
- New: [claude-code-action: how a run ends, subprocess isolation and the action's commits](claude-code-action-run.md),
  for #2930. It carries over the page of the work-lifecycle kit
  (`pvliesdonk/claude-plugins` at 1d27c2c) and adds how a run ends: the
  action's outputs, the Claude Code it installs, tag mode under
  `track_progress`, and the early end of a run with background agents. Every
  claim with a source was read again in the downloaded tree of the pinned
  commit (bbf0250c), in downloaded copies of Claude Code's environment and
  sandbox pages, and in the text of the action's issue 1499; one agent wrote
  the claims and ran the refute pass, in the same session, and a search found
  all 67 quotations and code fragments. Two later passes the same day each
  corrected a claim after a review. Every unsuccessful ending of a session
  fails the step, so two endings, not three, leave a step green without a
  review. And a calling workflow cannot read the output that marks the
  workflow-validation skip, because the composite action does not declare
  it; the first page's sentence on that output was corrected with it. The
  kit's four observations of runs
  were not repeated here and are marked unverified, each with the run that
  would settle it. The first run of `claude-code-review.yml`, on the pull
  request that adds it (#2948), was read afterwards: the action declined to
  sign in, its step succeeded, and the job left its notice and ended green.
  That run also settles what the token endpoint compares, on the first
  page. No review has run yet.
  Next review: 2027-06-26.
- Updated: [claude-code-action: how a run ends, subprocess isolation and the action's commits](claude-code-action-run.md),
  for #2940. The first two reviews by `claude-code-review.yml` ran, on
  #2958 and #2968, and both reached a report with a verdict. Their logs
  settle the claim that a review with background tasks disabled runs to
  its report on Claude Code 2.1.345. That claim was marked unverified. One
  claim is new: the review of #2968 applied sections of `REVIEW.md` that the
  workflow's prompt does not name. "Not covered" now names two things those
  runs do not show. One is whether the session starts the skill's agents.
  The other is a review with another verdict or with inline comments. The
  review of this change (#2971) was the third to run; its figures and one
  sentence of its report were added afterwards.
- New: [claude-code-action: who may start a run, forks, tokens and tools](claude-code-action.md),
  for #2931. Read the action's source and `docs/security.md` at the commit
  `.github/workflows/claude.yml` pins (bbf0250c), from a downloaded copy of
  that commit's tree. One agent wrote the claims and ran the refute pass, in
  the same session: a search of that tree found every quotation and every
  cited code fragment. Two claims about Anthropic's token endpoint stay
  unverified: whether it narrows a requested permission, and what its
  workflow validation compares. A second pass the same day added what
  Claude Code reads and runs without a rule,
  from its permissions and environment-variable pages, and matched each
  quotation against downloaded copies of those pages; they describe the
  current release, so the page marks as unverified that they held in the
  pinned 2.1.197. No run of the read-only job has been observed. Next
  review: 2027-06-26.

## 2026-12-10

- New: [OpenSSF Best Practices criteria on tests](openssf-best-practices-testing.md),
  for #2780. Read the criteria's text and categories from the badge
  project's source files, pinned to commits (`criteria/criteria.yml` at
  880f1cb, `config/locales/en.yml` at 5ea0f48), and cross-checked them with
  the published criteria pages. The refute pass re-matched every quotation
  against the source text and every level and category against
  `criteria.yml`, and corrected one quotation. Next review: 2027-06-10.

## 2026-12-09

- New: six pages on testing and CI practice, researched as practice in
  general rather than for a module:
  [Test sizes and test levels](test-sizes-and-levels.md),
  [Unit test design and test doubles](unit-test-design-and-doubles.md),
  [pytest test design](pytest-test-design.md),
  [Property-based testing, coverage and mutation testing in Python](python-property-and-coverage-testing.md),
  [CI pipeline design](ci-pipeline-design.md) and
  [GitHub Actions CI mechanics](github-actions-ci-mechanics.md).
  Three research passes read the primary sources; three independent refute
  passes re-fetched every cited source; a final pass checked the claims added
  after the first refute. Kent Beck's "Test Desiderata" and "Programmer Test
  Principles" and the Google Testing Blog's "Just Say No to More End-to-End
  Tests" refuse automated fetches, so they were read from copies the
  repository owner saved. Next review: 2027-06-09 for the tool and GitHub
  pages, 2027-12-09 for the others.
- [Git plumbing for a merge computed away from the working tree](git-merge-plumbing.md) and [Git push, credentials and remotes](git-push-and-remotes.md): claims added for #2771 about a branch with no commit yet and a remote with no branch yet — what `rev-parse HEAD`, `merge --ff-only`, `fetch` and the first `push` do there, and that two root commits are unrelated histories. Observed on git 2.56.0 with a clone of an empty bare repository, and pinned by tests; no existing claim changed.
- [Git plumbing for a merge computed away from the working tree](git-merge-plumbing.md): the unrelated-histories claim extended for #2502 and #1313 — `merge-tree --write-tree -z` writes no tree and exits 128, and `merge-base` on the same two revisions exits 1 and prints nothing. Observed on git 2.56.0 and pinned by a test; the engine tells an unrelated history from any other failed merge by those exit statuses.
- [Open Knowledge Format v0.3](okf-v0.3.md): a claim added for #2502, quoting §9's "Log entries are prose" from the pinned `SPEC.md` and pinned by the tests of the seeded change log, which no longer writes a revision identifier on each line.
- `git-history-queries.md`: a claim added for #2767 — `log`'s default order can print a file's creation before an older commit on a merged line; `--topo-order` does not. Observed on git 2.56.0 and pinned by a test.

## 2026-12-08

- [Git staging, commits and rebase state](git-staging-and-commits.md): the
  rebase mechanics in `git/conflict.py` were removed (#2743), so the page's
  consumer for rebase state is now the unfinished-operation check in
  `git/_cli_engine.py`. The two pins on tests of the removed
  `rebase_in_progress` were retargeted to tests of that check. The claim
  about `diff --name-only -z --diff-filter=U` lost its pin, because no code
  runs that command any more; the claims about `REBASE_HEAD:<path>`, the
  swapped sides of a rebase and `rebase --continue` stay as facts about git
  that no code depends on. No claim about git changed.
- [Git push, credentials and remotes](git-push-and-remotes.md) and the
  bundle index: `conflict.py` is no longer listed as a consumer; the
  `--git-path` claim is read by `git/_cli_engine.py`. No claim changed.
- [obsidian-git and isomorphic-git in a shared vault](obsidian-git.md): the
  departures paragraph said the server's pull rebases; it has merged since
  #2742.

## 2026-12-07

- New: [Git plumbing for a merge computed away from the working tree](git-merge-plumbing.md),
  for #2737. Read the manual pages installed with git 2.56.0 for
  `merge-tree`, `commit-tree`, `merge`, `githooks` and `gitattributes`, and
  the 2.38.0 release notes and `merge-tree` page; observed each claim on
  git 2.56.0 with git-lfs 3.8.1 in scratch repositories. The refute pass
  dropped a table column that restated messages as tree contents, moved the
  stage numbering from sourced to observed, and replaced a two-step
  inference about a rebase stopped at `edit` with a direct run, and re-ran
  two claims no run had shown: `Auto-merging` on a cleanly merged file, and
  a checkout that fails part-way, which leaves files half-updated. Four
  claims stay `[unverified]`: an unfetched LFS object at the advance, what a
  reader sees while the checkout is written, what git older than 2.38
  prints, and whether the `-z` layout changed since 2.38. No claim has a
  pin, because no code depends on the page yet. Next review: 2027-06-07.
- Updated the same page with #2741, which is the first code to depend on
  it: pins for the claims `integrate`, `record_integration` and the merged
  pull rely on; what git 2.37 does with `merge-tree --write-tree`, read from
  its source (`argc != 4` prints the usage and exits 129) and still not run;
  the `-z` output of a clean merge; a `CONFLICT` record that names a path
  with no file line; separate author and committer through the environment;
  and what the engine does differently from git. The added claims were
  checked again against the source lines and the probe runs by the agent
  that wrote them, which is the second `verified` entry.
- New: [Git plumbing for recording handed bytes](git-recording-plumbing.md),
  for #2727. Read the manual pages installed with git 2.56.0 for
  `hash-object`, `update-index`, `read-tree`, `commit`, `check-ignore`,
  `githooks` and `gitattributes`, and observed each claim on git 2.56.0 with
  git-lfs 3.8.1 in scratch repositories; the concurrency facts are cited
  from research #2728. The refute pass re-read each quotation against the
  page it came from, and corrected two. One claim stays
  `[unverified]` (the null object name in a SHA-256 repository), the
  timings are single runs, and nothing
  was run on Windows. Next review: 2027-06-07.
- [Git staging, commits and rebase state](git-staging-and-commits.md):
  recording moved to plumbing (#2727), so its staging and committing
  sections now say which functions still depend on them, the two
  `commit --only` claims lost their pins, and the departures name the new
  functions. No claim about git changed.

## 2026-11-28

- New: [Bounding a regular expression with a child process](regex-replacement-worker.md),
  for #2031. Read the published Python 3 documentation of `re`, `subprocess`
  and the command line, and observed the template check on CPython 3.14.8
  and 3.15.2. No refute pass yet, so the page stays `draft`. Next review:
  2027-05-28.
- New: [Windows CRT byte-range locks](windows-byte-locking.md), for #1923.
  Read the Python 3.15 `msvcrt` docs, CPython 3.14's `PC/msvcrtmodule.c`
  and `os.open`, and Microsoft's `_locking`, text-and-binary-mode,
  `LockFile` and `LockFileEx` pages. Builds on the page drafted in #2170,
  without its path-identity claims, which the code no longer relies on; adds
  the delayed release after a crash and binary mode. Three claims stay
  `[unverified]`, and nothing was run on Windows. Next review: 2027-05-28.
- [Open Knowledge Format v0.3](okf-v0.3.md) now lists the served `okf-spec`
  skill among its dependants, and [Claude as an MCP client](claude-mcp-client.md)
  pins the skill size limits to a test (#2090). No claim changed.
- [Open Knowledge Format v0.3](okf-v0.3.md): every rule the refute pass had
  left unchecked now has a verdict (#2402). Three are departures with bugs
  (#2452, #2454, #2455); #2453 was filed too, then closed by the account
  holder as not a departure; one departure is #1443 (032); the rest conform
  or are not applicable.
  Rows 24 to 29 record the 025 fixes. No spec claim changed.
- New: [UTF-8 byte order mark before a frontmatter block](bom-before-frontmatter.md),
  for #2452. Read OKF 0.3 SPEC.md and the OKF repository's parser, validator
  and scanner at 527e81aff5, the Unicode Standard 18.0.0, RFC 3629, YAML
  1.2.2, CommonMark 0.31.2 and its spec master, and the docs or source of
  python-frontmatter, Jekyll, Hugo, gray-matter and Obsidian. The OKF tooling
  claims were re-checked against the source; no refute pass yet, so the page
  stays `draft`. Next review: 2027-05-28.
## 2026-11-27

- New: [Claude as an MCP client](claude-mcp-client.md), for #2529. Read the
  Claude Code MCP page, the Claude connector files page, the 24 November 2026
  announcement and the MCP tasks, skills and files extension pages; a refute
  pass re-checked all 23 claims against them and narrowed four. Next review:
  2027-05-27.

## 2026-11-21

- The bundle now declares `okf_version: "0.3"` (#2439), and
  `scripts/check_references.py` reads it by OKF 0.3: any `<scheme>:<id>`
  actor, and only current reviews in the trust tier (#2430). [Negative
  outcomes and faults](negative-outcomes-and-faults.md) now reads as
  unverified: its refute pass (15:20) predates its `generated.at` (15:30).
  No page claim changed.
- [Open Knowledge Format v0.3](okf-v0.3.md): departure 17 fixed by #2418
  with the account holder's definition of a trivial edit. No spec claim
  changed.
- [Open Knowledge Format v0.3](okf-v0.3.md): departure 18 fixed by #2419;
  [YAML 1.2 core schema](yaml-1-2-core-schema.md): the re-serialization
  claim now names the splice. No spec claim changed.
- New: [YAML 1.2 core schema](yaml-1-2-core-schema.md), for #2415. Read
  YAML 1.2.2 §3.2.1.1, §6.8.1 and §10.2–10.4 and the YAML 1.1 bool and
  timestamp types; observed PyYAML 6.0.4 resolution and dumping, and
  python-frontmatter 1.3.0's handlers. Next review: 2027-11-21.
- [Open Knowledge Format v0.3](okf-v0.3.md): added departure 22,
  `okf_version` on a concept reported as a conformance finding, found while
  fixing #2406 and fixed by #2427. The v0.2 page's pin follows the renamed
  test. No spec claim changed.
- New: [RFC 3339 timestamps](rfc3339-timestamps.md), for #2428. Read RFC
  3339 §4.3 and §5.6–5.8, RFC 9557 §2, the RFC 3339 errata (5783 on the
  space separator is held for document update), the YAML 1.1 timestamp
  type and Python's `fromisoformat` docs; observed PyYAML 6.0.4 and
  Python 3.11.17 on each spelling, including a leap second that PyYAML
  cannot load. Next review: 2027-11-21.
- [Open Knowledge Format v0.3](okf-v0.3.md): departure 23 fixed by #2428;
  the timestamp section now points at the RFC 3339 page.
- [Open Knowledge Format v0.3](okf-v0.3.md): marked departures 8, 9, 10
  and 12, and the audit side of 11, fixed by #2406, #2413 and #2414, and
  pinned the §3.2, §8, §9 and §11.1 claims to the audit tests. Dropped the
  [v0.2 page](okf-v0.2.md)'s pins on the root-index and log-frontmatter
  audit tests, which now honour 0.3. No claim changed.
- New: [Open Knowledge Format v0.3](okf-v0.3.md), for #2403. Read SPEC.md at
  527e81aff5 in the successor repository, diffed it against the 0.3 draft and
  the amended 0.2 text, and observed 21 server departures with fixtures.
  Next review: 2027-05-21.
- [Open Knowledge Format v0.2](okf-v0.2.md): pointed its departures section at
  the v0.3 page and marked it deprecated, superseded by the v0.3 page: the
  server reads every bundle by 0.3's rules (account holder, 2026-11-21). No
  0.2 claim changed.
- [Open Knowledge Format v0.3](okf-v0.3.md): departure rows 4 and 5 marked
  fixed by #2404, which reads a date-only timestamp as the start of that day
  in UTC; the §5 timestamp claims gain their pins. No spec claim changed.
  The v0.2 page's bare-date pin, which named the removed server-local-day
  test, now points at `test_derive_stale` only.
- [Open Knowledge Format v0.3](okf-v0.3.md) and [v0.2](okf-v0.2.md): marked
  the `verified`-kept-as-history departure (row 16) fixed by #2405 and
  repointed its pins. No spec claim changed. Review dates unchanged.
- [Obsidian markdown dialect and link resolution](obsidian-markdown.md): added
  "Percent-escapes other than `%20`" under "Markdown links Obsidian writes".
  Reread the help sources (obsidian-help at ced32050), the API typings
  (obsidian-api at 737629a5) and the developer docs, and searched the desktop
  changelog through 1.15.1. Only `%20` decoding is documented. The
  write-side history is 0.8.5, 0.10.12 and 0.12.4, and the angle-bracket
  rename fix is 1.7.4. Each other escape is marked unverified with a
  fixture. Review date unchanged.

## 2026-11-20

- [Open Knowledge Format v0.2](okf-v0.2.md): reworded the project deviation
  on clearing `verified` for #1413. Clearing on a server write no longer
  claims the earlier review is invalid. No spec claim changed. Review date
  unchanged.

## 2026-11-17

- [Docker Hub PostgreSQL range tags](docker-hub-range-tags.md): added the
  observed `next` URL host for #1853, from a full pagination of both sources.
  Other claims and review date unchanged.
- Updated: [File creation permissions and default ACLs](file-creation-permissions.md),
  for #2054. Rechecked acl(5)'s permission-bit correspondence for a default
  ACL without a mask; the runtime now reads the default-ACL xattr instead of
  creating a probe file.

## 2026-11-16

- Added [Docker Hub PostgreSQL range tags](docker-hub-range-tags.md) for #1853.
  Observed anonymous responses for both repositories, pagination and strict tag
  shapes; checked variants against the chosen patterns. Next review: 2027-05-16.
- New: [File creation permissions and default ACLs](file-creation-permissions.md),
  for #2054. Checked Linux ACL inheritance, chmod masks and private staging;
  reproduced the new-file group-write loss against plain creation.
- [SQLite FTS5](sqlite-fts5.md): checked the documented default docsize
  rowid inventory in SQLite FTS5 §§4.5 and 9.3 for #1538; pinned insert
  and delete behavior in a fixture. Other claims and review date unchanged.

## 2026-11-15

- **Update**: Rechecked the canonical OKF specification's source/footnote join
  semantics for exact-note citation inspection; recorded the dated subsection
  in [Open Knowledge Format v0.2](okf-v0.2.md#citation-joins-checked-2026-11-15).
- New: [LEANN query-time embedding recomputation](leann.md), for #1368.
  Cross-checked the technique against paper v2, §§1, 3–4.2 and 7.1,
  and the upstream README. No implementation or deployment benchmark.
  Next review: 2027-05-15.

## 2026-11-14

- New: [Watchdog event filtering](watchdog-event-filtering.md), for #2045.
  Tagged observer, inotify and FSEvents sources establish mutation masks and
  the 4.0.2 minimum; the refutation pass rejects a ninth close-event class and
  an at-most-one-overflow claim. Pins cover production scheduling, native mask
  construction and mutation admission. Next review: 2027-05-14.
- [Git history and revision queries](git-history-queries.md): added Python's
  subprocess newline/encoding behavior behind path streams (#1290).
  Sources: Python 3.14 subprocess documentation and CPython source; observed
  CR/CRLF corruption with Python 3.12 and Git 2.43.0 in synthetic fixtures.
  Raw capture preserves path stdout, while stderr retains text normalization.
  Existing Git claims were not re-researched; next review remains 2027-03-06.
- [Git submodules](git-submodules.md): added the plain embedded-repository
  facet for #1949. Read Git v2.55.0 repository-layout, git-add and dir.c;
  refuted marker-only discovery with inert-directory/gitfile fixtures.
  Observed silent no-staging on Git 2.43.0 in a synthetic Boat sandbox and
  pinned it to the real Vault regression. Replan 2 replaces working-root
  equality with native structural resolution and strict gitfile reads, after
  configured/foreign-owned and unreadable-marker counterexamples. Read Git
  v2.55.0 setup.c and early rev-parse handling; pins cover the corrected owner.
  Follow-up confirms the native 1 MiB gitfile limit before open; memory-capped
  and unreadable-oversize fixtures pin bounded preliminary reads.
  Other claims and review deadline remain unchanged.
- New: [Linux ownership of disposable PostgreSQL test containers](test-postgres-container-ownership.md),
  for #1952. Read Linux 6.8 and pinned nsfs UAPI constants, namespace and kill
  manual pages, and Docker's static-label contract. Guards are pinned to unit
  tests; the real Docker SIGKILL regression awaits a Docker-capable CI worker.
  Next review: 2027-05-14.
- New: [CLI reader test logging lifetimes](cli-test-logging.md), for #2023.
  Read locked pytest, Click, pvl-core, Python logging and Rich source; reproduced
  a natural pytest capture closing beneath a retained handler and the real
  index writer contaminating a later command capture. Historical handler
  attribution remains unknown. Next review: 2027-05-14.
- New: [Python frontmatter serialization and mapping order](python-frontmatter-pyyaml.md),
  for #2029. Read and refuted the lockfile-matched python-frontmatter 1.3.0 and
  PyYAML 6.0.3 source distributions: keyword forwarding, default sorting,
  recursive mapping representation, loading order and formatting boundaries.
  Next review: 2027-05-14, or when either pinned dependency changes.
- New: [OpenAI-compatible embedding responses](openai-compatible-embeddings.md),
  for bug #2050. Sources: the OpenAI OpenAPI spec's `Embedding` and
  `CreateEmbeddingResponse` schemas, openai-python's `Embedding` type and
  `BaseModel.construct`, the ProtoJSON format's default-value rule and
  Google's OpenAI compatibility page, all read 2026-11-14. Observations: raw
  Gemini batch responses and per-text comparisons from #2050 and a rerun on
  `gemini-embedding-2`. Next review: 2027-05-14.

## 2026-11-07

- [CommonMark and GFM](commonmark-gfm.md), § Where this project departs,
  `_HEADING_RE`: the fence exception is gone (#2034). The section scan, the
  chunker and the title now skip lines inside fenced code by the §4.5 claims
  already on the page. No re-research: the page is within its
  `stale_after`, and those claims were read again against it.

## 2026-11-03

- New: [Python packaging boundaries](python-packaging-boundaries.md), for
  research #1473. Sources: core metadata 2.6, dependency specifiers,
  pyproject.toml, entry points, recording installed projects, PEP 771 (Draft),
  PEP 561, Hatch build docs and PyPI metadata for fastmcp/fastmcp-slim 4.1.6,
  all read 2026-11-03. Observations: `py.typed` shipping in the wheel, the
  slim client import, installers on an unknown extra, and five install
  footprints. Next review: 2027-05-03.
- Same day: added § Version alignment (a PyPI `requires_dist` survey of paired
  distributions, FastMCP's meta-distribution and console script) and knope's
  package model, for the account holder's lockstep question on #1473.

## 2026-11-01

- [PostgreSQL writes](postgresql-writes.md): one claim added for #1970, on
  binary results. A `binary=True` cursor returns `vector` through
  pgvector-python's binary loader as float32 bytes, with `text` and
  `jsonb` decoded as usual; the batched row read relies on it. Sources:
  psycopg's "Binary parameters and results" and pgvector-python 0.5.1's
  adapter, both read 2026-11-01, plus a timed read on a throwaway
  container. No other claim was re-researched. Next review unchanged:
  2027-04-22.
- Split [PostgreSQL and pgvector behaviour behind the vector store](postgresql-pgvector.md)
  (41 KB) by the module that reads it, for #1927:
  [PostgreSQL connections](postgresql-connections.md) (`_postgres.py`,
  `postgres_vectors.py`), [PostgreSQL writes](postgresql-writes.md)
  (`_postgres_lease.py`, `_postgres_tables.py`, `postgres_vectors.py`),
  [pgvector search and stored rows](pgvector-search.md)
  (`_postgres_search.py`, `_postgres_rows.py`) and
  [PostgreSQL extension, schema and operations](postgresql-schema-and-operations.md)
  (setup checks, the range workflow's test, the operator guide). Every claim
  and departure moved verbatim with its markers; no claim was re-researched,
  so the dates and sources' access dates are unchanged. Two lines are new
  rather than moved: the old "Pins" line is split between the connections
  and schema pages, each naming its own documentation-only claims, and the
  schema page describes the probes "control" and "versions", which the old
  page named only in its claims. The old page is deprecated and maps each
  section to its new page. Next review unchanged: 2027-04-22.
- `sqlite-wal-durability.md`: the verdict's bullet on a replaced store
  corrected for #1802. `VectorStoreSlot.fresh()` has closed the store it
  replaces since #1832, so the old store keeps no idle connections, and a
  write through it raises. The verdict still holds. Source: this project's
  code and tests; no SQLite claim changed. Next review unchanged:
  2027-04-15.

## 2026-10-31

- Extended [Authenticated subjects and human attribution](authenticated-subjects.md)
  for #1480: how Amazon Cognito, Authelia, Okta, Auth0, Microsoft Entra ID,
  Keycloak, authentik and Zitadel shape a client-credentials access token.
  No standard claim marks one. `sub == client_id` holds for Cognito, Authelia
  and Okta's default; Auth0 marks it with `gty: client-credentials` and Entra
  ID with `idtyp: app`; Keycloak, authentik and Zitadel issue it to a service
  account with no marker. Sources: vendor documentation and pinned issuer
  source. Next review: 2027-04-30.

## 2026-10-30

- `git-staging-and-commits.md`: a section on automatic maintenance added. `fetch`, `pull`, `commit` and `rebase` end with `git maintenance run --auto --detach`, whose detached session leader is re-parented to PID 1; in images up to 5.1.0 the server was PID 1 and never reaped them, which filled the cgroup's `pids.max` after 14 days at a 600 s pull interval (#1959). Sources: git-config(1) (`maintenance.autoDetach`, `gc.autoDetach`) and git-gc(1). Observed one orphan per `fetch` and per `pull` on git 2.47.3 (the published image) and 2.55.0, none with both keys `false`, and none on 2.43.0 in a repository where gc had no work. The `subject_version` gains those versions.

## 2026-10-28

- `git-history-queries.md`: a `--follow` claim added for #1779. From git 2.56.0, a single-path `--follow` walk crosses a rename made while resolving a merge without printing an `R` record, and walks on past the note's creation into an earlier owner of the old name. Git 2.55.0 printed nothing for the same walk. Source: the 2.56.0 release notes; observed by running both versions' Arch packages against the test's repository. The `subject_version` gains 2.56.0.

## 2026-10-27

- Extended [PostgreSQL and pgvector behaviour behind the vector store](postgresql-pgvector.md)
  for #1897: psycopg 3.3.0 iterates a named cursor wrongly (fixed in 3.3.1,
  ticket #1226), which cut a store search with a `predicate` short. Observed with
  the `postgres` extra's floors on Python 3.11; the floor is now 3.3.1.
  `valid_for` now reads psycopg 3.3.1 or later. Next review: 2027-04-22.
- Added [The SQLite each installation channel brings](sqlite-runtime-by-channel.md)
  for #1896. Observed: the published v5.1.0 image has SQLite 3.46.1 and the
  edge image 3.53.1; freshly downloaded uv-managed CPython 3.11 to 3.14 has
  3.53.1, older managed builds 3.50.4; python.org's macOS and Windows
  installers bundle 3.50.4; the system `python3` of Debian 12 to 14, Ubuntu
  24.04 and 26.04, and Fedora 43 and 44 links 3.40.1 to 3.53.4. Recorded
  uv's preference for an installed Python over a download, and WAL's
  same-host requirement. Next review: 2027-04-27.

## 2026-10-22

- Extended [PostgreSQL and pgvector behaviour behind the vector store](postgresql-pgvector.md)
  with how a full server refuses a connection: `too many clients already`
  comes before authentication and reads as `connect`; a refusal for reserved
  slots comes after it and reads as `refused`. Observed on a throwaway
  PostgreSQL 17 container. Next review: 2027-04-22.
- Extended [PostgreSQL and pgvector behaviour behind the vector store](postgresql-pgvector.md)
  with the supported range #1504's range workflow runs: PostgreSQL 15 to 18
  with pgvector 0.7.0 to 0.8.7, and `tensorchord/vchord-suite:pg17-20260501`.
  Image tags were read from Docker Hub; every image passed the store's 376
  PostgreSQL tests. `valid_for` now includes pgvector 0.7. Next review:
  2027-04-22.

## 2026-10-21

- Extended [PostgreSQL and pgvector behaviour behind the vector store](postgresql-pgvector.md)
  for #1504's operator guide: PgBouncer's pooling modes and what transaction
  pooling never supports (session `SET`, session-level advisory locks), so
  only session pooling serves the store; and what `DELETE` leaves behind,
  what plain `VACUUM` and `VACUUM FULL` reclaim and lock, and when autovacuum
  runs, with its defaults. Fixed the page's stale scope line, which still said
  the store module was yet to arrive. Next review: 2027-04-21.

- Extended [FastMCP 4](fastmcp-4.md#http-read-client) with the hosted CLI client APIs, checked against installed FastMCP 4.1.3/MCP SDK 2.2.0 and vendor documentation; real HTTP tests pin paths, payloads, auth, redirect confinement and cleanup.
- Extended the SQLite FTS5 and read-only connection references for scoped
  exhaustive queries: raw validation before scope wrapping, literal fallback,
  word-bounded excerpts, nested read savepoints and fractional UTC month
  boundaries. Primary SQLite documentation re-read; named regressions pin
  observations on Python 3.13.5 / SQLite 3.46.1.

- Revised how [Pull request size and review effectiveness](pull-request-size.md)
  is used: the file cap rises from three to five, and the line backstop
  counts only the files the cap counts, asks for a justification past 400
  lines and forces a re-plan past 1,000. Recorded the departure from
  SWE-Bench Pro's three-file cliff and the project history behind the
  change. No claim changed. Next review unchanged: 2027-04-17.

## 2026-10-18

- Extended [PostgreSQL and pgvector behaviour behind the vector store](postgresql-pgvector.md) for #1504's writer lease: how a single-`bigint` advisory key appears in `pg_locks` (`classid`, `objid`, `objsubid = 1`), and what an ordinary role sees of other sessions in `pg_stat_activity` (PostgreSQL 17 statistics docs, plus an observation that `application_name` stays visible while `state` is null). Pinned the advisory-lock claims to the lease tests.
- Added [PostgreSQL and pgvector behaviour behind the vector store](postgresql-pgvector.md),
  checked against the PostgreSQL 17 documentation (extensions, locking,
  isolation, WAL and client settings, schemas, privileges, error codes,
  `DECLARE`, `pg_dump`, libpq), the PostgreSQL 15 release notes, pgvector's
  README (v0.8.0) and changelog, and the psycopg 3 and pgvector-python docs,
  with probes on PostgreSQL 17.4 + pgvector 0.8.0 and 16.10 + 0.8.1 and on
  psycopg 3.3.6. Found:
  - `<#>` returns `-0` for a zero vector and `<=>` returns `NaN`;
  - a missing schema in `search_path` is silently ignored;
  - `SET LOCAL synchronous_commit = on` lowers a configured `remote_apply`;
  - psycopg reported every probed connect-time failure without a SQLSTATE,
    and only `ConnectionTimeout` and `Error.pgconn.needs_password` /
    `used_password` tell them apart, `needs_password` first, since
    `used_password` is also true when no password was supplied;
  - pgvector is not a trusted extension, so installing it needs a superuser.

  Not covered: pins (they arrive with #1504's store children), a lost
  `COMMIT` reply, crash behaviour, PostgreSQL 15 and 18. Next review:
  2027-04-18.

## 2026-10-17

- Added [Pull request size and review effectiveness](pull-request-size.md),
  checked against Google's engineering practices, SmartBear's guidance, the
  Microsoft studies (Bosu 2015, MacLeod 2016), the Google case study
  (Sadowski 2018), Rigby and Bird 2013, Kudrjavets 2022, Herzig 2013 and
  di Biase 2019, the Linux kernel's patch rules, LinearB and Graphite data,
  SWE-bench, Multi-SWE-bench and SWE-Bench Pro, and the Chroma and Anthropic
  context reports. Found that concern count and file count predict review
  usefulness and agent success before a line is written, while lines predict
  neither merge speed nor, in any primary source, post-merge defects. Refute
  pass re-found the quoted phrases of the ten load-bearing claims in the
  locally extracted paper text and re-read the web pages' quotes against
  the fetched text; the Cisco study's figures stay unverified because its
  write-up was unreachable, and the Google reviewer-guide claim is a
  paraphrase. Draft until a project reports on the rule. Next review:
  2027-04-17.

## 2026-10-15

- Added [SQLite WAL durability, checkpoints, the WAL-reset bug and backup](sqlite-wal-durability.md),
  checked against sqlite.org's WAL, pragma, transaction, backup and VACUUM
  pages and Python's sqlite3 docs, with a probe on SQLite 3.50.4 (the venv's
  stdlib) and 3.53.4. Found:
  - `synchronous=FULL` is fully durable in WAL mode, while `NORMAL` may lose
    the last commits on power loss but never on an application crash;
  - a `mode=ro` connection cannot checkpoint, and leaves `-wal`/`-shm`
    behind when it closes last;
  - the WAL-reset bug (3.7.0 through 3.51.2, fixed in 3.51.3, 3.50.7 and
    3.44.6) needs two connections writing or checkpointing at the same
    instant, which the vector store's single lock and single writing
    process rule out.

  How `busy_timeout` applies to `BEGIN IMMEDIATE` is not covered. Next
  review: 2027-04-15.

## 2026-10-07

- Added [SQLite read-only connections, WAL and FTS5's persisted rank](sqlite-read-only-connections.md),
  checked against sqlite.org's WAL, URI and FTS5 pages, with probes on
  SQLite 3.50.4 (Python stdlib). Found that `mode=ro` reads a WAL database
  whose `-wal`/`-shm` files are gone when the directory is writable, and
  fails when it is not; that it refuses every write and never creates a
  missing file; that re-writing FTS5's `'rank'` option bumps the structure
  cookie even when unchanged; and that an already-open connection ranks with
  a rank another connection commits. When a connection re-reads `%_config`
  is not documented. Next review: 2027-04-07.

## 2026-10-05

- Added [MCPB bundle variable substitution](mcpb-variable-substitution.md),
  checked against MANIFEST.md and `src/shared/config.ts` at the v2.1.2 tag
  and main (70fe3b34), main's `src/node/validate.ts`, and mcpb issues
  #217, #250, #251 and PR #221, #252, with a node probe calling
  `getMcpConfigForManifest` from `@anthropic-ai/mcpb@2.1.2`. Found that the
  library never substitutes variables inside a `user_config` default, that a
  new optional field gets the manifest default on an existing install, that
  a required field's default never satisfies the required check, that 2.1.2
  replaces the base `env` when a platform override sets `env`, and that
  main's unreleased validator rejects `${HOME}` in `mcp_config` despite the
  spec listing it. Claude Desktop's own `systemDirs` keys stay unverified.
  Next review: 2027-04-05.
- Added [Claude Code plugin variable substitution](claude-code-plugin-variables.md),
  checked against the plugin manifest, components, loading, CLI, MCP and
  settings reference pages and the CHANGELOG, with a probe plugin on Claude
  Code 2.1.288 (Linux). Found that `${CLAUDE_PLUGIN_DATA}` and `${HOME}`
  expand in `env`, that a `userConfig` default is not scanned for
  `${CLAUDE_PLUGIN_DATA}` but is for `${HOME}`, that `${VAR:-default}` does
  not nest, and that an unsaved option takes the manifest's current default.
  Windows `${HOME}` stays unverified. Next review: 2027-04-05.

## 2026-09-26

- Added [GitHub and git behaviour behind integration branches](github-integration-branches.md),
  checked against GitHub.com documentation, the git 2.36 release notes and
  the knope 0.23.0 source. Covered up-to-date requirements, merge queue
  availability, workflow branch filters, closing keywords, retargeting,
  merge methods, knope's commit walk, `--remerge-diff` and `range-diff`.
  Single pass; the merge-queue availability claim was re-checked against the
  page. Draft until a first epic runs through it. Next review: 2027-03-26.

## 2026-09-25

- Recorded a departure in [MCP model-facing text](mcp-model-facing-text.md):
  Anthropic's "caveats or limitations" is read as limits that hold for
  every call by design, and failures that depend on one call's state stay
  out of descriptions for the error text. No claim changed. Next review unchanged: 2027-03-23.
- Revised [MCP tool outcomes and errors](mcp-tool-outcomes-and-errors.md)
  for fastmcp-pvl-core 10.0.0 by source and by re-running the in-memory
  probe on FastMCP 4.0.9. The request-logging middleware now logs
  `tool_call_failed` at a `ToolError`'s `log_level`, and a new claim
  records pvl-core's `tool_boundary`: one ERROR `tool_failed` record with
  the traceback and a fixed "the request itself was fine" message for any
  exception that is not a FastMCP error. The other table rows are unchanged
  from 9.0.1. Next review unchanged: 2027-03-25.
- Extended [Git history and revision queries](git-history-queries.md) for
  #1608: git never rejects date text but filters by a date of its own
  choosing, an unknown ref in a range exits 128 indistinguishably,
  `rev-parse --verify --quiet <sha>^{commit}` separates a commit from anything
  else (exit 1), a prefix a commit shares with a blob passes it and the range
  and `<ref>:<path>` forms but not a bare `diff` or `merge-base`, `diff`
  never fails on an absent path, and an unborn HEAD fails `log` but only
  exits 1 from `rev-parse --verify --quiet HEAD`, and `merge-base
  --is-ancestor` exits 1 only for "not an ancestor" (128 for an unknown id). Observed on git 2.55.0, the `rev-parse`
  options re-read in the manual. Next review unchanged: 2027-03-06.
- Revised [MCP model-facing text](mcp-model-facing-text.md): markdown-vault-mcp
  removed `tests/test_client_surface_budget.py` and its aggregate ceilings
  (markdown-vault-mcp#1600, #1601). The 2026-09 baseline now cites the last
  commit that carried the test and the design text, and a new claim records
  that no source derives an aggregate ceiling; only the per-item client
  limits stay. Next review unchanged: 2027-03-23.
- Added [MCP tool outcomes and errors](mcp-tool-outcomes-and-errors.md),
  checked against the MCP 2026-07-28, 2025-11-25 and 2025-06-18 schema and
  tools pages at commit ab3a39c1, FastMCP 4.0.9, the MCP Python SDK 2.2.0 and
  fastmcp-pvl-core 9.0.1 source plus an in-memory probe, the Anthropic, OpenAI
  and Gemini tool-result docs, and the reference, GitHub, Sentry and Notion
  servers' source. Found that the spec never says whether "not found" or
  "permission denied" sets `isError`, that the Python SDK logs an anticipated
  `ToolError` at INFO while FastMCP defaults it to ERROR, and that pvl-core's
  middleware logs every raised `ToolError` as `tool_call_failed` at ERROR.
  Refute pass re-read the schema, the issue 199 ruling, the SDK and FastMCP
  docstrings, Anthropic's `is_error` wording and the Sentry and filesystem
  sources; host-side handling of `isError` stays unverified. Next review:
  2027-03-25.
- Added [Negative outcomes and faults outside MCP](negative-outcomes-and-faults.md),
  widening the same question beyond MCP: RFC 9110 and 9457, gRPC status codes,
  google.rpc.Code, AIP-193/194, the SRE Workbook, OpenTelemetry semconv v1.44.0
  (HTTP, gRPC, recording errors) and the Trace API, GraphQL September2025 with
  graphql.org, Apollo and Shopify, JSON-RPC 2.0, and the Rust, Go, Python,
  .NET, Java and Swift error-handling docs. Found broad agreement that a
  valid negative outcome is not a fault (OpenTelemetry leaves server-side 4xx
  and NOT_FOUND unset; only 5xx burns the SRE example SLO), and disagreement
  on which wire slot carries not-found. Refute pass re-read the OpenTelemetry,
  RFC 9110, gRPC, SRE, graphql.org, Rust and Python quotes. Next review:
  2027-09-25.
- Extended [fastmcp-pvl-core transfer errors and retries](fastmcp-transfer.md)
  with the validate hook's rejection contract, read from `register.py` at
  pvl-core 9.0.1 and 10.0.0 and `sink.py`'s `TransferValidator` at 10.0.0:
  through 9.x any exception rejects, and from 10.0.0 only a `ToolError` at INFO
  does. Pinned by the sink tests for #1623. Next review unchanged: 2027-03-13.

## 2026-09-23

- Added [MCP model-facing text](mcp-model-facing-text.md), checked against
  the MCP 2026-07-28 and 2025-11-25 schemas, the Claude, OpenAI, Gemini,
  VS Code and Cursor documentation, and FastMCP 4.0.5 by probe. Covered
  who reads each description field, Claude Code's 2,048-unit cut and
  tool-search deferral, FastMCP's docstring parsing (the issue 4952 leak
  and the unparsed resource docstring), pvl-core's instruction roles,
  the markdown-vault-mcp surface baseline, and SEP-2640 skills over MCP
  with FastMCP's skills provider probed on the wire. Refute pass re-fetched the
  claims the skill depends on; the Cursor tool cap and the Claude Desktop
  resource UI stay unverified. The same pass found the scaffold's own
  `ping`, `status` and `summarize` docstrings shipping developer
  commentary and a framework link as their wire descriptions, and fixed
  them. Next review: 2027-03-23.

- Added [Git submodules seen from a superproject](git-submodules.md) for the submodule epics #1561 and #1562. Checked seventeen git-scm.com manual pages (gitsubmodules, git-submodule, gitmodules, clone, fetch, pull, merge, rebase, checkout, reset, config, ls-files, ls-tree, rev-parse, status, add, log); the pages leave the superproject-level `add` refusal, the `ls-files`/`log`/`show` answers for a path inside a submodule, and the abort on a dirty submodule undocumented, so those are `[observed]` against a throwaway superproject on git 2.55.0. Refute pass re-found every quoted phrase in its page and confirmed git-merge(1) and git-rebase(1) carry no `--recurse-submodules`. No claim is pinned yet: no test exercises a submodule; the epic's features pin what they depend on. Left uncovered: push recursion outcomes, nested submodules, cross-boundary rename staging, LFS inside a submodule. Next review: 2027-03-23.

## 2026-09-19

- Added [SQLite FTS5 delete cost and shadow-table architecture](sqlite-fts5.md) for #1535. Checked sqlite.org/fts5.html (content-carrying default, the `'delete'` command's external-content/contentless restriction) and sqlite.org/vtab.html (`xBestIndex` as the mechanism that selects a virtual table's access path). The full-scan-on-ordinary-column-filter behaviour itself is not stated by either page — recorded as `[observed]`, pinned to the project's own `EXPLAIN QUERY PLAN` regression test rather than a documentation quote. Left `[unverified]`: the big-O of an FTS5 rowid lookup specifically. Next review: 2027-03-19.
- `commonmark-gfm.md`: three **markdown-it departures** recorded for #1531, found while widening the reference family's differential corpus and worth a page of their own because the corpora use markdown-it as their oracle, so a deviation there reads as a defect in the scanner. It abandons a link outright when only whitespace follows a `(` to the end of the inline block, where §6.3 falls back to a reference (`[a](` with `[a]` defined is a shortcut); it does not fall back on a whitespace-only second span, where §4.7's "at least one non-whitespace character" makes `[ ]` no label at all; and its label scan counts bracket nesting, where §4.7 forbids an unescaped bracket in a label outright, so it reads `[a[b]]` as a label. This scanner matches markdown-it on the third and the spec on the first two; `[unverified]` whether cmark agrees on the third, which is reported to stop at the first inner `[`. Each is pinned and excluded from the sweeps by name rather than silently. The reference-link accuracy block is rewritten for the same change: all four forms now, with inline precedence real rather than incidental, definition removal bounded by the destination, and the stale "shortcut not extracted" claim gone; "shortcut references" dropped from the not-covered list; the `iter_bracket_links` deactivation claim corrected to retire link openers only, an image opener staying live (Ex. 575).
- Noted while adding the above: #1517, #1519, #1526 and #1528 each amended this page without a log entry. Not backfilled here — they are separate merged changes — but recorded so the gap is visible rather than inferred from silence.

## 2026-09-18

- Added [GitHub repository security settings](github-repository-security-settings.md),
  checked against GitHub.com documentation and two read-only API probes.
  Covered the private-vulnerability-reporting, vulnerability-alerts and
  `security_and_analysis` endpoints, their visibility and licence limits, and
  the security policy file's locations. Single pass, no refute pass and no
  writes: the page is `draft` until a generated project's bootstrap run
  confirms the calls. Next review: 2027-03-18.

## 2026-09-14

- Added [Python Future completion and cancellation](python-futures.md) for #1483. Checked Python 3.14 documentation and pinned CPython v3.14.0 source; refuted callback-thread and result-completion assumptions against the implementation. Pinned the project guarantees to held-build and cancellation-callback regressions. Next review: 2027-03-14.

- Added [Authenticated subjects and human attribution](authenticated-subjects.md) for #1463, checked against pinned sources matching installed FastMCP 4.0.3 and pvl-core 7.1.0, plus RFC 9068 and RFC 9700. Reproduced static bearer attribution through the real verifier and SDK auth context. OAuth service subjects remain a separate limitation (#1480). Next review: 2027-03-14.

## 2026-09-13

- Added [fastmcp-pvl-core transfer errors and retries](fastmcp-transfer.md) for PR #1477, checked against installed 7.1.0 and matching pinned upstream source. Records sink-selected status codes, empty error responses, release-on-failure limits, and the grace-window replay that invokes the sink again. Refute pass checked handler branches and token transitions, including backend release failures and expiry. Next review: 2027-03-13.
- Added [FastMCP 4 protocol and server behaviour](fastmcp-4.md) for #1271, checked against FastMCP 4.0.3 and fastmcp-pvl-core 7.1.0 at pinned commits. Covered SDK snake_case names, the modern guard and legacy elicitation paths, default templated-resource screening, per-server task registration, public app-tool hash metadata, and the still-root-mounted OAuth authorization-server metadata route. Refute pass re-read each claim against the implementation and added project test pins. Next review: 2027-03-13.

## 2026-09-12

- Added [GitHub planning objects](github-planning-objects.md), checked against GitHub.com documentation and GitHub CLI 2.97.0. Covered milestone identity, pagination, PR membership, nullable updates, issue hierarchy and dependencies, and documented attachment support. Refute pass retained the cross-owner REST documentation conflict and marked unreproduced UI/search observations explicitly. Next review: 2027-03-12.

## 2026-09-11

- `okf-v0.2.md`: §8 and §9 re-read at the page's pinned commit 62432a09 for #1396 (identical at `open-knowledge-format` 0b87c52c). The reserved-frontmatter departure said §8 allows "none in `log.md`" and the `type`-exemption departure that reserved files "carry none by §8"; §8 names index files only and §9 says nothing about frontmatter, so both are corrected and the silence is recorded on the §9 claim. The `type` exemption is now stated as a reading of conformance rule 2 against §3.1 rather than the text's own consequence. The reserved-frontmatter departure gains the `index_frontmatter` audit finding and its pointer to #1438; the §8 and §9 claims gain pins.

## 2026-09-09

- `obsidian-git.md` created (#1424; owner's direction on PR #1426/#1429: split the multi-author design into small PRs and start with properly researched references). Questions framed from `git/strategy.py`'s pull path, `git/conflict.py`, `build_log_markdown`, issues #229/#231 and the Obsidian-everywhere guide; sources: the plugin's README and in-repo docs, `constants.ts`, `settings.ts`, `localStorageSettings.ts`, `main.ts`, the shared, desktop and mobile git managers, isomorphic-git's `merge` and `pull` pages, Obsidian's properties and templates help pages; `merge=union` observed on git 2.55.0. Records the `conflict-files-obsidian-git.md` note the plugin writes into the vault, that author identity lives in the repository git config on every platform, and that "No changes to commit" contradicts #229's mtime premise. Left `[unverified]`: `commitMessageScript` semantics; that a new Obsidian note carries no frontmatter. Refute pass (independent, every source re-fetched): three quotes trimmed to verbatim, one citation moved from the templates page to the properties page, the push step restored to the `reset` ordering; recorded in `verified`. Codex on PR #1430: the desktop identity claim widened to the process environment the plugin builds (`process.env` plus its desktop-only PATH, `GIT_DIR` and KEY=VALUE settings, handed to simple-git), pointing at the git page for the `GIT_COMMITTER_*` precedence instead of restating it; the conflict-note consequence qualified by `required_frontmatter` and exclusion patterns.

## 2026-09-07

- `obsidian-markdown.md`: eleven `[unverified]` rows settled by the maintainer's console session on Obsidian 1.13.7 / Windows (#1358): wikilink shape (`]` inside a target, no line ending, nesting), `[[#H]]` self-edge, schemed wikilink as unresolved note, extension case, unstable equal-length tie, name case, aliases never resolving links, scalar alias parse, heading holding a wikilink, links in `%%` comments, the desktop forbidden set, NFC/NFD, markdown destinations decoded and looked up vault-wide, what `generateMarkdownLink` writes. Departures rewritten from "unverifiable" to contrary-or-deliberate; two contrary ones filed.
- `git-staging-and-commits.md`: the rebase-and-identity claim #1362 added re-sourced to git-commit(1) "COMMIT INFORMATION" and git-config(1) `user.useConfigOnly` — its `[source: git-var]` named no declared source, and git-var(1) documents only the names of `GIT_AUTHOR_IDENT`/`GIT_COMMITTER_IDENT`; the identity resolution chain (environment, `user.*`, `EMAIL`, system user plus mail hostname) recorded from the same section. The `--author` claim corrected: the environment overrides `-c user.*`, not the reverse (git-commit(1); observed on git 2.55.0); the `_git_env` departure extended with what that means for the `-c` pair the conflict commit still passes.
- `obsidian-markdown.md`: the #1350 tie-break fixture run by the maintainer on Obsidian 1.13.7 through `getFirstLinkpathDest`; the tie-break section rewritten from `[unverified]` to the observed three rules (exact vault path, own folder, shortest path string) with the fixture and pins; the relative-wikilink and path-suffix rows settled by the same run; departure entries updated.
- `commonmark-gfm.md`: the `_RE_INLINE_LINK`, reference-definition and `apply_link_replacement` departure entries re-observed after #1353 (destination parsed by §6.3's grammar, entities by §2.5's rule; the three-level parenthesis cap recorded as the deliberate departure); pins added.
- `okf-v0.2.md`: the write-stamp departure removed for #1372 — `generated.at` and `verified[].at` are now UTC instants in the spec's example form, written as strings; the `generated`/`verified` claims gain their pins and the open offset question closes.
- `okf-v0.2.md`: the staleness departure rewritten for #1373 — an instant with an offset is now compared as one, the bare date stays as a recorded lenience, an offset-less datetime is ignored; the August `stale_after` claim gains its pin.
- Every page's `generated.at` and `verified[].at` rewritten from a bare date to the author instant of the commit that did the research or the refute (Codex on #1374: the OKF page documented the datetime rule and stamped itself with a date, as the template-owned skill's own template prescribes). `stale_after` stays a calendar date because `scripts/check_references.py` requires one; both raised upstream as fastmcp-server-template#603; the plugin's stale digest as claude-plugins#47. `okf-v0.2.md` gains the reserved-frontmatter departure (`ReservedFrontmatterPolicy`, #1174/#1175) and the bundle's own `stale_after` shape.

## 2026-09-06

- `okf-v0.2.md` created from `okf/SPEC.md` at commit 62432a09 and the July 2026 text it amended (Codex on #1371: #1357 changed runtime semantics on a digest of the spec with no reference page behind it). Records that the spec's timestamp contract moved in place on 2026-08-21 (`stale_after` is an instant, every timestamp carries an offset) while the header stayed 0.2; departures on staleness and write stamps recorded and filed as #1373 and #1372; the root `index.md` trimmed to `okf_version` only, which §8 requires and the plugin validator enforced.
- `commonmark-gfm.md`: the `_RE_INLINE_LINK` and reference-link departure entries re-observed after #1334 (per-region matching, LF normalisation, no line ending in a destination); the decision table's "Now" column filled in from `_paragraph_regions`, with "dep." for the two deliberate departures and "no, by choice" for the rows left unhonoured; pointer to the design-doc rationale added.
- `obsidian-markdown.md`: the `.md`-append and embed entries updated for #1333 (attachment references are not links; note embeds still are); the departure recorded as a deliberate notes-only carve-out pointing at #1359; test pins added; the stale "without decoding" departure note corrected to the #1332 behaviour.
- Bundle created: `obsidian-markdown.md`, `commonmark-gfm.md`, `git-cli.md` migrated from the first reference contract to OKF v0.2 (`generated`, `verified`, `stale_after`, `sources[].resource`); the refute pass on each page recorded as a `process:` verification.
- `git-cli.md` (37 KB, one page for every module in `git/`) split by consumer module into `git-push-and-remotes.md`, `git-staging-and-commits.md` and `git-history-queries.md`; claims and markers moved verbatim, each page declaring only the sources its body cites; the original deleted.
