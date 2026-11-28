---
description: "Connect claude.ai, Claude Code or another client to a Markdown Vault MCP server that runs somewhere else."
kind: tutorial
---

# A remote server

This page is for the reader who was given a URL: someone runs Markdown Vault MCP over HTTP, and you want your client to use it. It is also the operator's checklist for connecting the first client; [Deploy](../deploy/index.md) covers running the server itself.

Over HTTP, authentication is the only boundary: every caller the server accepts has every tool it exposes, and whoever runs the server decides who gets a credential. The [security model](../security-model.md) states it in full.

## What you need

- **The URL.** The server answers MCP requests at `https://<host>/mcp` unless the operator changed the path. `https://<host>/health` answers without a credential, so opening it in a browser tells you the server is up before you configure anything.
- **A credential.** Either a bearer token the operator hands you, or a sign-in with the operator's identity provider. Which one depends on how the server is configured; [Authentication](../deploy/authentication.md) is the operator's side of it.

## claude.ai and Claude Desktop

Claude on the web and Claude Desktop reach a remote server through a custom connector:

1. In your settings, open **Customize** › **Connectors**, choose **+ Add**, then **Add custom connector**.
2. Enter a name and the server's URL, then **Continue**.
3. Review the authentication settings Claude detected and change them if the server needs something else. Under **Authentication**, choose when to sign in:
    - **Sign in now**;
    - **Sign in when needed**;
    - **No sign in**.
4. For a server that takes a bearer token instead of a sign-in, add it as a fixed credential: a request header `Authorization: Bearer <token>` that Claude sends on every request.
5. Choose **Add**.

In a chat, click **+**, open **Connectors**, and switch the server on for that conversation. On a Team or Enterprise plan an organization owner adds the connector under **Organization settings** › **Connectors** first; members then connect it under **Customize** › **Connectors**.

## Claude Code

```bash
claude mcp add --transport http markdown-vault-mcp https://mcp.example.com/mcp
```

For a bearer token, add `--header "Authorization: Bearer <token>"`. The entry is stored for the current project; `--scope user` makes it available in every project. `/mcp` shows the connection.

## Another client

Any client that speaks the MCP streamable HTTP transport connects with the same URL. A bearer token travels in the `Authorization: Bearer <token>` header of every request.

## Ask Claude one question

> Which version of Markdown Vault MCP is running?

Claude calls the server's `get_server_info` tool, which reads the server's version and the protocol revision in use and changes nothing: a safe first check that the credential works.

### What to know about this server

<!-- DOMAIN-HTTP-CLIENT-EXTRA-START -->
A first task that changes nothing:

> Search the vault for notes about <a topic>, and summarize what they say.

Whether Claude can also write is the operator's choice: a server in read-only mode lists none of the tools that change files. Some tools depend on the client or the operator:

- `browse_vault` and `show_context` open an interactive view in clients that render [MCP Apps](../deploy/mcp-apps.md). Other clients get the same data as text.
- `create_download_link` and `create_upload_link` return a one-time URL for moving a file out of or into the vault, which works without your credential. See [Transfer links](../deploy/transfer-links.md).
- `summarize` appears only when the operator configured a language model for it.
- A client that supports MCP Events can watch note saves instead of polling the vault; see [Watch note saves](#watch-note-saves).

### Read a complete HTTP result

When building a client for this vault, discover `search` and `read` through
`tools/list`. Search with `mode="keyword"` works without an embedding provider.
Pass a returned note's `path` to `read`. The [terminal guide](../use/terminal.md)
shows the same workflow through the command line.

Keep the complete MCP result when calling these tools. For vault search,
`structuredContent.result` holds the hit list; for `read`, `structuredContent`
holds the note object. Search includes a Boolean `_meta.index_stale` describing index freshness; `read` reads the file
directly. Keep search metadata alongside the hits so a caller can decide
whether to wait for pending writes.

For result fields and error handling, see the
[MCP tool-result contract](https://modelcontextprotocol.io/specification/2026-07-28/server/tools).

The synthetic HTTP contract tests exercise the native vault server and these
whole-result shapes expected by an Executor caller. They do not establish
acceptance by an installed Executor runtime or verify a personal connection.
Use the operator's [authentication instructions](../deploy/authentication.md)
for credentials. The contract tests use only synthetic notes.

### Watch note saves

For a writable vault over the `http` transport the server offers one MCP event,
`vault.note.saved` (MCP Events, SEP-3415), to clients on protocol revision
`2026-07-28` that support the extension.

Each occurrence's `data` is `{"path": "Projects/plan.md", "operation": "write"}`:
the note's vault-relative path and the tool that saved it, `write`, `edit` or
`append`. Every successful save whose resolved target is a Markdown note sends
one, creation and unchanged rewrites included. Call `read` with the path for the
content. A `.md` symlink to a non-Markdown target sends no event. A save through
a symlinked folder reports the target folder. Each path component uses its
stored spelling when discoverable; if a parent cannot be listed, the component
keeps its resolved spelling. `replace_text`, `fetch`, `delete`, `rename` and
the OKF write tools don't send this event yet, so a quiet stream doesn't mean nothing changed.

A tool error after a write can leave a changed file without an event. An
unexpected event preparation or delivery failure also leaves the save successful
but the occurrence missing.

1. Call `events/list` to see the event, its `poll` and `push` delivery and
   its `directory` argument.
2. Poll or push:
    - **Poll.** Call `events/poll` with `name: "vault.note.saved"` and no
      cursor to get a starting `cursor`; each later poll with the returned
      cursor gives the saves since.
    - **Push.** Call `events/stream` with the same name; the server sends
      each save as it happens.
3. To watch one folder and everything under it, pass
   `arguments: {"directory": "Projects"}`. Folder names match exactly,
   case included, on every platform. `Projects` doesn't match a save
   reported as `projects/plan.md`, so use the casing the events report.
   Use `/` between folders. On POSIX a backslash can be part of a folder
   name. Omit `directory` for the whole vault. The server rejects an empty
   string, a leading `/`, and `.` or `..` segments.

A subscription starts from now. The server keeps the last 1,000 saves in
memory, across all folders, until it restarts. A cursor older than that
returns `truncated: true`; re-read the notes you care about.

Events take the same credential as tools, and a push stream is checked when
it opens. Every accepted caller can watch the whole vault; see the
[security model](../security-model.md).

### VS Code: connect to this vault

Use the operator's full MCP endpoint, such as
`https://mcp.example.com/mcp`, with server ID `markdown-vault-mcp` in
[VS Code's add-server flow](https://code.visualstudio.com/docs/agent-customization/mcp-servers#add-a-server-by-url-or-command).
Choose HTTP, then complete the operator's sign-in or bearer-token setup.
Ask Copilot to search the vault for a known note to check the connection.

For this deployment's authentication mode, follow
[Which mode](../deploy/oidc.md#which-mode),
[provider setup](../deploy/oidc-providers.md), and
[VS Code's authorization guidance](https://code.visualstudio.com/api/extension-guides/ai/mcp#authorization).
Check `MARKDOWN_VAULT_MCP_BASE_URL` using the
[reverse-proxy checklist](../deploy/reverse-proxy.md#what-the-server-needs-from-the-proxy).

### Goose Desktop: connect to this vault

For a vault on your own machine, start with the
[read-only local Goose configuration](installation.md#goose-desktop-local-vault).
For a hosted vault, use this extension entry in Goose's configuration;
replace the example URL with the endpoint the operator supplied:

```yaml
extensions:
  markdown-vault-mcp:
    name: Markdown Vault MCP
    type: streamable_http
    uri: https://mcp.example.com/mcp
    enabled: true
    timeout: 300
```

This entry targets the server's `http` transport, not its `sse` transport.
It does not supply a credential. Complete the operator's
[authentication setup](../deploy/authentication.md) using
[Goose's current extension guidance](https://goose-docs.ai/docs/getting-started/using-extensions/),
including its pre-registered OAuth client settings when needed.
For a bearer deployment, the extension's `headers` mapping can carry
`Authorization: "Bearer <operator-provided-token>"`; keep the real token
out of shared configuration and source control.
[Goose's extension schema](https://github.com/aaif-goose/goose/blob/main/crates/goose/src/agents/extension.rs)
also accepts `available_tools: [get_server_info, search, read]` to limit this
vault's tool list. This client-side selection does not replace the
server's read-only setting.

These examples were checked against the server configuration and primary
client documentation on November 16, 2026, not against installed clients or
a live identity provider. Confirm a read-only search before relying on a
remote session; older client issue reports do not establish current
compatibility with this deployment.
<!-- DOMAIN-HTTP-CLIENT-EXTRA-END -->

## Next

- [Deploy](../deploy/index.md): run a server like this one yourself.
- [Use](../use/index.md): what the server does for real tasks.
