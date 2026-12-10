# Security model

This page states what markdown-vault-mcp protects and what it leaves to the operator. [Authentication](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/deploy/authentication/index.md) covers how to configure each mode, and `SECURITY.md` in the repository covers how to report a vulnerability.

## Authentication is the boundary

Over HTTP, authentication is the only access control: a bearer token, a mapped bearer token file, or OIDC. A request without a valid credential is refused before it reaches a tool. It is the same model as any other MCP server reached over HTTP.

With OIDC, which credentials the server accepts depends on the [mode](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/deploy/oidc/#auth-modes):

- **`oidc-proxy`:** the server is the OAuth client registered with the identity provider and runs the sign-in itself. Anyone the provider lets sign in to that client gets through.
- **`remote`:** the server is a resource server. MCP clients get tokens from the provider on their own, and the server accepts any unexpired token the provider's issuer signed, unless `MARKDOWN_VAULT_MCP_OIDC_AUDIENCE` or `MARKDOWN_VAULT_MCP_OIDC_REQUIRED_SCOPES` narrows that down.

The server keeps no list of allowed users, so every caller it accepts has the full tool surface. Limit who can get a credential at the provider, and in `remote` mode set the audience.

## Running without authentication

With no authentication variables set, the server starts in mode `none` and logs `auth_mode_resolved` at warning level with `mode=none`. Every client that can open a connection to the port then has the full tool surface. Turning authentication off is a decision to trust everything that can reach the port.

The bind address decides which machines reach the port, and nothing more. Binding to `127.0.0.1` keeps other machines out. It does not keep out other processes on the host, nor a web page in a browser on the host that uses DNS rebinding. Without authentication, run the server only where everything that reaches the port is trusted, such as a single-user workstation or a private network you control.

## stdio

Over stdio there is no network listener and no authentication. The MCP client starts the server as a child process, and the server trusts that client. Authentication variables have no effect there, and the server logs `auth_configured_but_stdio_skips_enforcement` when they are set.

## What an authenticated caller can reach

An authenticated caller has every tool the instance exposes. Each tool runs with the server's own privileges: its filesystem and network access, and any credential in its configuration. `MARKDOWN_VAULT_MCP_TOOLS_ALLOW` and `MARKDOWN_VAULT_MCP_TOOLS_DENY` trim that set for an instance; see [Configuration](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/configuration/index.md). A deny-list entry that names no tool hides nothing: the server logs `tool_denylist_unmatched` at startup with the entry, so read the startup log after an upgrade that renames a tool.

Every tool works inside the vault directory the server serves, and a path that resolves outside it is refused. A path with a `..` segment is refused too, even one that stays inside the vault, because a symbolic link in the path can send `..` somewhere other than its spelling suggests; tools take the plain vault-relative path. A `.` segment or a repeated slash is dropped, so `./notes//a.md` names the note `notes/a.md`.

No tool reaches a path the server does not serve. By default that is every dot path, meaning any path with a segment that begins with `.`: `.git/`, `.obsidian/` and `.conventions.md` are all dot paths. `MARKDOWN_VAULT_MCP_NO_ACCESS` replaces that list with the operator's own patterns: `.obsidian/**,.trash/**` serves every other dot folder, such as `.claude/`. `.git` is never served, whatever the list says. A symbolic link that leads into a path the server does not serve is not served either. A read tool answers for such a path as for a path that does not exist, whether or not a file is there, and a write tool, `move_folder` included, refuses it. `get_history` leaves such paths out of a commit's changed paths, though the commit and its message still show. Search, listings, the link graph and the embeddings never hold such a path either, because the index leaves them all out, and the file watcher does not watch them. `move_folder` moves a folder as a whole, the files in it that are not served included, unchanged, and refuses a move whose files would land in a folder the server does not serve by way of a link. Obsidian's plugin code and plugin settings (API keys included) stay out of a client's reach. The server's own work still reads two kinds of vault metadata stored in dot paths: `get_conventions` serves `.conventions.md`, and git keeps working in `.git/`.

Read tools such as `search`, `read` and `get_history` only read the vault. Write tools (`write`, `edit`, `append`, `replace_text`, `delete`, `rename`, `move_folder`, `fetch` and the OKF write tools) change files in it. `MARKDOWN_VAULT_MCP_READ_ONLY=true` hides every write tool. `reindex` and `build_embeddings` stay available in that mode, since they rebuild the index and leave notes untouched.

Some tools send data beyond the vault:

- **`fetch`** downloads an `http` or `https` URL the caller names and saves the response in the vault. Only publicly routable addresses are allowed, on the first request and on every redirect, and proxy settings from the environment don't apply.
- **Embeddings.** With a remote embedding provider (OpenAI-compatible, Voyage, or Ollama on another host), indexing sends note text to that provider, and `search` sends the query text. What note text means is set by `MARKDOWN_VAULT_MCP_EMBED_INPUT`: `body` sends each section's text, `context` adds the note's title and section headings (the title is the frontmatter title field when the note sets one), and `context+fields` also sends the values of the searchable frontmatter fields ([what reaches the embedding provider](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/embeddings/#choose-what-reaches-the-embedding-provider)). With that setting unset, any configured searchable field selects `context+fields`, including the fields `MARKDOWN_VAULT_MCP_INDEXED_FIELDS` makes searchable when `MARKDOWN_VAULT_MCP_SEARCHABLE_FIELDS` is unset, so a vault configured only for filters sends those fields' values. The local fastembed provider sends nothing.
- **`summarize`** sends the notes it summarizes to the OpenAI-compatible endpoint set in `MARKDOWN_VAULT_MCP_SUMMARIZE_OPENAI_BASE_URL`. Without a configured endpoint the tool is hidden.
- **PostgreSQL.** With `MARKDOWN_VAULT_MCP_EMBEDDING_STORE=postgres`, the server connects to the database in `MARKDOWN_VAULT_MCP_EMBEDDING_POSTGRES_DSN` and keeps the vault's embeddings in one schema there, creating and changing only its own tables in it. Each embedding is stored with its chunk's text, title and path, so the database and its backups hold a copy of every embedded note, and that text crosses the network to the database, guaranteed encrypted only when the connection string [requires verified TLS](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/postgresql/#connect-securely) (`sslmode=verify-full`); libpq's default tries TLS and falls back to plain text. What the database role may do is the server's whole reach there: give it [only its own schema](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/postgresql/#provision-the-database).
- **Git.** With a remote configured, the server pushes to it after writes and pulls from it on a timer. `sync_now` lets a caller start either direction, on a server that mounts no webhook endpoint; where one is mounted, the tool is not offered.

Callers never pass credentials to these tools. The server uses its own: `MARKDOWN_VAULT_MCP_GIT_TOKEN` for an HTTPS remote, or the host's SSH setup for an SSH remote, the API keys of the embedding provider and the summarize endpoint, and the PostgreSQL role in the connection string. The CLI can send search queries to an explicitly selected HTTP(S) MCP endpoint. Its optional bearer credential comes only from the client token environment or the profile-selected environment variable; profiles contain no token value. Remote reads do not open the local vault. See the [CLI reference](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/cli/#search-a-hosted-vault).

The [legacy log repair](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/okf/#repairing-legacy-log-frontmatter) is the `admin repair-log` CLI command, not a tool, so no caller can reach it. Its apply writes one recovery copy, `log.md.frontmatter-repair.bak`, beside the log and never overwrites an existing one. Where Unix file modes apply, only the account that ran the command can read the copy. In a Git-backed vault it is committed like any other write, and pushed where the vault pushes.

## What answers without a credential

Some routes answer anyone who can reach the port, with authentication on or off:

- `/health` and `/health/ready`. `MARKDOWN_VAULT_MCP_HEALTH_DETAIL` decides how much they say; see [Health](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/deploy/docker/#health).
- In the OIDC modes, the OAuth metadata and sign-in routes a client uses before it holds a token.
- On a server with transfer links, `/transfer/{token}`. The token in the URL is the credential, good for one transfer of one file before it expires; [Transfer links](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/deploy/transfer-links/index.md) says what the server accepts on it.

## What the operator is responsible for

- **TLS.** The server speaks plain HTTP. Terminate TLS at a reverse proxy in front of it.
- **Exposure.** Which interfaces and networks can reach the port. [Ports](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/deploy/docker/#ports) covers the published port of the Docker deployment.
- **Secrets.** Bearer tokens, OIDC client secrets and the credentials the tools use live in the environment or in files you control. Anyone who can read them can act as the server.
- **Token lifetimes.** Under OIDC, a leaked access or ID token stays usable until it expires, because the server checks expiry and signature but not revocation; a refresh token stays usable until it expires or you revoke it at the provider. The lifetimes you set on the provider are that exposure window; [Authentication](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/deploy/authentication/#what-works-today) gives the trade-off.
- **The debugger port.** A debug build's debugger port grants code execution to anyone who reaches it; see [Remote debugging](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/deploy/docker/#remote-debugging).

## Host and Origin validation

FastMCP can refuse requests whose `Host` or `Origin` header does not name the server, which blocks DNS rebinding against a server running without authentication. It is off by default, and the model above does not depend on it. To turn it on, set `FASTMCP_HTTP_HOST_ORIGIN_PROTECTION` to `auto`, which checks requests that reach the server on a local address, or to `true`, which checks every request against `FASTMCP_HTTP_ALLOWED_HOSTS` (a JSON list of host names). Behind a reverse proxy, test it before relying on it: a request whose headers do not match is refused.

## Reporting a vulnerability

Read this page before reporting. A finding that depends on authentication being off describes the configuration above rather than a flaw in the server. `SECURITY.md` covers the reporting channel, scope and response targets.

## Routes that carry their own credential

One more kind of route answers without an MCP credential, and checks a credential of its own instead.

- **Git webhooks.** `/github-webhook` and `/gitlab-webhook` exist only when a webhook secret is set. A request must carry a valid signature or token for that secret, and a valid push event makes the server pull and reindex; see [Webhooks](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/git-integration/#push-triggered-pull-webhooks).
