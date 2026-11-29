# Storage and search in markdown-vault-mcp: a north star

- **Status:** proposed north star, not yet adopted. The account holder adopts it as a whole by merging the pull request that proposes it, which also amends the [OKF north star](okf-north-star.md): "we need to write one north star and change the okf north star in one PR" (account holder, 29 November 2026). The account holder answered its open questions on 29 November 2026 ([#2538](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2538#issuecomment-7259990677)). It follows spike [#2463](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2463), and [#2538](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2538) records the account holder's words it rests on.
- **Relates to:**
  - sustainable embedding storage ([#1499](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1499)) and its storage contract (ADR [0001](../decisions/0001-break-the-library-for-the-storage-contract.md));
  - versioned vaults without Git ([#1474](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1474));
  - the [version-control north star](version-control-north-star.md), which says "Version control and storage are different things";
  - the [OKF north star](okf-north-star.md);
  - the library north star ([#2540](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2540)).

**The server serves a vault. What it serves is a representation, and the storage behind it is a choice.** The account holder's words: "the server *serves*/*presents* an okf bundle. That is just a representation of what is actually stored on disk, with a direct projection of the filesystem just *one* possible implementation. It could also come from a database" (28 November 2026). A tree of files is one store and a database another. Search, OKF and the tools work on what the server presents, not on how it is stored.

The destination is mostly the road already taken. Asked for a framing, the account holder said: "No. I'm pretty happy with what we are already doing" (28 November 2026). This document records that road, and says where it goes next in the direction set for every north star: "we prefer clean, decoupled, abstracted/generalized architecture if possible. That may not be how it is right now, but it is a preferred goal" (account holder, 28 November 2026).

Several possibilities are not planned and not excluded. The rule for them is to keep the road open: "We just don't like us getting in an Architectural dead end where we have no choice anymore because the accumulated debt is too much" (account holder, 29 November 2026). A change that would close one of them off is a change to this north star.

Its scope is the line the version-control north star draws, plus the search policy above the stores (account holder, 28 November 2026, choosing the scope on #2463):
- the store that holds a vault's content, the working tree included;
- the keyword index and the vector stores;
- the source contract between them;
- the content side of a database-owned vault;
- the policy that turns those stores into search results.

History stays with version control.

## Layers: what exists, what a bundle is, what is retrieved

Three layers, each built on the one below, and each able only to narrow what the layer below gives it:

1. **What the server sees.** The store decides what exists for the server, content and metadata alike: "The bottom layer of whatever the *server* sees. Either on filesystem or in a database, either metadata or content" (account holder, 29 November 2026). An operator setting bounds the content the server sees, hiding every dot path by default. A path outside it does not exist for anything above. Metadata is reached through its own channel whatever that setting says (below): the conventions file and the git repository live behind dot paths on the file store.
2. **What the server presents.** These are the vault's notes and attachments, and, where an OKF bundle is in scope, the bundle that OKF's own rules make of them. "the okf layer can only serve whatever the lower layer finds … if the (storage) backend decided something didn't exist. Then it cannot exist for higher layers" (account holder, 29 November 2026).
3. **What a query retrieves.** The index and search admit a subset of what is presented. The exclude settings decide that subset, and they are retrieval policy only.

A link to something the server does not see is a link to a missing file. The layers answer the first and last rows of the OKF north star's table, "Does this file exist in the selected scope?" and "Should this query retrieve it?". They answer each in one place, so no rule for an exception is needed in another (account holder, 29 November 2026: "we are now building rules for every exception, which seems counter productive").

## Content and metadata

A vault holds two kinds of data:
- **Content:** notes and attachments.
- **Metadata about the vault:** its conventions, its templates and its version history.

Metadata is not part of the vault's files. "It is metadata for the vault" (account holder, on the conventions file); on the git engine, "Same"; and "Both are essentially metadata or a different datastream, not integration part of the same vault and its files" (29 November 2026). Templates are metadata too (account holder, 29 November 2026).

Each kind of metadata is reached through its own channel: the conventions through `get_conventions`, history through the history tools. Metadata is never a note and never an OKF bundle member. On the file store it lives in files with reserved names, but that is the file store's encoding, not the model: "we only use this filename because it is a convenient way to better those kinds of data in a single filesystem backend. Same for git. If we would make a *different* backend, say a database backed one, we would logically separate that into different objects" (account holder, 29 November 2026).

This is direction, not an immediate rework: "We will put that in the north star, which means we will *eventually* get there, not that we are immediately changing everything to be in line with that" (account holder, 29 November 2026).

## Stored and presented

On the file store, the files on disk are also an exchange format: Obsidian, a clone and other OKF tools read them directly. So there can be two bundles:
- **The stored bundle** is what those tools see.
- **The presented bundle** is what the server makes of what it sees.

They coincide unless an operator hides part of a bundle from the server. Then "an operator is on purpose making two *different* bundled" (account holder, 29 November 2026). That is the operator's choice. The server presents and maintains what it sees, and never looks past that bound to check completeness: "The server cannot really tell anyway. Either it has to read files it is told to ignore" (account holder, 29 November 2026).

Incompleteness is the normal state of a vault being edited, not an error to prevent. "it is technically perfectly feasible to have an incomplete bundle … this is probably up to the operator", and "independent of this server, it is possible for a bundle to be incomplete. Especially considering this is a *editing* surface" (account holder, 29 November 2026). Nothing the server presents or maintains assumes a complete vault or bundle. The vault is what the server serves: "If the vault is what the server serves, then the vault cannot have anything the server doesn't see" (account holder, 29 November 2026). Files a store holds outside it are not part of the vault.

On a database store the question does not arise: no second copy of the vault exists for other tools to read.

## Content stores

The file tree is the content store today. A database-owned store is one destination ([#1474](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1474)): there, a database holds the vault's current content, paired with a version-control engine for its history, as the version-control north star describes. Both stores present the same model. A tool, the OKF layer or a search never asks which store it is reading.

A store answers one question about a document the server has known: is it **present**, with a content version; **absent**; or **unavailable**? Only "absent" allows derived data to be deleted ([#1508](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1508)'s verdict, built in v6.0.0). An unreadable or unmounted store is unavailable, never empty. The content in the store is authoritative, and everything derived from it can be rebuilt and retried.

A document's content version is the version-control north star's "content version": it identifies one document's bytes, and it is a different thing from a revision of the whole vault. The storage contract's per-document token is that content version. The version-control north star counts the etag a conditional write checks as part of the same content version.

A document is a Markdown note today, and its identity is a vault-relative path ending in `.md`, on a database store too (#1508). Other document types ([#1234](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1234)) "may come later. Not a priority, but not an impossibility either" (account holder, 29 November 2026). So identities stay path-shaped, and nothing in the storage contract should make `.md` impossible to relax.

## Derived data: indexes and vector stores

Indexes and vector stores are derived from the content and never hold anything the content does not:
- **The keyword index** is rebuildable from the content.
- **The vector stores** are expensive to rebuild, so compatible embeddings are kept through upgrades and recoveries rather than recomputed. Epic #1499 frames that as not losing compatible embeddings "unnecessarily".

**A store that needs no service is the default.** Today that store is SQLite, searched streamed. A service-backed store is optional; PostgreSQL is the one built.

**Search is exact.** An approximation is admitted only as an option with "measured and documented quality limits", as #1499's outcome states.

**Today's coupling, and where it goes.** Today the keyword index and the embeddings are one system: one chunker serves both, embeddings are built from the keyword index's rows, and one writer serves both. The keyword index is also what the server knows exists: listings, generated navigation and export read it. Under the layers above, knowing what exists is the store's job, and the index is a retrieval structure on top. The OKF north star already asks for "an inventory independent of search admission". The road is therefore an inventory that comes from the store, with each index behind a contract of its own, as the vector stores already are. How far the keyword and vector indexes stay coupled after that is an implementation choice, made against the decoupling goal.

## Writers

Every store has one writer today, and two write paths are correct only under that rule. The account holder chose that start for the PostgreSQL store: "Eventually we might want to go to many writers strict. We start with single writer, but be prepared" (October 2026, [#1813](https://github.com/pvliesdonk/markdown-vault-mcp/pull/1813)). For work that a newer revision has overtaken, the account holder chose conditional replacement, re-reading the source on conflict: "A" (7 October 2026, #1508).

Many writers on one store ([#1812](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1812)) is open and not a priority: "it is not *settled* it will always be one writer, but it is definitely not a priority" (account holder, 29 November 2026). Many writers would need a content version that can be ordered, so a store can tell older from newer. Today's token is compared only for equality. Keeping it opaque to callers keeps that change possible.

## Search policy

The policy that turns the stores into results is governed here:
- how keyword and semantic results are fused;
- how results are ranked, grouped and trimmed;
- how notes are cut into chunks.

These have so far been decided one issue at a time. From now on they are decided against this document. The default search is hybrid where both kinds of search are available: "default is hybrid when available" (account holder, [PR #1189](https://github.com/pvliesdonk/markdown-vault-mcp/pull/1189)). Ranking signals that come from another subsystem, such as OKF's lifecycle weights, are that subsystem's to define. The OKF north star calls them "explicit local product choices". This document decides only how such signals enter ranking.

Search covers what the vault holds now. Search over past revisions is "Undecided … This already seems a bigger architectural change so unlikely, but not excluded" (account holder, 29 November 2026), which is the explicit choice #1476 asks for.

## Capacity

The measured operating envelope is the documented capacity, not a budget. The account holder called the proposed figures arbitrary numbers proposed by the agent, to be validated against measurements (28 October 2026, as recorded on #1506). The default store keeps search memory flat and accepts more latency as a vault grows. That was the account holder's choice of default, 28 October 2026.

## Where other north stars meet this one

- **Version control** owns the vault's history and exchange. This document owns where content lives and what the server sees. The vault version control records is the vault the server serves, since the vault cannot hold anything the server does not see.

- **OKF** owns what a bundle means. This document owns what the server sees, which is what the presented bundle is made from. The OKF north star separates the stored bundle from the presented one in the same pull request that adopts this document.
- **The library** owns which of these contracts are public, and whether they are supported for anyone to implement ([#2540](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2540)). This document owns what the contracts mean.
