# Storage: a north star

A vault consists of data and metadata. The store gives access to both, in
whatever way they are kept. Everything else reaches the vault through the
store, and so it works the same on a folder of files, on a database, or on
anything else that can hold a vault.

The store is an abstraction and no more than that. What a note means, and
whether a search should find it, is decided elsewhere.

## Data and metadata

**Data** is what the vault holds: its notes and its attachments. A note's
frontmatter is part of the note, so it is data too.

**Metadata** is what the vault keeps about itself. Its history is metadata, and
so are its conventions and templates.

The links between notes are neither, and nor is an index. They are derived: they
follow from the data.

The store offers each of them as what it is. A caller who asks for notes gets
notes, and a caller who asks for the history gets the history. Where and how
each is kept is known only to the store.

The store does not do the keeping itself. Engines below it do, such as Git for
the history. An engine determines how something is done, and the store
determines how it is represented to everything above.

A store need not have every kind of metadata: a vault without history is still
a vault, and the store says that it has none.

Someone who searches for a subject wants what the vault says about it, not the
rules for writing in that vault. And a caller who has to tell metadata from
data depends on how one kind of store happens to keep them.

It steers away when metadata turns up among the data, such as conventions that
a search finds as if they were a note. It also steers away when code outside
the store recognizes metadata by its file name or its place.

## Nothing goes around the store

Where the store has an abstraction for something, the rest of the system uses
it. If the abstraction lacks what a feature needs, or there is none yet, the
store is extended for everyone. The feature does not reach behind it, and does
not answer the same question in a way of its own.

A detour works for the kind of store its author had in mind. It fails on
another kind, or it gives a different answer than the rest of the system. A
note that is left out of search is still in the vault, but a listing made from
the search index would say it is not there.

It steers away when a tool reads a file straight from disk because that is
faster, or when a feature uses the search index to find out which notes exist.
Code that goes around the store is a fault to remove, never an example to
follow.

## No kind of store is second-class

Some people also open their vault in Obsidian or clone it, and files suit them.
Others reach their vault only through the library or MCP, and have no use for a
folder. Both can read, write and search, and both can work with OKF bundles.

It steers away when a feature that has nothing to do with files works only on a
folder.

## What is derived can be made again

Data and metadata are the truth. Indexes and embeddings are derived from them
and can be made again, so nothing that matters to a user is kept only there.

A store that cannot be reached is never taken for an empty vault. Otherwise a
disk that failed to mount would wipe everything made from it.

Embeddings are costly to make. They are kept for as long as they still fit the
data, through upgrades and repairs too.

All of this works without a separate service to run, although an operator may
choose one.

It steers away when information lives only in an index, so that a rebuild loses
it, or when an upgrade throws embeddings away because that is easier than
checking them. Needing a database server for an ordinary vault steers away too.

## Left open

Some questions are undecided, and none is a priority:

- several writers on one store
- searching past versions of a vault
- documents other than Markdown

No change should make one of them impossible. A change that depends on one of
them needs the account holder's decision first.
