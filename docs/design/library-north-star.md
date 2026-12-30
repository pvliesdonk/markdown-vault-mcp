# The library and its public surfaces in markdown-vault-mcp: a north star

- **Status:** proposed north star. The account holder adopts it as a whole by merging the pull request that proposes it. It follows spike [#2464](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2464). The account holder answered its main questions on 30 December 2026, each by agreeing to a proposal, as recorded under Decisions on [#2540](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2540).
- **Relates to:**
  - the first-class library (epic [#1471](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1471)) and its research ([#1473](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1473));
  - custom backends (epic [#2011](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2011));
  - the client's transport ([#2015](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2015));
  - the [storage](storage-north-star.md) and [version-control](version-control-north-star.md) north stars, and the release north star ([#2547](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2547)), which is not written yet.

**The vault is a library. The MCP server, the command line and the client are ways to reach it.** Each has its own public surface, and each surface makes one promise, stated in one place. This applies the direction set for every north star: "we prefer clean, decoupled, abstracted/generalized architecture if possible. That may not be how it is right now, but it is a preferred goal" (account holder, 28 November 2026).

Its scope is the one the account holder chose on #2464, "Surfaces incl. MCP policy":
- the surface a Python caller uses;
- packaging and distributions;
- the command line and the client;
- whether outside code may extend the library, and with what guarantee;
- the compatibility policy of every public surface, the MCP surface included.

## Who the library is for

The consumer to design for is generic: a Python program that is neither an MCP server nor an MCP client (account holder, 3 November 2026, as recorded on #1473). It constructs a vault, configures it, indexes, searches, reads, writes and closes it. It does not need to know that an MCP server exists.

Two kinds of consumer are kept apart:
- **Callers** use a vault on the built-in backends. They are supported first.
- **Extenders** implement a backend of their own. They come later, under #2011.

## Three distributions, one version

| Distribution | Holds | Depends on |
|---|---|---|
| `markdown-vault-core`, imported as `markdown_vault_core` | The vault: construction, indexing, search, content, links, OKF, and the storage and version-control engines | Its own few dependencies, with optional ones as extras. Never the server stack |
| `markdown-vault-mcp`, imported as `markdown_vault_mcp` | The MCP server, the operator's command line, and configuration from the environment | The library, at exactly the same version, and the server stack |
| The client | The commands that reach a hosted vault from another machine: reading, today | Never the library's engines or the server |

All three live in this repository, carry the same version and are released together, with exact pins between them. One documentation site covers them. How such a set is versioned, published and recovered is the release north star's subject.

The library is the part that moves, because the server's name is what operators install. The old `markdown_vault_mcp.*` library imports stop working in the major release that moves it. A migration table says where each supported name went, and there are no shims (account holder, 30 December 2026).

Dependencies point one way: the server depends on the library, and the library never imports the server or its framework, not even inside a function. What the library needs to know from a request, such as who is asking, the server hands to it.

The client ships after the library and the server. It speaks MCP to the hosted vault only because MCP is there. #2015 is to replace that transport, and decides whether shared protocol definitions become a distribution of their own.

## The server is an ordinary caller

The server uses the library's public surface and nothing else (account holder, 30 December 2026). It has no private access, and neither does the operator's command line. Where either needs something that is private, the question is what a caller would want, and the library gets a public operation for that. An operation only the server could ever use is a sign that the logic belongs in the server, or that the operation is shaped around one tool.

This is what keeps the public surface honest: if the server cannot be built on it, neither can anything else.

The surface describes a vault, not a server. It does not speak of MCP tools, requests or sessions, and a scope or an identity is described in the vault's own terms.

## What a caller sees

**A declared list.** The supported surface is a written list of names, and a test fails when one of them changes. Only the names on that list carry the compatibility promise (account holder, 30 December 2026). Being importable is not a promise. The result types and exceptions a supported operation returns or raises are part of the list, because a caller cannot use the operation without them.

**Typed settings.** A caller configures a vault with typed settings, `VaultSettings` today. Reading `MARKDOWN_VAULT_MCP_*` variables belongs to the server (account holder, 30 December 2026). The library's documentation never sends a caller through the server's configuration.

**Ownership.** "The vault closes what it opens; the caller closes what it injects" (ADR [0001](../decisions/0001-break-the-library-for-the-storage-contract.md)).

**The model, not the engine.** A caller chooses an engine or a store when constructing a vault. After that it works with what the version-control and storage north stars promise, and no operation's meaning depends on which engine was chosen. This is the version-control north star's "Callers get the model's behaviour and nothing of the engine behind it", applied to Python callers.

**Synchronous, for now.** The library is synchronous. Making it asynchronous ([#1811](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1811)) is deferred, except where other work has to change the affected code anyway (account holder, 3 November 2026, as recorded there). An asynchronous surface may be added beside the synchronous one later; nothing here rules it out.

## Extending the library

The backend protocols exist and can be imported, but implementing one outside this repository is not supported yet. The documentation says so wherever it shows them. #2011 decides which protocols become supported, and from then on the compatibility promise covers their implementers too. What the protocols mean stays with the storage and version-control north stars.

## The command line and the client

There are two command lines, for two people:
- **The operator's** runs the server and maintains a vault on this machine. It ships with the server.
- **The client's** works on a vault hosted elsewhere. It carries no command that needs a local vault.

A command that exists in both means the same thing in both. Neither is defined by the names of MCP tools. The client reads today. Writing from it is proposed ([#2060](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2060)), and this document neither asks for it nor rules it out. A write from the client would follow the server's rules, never rules of its own.

## What each surface promises

| Surface | Used by | A breaking change is |
|---|---|---|
| Library | Python callers | Removing or renaming a declared name, or changing its behaviour incompatibly |
| Operator | People who run the server | A change to an environment variable, file, command-line flag, deployment layout or stored state that a person must act on to upgrade |
| Client command line | People and scripts at a terminal | Removing or changing a command, option or machine-readable output they rely on |
| MCP | Models, through an MCP client | Making existing behaviour unreachable |

An MCP change that keeps existing behaviour reachable is not breaking, because the client discovers the surface again when it connects (account holder, 30 December 2026, confirming the rule in `AGENTS.md`). A program that calls the hosted vault without rediscovering it does not get that benefit. The client distribution is one, so it states which server versions it works with.

A break is judged against the last stable release, and a breaking change on any of these surfaces makes the shared version a major. That is the cost of one version for all.

Until the library's declared list exists ([#1436](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1436)), `AGENTS.md`'s present definition of the public library interface applies.

**One shape per surface.** What an MCP tool returns is defined for the MCP surface, separately from the library's result types. Today many tools return library dataclasses as they are, so one edit changes two surfaces under two rules. Separating them is a direction (account holder, 30 December 2026): new and reworked tools follow it, and nothing is rewritten only for its sake.

## Where other north stars meet this one

- **Storage** and **version control** own what their contracts mean. This document owns which of them are public, and for whom.
- **OKF** owns what a bundle means. OKF behaviour is part of the vault, so it lives in the library, and the server exposes it.
- **Release** ([#2547](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2547)) owns how the distributions are released together. This document owns which distributions there are and what each depends on.
- **The content of the MCP tools** stays outside this document. It is governed by the subsystem a tool serves, where that has a north star.
