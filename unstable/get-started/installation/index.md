# Installation

The client tutorials each install the server one way. This page lists every way, so you can pick by where the server runs, and ends with how to check what you installed. Which channel each release reaches is on the [Upgrade](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/upgrade/#release-channels) page.

Before you expose the server beyond your own machine, read the [security model](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/security-model/index.md).

## As a command on your machine

For a client that starts the server itself (Claude Desktop, or Claude Code over stdio), install it as a command with [uv](https://docs.astral.sh/uv/getting-started/installation/):

```
uv tool install "markdown-vault-mcp"
```

uv gives the server its own environment and finds a Python for it, downloading one when your machine has none. The `markdown-vault-mcp` command lands in uv's executable directory, `~/.local/bin` unless you configured another (`uv tool dir --bin` prints it). `uv tool upgrade markdown-vault-mcp` moves to the newest release; `uv tool install "markdown-vault-mcp==X.Y.Z"` pins one, a release candidate included (`X.Y.ZrcN`).

In an environment you manage yourself, `pip install "markdown-vault-mcp"` installs the same package. To run a release without installing anything:

```
uvx --from "markdown-vault-mcp" markdown-vault-mcp serve
```

Quote the package name whenever it carries an extra, `"markdown-vault-mcp[extra]"`: without the quotes, zsh, the default shell on macOS, reads the brackets as a pattern and the command fails. The extras this server defines are under [Notes for this server](#notes-for-this-server).

## Claude Desktop

Each release ships a `.mcpb` bundle on the [releases page](https://github.com/pvliesdonk/markdown-vault-mcp/releases). Open it with Claude Desktop, or choose **Settings** › **Extensions** › **Advanced settings** › **Install Extension…**; Claude Desktop asks for the settings this server declares and configures itself. The bundle carries no code: it pins the released package at its own version and fetches it from PyPI with `uvx` on first launch, so the machine needs network access then. A release candidate's bundle installs the same way. The [Claude Desktop](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/get-started/claude-desktop/index.md) tutorial takes it from there.

## Claude Code

Two commands inside Claude Code install the plugin, which runs the released package:

```
/plugin marketplace add pvliesdonk/claude-plugins
/plugin install markdown-vault-mcp@pvliesdonk
```

The marketplace entry follows stable releases only. The [Claude Code](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/get-started/claude-code/index.md) tutorial covers the scope question, settings and the command-line route.

## Docker

```
docker pull ghcr.io/pvliesdonk/markdown-vault-mcp:latest
```

`latest` is the newest stable release. The image's other tags (exact versions, `rc`, `edge`) are on the [Docker](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/deploy/docker/#image-tags) page, which is where a deployment continues.

## Linux packages

Each release ships a `.deb` and an `.rpm`. The names below carry no version and fetch the newest stable release:

```
curl -LO https://github.com/pvliesdonk/markdown-vault-mcp/releases/latest/download/markdown-vault-mcp_latest.deb
sudo apt install ./markdown-vault-mcp_latest.deb
```

```
curl -LO https://github.com/pvliesdonk/markdown-vault-mcp/releases/latest/download/markdown-vault-mcp_latest.rpm
sudo dnf install ./markdown-vault-mcp_latest.rpm
```

The package needs `python3` 3.11 or newer with `venv`. It creates a virtual environment under `/opt/markdown-vault-mcp/venv` and installs `markdown-vault-mcp` at the package's own version from PyPI, so the machine needs network access during the install; a release candidate's package installs the wheel attached to its own GitHub release instead. The package also installs:

- `/etc/markdown-vault-mcp/env`, copied from `env.example` on first install, readable by root only and never overwritten by an upgrade: the server's configuration, read by the service.
- `/var/lib/markdown-vault-mcp`, the state directory, owned by the `markdown-vault-mcp` system user the package creates.
- The systemd unit `markdown-vault-mcp.service`, which runs `markdown-vault-mcp serve --transport http` as that user. It is installed but not enabled; to start it now and on every boot:

```
sudo systemctl enable --now markdown-vault-mcp
```

An upgrade restarts a running service. [Deploy](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/deploy/index.md) covers the environment file and the service from here.

## From source

```
git clone https://github.com/pvliesdonk/markdown-vault-mcp
cd markdown-vault-mcp
uv sync --all-extras --all-groups
uv run markdown-vault-mcp serve
```

This is the setup for changing the project; [Contribute](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/contribute/index.md) continues from here.

## Check what you installed

- The command: `markdown-vault-mcp --help` lists its commands and options; the [command line](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/cli/index.md) reference describes them.
- A connected client, local or remote: ask Claude which version is running. The `get_server_info` tool reports `server_version`.

## Notes for this server

The plain package runs the server with keyword search, the write tools and git integration. Each extra adds one optional feature:

| Extra            | Adds                                                                                                                                                                                                        |
| ---------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `embeddings`     | FastEmbed, for search by meaning with a local model                                                                                                                                                         |
| `embeddings-api` | the clients for Ollama, Voyage and OpenAI-compatible embedding services                                                                                                                                     |
| `file-watcher`   | watchdog, so edits made outside the server reach the index without a reindex                                                                                                                                |
| `summarize`      | the OpenAI SDK the `summarize` tool calls a language model with                                                                                                                                             |
| `postgres`       | the PostgreSQL driver (`psycopg`), its connection pool and pgvector's adapter, for [keeping the embeddings in PostgreSQL](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/postgresql/index.md) |
| `all`            | every extra above                                                                                                                                                                                           |
| `debug`          | debugpy, for attaching a debugger                                                                                                                                                                           |

To install them all:

```
uv tool install "markdown-vault-mcp[all]"
```

The Docker image, the `.mcpb` bundle and the Claude Code plugin install `[all]`. The `mcp` extra stays for older install commands; the plain package already includes the server. [Embeddings](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/embeddings/index.md) explains choosing a provider.

### Goose Desktop: local vault

After [installing the command](#as-a-command-on-your-machine), add this entry to `extensions` in `~/.config/goose/config.yaml`, preserving any existing entries. Replace both paths with absolute paths on your machine; `uv tool dir --bin` locates the installed command.

```
extensions:
  markdown-vault-mcp:
    name: Markdown Vault MCP
    type: stdio
    cmd: /Users/me/.local/bin/markdown-vault-mcp
    args: [serve, --transport, stdio]
    enabled: true
    timeout: 300
    envs:
      MARKDOWN_VAULT_MCP_SOURCE_DIR: /Users/me/Documents/Notes
      MARKDOWN_VAULT_MCP_READ_ONLY: "true"
      MARKDOWN_VAULT_MCP_INDEX_EXCLUDE: .obsidian/**,.trash/**
```

This starts a local, read-only vault over stdio, without an HTTP listener. The settings folder and trash of an Obsidian vault stay out of searches. Ask Goose to find a known note. See [Goose's extension setup](https://goose-docs.ai/docs/getting-started/using-extensions/) for adding the entry through Desktop instead. The [remote client examples](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/get-started/http-client/#vs-code-connect-to-this-vault) cover VS Code and a hosted vault in Goose. This local setup does not need HTTP authentication; a public HTTP server does.
