# The release system in markdown-vault-mcp: a north star

- **Status:** proposed north star. The account holder adopts it as a whole by merging the pull request that proposes it. It follows spike [#2465](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2465). The account holder answered its main questions on 30 December 2026, as recorded under Decisions on [#2547](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2547).
- **Replaces:** [release-vision.md](release-vision.md), which was never adopted, and [release-migration.md](release-migration.md). Both are historical.
- **Relates to:**
  - release support for several distributions ([#3186](https://github.com/pvliesdonk/markdown-vault-mcp/issues/3186));
  - the inherited checks and generators ([#2273](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2273));
  - the [library north star](library-north-star.md), which says what the library, the server and the client are each for.

**A release is one reviewed pull request that publishes a set of distributions together, at one version.** The account holder's framing, 28 November 2026: "We are pretty happy with what it is now, but it is *purely* intended for an mcp server in various shapes. If we grow with a library, a cli, and maybe other options, the release system should accommodate." So this document keeps the model that was built and generalizes what it releases.

Its scope is how the set is versioned, tagged, stamped, checked, published and recovered; which channels each distribution gets; the changelog and the release notes; and how a release relates to packages of planned work. How branches and tags are protected stays outside it, and so does the structure of the documentation site ([#2467](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2467)).

## The set

Every distribution made from this repository is in the set: the server today, then the library and the client, and any later one. The set has one version, one tag and one changelog, and one release publishes all of it. The distributions pin each other exactly.

This is meant to last (account holder, 30 December 2026). Its cost is accepted: a breaking change in one distribution gives all of them a new major version, and a distribution that did not change is published again. A version line of its own for one distribution contradicts this document.

Every other artifact belongs to one distribution. The Docker image, the desktop bundle, the plugin, the Linux packages, the marketplace entry and the registry entry all belong to the server today.

The set is written down once: the distributions, how they depend on each other, and the artifacts of each. Stamping, the checks and publishing read that list. Adding a distribution means adding it there, not finding every place that assumed there was one.

## What a release is

- **The release is a pull request.** Someone starts it on purpose, and merging it is the decision to release. Merging a feature releases nothing.
- **The version is computed inside that pull request,** from the conventional commits since the previous release, and reviewed there. An explicit version is the exception, never the default. A breaking change is judged by the promise of each surface, as `AGENTS.md` defines it.
- **The channel shows in the version.** Whether it is a release candidate or a stable release is visible in the reviewed change, and everything after the merge follows from it.
- **A stable release has the source of its last candidate.** When a stable release follows a candidate, only release stamps and release notes may differ between the two. This is checked for the whole set. Any other change needs a new candidate.
- **A tag is never moved or reused.** A refusal therefore comes before the tag exists.

## Channels

| Channel | What it is | Where it goes |
|---|---|---|
| Edge | The newest commit on `main` that passed CI. It has no version, tag or release | The rolling `edge` image, and builds to download. Never PyPI |
| Release candidate | `X.Y.Z-rc.N`, a step toward exactly that version | PyPI, the Docker image and the files attached to the GitHub release, as a stable release does. Not the plugin marketplace, the MCP registry or the documentation site. Its image also takes the rolling `rc` tag |
| Stable | `X.Y.Z` | Everywhere |

**Every distribution gets every channel.** A candidate of the server needs the library at exactly the same candidate version, so candidates of all distributions go to PyPI. The unadopted vision kept them off it.

**Edge takes the whole set from one commit.** An edge build never combines `main`'s server with a released library.

**An artifact resolves where it is installed.** Every version an artifact names exists in the place the installer will look for it. The committed files behind the marketplace and the registry name the latest stable release, and a candidate leaves them alone, although it does reach PyPI.

**A rolling pointer moves only to the newest release of its series.** A candidate never moves `latest`, and a fix to an old series never takes `latest` back.

## The order of a release

1. **Build and check** every distribution and every artifact. Whatever can fail without publishing anything fails here, including fetching a tool.
2. **Tag** the merged commit.
3. **Publish**, the library before whatever depends on it. After the tag, only uploads can still fail.
4. **Point people at it.** `latest`, `rc`, the marketplace, the registry and the documentation's default version move once what they name can be installed.

This order answers a real failure. In September 2026, 5.0.0 was tagged and announced, a tool download then failed, and no package was published ([#1556](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1556)).

## When publishing stops halfway

A release that is partly out is finished, under the same version. Running it again publishes what is missing and skips what is already there. It uses the files that were built and checked before the tag, so that every place gets the same contents.

A version is withdrawn only when its contents are wrong, not because an upload failed (account holder, 30 December 2026). The correction is a new version, because a published version is never replaced.

There is no publication ledger, no verification of each destination and no automatic recovery. The workflow run shows what failed, and a person runs it again.

## Changelog and notes

`CHANGELOG.md` is written by the release tool from the commits. It lists the features, fixes and breaking changes of each version, and nobody edits a version's section by hand. It was corrected by hand once, in the 8.0.0 release pull requests, after a defect had garbled several entries. The account holder decided that ("It needs to be fixed", 6 December 2026, [#2685](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2685)), and another such correction needs their decision again.

The page in `docs/releases/` is the account for readers. It is written and reviewed in a pull request of its own, before the release is prepared. Each series has one page, which covers every distribution and says which of them a change concerns. The release's text on GitHub is a summary that points to it.

The notes belong to the release. Preparing one without them is refused, while that still costs nothing.

## Releases and planning

A release may read and update planning. A problem there only warns; it never blocks or fails a release (account holder, 30 December 2026).

A stable release closes every completed package, whatever its place in the order. In the account holder's words, 30 December 2026: "A stable release should be closing all completed package  milestones already". A package that still has open items stays open and keeps them, so a fix released out of order never uses up the package that comes next. The template this project came from worked this way first ([fastmcp-server-template#910](https://github.com/pvliesdonk/fastmcp-server-template/pull/910)); [#3191](https://github.com/pvliesdonk/markdown-vault-mcp/issues/3191) brought it here.

## Releasing from a branch

Releases come from `main`. A release from a `release/X.Y` branch is the exception, for a fix that cannot wait for what is on `main`. Afterwards the release comes back to `main` in an ordinary pull request. When it is the newest stable release, that pull request is merged with a merge commit, because the release tool finds the previous version through the history. Nothing further is built for this case.

## What the project builds itself

A release tool computes the version, writes the changelog and creates the tag. That tool is knope today, and it can be replaced without changing anything above.

The project owns only what the tool cannot do. Today that includes stamping `uv.lock` and the install manifests, and it will include the exact pins between the distributions.

Each check of its own guards against a failure that has happened, or against one that cannot be undone. A check that does neither is removed. #2273 applies this to what the project inherited.

The machinery serves this repository. It is general in the set it releases, not in the projects that could use it.

## Where other north stars meet this one

- **The library and its public surfaces** says what the library, the server and the client are each for. Which distributions there are and what each depends on is recorded on [#2540](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2540) and [#1473](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1473), and `AGENTS.md` defines what counts as breaking. This document owns how they are released together.
- **OKF, version control and storage** own what a release contains. None of them decides how it is released.
