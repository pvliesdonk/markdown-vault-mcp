# Markdown Vault MCP roadmap

This is agent-authored synthesis, not a record of decisions. Arguments are
tagged `stated` (the user's words), `derived` (synthesis), or
`evidenced` (with a durable locator). Read the
[`roadmapping` skill](../../.agents/skills/roadmapping/SKILL.md) before
charting work, and the
[`refining` skill](../../.agents/skills/refining/SKILL.md) before refining
it.

Epics are parent issues for stories; packages are milestones for single
release cuts. GitHub holds membership, dependencies and progress. This
index holds the argument for the direction and order.

## Constraints and direction

`stated` — The owner explicitly released this reconciliation from existing
milestones: issues can be considered "things we still need/want to do"
(13 September 2026, work on [#1462][1462]). Old membership conveys neither
priority nor a promise to ship. Leaving an issue unassigned preserves the wish.

`evidenced` — The product serves ordinary Markdown vaults, curated collections
and downstream Python consumers; MCP is one consumer of the library
([design specification](design.md#use-cases)). The adopted
[OKF north star](okf-north-star.md) adds faithful knowledge exchange and explicit
curation to that foundation. It does not replace the generic vault use cases.

`stated` — The owner selected first-class library support and proper documentation
as the package immediately after correctness work in `010`, centered on
[#1436][1436]. Research must determine whether that requires separate vault and
MCP PyPI distributions (13 September 2026). This inserts library support ahead of
the earlier OKF-foundations preference.

`stated` — The follow-ups after `020` are the optional Git-backend epic
[#1313][1313] and OKF epic [#1425][1425], broken into smaller packages
(13 September 2026). Neither epic is intended as a single release cut.

`stated` — "The next package would be the 015 incremental-embeddings package
and any relevant bugs and high priority bugs" (6 October 2026, while finishing
the 5.1.0 release).

`derived` — So `015` comes before `020`. The 13 September selection above still
sets what `020` delivers; only its position has moved.

`derived` — Correctness work establishes whether the storage and link behavior
that later curation relies on can be trusted. Git reliability supports both;
an alternate backend is one possible improvement, not a prerequisite for OKF.
These are preferences for selecting work, not a total order over all issues.

### Hosted terminal discovery

`evidenced` — [Proposal #1829](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1829) records the missing hosted CLI workflow: main's search constructs a local vault even when the data already lives behind MCP. It arrived as an outside contribution of nine pull requests.

`derived` — Nine incremental slices follow the dependencies: hosted search, existing search controls, note retrieval, graph traversal, structured keyword storage, reader/MCP query exposure, population CLI queries, bounded approximate paths, and path CLI. Hosted search and structured storage queries are independent main-based proposals. The reader/MCP query slice follows storage; CLI controls and discovery follow hosted search. Population and path CLI commands wait for both of their real upstream prerequisites. Prepared fork branches do not count as upstream submissions. The refinement and feature issues currently use ordinary cross-links because this contributor cannot create native sub-issue relationships.

`stated` — The owner adopted the contribution as package `016` and asked for
every pull request to be reviewed and merged into an integration branch, ready
for after `015` (2 November 2026). The maintainers carry the review work
themselves and keep the contributor's authorship.

`derived` — The children landed on `integration/1829-vault-cli`, and the epic
reaches the trunk as one merge-commit pull request ([#1990][1990]). Exact queries
became an optional keyword-index capability rather than new required
`KeywordIndex` methods, so the epic adds no break; whether they join the
required contract is an extender question, deferred with
[epic #2011][2011] (§ First-class library).

### Sustainable embedding storage and search

`evidenced` — [Epic #1499][1499] freezes the outcome: "An operator can sustain
small incremental edits without repeatedly persisting the whole vector corpus,
operate semantic search within a documented memory and latency envelope, and
upgrade or recover without losing compatible embeddings unnecessarily." The
measurement behind it is on [#1497][1497]: 517 full sidecar saves and at least
13.5 GiB of logical sidecar writes in eight hours on a deployed vault.
[#1368][1368] holds the vault-scale measurements that [#1370][1370] and
[#1377][1377] build on.

`evidenced` — Research [#1501][1501] and [#1502][1502] supplied the evidence, and
refinement [#1500][1500] chose the delivery: ordinary SQLite as canonical storage
with bounded-memory exact NumPy search for the built-in backend, and
PostgreSQL/pgvector as the one service backend. [#1501][1501] records the owner's
correction that no first cut or persistence-only release was requested;
[#1499][1499] records that PostgreSQL is an agent recommendation, not an
owner-stated engine choice.

`derived` — Order inside the package follows the native dependencies. Research
[#1508][1508] comes before the lifecycle contract [#1503][1503], because it is
cheap and decides whether that contract can also serve the database-owned
content of [#1474][1474] without delivering it here. Built-in persistence
([#1497][1497]) and the PostgreSQL integration ([#1504][1504]) build on the
contract; bounded-memory search ([#1377][1377]) follows #1497; migration and
recovery ([#1505][1505]) follow both backends. Qualification ([#1506][1506])
comes last, because it measures the assembled system and decides default
activation. The release kind follows from the commits, not from #1506.

`stated` — The figures proposed for [#1506][1506] on 25 October 2026, the
bounded-memory and latency numbers derived from [#1502][1502] with headroom
([proposals](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1506#issuecomment-6398756190)),
are proposals to validate, not agreed limits: the owner, 28 October 2026
([correction](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1506#issuecomment-6469508664)).
[#1899][1899]'s record, [operating-envelope.md](operating-envelope.md), sets
each beside the measurements. [#1900][1900] adopts none as a budget: the
measured envelope is the documented capacity.

`derived` — Inside #1506 the measurement harness ([#1895][1895]) comes first,
because no one had measured the whole server process, so the proposals left
its memory open until the harness supplied a baseline. The runtime policy
([#1896][1896]) is independent and can run alongside. The default store
([#1900][1900]) waited on the recorded run ([#1899][1899]) and the runtime
policy, since either could block activation.

`stated` — With the record in, the owner chose the SQLite store, searched
streamed, as the default (28 October 2026): it writes one note's pages per
edit and keeps search memory flat, at the cost of latency at growth size.

`evidenced` — Research [#1508][1508] answered the contract question
([verdict](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1508#issuecomment-6045346424)).
One source and publication contract serves file-backed vaults and
database-owned content without delivering the latter, and `015` needs only
its embedding side. Embeddings read the keyword index rather than the source.
They ask the source one question, whether a note is present, absent or
unavailable. Each published document carries a revision token compared only
for equality. Enumerating sources and discovering changes without a working
tree stays with [#1474][1474] through [#1476][1476]. The verdict found no
change of scope for `015`.

`stated` — For embedding work that a newer revision has overtaken, the owner
chose conditional replacement, re-reading the source on conflict, over one
writer per store: "A" (7 October 2026, answering the verdict's option (a)).

`stated` — The owner approved the triage proposal for `015` with "Add to 015"
(6 October 2026): [#1730][1730], [#1733][1733] and [#1728][1728] on the index
and embedding paths, and [#1564][1564], [#1542][1542], [#1480][1480] and
[#1492][1492] for their severity. For [#1734][1734]: "we'll do #1734 first"
(6 October 2026).

`derived` — These bugs do not depend on the storage transition, so they can land
while its features are still not ready. [#1728][1728] waited on the template's
packaged-install seam
([fastmcp-server-template#781](https://github.com/pvliesdonk/fastmcp-server-template/issues/781));
since the detach decision it waits on [#2246][2246] instead, which makes those
manifests this project's own (§ Independence from the template and pvl-core).
[#1734][1734] ships in the 5.1.0 cut instead, because 5.1.0 widens the exposure
it describes.

`derived` — Batched provider requests ([#1496][1496]) and the embedding cost of
generated OKF files ([#1498][1498]) come from the same measurement run. They sit
under #1499 because the "Done when" does not need them. #1496 is in `026`.
#1498 has no package: it first needs a decision on whether reserved files need
search by meaning at all.

`stated` — On writers to one PostgreSQL store: "Eventually we might want to go
to many writers strict. We start with single writer, but be prepared" (owner,
17–18 October 2026, in the [#1504][1504] design,
[#1813](https://github.com/pvliesdonk/markdown-vault-mcp/pull/1813)).

`evidenced` — Every built-in store and the keyword index enforce one writer:
the file stores by `flock`, or on Windows a byte-range lock ([#1923][1923])
(`stores/_writer_lock.py`), PostgreSQL by an advisory lease and the
keyword index by its own lock (decisions 34 and 36 in [design.md](design.md)).
Two write paths depend on it: the bulk re-token
(`indexing/embedding_reconciler.py`) and whole-generation publication.

`derived` — Many writers to one store ([#1812][1812]) sits under #1499 with
no package. It needs an orderable source revision, which the [#1508][1508]
contract's equality-only token does not provide. The
[storage north star](storage-north-star.md) leaves it open.

### First-class library

`stated` — The library should be a supported product in its own right, with
proper documentation, rather than something that happens to be importable.

`derived` — [Epic #1471][1471] freezes the outcome: a downstream Python developer
can discover, install, configure, use and close the vault for supported workflows
from published documentation, with an explicit and checked API contract. The MCP
integration consumes that contract, and both paths have an installation and
upgrade story. The outcome does not require a particular distribution layout.

`evidenced` — [#1436][1436] records the missing declared and guarded library
surface. The existing [API documentation](../reference/api/vault.md) describes library
construction; that does not establish complete support for a consumer outside
the MCP server's lifecycle. The reported downstream indexing/search use case
provides a concrete consumer for the research.

`stated` — `020` supports **callers**: code that constructs, configures, uses
and closes a vault on the built-in backends. **Extenders**, who implement the
backend protocols, come in a later package (3 November 2026). [Epic #2011][2011]
holds that outcome, and [#1994][1994] moves there with it.

`stated` — Making the library async ([#1811][1811]) is deferred, except where
`020` work has to touch the affected code anyway (3 November 2026).

`stated` — How to organise the package has to be decided anyway; [#2000][2000]
asks it for the remote terminal user (3 November 2026).

`evidenced` — [Research #1473][1473] found the library usable outside MCP, with
only two imports tying it to the server stack, while a generic consumer pays 81
packages and the FastMCP and pvl-core version lock for a library that needs 3
([verdict](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1473#issuecomment-6611539511);
[packaging reference](reference/python-packaging-boundaries.md)).

`stated` — The consumer to design for is generic: neither an MCP server nor an
MCP client. Major releases are acceptable. The distributions stay in full
lockstep, documentation stays together, and the template is changed to support
this (3 November 2026). The client depends on MCP only by convenience; a later
version drops it, leaving shared protocol definitions ([#2015][2015]).

`derived` — So the package splits into separate distributions in one repository:
a library free of FastMCP, `markdown-vault-mcp` as the server, and a remote
client, all at one version with exact pins ([#2540][2540] records the names).
This serves the end state in the [library north star](library-north-star.md).
It needs release support for several distributions ([#3186][3186]), import
independence (including [#2016][2016]) and a CLI whose local and remote paths
are separate.
[Refinement #1472][1472] turned that into features under
[epic #1471][1471]; GitHub holds them and their dependencies.

`derived` — Order: import independence ([#2018][2018]) comes first because it
is unblocked, and the #1473 experiment showed it is small. It also proves the
library can stand alone before anything is renamed. What breaks nobody
comes next, on `main`: a server without private access to the vault
([#3199][3199]), and the release support, from building before the tag
([#3194][3194]) to several distributions at one version ([#3186][3186]). The
split ([#2019][2019]), the declared surface ([#1436][1436]), the consumer
documentation ([#2021][2021]) and the install checks ([#2022][2022]) are then
built on an integration branch and reach `main` together, so the library is
never published without its promise and its guide
(§ Revisions, 30 December 2026).
The client distribution ([#2000][2000]) follows in a later package
(§ Revisions, 30 December 2026).

`derived` — The announced library removals in [#1225][1225] and [#1236][1236]
shipped with `010`, so the declared contract in [#1436][1436] describes the
interface after them. The compatibility baseline is now the latest stable release,
not the `010` cut.

`derived` — Refinement must cover consumer-oriented installation, a getting-started
path, configuration and lifecycle guidance, practical examples, API reference,
compatibility policy and consumer validation. A public-name inventory alone does
not complete this outcome. Establishing that contract before broader capability
work exposes which assumptions belong to the vault and which belong to its MCP
integration, reducing uncertainty for later OKF and other consumers.

### Subsystems governed by an adopted north star

`stated` — A complex subsystem needs "a consistent vision over the whole
project/repo/lifetime, and not an in-session thought or mini-design. That is
true for OKF by actually for many subsystems, this is the acute problem"; the
north star "is that document", and "If that document is wrong or outdated then
it needs to be reopened and rediscussed holistically, with an audit of where it
touches existing code" (owner, 22 November 2026).

`derived` — [Epic #2460][2460]'s **Done when**: a change to a complex
subsystem is always made against its adopted north star, a decision the north
star does not support reopens it instead of being settled in one session or
pull request, and any contributor or agent working from a clone meets that
rule in the repository. OKF, version control and storage have adopted north
stars, and so have the library and the release system. The documentation system
has an issue for writing its own, and vault views and search have none by the
owner's choice ([registry](north-stars.md)). [Refinement #2461][2461] decides
which subsystems need one, in what order, and how the rule is enforced. Each
candidate gets a review first: OKF ([#2459][2459], which reopens the existing
one), git integration ([#2462][2462], which led to the version-control north
star), storage and search ([#2463][2463], which led to
[#2538][2538], writing its north star), the
library and its public surface ([#2464][2464], which led to the
[library north star](library-north-star.md)), the release system
([#2465][2465], which led to the
[release north star](release-north-star.md)), vault views
([#2466][2466], which decided against one) and the documentation system
([#2467][2467], which led to [#2557][2557]).

`stated` — On which subsystems need a north star: "All likely deserve a North
Star"; on a CI check that a pull request touching a governed subsystem names
its north star: "F4 likely never" (owner, 25 November 2026, refining
[#2460][2460]).

`derived` — The rule reaches a clone through three features, none of which
blocks a merge: the always-loaded instructions say which subsystems are
governed and carry a registry of each north star and what it governs
([#2493][2493]); two skills say how to work under a north star and how to
write, revise or reopen one ([#2494][2494], [#3299][3299]); and review reports
a change that steers away from the end state ([#2495][2495],
[#3299][3299]). The registry comes first because the other two need
it to tell whether a change is governed. A deterministic CI gate was
considered and is not planned: it can check that a north star is named, not
that the change fits it. Known unknown: how precisely the registry must name
governed code for a reviewer to apply it; resolved by [#2493][2493].

`derived` — The spikes now expect "yes", so each reports the decisions a north
star for its area would have to make, and writing those north stars stays
outside [#2460][2460]. The spikes are independent and may run in parallel;
taken one at a time, they go in the order that areas would otherwise change
unguided: git first, because its decisions are made piece by piece across the
most fix history and four queued packages (`028`, `030`, `033`, `060`) change
it; storage and search next, where the PostgreSQL vector work is on `main` with
deferred work remaining; then the library, which `029` builds on; then the
release system, whose unadopted vision document may make its spike short;
vault views and documentation last, with the least queued work.

`stated` — On what a north star is and when it is reopened: "It should not
be reopened as long as there is no contradiction, or confusion about the major
road ahead"; asked what an agent does where the north star is silent, the
owner chose "Implementation detail" (owner, 25 November 2026, while designing
[#2494][2494]).

`stated` — On what a north star is for: "there are certain *big* ideas behind
the roadmap, that cover multiple milestones and releases before coming to
fruition"; "small PR-level ideas an contributions often steer away from the
big picture. So we have to write down the intended end state or vision, which
is our north star". On whether it covers the road there: "In principle not.
But it can be convenient to also commit to that line of thinking" (owner,
1 January 2027, recorded on [#3299][3299]).

`derived` — This narrows how the frozen **Done when** of [#2460][2460] is read
without editing it: a decision the north star "does not support" is one that
steers away from the intended end state, or that shows one of its big ideas
may be wrong. Everything else continues, and being far from the end state is
normal. A north star is not a plan, a specification or a record of decisions,
and it mentions the route only where the route is part of the idea. The first
form of the rule had agents classify each decision as settled, silent or
ruled out. That produced about 310 statements of silence in 133 pull requests
and never asked about direction. [#3292][3292] rewrites the five adopted north
stars to this definition.

`derived` — The OKF north star came first because 025 was built against it
without it being consulted, and it was demonstrably out of date: it named OKF
0.2 as current, described pre-025 behaviour, and lacked the 21–22 November
decisions.

`evidenced` — [#2459][2459] reopened it. Three independent auditors, who saw
only the documents and the code, found 49 places where it was outdated, silent,
contradicted by the code or by another design document; the account holder
rediscussed the questions only they could settle; and the revision was adopted
as a whole on 25 November 2026 ([#2476][2476], with `okf.md` and the OKF
roadmap aligned in [#2483][2483]). The record of each decision, in the account
holder's words, is on #2459. Departures from the adopted text were filed into
the OKF packages, not into `020`.

### Faithful OKF bundles and explicit curation

`evidenced` — [Epic #1425][1425], whose **Done when** preserves its adopted
outcome: people and agents can inspect, improve and exchange ordinary bundles
without losing supplied authorship or review evidence, mistaking missing evidence
for assurance, or publishing an incomplete snapshot as a faithful one.
The [OKF roadmap](okf-roadmap.md#sequence-and-completion-boundaries) owns the
stage-level argument and completion boundaries.

`derived` — Start with scope, document roles and inventory, because those expose
what preservation, review and export must account for. Coordinate preservation
with honest applicability presentation: preserving a review cannot mean claiming
it certifies changed content. Once those foundations exist, retrieval and
publication can advance alongside curation. Git trailers and generated editorial
summaries supply no authority and do not gate publication.

`derived` — [Refinement #1467][1467] checks coverage of the frozen outcome and
divides the outcome into independently useful release slices, starting with
inventory. It checks the candidate boundaries below against actual feature
coverage and the coordinated preservation transition. The existing reports
provide useful observations; their presence alone does not make a stage ready
to build.

### Reliable Git integration, with an optional backend

`stated` — The owner clarified that libgit2 addresses the fragile CLI integration,
with eventual retirement of that integration as the longer-term ambition. Testing
an abstraction is not its product purpose. Git remains a likely fit for Obsidian
synchronization; database-backed MCP-only/library-only operation is a distinct
use case and an original reason for the abstraction (13 September 2026).

`evidenced` — [Epic #1313][1313] defines an opt-in alternative that preserves
the default CLI backend and the repository shapes it serves. Its **Done when**
retains that outcome and requires both backends to satisfy the same real-repository
scenarios. The epic spans cuts; the former `git` milestone was a theme.

`derived` — Preserve that bounded opt-in outcome. The longer-term ambition does
not retire the CLI now or silently change the epic's default/compatibility promise;
field experience and repository support must inform a later transition decision.

`derived` — The scenario coverage in [#1307][1307] comes before backend delivery
in [#1309][1309]: it reveals compatibility obligations while improvements still
benefit the default backend. The interface work in [#1308][1308] is the other
recorded prerequisite. Native dependencies carry these delivery edges;
[refinement #1468][1468] checks their coverage of the epic outcome and separates
the contract/test foundation from optional-backend delivery. If backend delivery
is still too large, refinement must find a supported end-to-end opt-in slice,
not release a selector whose advertised operations do not work.

`derived` — Independently, observable replication in [#1293][1293] comes before
write refusal in [#1299][1299], because evidence of failure modes determines
whether refusal can be useful without rejecting recoverable writes. General
Git diagnostics, operational traceability and CLI hardening can ship independently
of the optional-backend epic.

### Vaults with git submodules

`stated` — The owner chose the split (23 September 2026): read-only support for a
submodule inside the vault first, and writes into a submodule later as an epic
of its own. In the read-only slice a write into a submodule of a writable vault
is rejected rather than silently accepted and lost.

`evidenced` — Today a submodule inside the vault is scanned like any folder while
every git command addresses the superproject: a write lands on disk and never
reaches git ([#1564][1564]), a managed clone leaves the folder empty and a pull
moves the pointer without the bytes ([#1565][1565]), and the history tools return
nothing for its notes ([#1566][1566]). The git behaviour behind each is recorded
with sources in [reference/git-submodules.md](reference/git-submodules.md).

`derived` — [Epic #1561][1561] is the read-only slice. The refusal ([#1564][1564])
comes first because it stops data loss on its own; content currency ([#1565][1565]) and the history answer
([#1566][1566]) follow and can ship independently. [Epic #1562][1562] (writes)
carries only its refinement task ([#1567][1567]), blocked by those three: a
two-repository write path is shaped against a working read-only layout, and its
detached-HEAD and credential questions stay unknowns until then. The read-only
slice is packaged as `025` and the write epic as `060`, both after `020`. The
refusal ([#1564][1564]) moved ahead into `015` on 6 October 2026, because it
stops data loss on its own (§ Sustainable embedding storage and search).

### Versioned vaults without Git

`stated` — The owner wants both database modes considered: ordinary Markdown
files with database-backed history, extending the existing non-Git-managed use
case; and everything in the database, including current content and history,
without a required Markdown working tree. SQLite could serve MCP-only or
library-only consumers; MongoDB is another suggested candidate. These are use
cases and candidates, not completed feasibility findings or a selected engine.

`derived` — [Epic #1474][1474] holds the Git-free versioned-vault outcome.
It is separate from [#1313][1313]: one improves the Git implementation, the other
supports consumers that do not need Git. Both candidate database modes receive
an explicit scope decision; consideration of both does not promise simultaneous
delivery or permit silently dropping one. Existing file/Git workflows remain
supported. Database-owned content is a new optional direction, not a replacement
for the file-based product or the OKF ordinary-file exchange outcome.

`derived` — [Research #1476][1476] assesses the source-of-truth and versioning
contract for each mode before [refinement #1475][1475] selects delivery issues.
It distinguishes durable content/history from rebuildable search data, local
history from synchronization, and file-backed history from database-owned
content. Backup/recovery, external edits, portability and the supported consumer
experience determine feasibility; neither a physical database layout nor Git-like
branching and replication is assumed. The research allowance is provisional and
needs confirmation before execution; this pass records work, not a verdict.

`derived` — Feed the database use cases into the library contract work
([#1436][1436], [#1473][1473]) and shared substitution work ([#1308][1308]) so
those decisions consider intended consumers beyond Git. That is context, not a
claim that database delivery blocks `020`, or that libgit2 must ship first.
No database package or order relative to the selected Git/OKF follow-ups is
committed yet; research must expose useful boundaries before making that choice.

### Usable vault views

`evidenced` — [Epic #809][809] records the Paper redesign and preservation of
existing app behavior. Its **Done when** names that existing outcome: the four
views provide the intended visual experience in both themes while keeping their
navigation and interactions. Native sub-issues carry its historical children.

`derived` — [Refinement #1469][1469] checks the outcome before retiring this epic; closed
implementation tickets alone do not establish it. The mobile defect
[#859][859] remains a separate report whose relationship to acceptance must be
assessed. This check need not delay vault correctness or bundle foundations.

`stated` — "i want a new roadmap package 030 that collects all currently open
issues around the MCP app" (7 October 2026).

`derived` — `033 mcp-app` (then `030`) therefore carries the refinement ([#1469][1469]) and
every open issue on the app and its tools: the mobile display defect
([#859][859]), the runtime font dependency ([#1198][1198]), the app tools'
error outcomes ([#1640][1640]), and the SonarCloud reliability findings in the
SPA ([#1750][1750], [#1753][1753], [#1754][1754]). The epic itself carries no
milestone: only its acceptance check is open, and that check is what `033`
commits. Doing the refinement in the same cut as the fixes lets it decide
whether [#859][859] belongs to the epic's outcome with the fix in view, rather
than before it.

### Reader-shaped documentation

`stated` — Domain documentation lives only in places the template designates
for it, and non-domain documentation always belongs to the template, with no
exceptions (owner's ruling, 28 September 2026, work on [#1272][1272]).

`stated` — Superseded on 18 November 2026: after the detach "*everything* is
MVM owned", so where the template designates domain pages no longer constrains
this repository's documentation (§ Independence from the template and pvl-core).

`stated` — The owner chose a structure organised by reader goal, with one
Diátaxis kind per page, a Contribute section last on the site, a front-door
README, reference generated from code, and the template building it first so
this repository migrates onto it (28 September 2026).

`evidenced` — Round 1 of the persona review found blockers on most reader
paths, and found content outside the ownership rule with no recorded decision
behind it; the walks, counts and audit are in the review comments on
[#1272][1272] (28 September 2026).

`derived` — The template epic
([fastmcp-server-template#710](https://github.com/pvliesdonk/fastmcp-server-template/issues/710))
came first, because this repository cannot place its domain pages
compliantly until the template designates where they go; its pages shipped in
template v11.1.0. The migration epic [#1665][1665] is refined on that
release: the adoption first, because every other child places text in
blocks and directories only the adopted render has; then one feature per
section, in any order; then round 2 of the review, because it is the
measurement the epic's "Done when" names and the evidence the template's
review skill distils. The standalone accuracy bugs from round 1 were fixed on
the old site first, because they misled readers then.

`evidenced` — Round 2 ([#1685](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1685),
read at `369e4917` on the integration branch, 4 October 2026) did not meet the
epic's "Done when": blockers fell from 21 to 11 across the eight walks, three
walks still ended in a `misled` or `absent` blocker, the evaluator decided over
its tolerance, and the audit found 15 `non-domain-in-mvm` units and no
`domain-undesignated` one. No round-1 standalone bug recurred as a blocker. The
walks, counts and audit are in the round-2 comments on [#1272][1272]. Six of the
blockers were template defects, fixed in template v11.1.4; one was resolved by
adopting it.

`stated` — The owner ruled on the remaining four, which were filed as
documentation bugs: "The blockers are not documentation problems: the
underlying issues must be addressed, but that is not 1690" (4 October 2026).

`derived` — They left the epic for `013 surfaced-fixes`, the nearest cut for
behaviour work; the ruling names no package. So the migration's final pull
request merges with round 2's
measurement on record, and [#1665][1665] stays open: its "Done when" is
unchanged and not yet met. Unknown: which of round 2's remaining items (the
evaluator's overrun, the published and unpublished `non-domain-in-mvm` units,
the seven `unclear` ones) the epic must still answer before a third
measurement. Resolved by the owner's ruling on the open list in the round-2
summary on [#1272][1272]; not knowing does not change the order of `013`.

`evidenced` — [#1665][1665] was closed as completed on 6 October 2026, together
with the `011` milestone, with no closing comment. The index does not record
whether its "Done when" was judged met or the remaining round-2 items were
dropped; the unknown above stays open until the owner says which.

### Independence from the template and pvl-core

`stated` — The owner decided to detach this repository from
`fastmcp-server-template` and to fold in `fastmcp-pvl-core`, because with an
active contributing community the upstream dependencies hold the project back
(18 November 2026). After the detach, "*everything* is MVM owned".

`stated` — On pvl-core: "We fold it in and eventually get rid of it altogether.
many things are just wrappers around fastmcp that we can get rid of by doing it
directly, while others are helper functions that we can just transfer to a
different package name." (18 November 2026)

`stated` — The repository takes template v11.7.0 as its final sync before
detaching. On the support this project asked of the template in
[fastmcp-server-template#855](https://github.com/pvliesdonk/fastmcp-server-template/issues/855):
"we would not be depending on the template for this anymore. sibling project
might still want that behaviour" (18 November 2026).

`derived` — [Epic #2240][2240] freezes the template outcome: a contributor
changes any file here and passes every check without a template-conformance
rule, a `copier update` or an upstream pull request, and the instructions agents
load name this repository as the only place fixes go. [Epic #2241][2241] freezes
the core outcome: the server installs and runs without `fastmcp-pvl-core`, every
setting of the last stable release still works, and no shared-core layer
remains. Their refinement issues are [#2242][2242] and [#2243][2243].

`evidenced` — `FORKING.md`'s detach is kept current and smoke-tested upstream,
but only on a fresh render that never runs `pytest`. A trial detach of
`eb374b2` broke 10 tests here and the Lint job's config-surface check, which
reads `.copier-answers.yml`, and left the upstream routing in `CONTRIBUTING.md`
and the `TEMPLATE-OWNED` banners on the skills in place. The release-flow tests
that failed in the same trial fail identically without the detach in that
environment, so the detach does not touch them.
pvl-core 10.2.0 is about 11,700 lines with about 15,800 lines of tests.
Figures and method are in the epic bodies of [#2240][2240] and [#2241][2241],
and in [#2246][2246] for the config-surface check. The refinement's import scan
([#2274][2274]) corrects the epic's file counts: this project uses 53 of the 96
public names, from 21 source files, 23 test files and one script.

`evidenced` — Order: the template first. pvl-core is imported outside sentinel
blocks in `server.py`, `cli.py`, `config.py` and `_server_apps.py`, and the
`fastmcp-pvl-core` requirement in `pyproject.toml` sits outside its
`PROJECT-DEPS` block. Every core child therefore edits template-owned lines,
which the conformance push hook rejects until the detach lands.

`stated` — At refinement the owner chose, from the options proposed, to dissolve
pvl-core area by area directly instead of vendoring a copy first, and ruled that
`ConfigurationError` becoming this project's own class is not breaking
(18 November 2026).

`derived` — Within the core epic: the import shim ([#2274][2274]) first, because
it is the only change that touches many files, and afterwards each area changes
only the shim and its own call sites. Then the eight areas, in any order:
configuration and environment ([#2275][2275]), logging ([#2276][2276]), auth
([#2277][2277]), serving ([#2278][2278]), state stores ([#2279][2279]), the tool
boundary and instructions ([#2280][2280]), jobs ([#2281][2281]) and transfer
([#2282][2282]). Dropping the dependency ([#2283][2283]) comes last, and it
meets the epic's "Done when". Copying core in only to delete it again was the
cost the owner declined. The price is that core stays a dependency until the
last area lands. Folding pvl-core into the server side also serves
[#1471][1471]'s library free of pvl-core. [#2275][2275] resolves the coupling
left in [#2016][2016] (pvl-core's errors and environment helpers,
fastmcp-pvl-core#543).

`derived` — Known unknown: which names in each area are thin FastMCP wrappers
and which are helpers with their own logic, and so whether an area fits one pull
request. Each area feature answers this before coding and splits if needed.
[#2273][2273] may shrink what the configuration area has to keep, for example
the config-surface generator's provenance layers.

`stated` — This work goes first: the template part as package `010`, the
pvl-core part as `015`, ahead of every other open package (18 November 2026).
§ Packages has both. Bug [#2235][2235] keeps its lock-only override as the
near-term fix, in `010`; its CI-side option becomes a local edit once
[#2240][2240]'s detach lands.

`derived` — Refinement turned [#2240][2240] into features. The final sync
([#2245][2245]) comes first, because whatever it does not bring in has to be
ported by hand afterwards. Stopping the tracking ([#2246][2246]) comes next,
because its conformance gate is what blocks every other child: the project
settings file ([#2247][2247]), the fix routing ([#2248][2248]), the
single-owner skills and docs ([#2249][2249]) and the experimental Python leg
([#2250][2250]) all edit template-owned lines, and they can then land in any
order. The same gate blocks [#1728][1728], [refinement #2251][2251] and every
child of [#2241][2241].

`derived` — Coverage falls short in one place, and the criterion stays as
frozen: while pvl-core is a dependency, fixes to its behaviour still go
upstream, so "the only place fixes go" holds only once [#2283][2283] drops the
dependency. [#2240][2240] stays open until then.

`derived` — The sentinel blocks stay. Five generators and the config-contract
test parse them; only the ownership wording around them goes. The detach keeps
`claude.yml`, the `@claude` responder this repository advertises, unless the
owner decides otherwise on [#2246][2246].

### Tests that are small and at the right level

`stated` — "We have tried to get agents to write minimal tests but failed
repeatedly. And with minimal I mean: only the functionality that needs
testing. Your default tendency send to turn every small test into an
integration scale test. Often while trying with live data instead of a mock."
On sizes: "Google (1a-a) is likely fine, with the repos test refactored to
that" (owner, 9 December 2026, quoted on [#2778][2778]).

`evidenced` — Three epics carry this. [#2778][2778] wrote the rules down
(design.md § Testing Strategy, the `writing-tests` skill, the size guard and
the shared doubles) and merged through [#2819][2819]. [#2785][2785] gave CI a
faster verdict and merged through [#2834][2834]; its outcome includes a
measured pull-request verdict time. [#2797][2797] migrates the existing suite.

`derived` — In [#2797][2797], the record of migrated subsystems
([#2858][2858]) comes first: no batch can be called done without it, and it is
cheap. The parsing and links pilot ([#2861][2861]) follows, because its units
take text and need none of the missing doubles, and because it settles the
largest unknown for every later batch: how many test files fit one reviewable
pull request. The other subsystem batches run in any order after it; the
vault's own units ([#2865][2865]) wait for the filesystem double
([#2859][2859]) and the clock ([#2860][2860]). The MCP ([#2868][2868]) and
CLI ([#2869][2869]) residues come last, because only then is it known what is
left at those layers.

`stated` — "Please see if you can drive the milestone to completion on an
integration branch" (owner, 27 December 2026, quoted on [#2797][2797]). The
batches after the pilot therefore go to `integration/test-practice`, and that
branch reaches `main` in one pull request. The pilot went to `main` directly.

`stated` — "Then we will start 2868 on a new branch off main. After we merged
the work so far" (owner, 29 December 2026, in session). The branch reached
`main` in [#3057][3057] with every batch up to the CLI. The MCP batch
([#2868][2868]), the tests of the repository's own tooling ([#3118][3118]) and
the mutation trial ([#2784][2784]) go to `integration/test-practice-2`.

`evidenced` — The mutation trial ([#2784][2784]) found what coverage hides.
On the path policy, whose tests run every statement, it named 25 lines that
could be changed unnoticed. 16 of them were worth a test, some because they
keep closed paths closed ([#3181][3181]), and one led to a bug
([#3180][3180]).

`derived` — That makes it worth having as a report on the lines a pull request
changes, and not as a gate, because it also names lines that need no test.
[#3182][3182] proposes the report; whether to build it is the owner's decision.

### Work that says when it may start and when it is finished

`stated` — "Q1-3 agreed" (owner, 26 December 2026, in session; recorded
under Decisions on [#2924][2924]). The first of those questions was whether
this work borrows single ideas from the `work-lifecycle` plugin in
`pvliesdonk/claude-plugins` into this repository's own skills, with epics as
parent issues and packages as milestones untouched, and without running the
plugin's installer.

`derived` — [#2924][2924] is the epic. Its outcome is that an agent picking
up an issue can tell from the repository alone whether it may start, what the
owner has decided and what is left to it, and when its pull request is
finished; that a stack reaches the owner as one linked, settled unit; and
that an empty Claude subscription blocks nothing. Nothing in the released
server changes.

`stated` — On why the automatic review had been switched off: "That was
because it makes a relatively public repo *dependent* on my Claude
subscription. If it runs out of credit then the workflow is broken, including
renovate. And there are a lot of contributions." (owner, 26 December 2026,
quoted on [#2930][2930]).

`derived` — The review [#2930][2930] brought back is therefore never a
required check, and it ends green with a notice when it cannot run.

`stated` — "One point of attention is that changing the Claude workflow means
it will not run in that pr. So likely we want that as a standalone" (owner,
26 December 2026, quoted on [#2924][2924]).

`evidenced` — The two workflow children therefore went to `main` first and
on their own: [#2931][2931] and [#2930][2930], through pull requests
[#2938][2938], [#2946][2946] and [#2948][2948]. The review workflow's first
run, on the pull request that adds it, shows the reason: the action declines
to sign in when the workflow differs from the default branch's copy
([reference page](reference/claude-code-action-run.md)). Its first review
with a verdict came on the pull request that added this section,
[#2958][2958], into `integration/work-lifecycle`.

`derived` — Every other child runs on `integration/work-lifecycle` and
reaches `main` in one pull request, because the skills and pages name each
other: a split skill, a new label and the pages that point at them are wrong
in every intermediate state.

`derived` — On that branch, linked stacks ([#2932][2932]) come first. The
children after it are built as stacks, and what the `stacking-prs` skill says
about GitHub's stacks is not backed by a reference page until that child
writes one. The limit on open pull requests ([#2933][2933]), the hook that
checks every pushed branch ([#2937][2937]) and the rule for skipping it
([#2944][2944]) follow, because each changes how the later children are
shipped. The states page with the definition of ready ([#2926][2926]) comes
before the two skills that use the `ready` label: `refining`
([#2928][2928]), which also needs the `grilling` copy ([#2927][2927]), and
the split of `authoring-issues-prs` ([#2929][2929], with [#2368][2368]). The
contribution checklist ([#2943][2943]) follows the split, because it points
at one of the new skills. The documentation rules for a review
([#2940][2940]) can come at any point after [#2930][2930].

`derived` — The protection children share the ruleset files, so they run as
one sequence: the merge-method check ([#2936][2936]) with the reference page
on what a ruleset can select, which also settles claims that
[#2941][2941] and [#2942][2942] mark as unverified; then the pull-request-only
bypass on `main` ([#2942][2942]), the pinned required checks
([#2941][2941]) and the integration branches without a bypass
([#2934][2934]). The weekly comparison with the live settings
([#2935][2935]) comes last, because it reads the files the others change.

### Other ambitions remain available

`derived` — Vault creation ([#1245][1245]) deserves a mechanism decision before
committing the scaffold or its walkthrough. The recorded
[creation discussion][creation-decision] separates one-time creation of user data
from possible refreshes of shared method packs. It supplies a useful boundary,
not a reason to commit every proposed creation mechanism to one release.

`derived` — Multi-vault hosting, per-user permissions, non-Markdown content
and attachment graphs remain independent ambitions, represented by
[#1232][1232], [#1233][1233], [#1234][1234] and [#1359][1359]. Storage scaling
([#1377][1377]) is now part of `015`.
No platform-wide release is implied by their proximity in the backlog. Refine
the concrete need before creating additional epics or packages. Documentation,
maintenance and infrastructure issues likewise remain actionable wishes without
a mandatory parent or a release promise.

## Packages

`stated` — **[010 template-detach](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/35)** and
**[015 pvl-core-fold](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/36)** come before every other open package
(18 November 2026).

`evidenced` — A closed package's title gives up its ordinal for the release
version at the cut (`v6.0.0 incremental-embeddings`), so the shipped
`010 reliable-vault` and `015 incremental-embeddings` below no longer hold those
numbers; the lowest ordinal on an open item was `024` (issue search by milestone
title, 18 November 2026).

`derived` — **010 template-detach** carries the children of [#2240][2240] and
[#2235][2235]. Most of it is `chore`, `ci` and `docs`, which cut no release on
their own; its kind follows whatever user-facing commit the final sync
([#2245][2245]) brings, and the template's v11.7.0 changes are features. The
epic itself carries no package: it stays open until `015` drops the pvl-core
dependency ([#2283][2283]; § Independence from the template and pvl-core).

`derived` — **015 pvl-core-fold** carries the whole fold: the import shim, the
eight area features and the dependency drop ([#2274][2274] to [#2283][2283]).
Its kind is not major: the owner ruled that the one candidate break,
`ConfigurationError` becoming this project's own class, is not breaking.

`derived` — Because the release workflow then closed the lowest open package at a
stable cut, `010` and then `015` are what the next stable cuts consume. A
stable release cut before either is complete unassigns its open members.

`stated` — Stable releases pause until these packages ship: "This is the plan"
(18 November 2026).

`derived` — **[010 reliable-vault](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/12)
(major)** is the first cut: carry the adopted
platform transition, announced compatibility removals and overwrite-protection
default change together with bounded correctness repairs, so subsequent
capability work starts from a dependable baseline. Its GitHub milestone owns
membership. The exact version is computed from what lands.

`evidenced` — Major intent accounts for the template/FastMCP adoption already
recorded in [commit 2c7d46e5][template-adoption]. The already-announced library
removals ([#1225][1225], [#1236][1236]) and
[operator default change](../reference/configuration.md#write-safety) were checked against
stable behavior during
this reconciliation; their original next-major deferral is the reason to group
them here. Other former `v5` wishes do not acquire a release commitment.

`stated` — **[011 reader-shaped-docs](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/18)**
carries the documentation migration ([#1665][1665]) and the template epic it
adopts, as one cut (28 September 2026).

`stated` — **[013 surfaced-fixes](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/19)
(patch)** holds the code defects the migration surfaced, as their own cut after
`011` (4 October 2026).

`derived` — Round 2's four remaining blockers joined `013` as behaviour work;
§ Reader-shaped documentation has the ruling that took them out of the
migration.

`stated` — "Reopened already and we'll do #1734 first" (6 October 2026),
after the triage found `011` and `013` closed before the stable 5.1.0 cut.

`derived` — The release workflow then closed the lowest open package at a stable cut.
With `011` and `013` closed, the 5.1.0 promotion would have consumed `015` and
returned its open members to the backlog. Reopening `013` makes 5.1.0 consume
it, carrying [#1734][1734].

`evidenced` — **[015 incremental-embeddings](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/14)**
ships the built-in backend and one service backend together, with incremental persistence, bounded-memory exact retrieval,
compatible migration and recovery, and a validated operating envelope (its
milestone description). Its release kind is what knope cuts from the commits;
the library changes already on the trunk since v5.1.0 carry `!`, and the
default-store change asks nothing of an operator ([#1900][1900]). § Sustainable embedding storage and search has the
argument.

`stated` — **[016 Query a hosted vault from the terminal](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/21)
(minor)** ships epic [#1829][1829] after `015`: the hosted terminal workflow,
reviewed child by child on its integration branch (2 November 2026).
§ Hosted terminal discovery has the argument.

`stated` — **[020 first-class-library](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/13)**
delivers the owner's selected next outcome: supported library use with proper
documentation, centered on [#1436][1436]. Research and refinement belong to this
package; implementation membership is completed from their findings.

`derived` — **Major intent.** The split chosen in [research #1473][1473] moves the
library to a new import package, and majors are acceptable to the owner, so plan
`020` as a major. Its timing depends on the library and release north stars
([#2540][2540], [#2547][2547]) and on this project's own release support for
several distributions ([#3186][3186]), which replaces the template support once
asked for in
[fastmcp-server-template#855](https://github.com/pvliesdonk/fastmcp-server-template/issues/855).

`derived` — `020` follows `015` (§ Constraints and direction). The embedding
research informs its storage, lifecycle and installation expectations without
blocking the library research, which can run concurrently.

`stated` — **[021 backlog-fixes](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/22)**,
**[022 startup-and-memory](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/23)**
and **[023 reported-bugs](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/24)**
come before `028`, in that order (15 November 2026). Each draws its issues from
the contributed pull requests open on that date.

`derived` — **Patch intent for all three.** `021` holds owner-filed bugs whose
contributed fixes are small, and the test-only de-flake work lands first inside
it, so that CI is quiet for everything after. `022` holds owner-filed bugs whose
contributed PRs need an owner decision before review, and since `021` shipped
it also takes the small owner-filed fixes that need none. `023` holds bugs the
contributors reported, which join after their issues are accepted. The order
follows from that: the least open decision ships first.

`stated` — Since `022` shipped, `023` also takes the small owner-filed fixes,
decay, tests and docs contributed after packaging, as `022` did (17 November
2026).

`stated` — **[024 okf-evidence](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/25)**
follows `023` with the contributed OKF evidence work under [epic #1425][1425]
(16 November 2026). Since 20 November it holds only the starting points of the
contributed OKF chain: [#1444][1444], [#2059][2059] and the slices
[#2378][2378] (of [#1413][1413]) and [#2379][2379] (of [#1446][1446])
(§ Revisions, 20 November 2026).

`derived` — **Major intent**, because the owner kept the breaking marker on
the [#1444][1444] fix: malformed review records no longer promote
`derive_trust_tier`.

`stated` — `024` also takes two breaking fixes outside OKF, because it is
already a major (17 November 2026). [#1631][1631] accepts only a closed set of
history date forms, and [#2205][2205] refuses degenerate or colliding search
weight maps.

`derived` — The content name `okf-evidence` no longer covers everything in the
package. It is a label, not a scope.

`stated` — **[025 contributed-features](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/26)**
follows `024` with eight owner-filed features that have contributed PRs:
[#1293][1293], [#1241][1241], [#1923][1923], [#875][875], [#1605][1605],
[#1496][1496], [#2031][2031] and [#1405][1405] (17 November 2026).

`derived` — **Minor intent.** Each feature still has an open design question
for the owner, recorded in the package description. A feature's PR merges only
after that ruling, and one left unsettled at the cut moves out rather than
holding the release.

`stated` — `020 first-class-library` is renumbered `027` and `025
submodules-read` is renumbered `028`, so that `024` fits after `023` and the
order is otherwise unchanged (16 November 2026). Each milestone keeps its
identity and membership.

`stated` — The candidate cuts of [epic #1425][1425] and [epic #1313][1313]
(§ Follow-up slices) are packages, OKF inventory first (18 November 2026). To
put both tracks' first cuts directly after `025`, `027 first-class-library`
became `028`, `028 submodules-read` became `029`, and `030 mcp-app` became
`033`. Each milestone keeps its identity and membership:

`derived` — The list shows the packages as re-cut on 20 November 2026, after
that statement (§ Revisions); the OKF entries no longer have their 18 November
membership. Since 21 November 2026 every ordinal from `025` to `041`
is one higher, so that OKF v0.3 conformance takes `025` (§ Revisions).

- **[test-practice](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/44)**
  (not a release package): the open work of [#2778][2778] and [#2797][2797]
  (§ Tests that are small and at the right level). Test-only and CI changes,
  which cut no release on their own. The milestone carries no ordinal, so a
  stable cut never closes it; it is closed by hand.
- **[work-lifecycle](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/45)**
  (not a release package): the children of [#2924][2924] (§ Work that says
  when it may start and when it is finished). Instructions, skills, workflows
  and repository protection, which cut no release on their own. The milestone
  carries no ordinal, so a stable cut never closes it; it is closed by hand.
- **[north-star-governance](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/43)**
  (formerly `020`; not a release package):
  epic [#2460][2460], refinement [#2461][2461], the OKF north star's
  reopening [#2459][2459], the three features that carry the rule
  ([#2493][2493] first, then [#2494][2494] and [#2495][2495]), and the spikes
  for the other subsystems ([#2462][2462] to [#2467][2467]), and writing the
  storage, library, release and documentation north stars that followed
  ([#2538][2538], [#2540][2540], [#2547][2547], [#2557][2557]), and the
  template-artifact removal ([#2558][2558]). The rules then move from
  settling decisions to judging direction ([#3299][3299]), and the adopted
  north stars are rewritten to match ([#3292][3292]), before the
  documentation north star is written. Docs and process, which cut no
  release on their own, like `010 template-detach`: the reopening's code
  departures went to the OKF packages below. The milestone carries no ordinal,
  so a stable cut never closes it; it is closed by hand.
- **[025 okf-v03-conformance](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/42)**
  (major): epic [#2401][2401]: research [#2403][2403] first, then one bug per
  departure from the spec, including the three the north-star audit found
  ([#2484][2484] to [#2486][2486]).
- **[026 contributed-features](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/26)**
  (minor): the owner-filed features [#1293][1293], [#1241][1241],
  [#1923][1923], [#1605][1605], [#1496][1496] and [#2031][2031], the accepted
  contributor features [#2311][2311], [#2124][2124] (narrowed) and
  [#2090][2090], and the bug [#1938][1938] (§ Revisions, 28 November 2026).
- **[027 okf-capabilities-inventory](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/27)**
  (major): what exclusion means ([#1610][1610]) and the fixes it settles
  ([#1606][1606], [#2607][2607], [#2608][2608]); what the server serves
  ([#2602][2602], after [#2605][2605]); the audit freed from local exclusion
  ([#2488][2488]) and the bundle inventory from the store, with its consumers
  ([#1442][1442], [#1421][1421]); capability grants that the declaration
  cannot switch off ([#2487][2487], [#2380][2380], [#1419][1419],
  [#1432][1432]), shipped together; and index robustness ([#2604][2604],
  [#2616][2616], [#2617][2617]) (§ Revisions, 29 and 30 November 2026).
- **[028 git-contracts](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/28)**
  (major): the git command line behind an engine port ([#2513][2513],
  [#2514][2514], [#2515][2515], [#1310][1310]), the engine setting and the
  no-history engine ([#2516][2516], [#2504][2504], [#1308][1308],
  [#1569][1569]), the shared scenarios ([#2517][2517]), and a caller's
  vocabulary that names no engine ([#2502][2502], [#2506][2506]), with
  [#2224][2224] (§ Revisions, 9 December 2026).
- **[029 first-class-library](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/13)**:
  (major) the `027` of the sections above, without the client distribution
  (§ Revisions, 30 December 2026).
- **[030 submodules-read](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/15)**:
  the `028` of the sections above.
- **[032 okf-provenance](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/29)**
  (major): explicit authoring ([#1422][1422]), then preserved provenance
  ([#1412][1412], [#1443][1443], [#2057][2057]), then reserved files without
  seeded placeholders ([#1438][1438]).
- **[033 git-optional-backend](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/30)**
  (minor): [#1309][1309].
- **[034 mcp-app](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/20)**:
  the `030` of the sections above.
- **[035 okf-write-groups](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/39)**
  (minor): [#1677][1677], the git conflict fixes its pull deferral sits on
  ([#1395][1395]) and [#1415][1415].
- **[036 okf-observations](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/40)**
  (minor): [#1414][1414] and [#2045][2045].
- **[037 okf-review-binding](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/41)**
  (major): [#1445][1445] and [#1413][1413].
- **[038 okf-publication](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/34)**
  (major): [#1448][1448], and [#2568][2568], whose validity is to be settled
  when the package is refined.
- **[039 okf-repair](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/32)**
  (major): [#1420][1420], [#2061][2061] and [#2062][2062].
- **[040 okf-navigation](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/31)**
  (minor): [#1611][1611], [#1612][1612] and [#1394][1394].
- **[041 okf-retrieval](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/38)**
  (major): [#1447][1447], [#2058][2058] and [#1446][1446].
- **[042 okf-editorial-history](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/33)**
  (minor): [#1416][1416], [#1418][1418] and [#2381][2381].

`derived` — The OKF packages follow the order in which the contributed pull
requests are built, not the candidate cuts of § Follow-up slices (§ Revisions,
20 November 2026). The candidate rows still name the outcomes. An open decision
inside a package is work for that cut, not a reason to keep its issue out.

`stated` — "The milestone is a collection of issues to resolve for a release.
Not a collection of already accepted PRs" (20 November 2026). A
contributor-filed issue therefore joins the package it is meant for, and
accepting it is work inside that package. This
supersedes the 17 November rule that a contributor-proposed issue has no
package until accepted.

`stated` — "If a PR carries ! then it will be a major break" (20 November
2026). By that rule `024`, `025`, `027`, `032`, `037`, `038`, `039` and
`041` are majors (as renumbered on 21 November 2026).

`derived` — Two packages were added on 20 November 2026:

- **[030 terminal-followups](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/37)**
  (minor) holds the contributed follow-ups to the shipped hosted terminal epic
  [#1829][1829]. The free ordinal before `031` keeps them from waiting on the
  OKF and Git tracks, which they do not depend on. It is `031` since 21
  November.
- **[038 okf-retrieval](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/38)**
  (major) is the evidence-aware retrieval cut of § Follow-up slices, which had
  no package. It follows the evidence and inventory cuts it reads from. It is
  `040` since the re-cut later that day, and `041` since 21 November.

`derived` — **[029 submodules-read](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/15)
(minor)** follows `028` with the read-only submodule epic [#1561][1561], less the
refusal that moved to `015`.

`stated` — **[033 mcp-app](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/20)**
collects the open MCP app issues as one cut (7 October 2026).

`derived` — **Minor intent**, because [#1198][1198] is a feature; the rest are
defects and decay. The owner set the ordinal, which places it after `029` and
before `060` (renumbered from `030` on 18 November 2026). § Usable vault views
has the argument.

`derived` — **[060 submodules-write](https://github.com/pvliesdonk/markdown-vault-mcp/milestone/16)
(minor, provisional)** ships the writable-submodule epic [#1562][1562] atomically,
refined after `029` lands. § Vaults with git submodules has the argument.

### Follow-up slices after `020`

`derived` — The following are candidate release boundaries for the owner's two
selected follow-up epics, not milestone membership or implementation plans.
Refinement assigns ordinals and commits the nearest coherent cuts once their
scope is understood. Start with the Git contract/test foundation and OKF bundle
inventory; their relative release order is not yet selected. Neither track waits
for the other epic to finish, and the optional backend does not gate OKF.

All rows below are `derived`. Names describe an outcome; prerequisites express
needed contracts, not a requirement to finish every issue in an earlier stage.

| Track | Candidate cut | Independently useful completion boundary | Ordering argument |
| --- | --- | --- | --- |
| Git | Real Git contracts | Existing CLI behavior is exercised against real repositories, and backend substitution seams preserve that behavior and the supported library contract. | Reveals compatibility obligations before adding a second implementation. |
| Git | Optional backend | An operator can opt into a supported alternative, with shared scenario coverage, actionable capability refusals and installation/operation documentation; CLI remains the default. | Requires the contract/test foundation. Reassess backend capabilities during delivery, not from the historical spike alone. |
| OKF | Bundle inventory | Inspect scoped, role-aware bundle membership independently of search admission, without forcing concept metadata into navigation/history. | Exposes the material every later service must preserve or assess. |
| OKF | Faithful storage and explicit policy | Preserve supplied provenance and extensions; expose semantic-write authority and effective capabilities, with an explained upgrade path and honest uncertainty about retained reviews. | Requires role/scope inventory. Basic review-applicability presentation ships here; it cannot be deferred behind misleading certification. |
| OKF | Evidence and applicability | Distinguish claims, local observations and policy assessments across relevant change routes; show which revision evidence supports and where history is unavailable. | Extends the basic honest presentation with fuller observation coverage, without delaying preservation for complete history. |
| OKF | Deliberate authoring and review | Explicit authoring, repair and snapshot/check-specific review are usable workflows, with imported claims distinct from local checks. | Requires preservation/policy and evidence contracts. Refine authoring and review separately if this is still more than one useful cut. |
| OKF | Generated navigation | Explicitly authorized generated listings converge across writers while authored navigation survives; recovery respects role and authority. | Requires inventory, policy and observations, not generated editorial explanations. |
| OKF | Editorial history | Deliberate knowledge events preserve curated history and can span concepts; any assisted explanation is an attributable proposal. | Uses the curation contracts; navigation convergence is a separate completion boundary, not a reason to bundle both. |
| OKF | Evidence-aware retrieval | Citation sources and affected concepts are discoverable; retrieval purpose and evidence limitations remain visible. | Inventory and evidence unlock this alongside curation; assess citation traversal and policy-aware ranking as separate cuts if needed. |
| OKF | Faithful publication | Publish an explicit scoped snapshot with preserved membership/link meaning and an honest report about the actual artifact. | Inventory, preservation and evidence unlock this alongside curation/retrieval. New-review publication alone needs deliberate review. |

`derived` — These boundaries refine, rather than replace, the
[OKF stages](okf-roadmap.md#sequence-and-completion-boundaries). Publication is
listed last for readability, not as a dependency on every preceding row.
Each candidate needs documentation and validation of its own supported outcome.
Do not make one broad existing issue span multiple milestones: refinement splits
delivery issues where a candidate boundary cuts across their current scope,
preserving the epic's frozen acceptance outcome.

`derived` — Capability cuts have provisional minor intent, unless a PR in the
cut carries a breaking marker, which makes it a major (§ Packages, 20 November
2026). The Git foundation may need an explicit release-version override
if its changes are only refactoring/tests; a package label does not itself cut a
release. Every cut is classified against the stable operator/library contract
it will follow, especially the contract established in `020`.

`evidenced` — [The package convention](../../.agents/skills/roadmapping/SKILL.md#packages)
selects the lowest open ordinal as current. Membership commits an issue to one
cut; no milestone means backlog. Epics spanning cuts have no milestone. Package
descriptions and native issue dependencies carry membership and executable order;
this index carries their rationale, without copying progress or item lists.

## Known unknowns

All entries below are `derived`: questions for the linked work, not newly
verified implementation findings.

| Question | Resolved by | Consequence for order |
| --- | --- | --- |
| Which support for several lockstep distributions must this project build itself, and which parts of the folded-in pvl-core (client, authentication, non-MCP API) does the split reuse? | [Refinement #2251][2251] of [#1471][1471]; [fastmcp-server-template#855](https://github.com/pvliesdonk/fastmcp-server-template/issues/855) no longer gates it | Decides when the split can ship; the import-independence work in `020` does not wait for it. |
| Which names in each pvl-core area are thin wrappers around FastMCP, and which are helpers to keep under this project's names, and does each area fit one pull request? | Each area feature, [#2275][2275] to [#2282][2282], before it codes | Effort and splitting only; the areas run in any order. |
| What documentation and consumer validation make the library independently adoptable? | [Refinement #1472][1472], using [#1436][1436] and the research verdict | The package must deliver a supported consumer experience, not only a list of public names. |
| How should Obsidian lookup coexist with source-relative links? | The compatibility decision in [#1383][1383] | Leave this defect outside the cut until its desired semantics are settled; the choice is not supplied by its old priority proposal. |
| What is the smallest useful bundle-inventory boundary, and which later services can use it? | [#1442][1442] and [refinement #1467][1467] | Answer before committing the foundation package; the adopted outcome remains fixed. |
| Which preservation and capability changes need an operator migration, and how are retained reviews presented honestly? | [#1412][1412], coordinated with [#1443][1443] and [#1444][1444] | Classify the transition before promising a minor cut. Full historical observation need not precede basic uncertainty presentation. |
| Which backend compatibility cases remain unpinned? | [#1307][1307] and [refinement #1468][1468] | Learn from the shared scenarios before delivering the optional backend. |
| What makes both file-authoritative/database-history and database-authoritative vault modes viable, and which database fits each? | [Research #1476][1476], then [refinement #1475][1475] | Resolve scope before committing database delivery; feed relevant consequences into the library and shared-interface work without an automatic blocker on `020` or libgit2. |
| Which replication failures justify refusing writes? | [#1293][1293], then the decision in [#1299][1299] | Observe before committing refusal semantics. |
| Does the Paper experience meet its original outcome, including the implications of the mobile report? | [Refinement #1469][1469], considering [#859][859] | Answer inside `033`, before closing the epic. |
| Which creation mechanism meets the agreed boundary? | [#1245][1245] | Decide before committing the scaffold and walkthrough. |
| Do attachment graph nodes require non-Markdown search admission? | Scope decision in [#1359][1359], with [#1234][1234] | Not knowing does not change the first cut or OKF foundation refinement; no speculative dependency is created. |
| Does the built-in backend stay within a documented memory and latency envelope on every supported install route, including SQLite builds without the WAL-reset fix? | Answered by [#1899][1899]'s measurements ([operating-envelope.md](operating-envelope.md)) and the runtime policy in [#1896][1896]; no number proposed on [#1506][1506] is adopted as a budget | The owner chose streamed SQLite as the default ([#1900][1900]). The release kind of `015` follows from its commits. |
| How many test files fit one reviewable pull request when a subsystem's tests are migrated? | The pilot batch [#2861][2861] | Batches larger than that are split into child features when they are picked up; the order does not change. |
| Does keeping a submodule current on pull need an operator switch, and what happens when the submodule tree is dirty? | [#1565][1565], under [refinement #1563][1563] | Decide before committing the read-only slice to a cut; the refusal in [#1564][1564] does not depend on it. |
| Which branch and credentials does a writable submodule use, given the detached HEAD `submodule update` leaves and a remote of its own? | [Refinement #1567][1567] | Not knowing does not change the read-only slice; do not shape the write path before it lands. |
| How does the docs migration interact with the `020 first-class-library` package's documentation work? | [Refinement #1666][1666] of [#1665][1665], with [#1436][1436] | Not knowing does not change the template-first order; decide at refinement whether library docs move with `020` or with the migration. |

`derived` — The distribution and database-mode decisions change their respective
delivery scopes, so each has a research issue with an explicit appetite. Other
recorded unknowns retain their existing resolution pointers; create further
spikes only when the answer changes the next action and no planned work resolves it.

## Revisions

### 13 September 2026 — replace inherited buckets with deliberate cuts

`stated` — The owner's instruction on [#1462][1462] removes the old milestones
as constraints and preserves issues as things still wanted. The owner confirmed
the proposed correctness-first ordering during the reconciliation.

`derived` — Reassessed release membership from that premise. Archived the legacy
`v5`, `git`, `v4.3`, `v4.4` and `okf-roadmap` milestones, recording their former
open membership in their descriptions before unassigning it. Historical closed
membership and milestone identities remain recoverable. Only explicitly selected
work joins the new package; all other former members return to unassigned backlog.

`derived` — Restore one product-wide argument, retain the adopted OKF direction,
and normalize the open epics with outcome statements, refinement tasks and native
relationships. The outcomes are carried forward from their existing descriptions,
not rewritten to match a fresh decomposition. No feature is declared ready and
no epic is declared delivered by this migration.

`evidenced` — [PR #1390][1390] preserves the earlier roadmap proposal and its
record of prior discussions. This index replaces its milestone model and package
proposals under the owner's new instruction; it does not treat unmerged agent
synthesis as newly stated user intent. The studies linked there remain working
material on their branches. The adopted [OKF roadmap](okf-roadmap.md) retains its
stage argument; this index replaces its old theme-milestone and release references.

### 13 September 2026 — support the library as the next product outcome

`stated` — After accepting correctness first, the owner directed that the package
after `010` promote the vault to a first-class library with proper documentation.
The owner explicitly asked research to determine whether that also means splitting
the vault library and supporting MCP surface into separate PyPI distributions.
This revises the earlier preference for OKF foundations immediately after `010`.

`derived` — Commit the announced next-major changes to `010`, then establish
`020 first-class-library`. Preserve [#1436][1436] as the existing API-contract
issue under [epic #1471][1471], with [research #1473][1473] informing
[refinement #1472][1472]. The research is planned, not a completed finding.
Package separation and release kind remain open decisions; neither the package
title nor the broad architectural studies settle them.

### 13 September 2026 — slice both follow-up epics

`stated` — The owner selected [#1313][1313] and [#1425][1425] as follow-ups
and asked to break them into smaller packages.

`derived` — Record candidate cuts for both tracks after `020`, replacing the
earlier asymmetry of OKF next and Git merely available. Keep their independent
dependency paths, the OKF preservation/applicability delivery constraint and
the original epic outcomes. [#1468][1468] and [#1467][1467] own refinement into
bounded delivery issues and concrete package membership; no entire epic or
distant unrefined slice acquires a release promise here.

### 13 September 2026 — distinguish Git reliability from database-backed use

`stated` — The owner corrected the abstraction-test framing: libgit2 is for
reducing dependence on the fragile CLI integration, while database-backed
operation is an original purpose of the abstraction. Both file-authoritative
history and database-owned vaults are to be considered, with different needs
from Git-based Obsidian synchronization.

`derived` — Record [#1474][1474] with research and refinement, keeping both
modes open and the engine undecided. Preserve #1313's frozen opt-in outcome
alongside its longer-term motivation. This extends the product's optional storage
directions without changing current runtime design, the OKF exchange outcome,
or the selected `010` / `020` order.

### 23 September 2026 — re-cut `010` after the withdrawn 5.0.0

`evidenced` — The 5.0.0 release run tagged and announced the cut, then failed
before any artifact was published; [#1556][1556] records the failure and the
withdrawal of the tag, GitHub release and `5.0` docs.

`stated` — The owner chose to withdraw 5.0.0 and re-cut `010` as a
`5.0.0-rc.1` from `main`, carrying the work merged since, rather than
re-running the failed publish. The owner accepted committing [#1551][1551],
[#1532][1532] and [#1544][1544] to `010`, landing before the rc, and moving
[#1370][1370] to `015`.

`derived` — `010` therefore keeps its milestone and major intent and now also
carries link-fidelity repairs, large-vault indexing ([#1535][1535]) and the
template v9 adoption. The remaining open bugs stay backlog with their existing
resolution pointers; [#1383][1383] still waits on its compatibility decision.

### 23 September 2026 — chart submodule support as two epics

`stated` — The owner asked what it takes to support a vault where part of the
vault is a git submodule, chose read-only support first with writes as a later
epic, and added that the read-only slice must reject a write into a submodule
instead of accepting and losing it.

`evidenced` — The investigation reproduced every git command the server issues
against a superproject holding one submodule (git 2.55.0); the findings are the
[reference page](reference/git-submodules.md) and the issues under
[#1561][1561] and [#1562][1562].

`derived` — Neither epic joins a package yet; § Vaults with git submodules
argues the order.

### 28 September 2026 — chart reader-shaped documentation

`derived` — Added § Reader-shaped documentation after [#1272][1272]'s round-1 review.
The template epic precedes this repository's migration epic; neither joins a
package yet.

### 2 October 2026 — refine the documentation migration

`derived` — Template v11.1.0 shipped the structure, so [#1665][1665] is
refined: adoption, then one feature per section, then round 2 as the
measurement. The ordering argument above is restated accordingly; the
"Done when" is unchanged.

### 4 October 2026 — record round 2 of the documentation review

`derived` — Round 2 resolved § Reader-shaped documentation's unknown: the
migrated site does not yet meet the epic's "Done when". The owner ruled the
remaining blockers out of the migration's final pull request; they joined
`013 surfaced-fixes` as behaviour work, and the epic stays open on an unchanged
"Done when". Added `011` and `013` to § Packages, which did
not list them.

### 6 October 2026 — record `015` and the packages after 5.1.0

`stated` — The owner named `015` as the next package with the relevant and
high-priority bugs, approved the triage's additions to it, reopened `013` and
put [#1734][1734] first (§ Constraints and direction, § Packages).

`derived` — Added § Sustainable embedding storage and search, which [#1499][1499]
and the `015` milestone already pointed at but which had never landed. Listed
`015`, `025` and `060` under § Packages in ordinal order. Corrected § Vaults with
git submodules, which said neither epic had a package. Replaced the
vector-storage unknown, which [#1368][1368] and the `015` refinement answered,
with `015`'s open questions; removed the service-token and stale-read rows,
closed by [#1481][1481] and [#1482][1482]. Recorded [#1665][1665]'s closure.

### 7 October 2026 — package the MCP app work as `030`

`stated` — The owner asked for a package `030` collecting every open MCP app
issue (§ Usable vault views).

`derived` — Created `030 mcp-app` with [#1469][1469] and the six open app
issues, including three filed from the SonarCloud reliability review that day.
Listed it under § Packages and moved the Paper-acceptance unknown into it.

### 7 October 2026 — record the [#1508][1508] verdict

`derived` — The research closed the storage-contract unknown, so its row
left the open questions. § Sustainable embedding storage and search records
the verdict and the owner's choice on obsolete work. The order inside `015`
is unchanged: [#1503][1503] comes next, with its source-facing part settled.

### 25 October 2026 — refine [#1506][1506]

`derived` — Recorded the owner's budget choice and the order inside #1506 in
§ Sustainable embedding storage and search, and pointed the envelope question
at the work that now answers it. The order inside `015` is otherwise unchanged:
#1506 still comes last.

### 28 October 2026 — the #1506 figures are proposals

`stated` — The owner said the figures recorded on 25 October as agreed budgets
are proposals to validate. § Sustainable embedding storage and search and the
envelope question now say so, and point at #1899's measurements. Adopting
numbers, if any, moves to [#1900][1900] beside the default store. The order
inside `015` is unchanged.

### 28 October 2026 — the default store, and what sets the release kind

`stated` — The owner chose the SQLite store, searched streamed, as the
default, and said the release kind is knope's: what the package says is
informational, and the trunk already carries breaking commits. The release
kind was never #1900's to decide; #1900 records what its default change
means for it: the change asks nothing of an operator, so it adds no break,
and knope cuts the kind from the commits. § Packages and the envelope
question now say so. The order inside `015` is unchanged.

### 2 November 2026 — adopt the hosted terminal contribution as `016`

`stated` — The owner made epic #1829 package `016`, to be merged after `015`
was released, and asked for each pull request to be reviewed onto an
integration branch first. § Hosted terminal discovery and § Packages now
say so. `015` shipped as 6.0.0 the same day.

### 3 November 2026 — scope `020` to callers

`stated` — The owner scoped `020` to callers, deferred extenders to a later
package and deferred [#1811][1811] except where `020` has to touch that code anyway.
They also widened [#1473][1473] to how the package is organised, which takes in
[#2000][2000].

`derived` — [Epic #2011][2011] holds the extender outcome, with [#1994][1994]
under it; § First-class library and the known unknowns say so. The stale
"before `010`" prerequisites are removed because `010` has shipped.

### 3 November 2026 — record the [#1473][1473] verdict

`stated` — The owner accepted separate, fully lockstep distributions for library,
server and client, with documentation kept together, majors allowed and the
template to change. They also raised a pvl-core-level split with a premade
client, authentication and non-MCP API.

`derived` — § First-class library now carries the split, `020`'s kind moves from
provisional minor to major, and the resolved unknown is replaced by the template
and pvl-core question.

`derived` — Refinement [#1472][1472] filed [#2018][2018]–[#2022][2022], moved
[#1911][1911] and [#2000][2000] under [epic #1471][1471], and committed
[#2016][2016] to `020` as a prerequisite of the client distribution.

### 15 November 2026 — package the contributed pull requests as `021`–`023`

`stated` — The owner asked for packages from the triage of open contributed
PRs, in its order. They folded the test-only bucket into `021`, because a
test-only cut would release nothing. They placed the packages before `025`, and
left [#1606][1606] out because it is still deferred on [#1610][1610].

`derived` — Re-committed [#1911][1911] from the closed `020` milestone to `021`.
Moved [#1754][1754] from `030` to `021`. `022` carries [#1678][1678], where report
versus commit at startup is still the owner's call, and [#1938][1938], whose
"after 015" postponement has passed. Contributor-proposed features have no
package until their issues are accepted.

`evidenced` — The v6.1.1 cut, a fix outside any package, renamed `020` to
`v6.1.1 first-class-library` and closed it with its open items still attached
(Release run 42457174500's package step; milestone #13). The template defect is
[fastmcp-server-template#885](https://github.com/pvliesdonk/fastmcp-server-template/issues/885).

`stated` — The owner reopened it as `024`, above `023`, so that the next cut,
the `021` fixes, does not consume it again before that defect is fixed.

### 15 November 2026 — place the pull requests contributed after packaging

`evidenced` — `021` shipped as v6.1.2 (milestone #22, now titled
`v6.1.2 backlog-fixes`; commit 495afd1f).

`stated` — The owner committed the small owner-filed work contributed since
then to `022`, so that it ships in that cut rather than a docs-only one: [#1755][1755], [#1676][1676], [#1294][1294], [#1368][1368] and
[#1598][1598]. They also committed [#1403][1403] to `022`, because its
contributed PR proposes a deliberate repair and that choice is theirs.

`stated` — The owner accepts PR #2127 as a standalone refactor, reviewed on its
merits. The direction of [#1232][1232], several vaults behind one server, stays
open and unrefined.

`derived` — [#2121][2121] is a contributor-proposed feature, so it has no
package until it is accepted. [#1442][1442] waits on [#1610][1610], as
[#1606][1606] does.

### 16 November 2026 — package the contributed OKF evidence work as `024`

`stated` — The owner packaged three contributed features under [epic
#1425][1425] as `024 okf-evidence`, after `023`: [#1413][1413], [#1444][1444] and
[#1446][1446]. They kept the breaking marker on the [#1444][1444] fix, so the
package is a major. To fit it in, `020 first-class-library` (the `024` of 15
November) became `027` and `025 submodules-read` became `028`. Earlier
mentions of those ordinals describe the record at the time.

`derived` — [#1566][1566], which a contributed PR closes, was already in
`028` (then `025`) and stays there.

### 16 November 2026 — settle `022`'s open decisions

`stated` — The owner settled the three decisions `022` carried. [#1678][1678]
reports a dirty tree at startup and does not commit it. The contributed
first slice of [#1938][1938] is accepted as the start of its series. The
[#1403][1403] repair is a library method and an admin CLI command, not MCP
tools, because a one-off historical repair should not spend permanent tool
surface.

`evidenced` — All eight contributed pull requests merged on 16 November
2026, the last as 0bf06aa7.

`stated` — [#1938][1938] leaves `022` for a later package, because its
remaining three slices are not yet contributed. The `move_folder` half of
[#1676][1676] splits into [#2139][2139], so that [#1676][1676] closes with the
rename half.

`derived` — The later package is `023`, the next bug cut, where contributed
slices can land. With those moves `022` holds only closed issues and is ready
to cut. [#2139][2139] and the flaky-test report [#2138][2138] have no package
yet.

### 17 November 2026 — package the pull requests contributed after `022`

`stated` — The owner asked for packages from the triage of about fifty pull
requests contributed on 16 and 17 November. The owner committed the small
owner-filed work to `023`, the two breaking fixes to `024`, and the
owner-filed features to a new minor `025`. The owner parked the epic-scale
work.

`derived` — `023` received the issues whose PR resolves them in full, is
patch-safe and needs no other PR first: [#1729][1729], [#1955][1955],
[#1538][1538], [#1349][1349], [#1976][1976], [#1434][1434], [#2138][2138],
[#778][778], [#1853][1853], [#1751][1751], [#650][650], [#2139][2139],
[#2054][2054], [#1268][1268], [#1752][1752] and [#1131][1131]. Three stayed
out:

- [#1383][1383]: its PR rebuilds every index and leaves a link-precedence
  question open.
- [#2128][2128]: its PR is stacked on the `027` refactor for [#2018][2018].
- [#1310][1310]: it needs a third PR that links no issue.

Six issues whose PRs resolve only part of them stay unpackaged while those
PRs merge: [#1432][1432], [#1361][1361], [#1312][1312], [#1296][1296],
[#871][871] and [#752][752].

`stated` — For [#1631][1631] the owner chose the closed set of date forms, with
the breaking marker. For [#871][871] the owner chose to split the weight-map
items into [#2205][2205], which refuses rather than warns. [#871][871] stays
open for its remaining items.

`stated` — Under [epic #1313][1313], the foundation PRs for [#1307][1307] and
[#1308][1308] merge now. Neither issue closes, because each PR covers part of
it. The two libgit2 PRs for [#1309][1309] are parked until refinement
[#1468][1468] and a ruling on the backend's refusal set. Under [epic
#1425][1425], the new PRs are parked until the decisions they depend on:
[#1610][1610], [#1438][1438], [#1412][1412], [#1421][1421]'s prerequisite and
[#1677][1677]'s keying.

`evidenced` — The parked PR bodies cite slice plans and approvals that this
repository does not record (comments on [#1313][1313] and [#1425][1425], 17
November 2026). The roadmap treats those plans as input to refinements
[#1467][1467] and [#1468][1468], not as accepted designs.

`derived` — The second and third slices of [#1938][1938] arrived as PRs and
stay with [#1938][1938] in `023`. [#2124][2124] is a contributor-proposed
feature, so it has no package until it is accepted.

### 18 November 2026 — package the epic cuts by issue intent

`stated` — The owner corrected the 17 November packaging. A package holds the
issues a cut is meant to ship, solved together. An issue whose PR still waits
on a decision, is stacked or is oversized belongs in the package it is meant for:
the decision is work inside that package. This supersedes the 17 November
statement that the epic work was parked with no package.

`stated` — Every candidate cut of [#1425][1425] and [#1313][1313] became a
package, with OKF inventory first and both tracks' first cuts directly after
`025`. The existing `027`, `028` and `030` moved up to make room (§ Packages).
[#2128][2128] joins `023`.

`derived` — [#2018][2018] moves with it from `028` to `023`, because #2128's PR
is stacked on the #2018 refactor, which therefore ships in the same cut.

`stated` — The owner then held #2128's fix out of the patch, because it makes
every writing tool call wait up to 30 s for its own local commit. #2128 moves to
`027 git-contracts`. [#2018][2018] stays in `023`, where its PR already merged.

`stated` — The owner then reopened [#2018][2018] and returned it to `028`: its
PR delivered only the commit-scope part of the outcome. The remaining coupling,
through pvl-core's errors and environment helpers, is [#2016][2016] and
fastmcp-pvl-core#543.

`derived` — [#2224][2224], the subdirectory `force_pull` bug from #2211, is split
out of [#1395][1395] into `027 git-contracts`. [#1498][1498] stays under
[#1499][1499] with no package, as § Sustainable embedding storage and search
already argues, until its decision on reserved files and semantic search.

### 18 November 2026 — detach from the template and fold in pvl-core

`stated` — The owner decided to detach from the template, and to fold pvl-core in
and then dissolve it (§ Independence from the template and pvl-core). This supersedes the 28 September
ruling that domain documentation lives only where the template designates
(§ Reader-shaped documentation), and the 3 November statement that the template
is changed to support the distribution split (§ First-class library): "we would
not be depending on the template for this anymore".

`derived` — The template dependencies of [#1728][1728], of the distribution
split and of `020` are revised in place to point at the new section, and the
known-unknowns row on fastmcp-server-template#855 now resolves through the
re-refinement of [#1471][1471]. Epics [#2240][2240] and [#2241][2241] are filed
with their refinement issues only.

### 18 November 2026 — refine [#2240][2240]

`derived` — Six features cover the template epic, with one recorded shortfall
on pvl-core routing (§ Independence from the template and pvl-core). The epic body's planned
re-refinements moved to their own epics: [refinement #2251][2251] under
[#1471][1471], and [#1728][1728] now waits on [#2246][2246]. The trial detach
answered the known unknown on template-coupled tests, so its row is removed.

### 18 November 2026 — refine [#2241][2241]

`stated` — The owner chose direct dissolution over a vendored copy, and ruled that the `ConfigurationError` change is not breaking (§ Independence from the template and pvl-core).

`derived` — Ten features cover the core epic: the shim, eight areas and the dependency drop. The vendor-then-dissolve order in the epic body is superseded, and the epic's file counts are corrected. [#2016][2016] is resolved by [#2275][2275]. The known-unknowns rows on pvl-core types in the public interface and on vendored tests are removed: the owner's ruling settles the first, and the second no longer applies.

### 18 November 2026 — put the independence work first

`stated` — The owner placed the template part as package `010` and the pvl-core
part as `015`, ahead of every other open package, and paused stable releases
until they ship (§ Packages).

`derived` — `024` and later keep their relative order behind them.

### 20 November 2026 — place the pull requests contributed after `025`

`stated` — The owner asked, before work on `024` starts, for the open
contributed pull requests to be fitted into packages, and approved the
placements below. Contributor-filed issues are packaged too (§ Packages).

`derived` — Owner-filed issues under [epic #1425][1425] joined the cut their
candidate row describes:

- `024`: [#1414][1414], because the applicability assessment of
  [#1413][1413] needs its observations.
- `031`: [#1443][1443], fixed by the same PR as [#1412][1412].
- `034`: [#1394][1394], [#1611][1611] and [#1612][1612].
- `035`: [#1445][1445] and [#1420][1420].
- `036`: [#1416][1416] and [#1418][1418].
- `038`: [#1447][1447].

`derived` — Other owner-filed issues: [#1383][1383] joined `024` as a bug in
the current package, with its link-precedence question as work there.
[#1415][1415] joined `025`. [#1232][1232], [#1299][1299], [#871][871],
[#152][152] and [#1498][1498] stay in backlog, because their open PRs only
reference them or the 18 November hold on [#1498][1498] still applies.

`derived` — Contributor-filed issues: [#2045][2045] and [#2059][2059] joined
`024`. [#2056][2056], [#2124][2124], [#2311][2311] and [#2090][2090] joined
`025`. [#2057][2057] joined `031`, because it preserves a supplied
`generated.by`. [#2061][2061] and [#2062][2062] joined `035`, and
[#2058][2058] joined `038`. The six hosted terminal follow-ups joined `030`.

`evidenced` — [#1631][1631] had closed when [#2206][2206] merged, while its
fix [#2143][2143] was still open; it was reopened. The body of
[#2216][2216] listed other PRs as "Closes #N", which GitHub would have used to
close nine unrelated issues on merge; the account holder's agent reworded that
section, leaving only [#1422][1422].

### 20 November 2026 — cut the OKF packages in the order the pull requests are built

`evidenced` — The placements above put issues in earlier packages than work
their pull requests are built on. A pull request ships every commit its branch
contains, so the account holder's agent mapped, for each open contributed pull
request, which other pull requests' own commits its branch contains. At issue
level the OKF work formed one dependency cycle: each broad issue has slices at
different points of the chain. Nine branches contain pull requests their
"Stacks on" lines do not name, for example D3 [#2270][2270] contains F5 and C1.

`derived` — The slice letters in the branch names (A inventory to H
publication) name the outcome a slice serves, not when it was built. The
contributor built capability settings and gating before inventory, explicit
authoring (D1) before preserved provenance (B7), and write groups before review
binding (D3). Nearly everything later stands on D4, the review assessment.

`stated` — The owner asked what order the contributions expect and then
confirmed the re-cut that follows it, taking the undeclared edges as real
dependencies (20 November 2026): `024` starting points, `026` capabilities and
inventory, `031` provenance, `034` write groups, `035` observations, `036`
review binding, `037` publication, then `038` repair, `039` navigation, `040`
retrieval and `041` editorial history, all built on D4 (§ Packages). This
supersedes the 18 November order of the OKF packages.

`derived` — Existing milestones were renamed, keeping their identity; `034`,
`035` and `036` are new. Where a broad issue's slices fall in different cuts,
the early slice became its own issue: [#2378][2378] and [#2379][2379] in `024`,
[#2380][2380] in `026` and [#2381][2381] in `041`. [#1414][1414], [#2045][2045]
and [#1413][1413] leave `024`. Native blocked-by edges now mirror the pull
request graph between issues in different cuts. Two edges were left out:
[#1611][1611] and [#1612][1612] depend on each other inside `039`, and
[#1448][1448] would wait on [#1413][1413] only through a slice that follows its
own closing pull request.

`derived` — One placement differs from the confirmed list: E1 [#2211][2211]
stays in `027` rather than `034`. It fixes [#2224][2224], which is already in
`027`, and it needs nothing later than `027`.

`derived` — Publication needs only inventory and [#1241][1241] until its
review-assurance slice, so it could ship directly after `026`. It stays
after `036` as confirmed.

### 21 November 2026 — put OKF v0.3 conformance at `025`

`stated` — The owner ruled that the server matches the OKF specification
exactly: "Spec needs to match *exactly*, that is what it's a spec/standard
for", and "I consider deviation from the standard a bug". The owner placed the
conformance work at `025` "because it allows us to strictly verify any pr
afterwards", and chose to shift every later package up by one to make room.

`stated` — "Contributions are unasked for. They are convenient where they
exist, but we owe nothing more." The contributed v0.3 pull requests cite a
slice plan and a gap audit that this repository does not hold; they are input
where they fit an issue epic [#2401][2401] produces, judged against the
primary spec text.

`derived` — `025 okf-v03-conformance` holds epic [#2401][2401]: research
[#2403][2403] reads OKF v0.3 from its primary text, records the 0.2 to 0.3
differences and every departure, and supersedes #2388. The departures already
known from the OKF v0.2 reference page are filed as bugs blocked on it:
[#2404][2404] (bare-date `stale_after`), [#2405][2405] (`verified` cleared on
writes), [#2406][2406] (reserved files exempt from the `type` rule),
[#2407][2407] (actor-id grammar) and [#2400][2400] (this repository's own
reference bundle). Generated reserved-file frontmatter stays [#1438][1438] in
`032`.

`derived` — `025 contributed-features` became `026`, and `026` to `041` became
`027` to `042`. Each milestone keeps its identity and membership; three
descriptions that named stale ordinals now name the current ones.

### 22 November 2026 — put north-star governance at `020`, ahead of `025`

`stated` — "That means a new high-priority milestone first. 020 or something"
(owner, 22 November 2026), after the owner found 025's scoping drifting from
the OKF north star and `okf.md` §6.0 because they were not consulted, and ruled
that the fix belongs in the repository, not in any one agent's memory.

`derived` — `020 north-star-governance` holds epic [#2460][2460]. Its first
application, [#2459][2459], reopens the OKF north star; the `025` work that
depends on the outcome is blocked by it: [#2402][2402], [#2421][2421],
[#2423][2423] and [#2453][2453] to [#2455][2455]. #2457 and #2458, which
framed the problem as getting documents read, were closed as superseded.

`evidenced` — While aligning `generated` with `verified` for [#2386][2386], the
recommendation omitted that OKF 0.2 §5.2 requires only `by` within
`generated`. The owner rejected the resulting stricter rule. The open pull
request for #2386 now follows §5.2 and §5.1 exactly: `generated.at` is
optional, and each `sources` entry needs `resource`.

### 25 November 2026 — re-adopt the OKF north star

`stated` — On the root `okf_version`: "Changing 'okf_version' would basically
mean upgrading the whole vault to a newer version and should not be seen
independent from that"; on the server's exclude settings, which OKF consumers
cannot see: "So we cannot and should not rely on it"; on a skill that follows
another format: "I don't think smoothening conflicting specs is this servers
task" (owner, 24–25 November 2026, rediscussing [#2459][2459]).

`derived` — The adopted revision ([#2476][2476]) changes the direction of four
packages without changing their order. `025` gains three spec departures
([#2484][2484] to [#2486][2486]). `027` gains how an operator grant and the
vault's declaration combine ([#2487][2487]) and the audit's reliance on local
exclusion ([#2488][2488]), and its inventory work ([#1442][1442]) now means
disjoint bundles within a vault. `032`'s [#2423][2423] becomes the upgrade of a
managed bundle, and [#1443][1443] carries the adopted stamping rule. `041` gains
two retrieval departures ([#2489][2489], [#2490][2490]). The `025` items blocked
on #2459 are free to continue against the adopted text.

### 25 November 2026 — adopt the version-control north star

`stated` — On spike [#2462][2462]'s verdict: "The point is not 'how far are
we', but where do we want to go. And I think that is clear enough: a
generalized version control, with libgit2 as one implementation". Rediscussing
the draft: submodules belong "In this one"; storage and version control are
"Different"; on what callers see, "Probably the less exposed the better. An llm
will make assumptions about behaviour that may not be true"; on the shape of
integrated history, "never rewrite" (owner, 25 November 2026).

`derived` — [The version-control north star](version-control-north-star.md)
now governs git integration and its alternatives. Epic [#1313][1313] keeps its
frozen outcome, and its refinement [#1468][1468] is shaped against the north
star: policy above the engines, primitives below. The parked libgit2 pull
requests wait on that refinement, as before. Departures from the north star are
filed as issues once it is adopted, for example git's output reaching tool
results.

### 26 November 2026 — what the server needs from version control

`stated` — On the libgit2 engine's refusal set: "It is not what do we cover
(and/or refuse), but what does the server *need*", in three categories (its own
operation, synchronisation, and compatibility with others using the same
repository), plus "additional (engine-specific?) features a server *could*
benefit from"; on gaps, "a null/placeholder operation, as long as its absence is
clearly logged and tracked as deferred"; and on a plain folder without git: "It
would not have history *and that is fine*" (owner, 26 November 2026, refining
[#1468][1468]).

`derived` — The [version-control north star](version-control-north-star.md)
now states those categories and three cases for what an engine does not
implement: not intended; a deferred non-breaking gap, with a logged placeholder;
and a deferred breaking gap, which fails at startup. This replaces the refusal
set the parked libgit2 pull requests defined for themselves.

### 27 November 2026 — refine the optional Git backend

`derived` — Refinement [#1468][1468] shapes [#1313][1313] against the
[version-control north star](version-control-north-star.md) without editing
its frozen **Done when**. The north star puts the policy above the engines and
the primitives below. So `028` first moves the CLI behind an engine port, in
this order: reading ([#2513][2513]), recording ([#2514][2514]) and exchange
([#2515][2515], which resolves [#1311][1311]). It then adds an engine setting
([#2516][2516]) and runs the shared scenarios over every engine
([#2517][2517]). `033` then implements the same three ports on libgit2
([#2518][2518] to [#2520][2520]). It also classifies the engine's coverage of
the four categories of need ([#2521][2521]) and documents it for operators
([#2522][2522]). The port comes before the engine because a second engine
implements primitives, so the primitives must exist first. The parked
contributed pull requests (#2188, #2198) are taken up with [#2517][2517], whose
scenarios their tests feed (owner, 27 November 2026: "We'll get to that when we
do 2517").

### 28 November 2026 — the north-star spikes report

`stated` — `025` is an actual release package, so the governance milestone is
renamed, "otherwise release will close it" (owner, 28 November 2026).

`derived` — A stable cut closes the lowest open milestone titled `NNN name`
(`scripts/package_milestones.py`). `020 north-star-governance` was lower than
`025` and cuts no release, so it is now `north-star-governance`, with no
ordinal. `020` in the entries below and earlier names this milestone.

`stated` — Asked for a framing for spike [#2463][2463]: "No. I'm pretty happy
with what we are already doing." On the spike's questions, the owner chose
"VC line + search policy (Recommended)" for the scope and "Finish spikes
first" for the timing (owner, 28 November 2026).

`evidenced` — The spike's three reports and synthesis are on [#2463][2463].
They find that the keyword index and the embeddings are one system in code:
- the embedding model is part of the keyword index's provenance
  (`indexing/coordinator.py`, the chunking-provenance check);
- vectors are built from its chunks (`indexing/embedding_reconciler.py` reads
  `list_chunks`);
- one writer thread serves both (`indexing/index_writer.py`).

Yet the two were decided apart: storage as epic [#1499][1499], and keyword
indexing and ranking one issue at a time.

`derived` — The storage north star, written under [#2538][2538], is to record
the road v6.0.0 took instead of choosing a new one. Its scope is the line the
version-control north star draws, plus the search-policy layer above the
stores:
- the working tree as content store;
- the keyword and vector stores;
- the source contract;
- the content side of [#1474][1474].

History stays with version control. As the owner chose, it is drafted after
the remaining spikes ([#2464][2464] to [#2467][2467]) have reported; the
library spike overlaps its question of which storage protocols are a supported
extension surface. The spike also corrected this index: [#1496][1496] is in
`026`, not unpackaged, and [#1938][1938] is in `026` too, not `023` as the
17 November entry left it.

`stated` — For this and every later north star: "we prefer clean, decoupled,
abstracted/generalized architecture if possible. That may not be how it is
right now, but it is a preferred goal" (owner, 28 November 2026, framing spike
[#2464][2464]). On that spike's scope question, the owner chose "Surfaces incl.
MCP policy (Recommended)".

`evidenced` — Spike [#2464][2464] found that epic [#1471][1471]'s premises
have moved since refinement, and that the code draws the library/server
boundary far from the plan:
- **The template detach.** [#2019][2019] and [#2000][2000] are still blocked
  by template#855. The verdict of [#1473][1473] moved the library to a new
  import package because keeping `markdown_vault_mcp` "fights the template".
- **Private reaches.** The server reads private `Vault` internals as "a
  trusted consumer" (`_tools/git.py`), against [#2020][2020].
- **No declared surface.** The import-surface guard checks an empty package
  root (`tests/public_import_surface.txt`).
- **One shape, two rules.** MCP payloads are the library's dataclasses, so
  one edit changes two surfaces under two compatibility rules.

`derived` — The library north star ([#2540][2540]) covers:
- the Python caller surface;
- packaging and distributions;
- the CLI and client;
- whether an extension surface exists;
- one compatibility policy for every public surface, the MCP surface's
  included.

The content of the tools, the meaning of the storage and history protocols,
and how lockstep releases are cut stay outside it. It is drafted after the
remaining spikes, like the storage one. In § First-class library and the
sections before it, `020` names the package now numbered `029`.

`stated` — On releasing: "We are pretty happy with what it is now, but it is
*purely* intended for an mcp server in various shapes. If we grow with a
library, a cli, and maybe other options, the release system should
accommodate." On spike [#2465][2465]'s question, the owner chose "Replace with
new NS (Recommended)" (owner, 28 November 2026).

`evidenced` — The release model generalizes: a release is a reviewed pull
request, with one tag and one changelog, and the edge build is versionless.
The plumbing assumes one server distribution:
- knope versions only the root `pyproject.toml` (`knope.toml`);
- the plugin builder accepts exactly one wheel
  (`.github/actions/build-plugin-zip/vendor.py`);
- every artifact except the wheel is the server's.

[release-vision.md](release-vision.md) was never adopted, and the build
reverses it in several places. For example, rc wheels reach PyPI because the
mcpb bundle points there (`release.yml`).

`derived` — The release north star ([#2547][2547]) is written from what was
built, generalized to a set of distributions released together, and settles
those reversals in its rediscussion. The vision and
[release-migration.md](release-migration.md) then become historical. It meets
the library north star at the `==` pins between distributions.

`stated` — On vault views: "The visual surface does not have an actual
*vision*.  It has been created ad-hoc. The North star may just indicate there
is no current vision. Or we can omit a north star altogether"; the owner chose
to omit it and record why (28 November 2026, [#2466][2466]).

`derived` — [The registry](north-stars.md) lists vault views as deliberately
ungoverned. `034 mcp-app` proceeds on each issue's own outcome, and a north
star is written if a vision forms.

`stated` — On documentation, five points (owner, 28 November 2026, framing
[#2467][2467]):
- "we create reference files after a research spike for internal reference.
  That is so an agent (builder/reviewer) can work from docs instead of
  parametric memory, or has to research again";
- "documentation should *always* be kept up to date with any PR or package";
- "release notes are mandatory (and agent generated via a special skill)
  before every release";
- "general documentation should be actually useable by actual users. There is
  a persona skill to test for that, that we run every now and then to improve
  docs";
- "there is an artifact in documentation coming from template/domain
  separation. That is not relevant anymore".

On the spike's questions, the owner chose "The system (Recommended)" for the
scope, "File it now (Recommended)" for the template artifact, and "Release
(#2547)" as the first north star to draft.

`evidenced` — The site's own checks block no merge. The strict build and the
structure check run in `docs.yml`, and the rulesets require only `CI Success`
and, on `main` and release branches, `SPA source up-to-date`
(`.github/rulesets/`). Reader testing ran twice, on 28 September and
4 October, and not since ([#1272][1272]). Most template markers are read by
nothing ([#2558][2558]).

`derived` — The documentation north star ([#2557][2557]) governs the system,
not what each subsystem's pages say. It takes over [#2260][2260]. Removing
what nothing reads of the template artifact ([#2558][2558]) does not wait for
it.

`derived` — Order of drafting: release ([#2547][2547]) first, by the owner's
choice. The order of storage ([#2538][2538]), the library ([#2540][2540]) and
documentation ([#2557][2557]) after it is open.

### 28 November 2026 — settle `026`'s membership and design questions

`stated` — The owner reviewed `026`'s contributed pull requests against the
north stars. Contributions are reused and credited where possible, but "The
existence of the issue doesn't make the problem valid per se" (owner,
28 November 2026). Each answer is recorded on its issue as the option the
owner picked:
- [#2124][2124]: "Accept narrowed";
- [#1923][1923]: "Adopt, fake-only tests";
- [#1241][1241]: "perf (Recommended)";
- [#2056][2056] and [#1405][1405]: "Move both out of 026 to 028+
  (Recommended)";
- [#875][875]: "Decline, move out";
- [#2311][2311]: "Accept, one enum", then "Deprecated alias (Recommended)";
- [#1293][1293]: "Yes: stats, failures only";
- [#2031][2031]: "Per-note outcomes", "Body only", then "Go, lean rebuild
  (Recommended)";
- [#2090][2090]: "Accept, as a served skill", then "Vendor, keep metadata
  MIT";
- [#1605][1605]: "Deprecate with a warning".

[#1938][1938]: "See if it was contributed later, outside the milestone.
Otherwise *we* do it". [#1415][1415] stays in `035`: "Leave it in 035
(Recommended)".

`derived` — This settles the "open design question" that the package section
gave each feature on 17 November. [#2056][2056] and [#1405][1405] are blocked by the
version-control engine work in `028 git-contracts`:
- [#2056][2056] by [#2504][2504] and [#2516][2516];
- [#1405][1405] by [#2513][2513] and [#2514][2514].

Their contributed PRs contradict the version-control north star: a second "is
there git?" setting, and recording policy inside one engine. `028` is a patch
package and both are features, so they stay unpackaged until a package after
`028` takes them. Placing them is the owner's call. [#875][875] returns to the
backlog.

`evidenced` — Profiling for [#1938][1938] puts the cold build's peak in each
store's `publish_generation`, which reads the whole embedding spool back into
memory (`stores/_resident.py`). The build itself is bounded before that
point, so the series' earlier slices did their part. The PostgreSQL store
already streams its publish. One new departure surfaced in review:
- [#2568][2568]: export leaves out the conventions file and the template folder
  by server setting.

It is unpackaged, with the other exclusion issues of
`027 okf-capabilities-inventory` its likely home.

### 29 November 2026 — settle `027`'s decisions

`stated` — The owner reviewed `027`'s contributed pull requests against the
north star and answered the questions they raised. "Issues are (likely)
contributed by coding agents ... They must still be checked for sanity and
alignment with the project north star" (owner, 29 November 2026). Each answer
is recorded verbatim on its issue:
- [#1610][1610]: the exclude setting is a retrieval filter, renamed with an
  alias: "Agreed with rename and alias", and the name: "Index"
  ([#2607][2607]);
- [#1610][1610]: keeping the agent out of a path is a separate ask, covering
  `.git` and `.obsidian`: "All dot path is probably better" ([#2602][2602]),
  filed as a normal public issue: "Normal route is fine", in this package:
  "027 agreed";
- [#1606][1606]: a write that leaves a note without its required fields is
  refused monotonically, `append(create_if_missing)` refuses with a hint, and
  link upkeep inside files the index leaves out is a follow-up
  ([#2606][2606]): "Agreed";
- [#2380][2380]: grants for the root bundle first: "Root bundle first. That
  leaves creating the follow-up" ([#2603][2603]); the `OKF_WRITE`
  transition moves here from [#1412][1412]: "Take the break"; `okf_verify`
  follows the general write policy: "The second";
- [#1438][1438]: PR #2201 stays with it in `032`: "Keep there";
- [#2568][2568]: "I'm not sure it's a valid issue. But push to 037", placed in
  `038 okf-publication`, which holds the export work;
- contributed pull requests: "We land them. Or if we have to recreate a PR,
  then make sure they get credit via such a footer";
- delivery: "Please use /gh-stack where possible. Then CI and review can run
  in parallel without being blocked on rebases".

`derived` — The contributed pull requests for this package were cut on 18–20
November, before `025` and before the north star's re-adoption. The larger
ones contradict it in some passage: an `OKF_WRITE` alias that turns on
upkeep, the root index designated by default, the per-call declaration check
that [#2487][2487] removes, and inventory that hides excluded files. They are
reimplemented from `main` reusing their parts, with credit; the smaller fixes
are adopted with changes. No pull request
addressed [#2487][2487], on which the capability chain rests. The capability
chain ships as one stack merged at once, so `main` never holds `OKF_WRITE`
reduced to stamping without the grants that replace it.

`evidenced` — A probe on `main` at v7.1.0 found client tools reading and
writing inside `.git/` and `.obsidian/`, including writing an Obsidian
plugin's code ([#2602][2602]). [#1432][1432]'s reported gap is mostly closed:
`config://vault` reports `okf_write_configured` and `okf_write_effective`
(`resources.py`). Review surfaced [#2604][2604], [#2605][2605] and
[#2608][2608], which join the package as bugs that should ship next.

### 29 November 2026 — storage first, with the OKF amendment

`stated` — While 027 was being built, the owner gave the storage north star
its layered model: what the server sees, what it presents, what a query
retrieves. It also separates vault metadata (conventions, templates,
history) from content, and separates the stored bundle from the presented
one. "It means we need to write one north star and change the okf north star
in one PR"; asked whether that moves storage ahead of release, the owner chose
"Storage + OKF first" (owner, 29 November 2026, [#2538][2538]).

`derived` — The [storage north star](storage-north-star.md) is therefore
drafted first, with the [OKF north star](okf-north-star.md)'s amendment in the
same pull request, which closes [#2538][2538]. This replaces the 28 November
order, which put release first. Release ([#2547][2547]) follows, and the order
of the library ([#2540][2540]) and documentation ([#2557][2557]) is still open.

### 30 November 2026 — finish `027`'s decisions

`stated` — After the 29 November decisions above, the owner settled the rest
of `027` in session. Each answer is recorded verbatim on its issue:
- [#2602][2602]: closing every dot path was "intended to be safe default.
  Overriding was in my mind still possible"; then, on the conflict between OKF
  and non-OKF rules this kept producing, "we are now building rules for every
  exception, which seems counter productive", which led to the layered model
  now in the [storage north star](storage-north-star.md): one operator setting
  decides what the server serves, and every layer above can only narrow it.
  Templates are vault metadata too: "we will *eventually* get there, not that
  we are immediately changing everything to be in line with that".
- [#1411][1411]: "Move 1411." Conventions files are metadata, reached through
  their own channel, so protecting them is storage direction, not a list of
  protected paths.
- [#2608][2608]: "small fix now. Review after north star".
- [#2617][2617] joins `027`: "Yes"; [#2616][2616]'s stale marker stays in
  memory: "Yes".
- [#1442][1442] and [#1421][1421]: the full inventory in `027`, consumers
  rewired: "C"; `list_documents` reads the inventory, then applies the index
  exclusion, and conventions files and the templates folder are left out of it:
  "1a 2a"; the audit also reports nested bundle roots and, apart from
  conformance, the files the index excludes: "b".
- `REQUIRED_FIELDS` ([#1606][1606]): "I think "required fields" may be
  considered a form of technical debt. It tries to do things at multiple layers
  at once." Its corpus-membership use is dropped ("Let's discard this as a use
  case"); the authoring standard "probably doesn't live at the storage layer";
  index admission is "A fair case. But the meaning now is at the very least
  confusing." The write refusal agreed on 29 November is withdrawn before
  release in favour of reporting the missing fields: "3".

`derived` — A note missing a required field is an ordinary vault and bundle
member: listed with a `not_admitted` state, included in generated listings,
citation lookup, export and the audit, and kept out of search only.
[#2654][2654] carries the decomposition of `REQUIRED_FIELDS`. [#1411][1411]
leaves the package without a milestone, and [#2568][2568] is answered by the
model (metadata is never listed), pending its review in `038`. The inventory
comes from the content store, as the storage north star's road sets; listing
latency is about three times `main`'s for a whole vault and close to it for one
folder, without caching.

`derived` — Follow-ups filed while building `027`, none of them packaged:
several bundles in one vault ([#2603][2603]); link upkeep inside files the index
leaves out ([#2606][2606]); walks that enter folders the server does not serve
([#2638][2638]); an unused walker parameter ([#2642][2642]); citations of a
source listed without a marker ([#2651][2651]); per-folder completeness of the
content listing ([#2652][2652]).

### 7 December 2026 — the server's checkout is its own

`stated` — On other processes using git in the server's checkout: "Generally
multiple processes using git in the same checkout is a bad idea"; on the north
star's "Writers": "The idea behind the Northstar multiple writers was in
different locations. But it is not written and this research can shape that
answer"; and on the verdict of research [#2728][2728]: "adopt the verdict as
proposed", because "We would be building safeguards for a process that is not
really supported upstream" (owner, 7 December 2026).

`evidenced` — [#2728][2728] records what git guarantees between processes in
one checkout: the index and each ref are locked and fail loudly, the working
tree is not protected at all, and git's manual says users who run commands
concurrently "have to live with some risk of corruption". A linked worktree
isolates the index, `HEAD` and the files, but puts the server on another
branch in another directory, so changes still cross only by a merge.

`derived` — The [version-control north star](version-control-north-star.md)
now says the other writers are in other copies and that a checkout shared with
another process using git carries no guarantee. Worktrees are not supported as
a way to separate the server from another writer. In `028 git-contracts` this
lets the git command line record a write with `git commit` on a private index
([#2514][2514]), keeping the repository's hooks and signing. The user guide's
commit-only mode is brought into line after adoption.

### 9 December 2026 — `028 git-contracts` is a major

`stated` — Asked whether `028` is a patch or a major: "Follows from whether
there are breaking changes. We *like* minor releases, but we are not going to
stop a *major* if that is what it takes" (owner, 7 December 2026, on
[#1313][1313]).

`derived` — `028` was charted as a patch that moved the CLI behind seams and
changed no behaviour. Refined against the version-control north star, its
pull requests carry the breaking marker: a diverged pull merges where it
rebased and keeps conflicts by one policy ([#2515][2515], [#2505][2505]); a
store declares batching on its protocol and is built from one settings object
([#1308][1308], [#1569][1569]); and the tools and the library name history and
synchronisation in the model's words, with the sync tool renamed and offered
only where a caller is how the vault syncs ([#2502][2502], [#2506][2506]). So
the package is a major and needs no `override_version`.

`evidenced` — Work in the package filed [#2767][2767] (a revision missing from
a note's history, fixed in the package), [#2771][2771] (a clone of an empty
remote cannot pull) and [#2801][2801] (a deny-list entry naming no tool is
ignored, so a renamed tool is offered again). The last two are in the package
and open; [#2801][2801] bears on the rename it ships.

### 10 December 2026 — `028` fixes what it surfaced

`stated` — Asked whether [#2771][2771] is fixed in `028` or later: "3 fix
here"; and on a startup warning for [#2801][2801]: "2 your suggestion makes
sense" (owner, 9 December 2026, on those issues). On states such as an empty
remote: "Detecting/acting on it is a good idea, but not if it requires complex
machinery to maintain; in that case just erroring-out is probably the better
option" (owner, 10 December 2026, on [#2771][2771]).

`derived` — Both are fixed in the package, so the entry above is out of date
on that point: a vault cloned from an empty remote pulls and publishes
([#2771][2771]), and an allow-list or deny-list entry that names no tool is
reported at startup ([#2801][2801]). A webhook delivery retries a pending
push, which the choice to not offer the sync tool beside a webhook
([#2506][2506]) made necessary.

`evidenced` — Filed by the package and left out of it: the first write in a
vault with no revision logs an error about large files ([#2813][2813]); a
push refused again on retry is visible only at debug level ([#2814][2814]);
and a test reads a log record another test's timer leaked ([#2752][2752]).

### 11 December 2026 — chart the test-practice work

`stated` — "And yes to the roadmap (plus milestone I think). We just went
ahead with the previous epics without arranging that" (owner, 11 December
2026, in session).

`derived` — [#2778][2778], [#2785][2785] and [#2797][2797] ran without an
index entry or a milestone. They now have § Tests that are small and at the
right level and the `test-practice` milestone, with no ordinal, because the
work cuts no release. [#2797][2797] was refined into [#2858][2858] to
[#2869][2869] ([#2798][2798]); the refinement record is on the epic.

### 26 December 2026 — chart the work-lifecycle epic

`derived` — [#2924][2924] was filed and refined on 26 December 2026 without an
index entry; its body proposed that the entry come with the first pull request
on the integration branch, and this is that entry: § Work that says when it
may start and when it is finished, and the `work-lifecycle` milestone, with no
ordinal, because the work cuts no release. The refinement record is on
[#2925][2925]; each child carries the owner's answers under Decisions.

`derived` — The epic's own order names three constraints ([#2926][2926] before
[#2928][2928] and [#2929][2929]; [#2927][2927] before [#2928][2928];
[#2930][2930] before [#2932][2932] and [#2940][2940]) and leaves the rest
free. Putting [#2932][2932] first on the branch, and running the protection
children as one sequence, is the implementing session's choice within that.

### 27 December 2026 — the test migration moves to an integration branch

`stated` — The owner asked for the rest of the test-practice milestone on an
integration branch (quoted on [#2797][2797]). This replaces the `derived`
choice in § Tests that are small and at the right level, which sent each child
straight to `main`.

`derived` — The order of the batches does not change. The parsing pilot stays
the measure for the size of one pull request.

### 29 December 2026 — the rest of the test migration gets a second branch

`stated` — The owner had the finished batches merged and the rest started on a
new branch from `main` (quoted in § Tests that are small and at the right
level). The first branch therefore reached `main` before the epic was done.

### 30 December 2026 — the library north star, and what it changes in `029`

`stated` — The owner agreed to each of the agent's proposals (30 December 2026,
recorded on [#2540][2540]). On the package:
- the library north star is written before the rest of `029` is refined, and
  [#2018][2018] goes ahead meanwhile;
- a library, a server and a client at one version remain the destination after
  the template detach;
- the client distribution ([#2000][2000]) moves to a later package, which
  replaces the 3 November choice to keep it with the library;
- the release north star ([#2547][2547]) follows this one, and release support
  for several distributions ([#3186][3186]) waits for it.

On the library: its name and import package, no shims for the old imports, a
server that uses only the public surface, a declared list as the only
compatibility promise, and the MCP surface's rule. The
[library north star](library-north-star.md) states them.

`derived` — This settles the order the 29 November entry left open, with the
library before release; documentation ([#2557][2557]) comes last. The split now
waits on two north stars. That is slower, and it avoids deciding the package's
main questions one issue at a time. Refinement [#2251][2251] stays open until
the release north star is adopted and the features again cover [#1471][1471]'s
**Done when**.

### 30 December 2026 — the release north star

`stated` — The owner agreed to the agent's proposals, with one correction (30
December 2026, recorded on [#2547][2547]): "A stable release should be closing
all completed package  milestones already". The
[release north star](release-north-star.md) states them. It replaces the
unadopted [release-vision.md](release-vision.md).

`derived` — For `029`:
- release support for several distributions ([#3186][3186]) can now be
  refined, and so can the rest of the package under [#2251][2251];
- today's workflow departs from the north star in the order of building and
  tagging, in what a re-run does after a partial upload, and in closing one
  package per release ([#3191][3191]).

### 30 December 2026 — `029` refined

`stated` — The owner agreed to the agent's proposals (30 December 2026,
recorded on [#1471][1471] and its issues):
- every supported name is imported from `markdown_vault_core` itself, and
  submodule paths carry no promise;
- the major changes import paths only, apart from names that make sense only
  for the server;
- the split, the supported list, the documentation and the install checks
  reach `main` together.

`derived` — Refinement [#2251][2251] is closed, and [#1471][1471] lists the
order. One preparation step cannot go to `main` first: taking the server's
configuration out of the library ([#3198][3198]) removes names that can be
imported today, so it opens the integration branch.

### 1 January 2027 — north stars describe an end state again

`stated` — "later north star documents tried to *imitate* older ones instead
of thinking about that issues at hand. There are shaped like something
between a design spec and an ADR"; of rewriting them, "We will fix that in
one PR stack" (owner, 1 January 2027, recorded on [#3299][3299]).

`derived` — The rules change first ([#3299][3299]), because they asked for
decisions and citable passages, which is the shape the documents took. The
five adopted north stars follow in the same stack ([#3292][3292]), each
talked through with the owner before it is drafted. The documentation north
star ([#2557][2557]) waits for the rules, so that it does not copy the old
shape.

`derived` — The rewritten library north star no longer states the library's
name and package, the end of the old imports, the declared list, the pins
between distributions or the MCP surface's rule, as the earlier entries say it
does. [#2540][2540] records those decisions, and `AGENTS.md` holds the rule for
the MCP surface.

### 2 January 2027 — search leaves the storage north star

`stated` — "I'm happy with the current hybrid search and there is no 'big idea
' that is not already implemented" (owner, 2 January 2027, recorded on
[#3292][3292]). On the storage north star: "the north star is not a diff on the
current. It is an end state".

`derived` — The rewritten [storage north star](storage-north-star.md) covers
the vault's data and metadata and the store that gives access to them. Search
is deliberately ungoverned, with `design.md` as its specification. The layered
model that the 29 and 30 November entries place in the storage north star is no
longer in it. The owner corrected its rule that every layer above the store can
only narrow what the store decides: the store is an abstraction layer, and other
subsystems should not go around it ([#3292][3292]).

[809]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/809
[859]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/859
[1198]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1198
[1225]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1225
[1232]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1232
[1233]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1233
[1234]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1234
[1236]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1236
[1245]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1245
[1272]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1272
[1293]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1293
[1294]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1294
[1299]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1299
[1307]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1307
[1308]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1308
[1309]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1309
[1313]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1313
[1359]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1359
[1368]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1368
[1370]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1370
[1377]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1377
[1383]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1383
[1390]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/1390
[1403]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1403
[1412]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1412
[1413]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1413
[1425]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1425
[1436]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1436
[1442]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1442
[1443]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1443
[1444]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1444
[1446]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1446
[1462]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1462
[1467]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1467
[1468]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1468
[1469]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1469
[1471]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1471
[1472]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1472
[1473]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1473
[1474]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1474
[1475]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1475
[1476]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1476
[1480]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1480
[1481]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/1481
[1482]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/1482
[1492]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1492
[1496]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1496
[1497]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1497
[1498]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1498
[1499]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1499
[1500]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1500
[1501]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1501
[1502]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1502
[1503]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1503
[1504]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1504
[1505]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1505
[1506]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1506
[1508]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1508
[1532]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1532
[1535]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1535
[1542]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1542
[1544]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1544
[1551]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1551
[1556]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1556
[1561]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1561
[1562]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1562
[1563]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1563
[1564]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1564
[1565]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1565
[1566]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1566
[1567]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1567
[1598]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1598
[1640]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1640
[1665]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1665
[1666]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1666
[1676]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1676
[1728]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1728
[1606]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1606
[1610]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1610
[1678]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1678
[1755]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1755
[1938]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1938
[2138]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2138
[2139]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2139
[1730]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1730
[1733]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1733
[1734]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1734
[1750]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1750
[1753]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1753
[1754]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1754
[1811]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1811
[1829]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1829
[1895]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1895
[1896]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1896
[1899]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1899
[1900]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1900
[1911]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1911
[1990]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/1990
[1994]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1994
[2000]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2000
[2011]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2011
[2015]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2015
[2016]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2016
[2018]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2018
[2019]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2019
[2021]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2021
[2022]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2022
[2121]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2121
[creation-decision]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1245#issuecomment-5475514917
[template-adoption]: https://github.com/pvliesdonk/markdown-vault-mcp/commit/2c7d46e56e16a958a9d085a65ff582b8de885a31

[650]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/650
[752]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/752
[778]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/778
[871]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/871
[875]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/875
[1131]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1131
[1241]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1241
[1268]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1268
[1296]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1296
[1312]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1312
[1349]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1349
[1361]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1361
[1405]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1405
[1421]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1421
[1432]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1432
[1434]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1434
[1438]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1438
[1538]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1538
[1605]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1605
[1631]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1631
[1677]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1677
[1729]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1729
[1751]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1751
[1752]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1752
[1853]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1853
[1923]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1923
[1955]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1955
[1976]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1976
[2031]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2031
[2054]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2054
[2124]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2124
[2205]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2205
[1395]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1395
[1411]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1411
[1419]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1419
[1422]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1422
[1448]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1448
[1569]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1569
[2224]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2224
[2235]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2235
[2240]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2240
[2241]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2241
[2242]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2242
[2243]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2243
[2245]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2245
[2246]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2246
[2247]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2247
[2248]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2248
[2249]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2249
[2250]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2250
[2251]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2251
[2273]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2273
[2274]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2274
[2275]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2275
[2276]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2276
[2277]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2277
[2278]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2278
[2279]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2279
[2280]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2280
[2281]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2281
[2282]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2282
[2283]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2283
[152]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/152
[1394]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1394
[1414]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1414
[1415]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1415
[1416]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1416
[1418]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1418
[1420]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1420
[1445]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1445
[1447]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1447
[1611]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1611
[1612]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1612
[2045]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2045
[2056]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2056
[2057]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2057
[2058]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2058
[2059]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2059
[2061]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2061
[2062]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2062
[2090]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2090
[2143]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/2143
[2206]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/2206
[2216]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/2216
[2311]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2311
[1310]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1310
[2128]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2128
[2378]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2378
[2379]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2379
[2380]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2380
[2381]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2381
[2270]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/2270
[2211]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/2211
[2386]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2386
[2400]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2400
[2401]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2401
[2403]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2403
[2404]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2404
[2405]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2405
[2406]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2406
[2407]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2407
[2402]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2402
[2421]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2421
[2423]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2423
[2453]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2453
[2454]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2454
[2455]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2455
[2459]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2459
[2460]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2460
[2461]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2461
[2462]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2462
[2463]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2463
[2504]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2504
[2538]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2538
[2540]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2540
[2547]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2547
[2557]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2557
[2260]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2260
[2558]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2558
[2020]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2020
[1812]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1812
[2464]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2464
[2465]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2465
[2466]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2466
[2467]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2467
[2476]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/2476
[2483]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/2483
[2484]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2484
[2486]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2486
[2487]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2487
[2488]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2488
[2489]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2489
[2490]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2490
[2493]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2493
[2494]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2494
[2495]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2495
[1311]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/1311
[2513]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2513
[2514]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2514
[2515]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2515
[2516]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2516
[2517]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2517
[2518]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2518
[2520]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2520
[2521]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2521
[2522]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2522
[2568]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2568
[2602]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2602
[2603]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2603
[2604]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2604
[2605]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2605
[2606]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2606
[2607]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2607
[2608]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2608
[2616]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2616
[2617]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2617
[2638]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2638
[2642]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2642
[2651]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2651
[2652]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2652
[2654]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2654
[2728]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2728
[2502]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2502
[2505]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2505
[2506]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2506
[2767]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2767
[2771]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2771
[2801]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2801
[2813]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2813
[2814]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2814
[2752]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2752
[2778]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2778
[2784]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2784
[2785]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2785
[2797]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2797
[2798]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2798
[2819]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/2819
[2834]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/2834
[2858]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2858
[2859]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2859
[2860]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2860
[2861]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2861
[2865]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2865
[2868]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2868
[2869]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2869
[2368]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2368
[2924]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2924
[2925]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2925
[2926]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2926
[2927]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2927
[2928]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2928
[2929]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2929
[2930]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2930
[2931]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2931
[2932]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2932
[2933]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2933
[2934]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2934
[2935]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2935
[2936]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2936
[2937]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2937
[2938]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/2938
[2940]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2940
[2941]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2941
[2942]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2942
[2943]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2943
[2944]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2944
[2946]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/2946
[2948]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/2948
[2958]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/2958
[3057]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/3057
[3118]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/3118
[3180]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/3180
[3181]: https://github.com/pvliesdonk/markdown-vault-mcp/pull/3181
[3182]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/3182
[3186]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/3186
[3191]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/3191
[3194]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/3194
[3198]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/3198
[3199]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/3199
[3292]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/3292
[3299]: https://github.com/pvliesdonk/markdown-vault-mcp/issues/3299
