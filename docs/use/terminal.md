---
description: "Search and read a running vault from a terminal, on another machine or inside the server's Docker container."
kind: how-to
---

# Query a vault from the terminal

The `markdown-vault-mcp` command can look things up in a vault without Claude, from a quick search to a count of every matching note. It reads either a vault on the same machine or one that a server elsewhere publishes over MCP. The [command reference](../reference/cli.md) lists every command and option.

## On this machine

Put the local vault and index paths in the [client profile](../reference/cli.md#local-profile). Build the index once, then search it:

```bash
markdown-vault-mcp admin index
markdown-vault-mcp search "release notes"
```

If the profile also has a `[remote]` table or `MARKDOWN_VAULT_MCP_SERVER_URL` is set, bare read commands still go to that server; use `--local` to read the `[local]` vault instead.

After notes change, run `markdown-vault-mcp admin reindex` to refresh the stored index. Rerunning `admin index` can skip a changed vault.

## From another machine

### Install the command

```bash
uv tool install markdown-vault-mcp
```

`pipx install markdown-vault-mcp` works as well. A remote lookup needs no extras, because the vault and its index stay on the server.

### Point it at the server

Create `~/.config/markdown-vault-mcp/client.toml`:

```toml
[remote]
url = "https://vault.example/mcp"
token_env = "VAULT_ACCESS_TOKEN"
```

`url` is the server's complete MCP endpoint, path included: its public address followed by `MARKDOWN_VAULT_MCP_HTTP_PATH`. `token_env` names the environment variable that holds the bearer token, so the token itself never lands in the file. Put the token there before running a command:

```bash
export VAULT_ACCESS_TOKEN="your-bearer-token"
```

The server must accept that token, as a [bearer token server](../deploy/authentication.md) does. The command can't sign in interactively; with OIDC, pass an access token you already hold. To query a different server for one command, pass `--server` with its endpoint; `--local` reads the vault on this machine instead.

### Look something up

```bash
markdown-vault-mcp search "release notes"
markdown-vault-mcp read "Projects/plan.md" --section "Next steps"
markdown-vault-mcp links to "Projects/plan.md"
markdown-vault-mcp query count "release" --scope body
markdown-vault-mcp query aggregate --by tag
markdown-vault-mcp query path "relase plan" --fuzzy
```

Output is plain text by default. Add `--json` for the server's structured result, for scripts, or `--agent` for one escaped record per line. A remote lookup never falls back to a local vault. If the server can't answer, the command says why and exits 1.

## Inside the server's Docker container

The image carries the same command. Run inside the container, it reads the server's own index with the container's settings, so it needs no address and no token, and it never writes to the index or the vault:

```bash
docker compose exec -u appuser markdown-vault-mcp markdown-vault-mcp search "release notes"
```

Running as `appuser` uses the same file permissions as the server. Local search also works as root on a service-owned Git checkout: like the other local readers, it ignores managed Git credentials and reads the existing files without cloning or synchronizing them. File permissions still apply.

Local read commands suppress routine INFO logs while producing results. Warnings and errors remain on stderr. Use `-v` or `MARKDOWN_VAULT_MCP_LOG_LEVEL=DEBUG` for diagnostics; an existing stricter logging policy still applies. Server and admin commands keep their configured logging behavior. An alias for a container started with `docker run --name my-vault` puts the read command in one word:

```bash
alias vault='docker exec -u appuser my-vault markdown-vault-mcp'
vault search "release notes"
```

What the command can reach on either route is in the [security model](../security-model.md).
