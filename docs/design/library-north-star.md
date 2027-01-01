# The library and its public surfaces: a north star

The vault is a library that any Python program can use. Everything else is a
way to reach it: the MCP server for models, the operator's command line for
whoever runs a vault, and the client for someone at a terminal whose vault is
on another machine.

It began the other way round, as the inside of an MCP server, and the pull is
still in that direction: the server is the caller at hand, so whatever serves
it looks finished. Five ideas hold the other course.

## A product in its own right

Developers choose the library for their own programs, which may never have
heard of MCP. Everything a vault does is in it: searching and writing notes,
following their links, keeping their history, and working with OKF bundles.
They configure it in their own code, and using it brings in neither the server
nor MCP.

"Good enough for our server" is a low bar. A program we do not know needs names
that stay and errors it can act on. It also needs documentation that assumes no
knowledge of the server.

It steers away when vault behaviour is built into a server tool, or when the
library imports the server. Reading the server's environment variables steers
away too, and so does documentation that sends a reader to the server's
configuration.

## The server is an ordinary caller

The server and the operator's command line use what every other caller can use,
and nothing else. Where one of them needs something private, there is one
question: would a program without MCP want this too? If so, the library gains a
public operation for it. If not, the logic belongs in the server.

This keeps the first idea honest. If our own server cannot be built on the
public library, nobody else's program can.

It steers away when a tool reaches for a private method because the server can
be trusted, or when the library gains an operation shaped around one tool or
one MCP request. Each such shortcut is small, and together they make the
library the inside of a server again.

## Choose the engine, then work with a vault

A vault runs on engines, such as the one that stores its vectors and the one
that keeps its history. A caller chooses them and configures each in that
engine's own settings, and can find out which ones exist and what each offers.

After that choice, working with the vault is the same. An operation makes the
same promise on every engine, even where one is faster or ranks results
differently. Where an engine cannot do something, such as keep history, the
vault says so in its own terms. A program can then change engines without being
rewritten.

It steers away when an operation or a result makes sense for only one engine,
or when a caller has to know which engine it has before it can trust a result.
Hiding the choice itself steers away too: the program that opens a vault must
be able to see and configure what it runs on. What a model is told about that
is the server's own promise, described below.

## Others can bring their own engine

Someone outside this project can write an engine from the documentation alone.
It plugs in like ours do, and we do not break it.

Callers come first, because a promise to engine authors fixes the inside of the
library while callers still need it to move. Until we make that promise, the
documentation says that outside engines are not supported.

It steers away when the library assumes that the engines it ships are the only
ones, by checking for one of them by name or by going around the contract they
share.

## Each way in makes its own promise

A Python developer and a model need different things, and so do an operator and
a person at a terminal. They also notice different changes. That is why the
library, the MCP server, the operator's command line and the client each have a
public shape of their own. What each one promises is written down. Being
reachable is not a promise.

A change for one group then reaches another only when somebody decides that it
should. A new field for Python callers does not silently change what a model
reads.

It steers away when a tool returns a library object as it is, or when a command
is defined by the name and shape of an MCP tool.

## Left open

Some questions are deliberately undecided, and a change that depends on an
answer needs the account holder's decision first. Will the library also get an
asynchronous form? May the client write, or only read? The client talks to a
hosted vault over MCP today because MCP is there, and something else may
replace it.
