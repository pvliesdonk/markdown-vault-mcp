# Docker Deployment

## Quick start

In a clone of the repository:

```
cp .env.example .env
docker compose up -d
```

Without a clone, fetch the two files from a release tag into an empty directory first, replacing `vX.Y.Z` with the release you run:

```
curl -fsSLO https://raw.githubusercontent.com/pvliesdonk/markdown-vault-mcp/vX.Y.Z/compose.yml
curl -fsSLO https://raw.githubusercontent.com/pvliesdonk/markdown-vault-mcp/vX.Y.Z/.env.example
```

[The service](#the-service) shows what `compose.yml` runs, if you want to read it before starting it or adapt it to an existing Compose setup.

The server listens on port 8000 with HTTP transport, published on the host as `127.0.0.1:8000:8000`, so only the host itself can connect. No reverse proxy, TLS terminator, or external network is assumed. Authentication is off, since every auth variable in `.env.example` is commented out; [Ports](#ports) covers serving other machines.

The [security model](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/security-model/index.md) says what a deployed server exposes and what stays your responsibility.

Copying `.env.example` first is the step to keep. Every variable in it arrives commented out, so the server starts on its defaults and the copy changes no behaviour by itself. It is the file you edit next, and `compose.yml` names it.

Apply a later edit with `docker compose up -d`, which recreates the container with the new values. `docker compose restart` does not pick them up: an env file is read when a container is created, so a restarted container keeps the values it was created with and the edit is ignored without any message.

## Docker Compose

`compose.yml` is a working deployment, not an illustration. Fixes and new defaults land in it with each release; keep your own changes inside the sentinel blocks described below, so they stay apart from the shipped lines.

### The service

This is `compose.yml` as this version of the documentation ships it, including any entries this project adds in its sentinel blocks:

```
# Minimal working deployment for Markdown Vault MCP.  Runs as-is:
#
#     cp .env.example .env
#     docker compose up -d
#
# Configuration lives in `.env`, not here.  `.env.example` is generated from
# the server's own config surface and lists every variable with its default
# and a one-line description, so it is the file to edit; `docs/reference/configuration.md`
# carries the full reference.  The `environment:` block below is only for
# values this compose file itself determines — paths on the volumes it mounts.
#
# Reverse proxies, TLS and published hostnames are deployment-specific and are
# NOT assumed here; `docs/deploy/docker.md` has a Traefik overlay to copy.
#
# The image is pulled, not built.  To run your own build:
# `docker build -t ghcr.io/pvliesdonk/markdown-vault-mcp:dev . && docker compose up -d`
# with the tag overridden.
services:
  markdown-vault-mcp:
    image: ghcr.io/pvliesdonk/markdown-vault-mcp:latest
    restart: unless-stopped
    # `required: false` (Compose >= 2.24.0) so a checkout with no `.env` still
    # starts on defaults; a named env_file that does not exist is otherwise a
    # hard error, not a skipped entry.
    env_file:
      - path: .env
        required: false
    # Published on the host's loopback interface only, so this file as written
    # reaches no other machine.  Authentication, not the bind address, is what
    # protects the server: set a bearer token or OIDC in `.env` first, then
    # publish wider from `compose.override.yml` (`docs/deploy/docker.md`).
    ports:
      - "127.0.0.1:8000:8000"
    # Named volume permissions are fixed automatically by the entrypoint.
    # For bind-mount UID/GID mismatch, set PUID/PGID in your .env file:
    #   PUID=1001
    #   PGID=1001
    volumes:
      - service-data:/data/service
      - state-data:/data/state
      # DOMAIN-COMPOSE-VOLUMES-START — project mounts; kept across copier update
      - ${MARKDOWN_VAULT_MCP_SOURCE_DIR:-./vault}:/data/vault
      # DOMAIN-COMPOSE-VOLUMES-END
    environment:
      # Determined by this file, not an operator knob: points the server at
      # the state volume mounted above.  Everything else belongs in `.env`.
      FASTMCP_HOME: /data/state/fastmcp
      # A container's stderr is not a terminal, so the server logs one JSON
      # object per record with nothing set.  Uncomment to read `docker logs`
      # in colour instead (`.env` works too; this is the same knob).
      # MARKDOWN_VAULT_MCP_LOG_FORMAT: rich
      # DOMAIN-COMPOSE-ENVIRONMENT-START — project env; kept across copier update
      MARKDOWN_VAULT_MCP_SOURCE_DIR: /data/vault
      MARKDOWN_VAULT_MCP_INDEX_PATH: /data/state/index.db
      MARKDOWN_VAULT_MCP_EMBEDDINGS_PATH: /data/state/embeddings/embeddings
      MARKDOWN_VAULT_MCP_FASTEMBED_CACHE_DIR: /data/state/fastembed
      # DOMAIN-COMPOSE-ENVIRONMENT-END
    # Liveness: `GET /health` answers 200 for as long as the process serves.
    # Compose itself only reports the verdict (`docker compose ps`, `up
    # --wait`, `depends_on: condition: service_healthy`); an orchestrator that
    # acts on it (Swarm, a Kubernetes livenessProbe, an autoheal sidecar)
    # restarts the container.  Deliberately not `/health/ready` (503 when a
    # backing store is gone): a restart does not fix an unreachable backend,
    # and a readiness verdict here would hold up every `service_healthy`
    # dependent for one.  Probe `/health/ready` from the load balancer instead.
    # The path assumes the conventional `/mcp` mount — the server derives its
    # health prefix from `MARKDOWN_VAULT_MCP_HTTP_PATH`, so a `.env` that mounts
    # under `/x/mcp` moves the route to `/x/health` and this probe must
    # follow.  `python` is the image's venv interpreter, already on PATH;
    # `urlopen` raises on any non-2xx, so a 503 or a refused socket exits 1.
    healthcheck:
      test:
        - CMD
        - python
        - -c
        - "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).close()"
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 10s
  # DOMAIN-COMPOSE-SERVICES-START — sidecars (a task backend, a cache); kept across copier update
  # DOMAIN-COMPOSE-SERVICES-END

volumes:
  service-data:
  state-data:
  # DOMAIN-COMPOSE-VOLUME-NAMES-START — named volumes for the mounts above; kept across copier update
  # DOMAIN-COMPOSE-VOLUME-NAMES-END
```

### Upgrading the image

`compose.yml` names a rolling tag, so a new release is adopted by pulling and recreating:

```
docker compose pull
docker compose up -d
```

`docker compose restart` does not pick up a new image any more than it picks up an edited `.env`: a restarted container keeps the image it was created from. State lives in the [volumes](#volumes), so recreating the container keeps it; what a release changes for your clients and your data is on the [Upgrade](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/upgrade/index.md) page.

### Where configuration goes

The split matters, because two files can set the same variable:

- **`.env` holds the server's configuration.** `compose.yml` reads it with `env_file:`. `.env.example` is generated from the server's own config surface and lists every variable with its default and a one-line description, so it is both the checklist and the place to edit. [Configuration](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/configuration/index.md) carries the full reference.
- **`compose.yml`'s `environment:` block holds only what the deployment itself determines**, such as paths on the volumes the file mounts. The template's own entry is `FASTMCP_HOME`, which points at the state volume. This project may add more in its `DOMAIN-COMPOSE-ENVIRONMENT` block ([The service](#the-service) shows the block as shipped). Values here override `.env`, so a knob set in both places takes the value from `compose.yml`, which is rarely what an operator editing `.env` expects.

The `env_file:` entry is marked `required: false`, so a checkout with no `.env` still starts on defaults. That form needs Compose 2.24.0 or newer; on an older engine, either upgrade or replace the entry with plain `env_file: .env` and make sure the file exists.

### Ports

The image pins its own listener: `CMD` passes `--host 0.0.0.0 --port 8000`, so `MARKDOWN_VAULT_MCP_HOST` and `MARKDOWN_VAULT_MCP_PORT` in a `.env` do not move it. To serve on a different host port, change the host port in the mapping (`"127.0.0.1:9000:8000"`) rather than the server's port.

`compose.yml` publishes on `127.0.0.1` because the quick start runs without authentication. The bind address limits which machines can connect; it does not replace authentication. To serve other machines, first configure a bearer token or OIDC ([Authentication](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/deploy/authentication/index.md)), then either put a reverse proxy in front ([Behind a reverse proxy](#behind-a-reverse-proxy)) or publish on every interface from `compose.override.yml`:

```
services:
  markdown-vault-mcp:
    ports: !override
      - "8000:8000"
```

`!override` replaces the mapping instead of appending to it. The override file leaves `compose.yml` unedited, so a new release of it does not conflict with the change.

### Your additions to `compose.yml`

Four sentinel blocks mark the parts of `compose.yml` meant for additions. Keep your changes inside them; the lines outside them change with releases, and an edit there will conflict when you update.

| Block                         | For                                                     |
| ----------------------------- | ------------------------------------------------------- |
| `DOMAIN-COMPOSE-VOLUMES`      | Extra mounts on the service                             |
| `DOMAIN-COMPOSE-ENVIRONMENT`  | Extra environment this file determines                  |
| `DOMAIN-COMPOSE-SERVICES`     | Sidecars, such as a task backend or a cache             |
| `DOMAIN-COMPOSE-VOLUME-NAMES` | Top-level declarations for any named volume added above |

A named volume needs an entry in two of those: the mount in `DOMAIN-COMPOSE-VOLUMES`, and its declaration in `DOMAIN-COMPOSE-VOLUME-NAMES`. A bind mount needs only the first.

### Behind a reverse proxy

A `compose.override.yml` that puts the container on the proxy's network, and the routing a path prefix needs, are on [Reverse proxy](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/deploy/reverse-proxy/index.md). Set `MARKDOWN_VAULT_MCP_BASE_URL` to the public URL there; `MARKDOWN_VAULT_MCP_HOST` is the interface the server binds to, not the name the proxy routes.

### Building the image yourself

`compose.yml` pulls a published image rather than building one, so `docker compose up -d` never rebuilds from a stale checkout. To run your own build, build and tag it first:

```
docker build -t ghcr.io/pvliesdonk/markdown-vault-mcp:dev .
```

then point the `image:` line at that tag.

The image is Debian 13 with a Python build that uv installs under `/opt/python`, at the version CI collects coverage on (3.14). That build bundles its own SQLite, so a server that keeps state in SQLite does not depend on Debian's library.

### Health

The server serves two unauthenticated routes for an orchestrator to probe. They sit outside the MCP mount and outside auth, so they answer normally while the MCP endpoint still answers `401`.

| Route           | Question                | Answer                                                                                              |
| --------------- | ----------------------- | --------------------------------------------------------------------------------------------------- |
| `/health`       | Is the process serving? | Static `200` for as long as it does. A failure means restart it.                                    |
| `/health/ready` | Can it do its job?      | Runs every readiness check and answers `503` if any fails. A failure means take it out of rotation. |

`compose.yml` probes `/health`, so `docker compose ps` reports `healthy` once the server answers and `docker compose up --wait` returns. The image carries the same probe as its `HEALTHCHECK`, so a bare `docker run` reports health too. Compose only reports the verdict: it gates `depends_on: condition: service_healthy` on it but restarts nothing. An orchestrator that does act on liveness, such as Swarm or a Kubernetes `livenessProbe`, restarts the container, so the probe is deliberately not `/health/ready`. A restart does not fix an unreachable backing store, and a readiness verdict here would hold up every dependent service for one. Point a load balancer or a Kubernetes `readinessProbe` at `/health/ready` instead.

Readiness ships with one check, `kv_store`, which writes a short-lived key so a state volume that has silently vanished is detected. A project adds its own checks, such as whether an upstream API key is still valid, in the `health_checks` dict beside the `DOMAIN-WIRING` block in `src/markdown_vault_mcp/server.py`.

The paths follow the mount. The server strips a conventional trailing `mcp` segment from `MARKDOWN_VAULT_MCP_HTTP_PATH`, so the default `/mcp` publishes `/health` and a mount at `/markdown-vault-mcp/mcp` publishes `/markdown-vault-mcp/health`. The shipped probe assumes the default, so a `.env` that changes the mount path must move the probe with it.

Check the readiness verdict through the published port; `curl` prints the body on a `503` as well, which is where the failing check is named:

```
curl -s http://localhost:8000/health/ready
```

`MARKDOWN_VAULT_MCP_HEALTH_DETAIL` decides how much the bodies say, because anyone who can reach the port can read them. `status` returns the status alone. The default, `standard`, adds the server name and version on `/health` and a verdict per check on `/health/ready`. `full` adds the exception type and a redacted reason for each check that raised, and belongs only where the port is reachable from a trusted network.

### Logs

`docker logs` gets one JSON object per record: a container's stderr is not a terminal, so the server picks its JSON renderer with nothing configured. Each line carries `ts`, `level` and `logger`, then the event name and its fields for a request or a tool call, and Docker adds its own timestamp on `docker logs -t`. Every logger in the process renders this way, FastMCP's and uvicorn's included.

The image sets no log format, so `.env` or the compose `environment:` block decides. To read the stream in colour instead, for a person rather than a collector:

```
MARKDOWN_VAULT_MCP_LOG_FORMAT=rich
```

Records then render one `event key=value` line each. The packaged Debian and RPM installs behave the same way under `journalctl`: the systemd unit sets nothing, and `/etc/markdown-vault-mcp/env` carries the choice.

`MARKDOWN_VAULT_MCP_LOG_LEVEL` sets how much is logged; see [Configuration](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/configuration/#logging).

## Image tags

| Tag          | Contents                                                     | Updated by                                           |
| ------------ | ------------------------------------------------------------ | ---------------------------------------------------- |
| `latest`     | Newest stable release                                        | Each stable release that is newest across all series |
| `vX.Y.Z`     | That exact release (pre-releases included, as `vX.Y.Z-rc.N`) | Never (immutable)                                    |
| `vX.Y`, `vX` | Newest stable release in that series                         | Each stable release that is newest in its series     |
| `rc`         | Newest release candidate                                     | Each pre-release still ahead of `latest`             |
| `edge`       | Newest commit on `main` whose CI passed                      | Each CI run on `main` that passes                    |

Rolling tags are ordering-aware: a patch release cut from an old `release/X.Y` branch after a newer stable has shipped updates its own series tags but never `latest`. The same rule governs `rc`: a candidate only moves the tag while its version is still ahead of the newest stable, so a candidate for an already-released version never pulls `rc` behind `latest`.

The three rolling tags answer different questions. Use `latest` to run released code, `rc` to test the candidate for the next release, and `edge` to run the newest merged commit that passed CI. `edge` lags `main` by one CI run: it moves only after CI passes on a merge, and a merge whose CI fails is never published, so `edge` keeps the last green commit until a later merge passes. Note that `rc` is not cleared when its release ships: it keeps pointing at the last candidate until the next one is cut, so `latest` is the tag to follow in production. To find the commit behind an `edge` image, read its `org.opencontainers.image.revision` label:

```
docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' \
  ghcr.io/pvliesdonk/markdown-vault-mcp:edge
```

## Environment variables

| Variable                                  | Default                      | Description                                                                                                   |
| ----------------------------------------- | ---------------------------- | ------------------------------------------------------------------------------------------------------------- |
| `MARKDOWN_VAULT_MCP_BEARER_TOKEN`         | n/a                          | Enable bearer token auth                                                                                      |
| `MARKDOWN_VAULT_MCP_LOG_LEVEL`            | `INFO`                       | Log level (`DEBUG` / `INFO` / `WARNING` / `ERROR` / `CRITICAL`)                                               |
| `MARKDOWN_VAULT_MCP_LOG_FORMAT`           | unset: `json` in a container | `rich` or `json`; unset picks by whether stderr is a terminal (see [Logs](#logs))                             |
| `MARKDOWN_VAULT_MCP_INSTANCE_DESCRIPTION` | n/a                          | Routing context that distinguishes this deployment                                                            |
| `MARKDOWN_VAULT_MCP_INSTRUCTIONS_EXTRA`   | n/a                          | Deployment-specific behavioral policy added to the generated MCP instructions                                 |
| `MARKDOWN_VAULT_MCP_INSTRUCTIONS`         | (computed at startup)        | Legacy full replacement of the generated instructions (deprecated)                                            |
| `MARKDOWN_VAULT_MCP_DEBUG_PORT`           | n/a                          | Remote-debugger TCP port (see [Remote debugging](#remote-debugging); requires `--build-arg DEBUG=true` image) |
| `MARKDOWN_VAULT_MCP_DEBUG_WAIT`           | `false`                      | Block startup until IDE attaches (see [Remote debugging](#remote-debugging))                                  |

For OIDC auth variables, see [Authentication](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/deploy/authentication/index.md).

Running behind a reverse proxy on a path prefix (`https://mcp.example.com/myservice/mcp`) rather than its own hostname needs two routing rules, one of which sits outside the prefix: see [A path prefix](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/deploy/reverse-proxy/#a-path-prefix).

## Volumes

| Path            | Purpose                                                                                                             |
| --------------- | ------------------------------------------------------------------------------------------------------------------- |
| `/data/service` | For a server that keeps files of its own (bind-mount or named volume); one that stores nothing here leaves it empty |
| `/data/state`   | State files (FastMCP OIDC state, etc.)                                                                              |

## UID/GID

Set `PUID` and `PGID` in your `.env` file to match the owner of bind-mounted directories (default 1000/1000).

## Init process

The image runs [`tini`](https://github.com/krallin/tini) as PID 1, with the server as its child. `tini` reaps the zombie processes that a detached child process leaves behind, so they do not pile up over a long uptime. You do not need `init: true` in Compose or `docker run --init`; both still work, because `tini` keeps reaping when another init is PID 1. If you replace the entrypoint with `--entrypoint`, nothing reaps those processes unless your replacement does.

## Remote debugging

Production images ship without `debugpy` to keep the image lean. To attach a remote Python debugger from VS Code or PyCharm:

1. **Build with the debug extra:**

   ```
   docker build --build-arg DEBUG=true -t markdown-vault-mcp:debug .
   ```

   This installs the `[debug]` optional-dependency group, which pulls in `debugpy`. Default builds (`DEBUG=false`) skip it.

1. **Run with the debug env vars set and the port mapped:**

   ```
   docker run --rm \
     -e MARKDOWN_VAULT_MCP_DEBUG_PORT=5678 \
     -e MARKDOWN_VAULT_MCP_DEBUG_WAIT=true \
     -p 127.0.0.1:5678:5678 \
     -p 127.0.0.1:8000:8000 \
     markdown-vault-mcp:debug
   ```

   | Env var                         | Effect                                                                                                                                            |
   | ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
   | `MARKDOWN_VAULT_MCP_DEBUG_PORT` | TCP port the debugger listens on (any value parsing to `0` disables; non-numeric or out-of-range values log a WARNING and the listener stays off) |
   | `MARKDOWN_VAULT_MCP_DEBUG_WAIT` | When truthy (`1`/`true`/`yes`/`on`), block startup until the IDE attaches. Default is non-blocking.                                               |

1. **Attach from VS Code**, adding a launch config:

   ```
   {
     "name": "Attach to markdown-vault-mcp",
     "type": "debugpy",
     "request": "attach",
     "connect": { "host": "localhost", "port": 5678 }
   }
   ```

   PyCharm uses *Run → Edit Configurations → Python Debug Server* with the same host/port.

Never publish the debug port on a public network

The debug listener binds `0.0.0.0` inside the container so the IDE can reach it from the host, but **debugpy's DAP protocol is unauthenticated**: any peer that can reach the port has arbitrary code execution as the server process. Always bind the port mapping to localhost (`-p 127.0.0.1:5678:5678`) or tunnel via `kubectl port-forward` / SSH. Production images should be built with default `DEBUG=false`.

When the helper is invoked but `debugpy` isn't installed (say, someone sets `DEBUG_PORT` on a non-debug image), it logs a WARNING and continues; this is the safe failure mode.

### The vault

Set `MARKDOWN_VAULT_MCP_SOURCE_DIR` in `.env` to the vault's path on the host. This server's `compose.yml` mounts that path at `/data/vault` and tells the server inside to use `/data/vault`, so the one variable is a host path to Compose and a container path to the server. Left unset, as `.env.example` ships it, Compose mounts `./vault` beside `compose.yml`: an empty vault, enough for a first try. The files under `examples/` carry a host path; replace it with your own.

If the vault's volume is missing when the server starts, Docker gives the server an empty folder at `/data/vault`. A vault folder that holds nothing at all (no notes, and no folder such as `.obsidian/`) while the index holds notes counts as unavailable, logged as `vault_root_empty_removals_refused`. The index and the embeddings are kept, so the server picks up where it left off once the volume is back. Meanwhile it refuses writes, since one file written into the empty folder would make it look like a vault whose notes were deleted. To empty a vault on purpose, stop the server and delete its notes. `markdown-vault-mcp admin index --force` then rebuilds the index and the embeddings from the empty folder. Deleting the last notes another way leaves their embeddings stored, never shown in search, until a note is added or you run that command.

The write tools are on by default; `MARKDOWN_VAULT_MCP_READ_ONLY=true` makes a search-only server. The server keeps its own state on the `state-data` volume, so the vault mount can be read-only.

### Looking things up from the host

The image carries the `markdown-vault-mcp` command, so you can search and read the running vault with `docker exec`, as the `appuser` user. [Query a vault from the terminal](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/terminal/#inside-the-servers-docker-container) has the command and an alias.

### What `/data/state` holds

By default, this server keeps its search index (`index.db`), its embeddings and the FastEmbed model cache under `/data/state`, beside the server's own state. It writes nothing to `/data/service`. The notes live only in the vault: the index and embeddings under `/data/state` are rebuilt when lost, at the cost of a full reindex. Keep the `state-data` volume on a local disk, not a network share: the index is SQLite in WAL mode ([Index storage and SQLite](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/storage/index.md)).

### Separate search data from persistent state

For an opt-in separation, keep the existing `state-data` volume for the default file-backed KV store and FastMCP state, and put search data on a second local volume. This preserves the existing auth, session and other KV state when switching an existing deployment. The vault remains on its own mount. External KV or PostgreSQL embedding stores retain their own storage and are not reset by this recipe.

Save this as `compose.override.yml` beside `compose.yml`. If that file already exists, merge these entries into it and keep its existing settings:

```
services:
  markdown-vault-mcp:
    volumes:
      - search-data:/data/search
    environment:
      MARKDOWN_VAULT_MCP_INDEX_PATH: /data/search/index.db
      MARKDOWN_VAULT_MCP_STATE_PATH: /data/search/index.db.state.json
      MARKDOWN_VAULT_MCP_EMBEDDINGS_PATH: /data/search/embeddings/embeddings
      MARKDOWN_VAULT_MCP_FASTEMBED_CACHE_DIR: /data/search/fastembed

volumes:
  search-data:
```

The four paths hold the SQLite index, change tracker, local embeddings and FastEmbed model cache, respectively. The tracker normally defaults to `index.db.state.json` beside the index. The overlay overrides any values for these paths in `.env` or `compose.yml`; adjust it if you have customised them. It leaves `FASTMCP_HOME` at `/data/state/fastmcp` and the default `MARKDOWN_VAULT_MCP_KV_STORE_URL` at `file:///data/state`. If either was customised, keep its persistent storage mounted and backed up separately.

The normal root-started image changes ownership of root-owned directories under `/data`, including the new volume, before dropping privileges to `PUID`/`PGID`. With a Compose `user:` override, provision the new volume as writable by that user yourself; the entrypoint cannot fix its ownership.

With default file selection, Compose loads `compose.override.yml` automatically. If you select files with `COMPOSE_FILE` or `-f`, include the override in that selection on every command. Before starting, this recipe chooses a cold rebuild on an empty `search-data` volume: local vectors are generated again, and a metered embedding provider can charge for them again. The cold reset below repeats that work and cost.

Start or recreate the service, including after later changes:

```
docker compose up -d
```

The server rebuilds search data from the vault; model downloads and embedding generation can take time. The old search files remain unused in `state-data`; keep them until you have verified the new index.

Use the configured full paths above for backups. With the default SQLite embedding store, the file is `/data/search/embeddings/embeddings.sqlite3`. Stop the service before file-level copies, or use SQLite's online backup. Once the split is verified, resetting auth and session data on `state-data` leaves the active search data on `search-data` untouched.

A normal reindex is the usual way to rebuild search; the following cold reset is for testing a fresh search volume. Before resetting, use `docker compose config` to confirm the `/data/search` mount and all four paths above. The reset deletes everything on `/data/search`, so use it only with the overlay above and no other data on that volume:

```
docker compose stop
docker compose run --rm --no-deps --entrypoint sh markdown-vault-mcp -c 'find /data/search -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +'
docker compose up -d
```

The reset leaves `state-data` and the vault mounted, preserving their contents.

To reset local persistent state while keeping the active search data, first use `docker compose config` to confirm the `/data/state` mount, `FASTMCP_HOME=/data/state/fastmcp`, and the `/data/search` mount and four search paths above. Confirm the KV URL is `file:///data/state`, or that both `MARKDOWN_VAULT_MCP_KV_STORE_URL` and the legacy `MARKDOWN_VAULT_MCP_EVENT_STORE_URL` are unset, which selects that default. This deletes **all** contents of `state-data`, including local auth, session and other KV state and any unused old search files. Use it only when those contents can be lost; custom or external KV stores are not reset by this procedure:

```
docker compose stop
docker compose run --rm --no-deps --entrypoint sh markdown-vault-mcp -c 'find /data/state -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +'
docker compose up -d
```

The active index and local embeddings on `search-data` remain in place.

### Git

The image includes `git` and `git-lfs`. For a vault that commits and pushes the changes made through the server, set the variables in [Git integration](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/git-integration/#managed-mode-recommended-for-containerized-deployments). An empty vault folder plus `MARKDOWN_VAULT_MCP_GIT_REPO_URL` is cloned at the first start.

After a fetch, pull or commit, git's automatic maintenance detaches into the background, and the [init process](#init-process) reaps it once it exits. Images up to 5.1.0 have no init: there each pull left one zombie `git` process, until the container could start no more processes. If you run 5.1.0 or earlier with git sync on, add `init: true` to the service in `compose.yml`, or `--init` to `docker run`.
