# Git Integration

Use this guide to choose and configure the right git mode for your deployment.

## Modes

`MARKDOWN_VAULT_MCP_VERSION_CONTROL` names what keeps the vault's history. With `git`, the default, the mode follows from the other settings and from where the vault folder is:

1. **Managed** (`GIT_REPO_URL` + `GIT_TOKEN`) The server owns clone, periodic pull, commit, and deferred push.
1. **Unmanaged / commit-only** (no `GIT_REPO_URL`, existing git repo) The server commits writes (one commit per tool call), but never pulls or pushes.
1. **No-git** (no `GIT_REPO_URL`, folder in no git repository) The vault is treated as a plain directory with no git operations.

With `none`, the server keeps no history and runs no git command, wherever the folder is: see [Turning version control off](#turning-version-control-off).

## Runtime Git version

For a Git-backed vault, startup logs `git_runtime_version` at INFO with the output of `git --version`. This identifies the Git executable on the server's `PATH`, not Git on your MCP client's computer. Include that value when reporting a Git problem. A container uses Git inside the container, so do not substitute the host's version.

The diagnostic does not enforce a minimum version or certify compatibility. A failed version probe is logged at DEBUG and does not block startup. A plain-directory vault does not emit this diagnostic.

One operation does have a minimum: a pull that finds new commits on both sides needs Git 2.38 or later (see [When both sides have new commits](#when-both-sides-have-new-commits)). With an older Git, that pull fails with a message naming the version and nothing moves. Commits, pushes and fast-forward pulls are not affected.

## Filenames from outside the server

Notes created through Git or directly on disk can carry carriage returns (`CR`) or carriage-return/newline pairs (`CRLF`) in their filenames. History, rename tracking, revision reads and conflict recovery preserve those characters, along with newlines, tabs and supported non-ASCII names. Ignored filenames retain the same spelling when Git decides which paths to stage.

## What a commit covers

In both git modes, the commit boundary is the MCP tool call, not the file. A call that wrote one file commits under that file's path (`write: notes/one.md`), so an ordinary vault's log reads as it always did. A call that touched many primary files, such as `okf_convert_links` or a `replace_text` that changed several notes, produces one commit with the subject `<tool>: N files`, where a per-file boundary produced one commit per file ([#1264](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1264)). With OKF index or log upkeep enabled, a single-note `write`, `edit`, `append` or `delete` keeps that note's path in the subject. Its automatic index and log updates remain in the same commit; they do not replace the note's subject with a file count. Direct writes to `index.md` or `log.md` still name their own path. A single-note rename names both paths: `rename: notes/old.md -> notes/new.md`, even when `update_links=True` rewrites backlinks or OKF refreshes index listings. Those derived writes stay in the same commit. A folder move names its source and destination relative to the Git working tree root, or as an absolute path if a root lies outside it: `move_folder: drafts -> archive/2026`. Moved files, backlink rewrites, and OKF updates share that commit. Folder names with control characters, boundary whitespace, quotes, backslashes or the arrow delimiter are quoted and escaped to keep the subject identifiable on one line.

No setting changes this. In managed mode, the deferred push sends whatever commits accumulated during the idle delay, however many calls produced them.

A commit holds what the call wrote, even when a later call has already moved, renamed or deleted the file by the time the commit is made. An edit another program makes to the same file in that interval stays an uncommitted change. The repository's commit hooks run on each of these commits, and its signing configuration applies; a hook that rejects a commit leaves the write on disk, uncommitted, with the failure in the log.

The server does not commit into another program's unfinished Git operation. While a rebase or a merge is in progress in the working tree, or `HEAD` is detached, each write still lands on disk, and the log records `git_operation_failed` or `git_batch_failed` with the reason. Finish or abort the operation, or check out a branch, and later writes commit again; commit the files written meanwhile yourself.

## Uncommitted files at startup

Startup inspects the repository's working tree and staging area in both git modes, even with periodic pulls disabled. If it finds changes, it logs `git_worktree_dirty`. `sync_health()` reports the reason `unrecorded_changes`, which also appears in the `remote` diagnostic on write-tool results and in `stats`. Ignored files do not trigger this warning; files Git reports as `untracked` do. Changes inside submodules and plain repositories nested in the vault do not, because the server never writes into them.

The server cannot tell whether a crash or an operator left those changes. It does not automatically commit or discard them. Inspect `git status` in the repository, preserve the files you need, and commit or resolve the changes yourself. If the vault is a subdirectory, the check covers its whole repository, since git sync acts on that repository.

The health result caches the startup observation. The server checks outstanding startup changes after its commits and during sync, and only a clean tree clears the warning. A successful push or pull alone does not. An external repair shows at the next such check or at restart, with `git_worktree_clean` in the log. After that, ordinary pending writes do not open another startup warning.

A failed inspection keeps any existing warning and is retried at the first commit or sync a minute later. The server logs `git_worktree_check_failed` for the first failure only.

## Getting an overwritten note back

On a git-backed vault, a `write` that replaces an existing note returns `previous_revision`: the commit holding the content it replaced. Pass that SHA to `read` as `revision=` and the replaced content comes back, ready to write again:

```
read(path)                                         → the pre-write etag
write(path, content=..., if_match=<pre-write etag>)  → previous_revision: 9f2c1ab
read(path, revision="9f2c1ab")                       → the replaced content
read(path)                                         → the current etag
write(path, content=<replaced content>, if_match=<current etag>)
```

Overwrite protection is enabled by default. Each replacement uses the etag from a current read of its target; a historical read supplies the old content, not an etag for replacing the current file.

A `revision` from `get_history` works the same way, which is also how a note deleted since is recovered: read it at a revision that still has it. Pass the name the note has today; a rename since that revision is followed.

Two limits. `previous_revision` is absent when no commit provably holds the replaced content: a newly created note, or two writes in quick succession where the first never reached a commit. Content that never reached a commit is not recoverable from git at all. Separately, `read` resolves the note, not the path: pass the name the note has today, and a rename since that revision is followed, with `historical_path` reporting the name it carried. Where git's records do not connect the revision to today's note, `read` fails rather than returning content, because the next thing a caller does with the result is write it back. It fails when:

- a different note has since taken over the name;
- the note was deleted and a new one created at the same path;
- a rename also rewrote the note so heavily that git records an unrelated add;
- the note on disk was never committed, so git has nothing recording its identity;
- the revision is not an ancestor of the current history, such as a SHA from a branch that history has since moved off;
- the note lived outside the vault at that revision, having been renamed in from elsewhere in the repository;
- the path held a symbolic link or something other than a file at that revision;
- git stores the note in LFS at that revision, where the repository holds a pointer rather than the note's text.

A whole-note read at a revision keeps the same size limit as any read; read such a note by `section`. A note that has since been deleted is still readable at a revision that has it, which is how a deleted note is recovered.

## Managed Mode (Recommended For Containerized Deployments)

Use managed mode when the server should fully own git synchronization.

The examples on this page give `MARKDOWN_VAULT_MCP_SOURCE_DIR` as the server sees it. With the shipped `compose.yml`, set it to the vault's path on the host instead; [Docker](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/deploy/docker/#the-vault) explains why.

```
MARKDOWN_VAULT_MCP_SOURCE_DIR=/data/vault
MARKDOWN_VAULT_MCP_READ_ONLY=false
MARKDOWN_VAULT_MCP_GIT_REPO_URL=https://github.com/your-org/your-vault.git
MARKDOWN_VAULT_MCP_GIT_USERNAME=x-access-token
MARKDOWN_VAULT_MCP_GIT_TOKEN=github_pat_xxx
MARKDOWN_VAULT_MCP_GIT_PULL_INTERVAL_S=600
MARKDOWN_VAULT_MCP_GIT_PUSH_DELAY_S=30
```

Behavior:

- If `SOURCE_DIR` is empty at startup, the server clones `GIT_REPO_URL` into it.
- `GIT_REPO_URL` may name a repository that is still empty. The server clones it and starts with an empty vault, and the first write creates the remote's first commit when it is pushed. If another clone publishes that first commit instead, on the same branch, the next pull brings it in. A repository you made yourself with `git init` and `git remote add`, against a remote that is still empty, is not recognised as having a remote: `sync_now` reports `no_remote` for the pull and for the push until you have pushed its branch to the remote by hand.
- If `SOURCE_DIR` is already a git repo, the server verifies `origin` matches `GIT_REPO_URL`.
- Each write tool call is committed (see [What a commit covers](#what-a-commit-covers)); the accumulated commits are pushed after the configured idle delay.

### What the remote must permit

`GIT_USERNAME` and `GIT_TOKEN` decide who the server authenticates *as*. They say nothing about what that identity is allowed to do, and a token that authenticates perfectly can still be refused at push time. Both conditions below are ordinary first-run states rather than mistakes, and neither is visible from the credentials.

**The token needs push access to the branch the vault tracks.** A read-only token clones and pulls without complaint, so a vault can run for hours, committing locally, before anything reveals that nothing is replicating.

**A branch that requires linear history refuses the server's pushes.** When the server and another writer both commit before a pull, the server joins the two with a merge commit (see [When both sides have new commits](#when-both-sides-have-new-commits)). A remote that forbids merge commits on the branch rejects the push that carries one. Remove that requirement from the branch the vault tracks.

**A protected default branch refuses the push.** GitLab protected branches, GitHub branch protection, and GitHub rulesets all reject a push that does not meet their conditions, whatever the token's own scopes say. Either grant the token's identity permission to push to that branch, or point the vault at a branch it may write:

- GitLab: Settings → Repository → Protected branches, or use a token whose role is listed under **Allowed to push and merge**.
- GitHub: Settings → Branches (or Rules → Rulesets); a bypass entry for the app or account behind the token.

The symptom is the same either way: writes succeed, `read` serves them back, and the commits accumulate in the clone without reaching the remote. See [When the clone stops reaching its remote](#when-the-clone-stops-reaching-its-remote) for what that looks like, and [Manual sync](#manual-sync-sync_now-tool) for the one call that returns the remote's actual refusal message.

- Periodic pull fast-forwards when only the remote has new commits, and merges when both sides do (see [When both sides have new commits](#when-both-sides-have-new-commits)).
- After every periodic tick, the index is brought up to the current HEAD when the two differ. A reindex that failed after an earlier pull is retried on the next tick, and a commit that reached the clone some other way is picked up too.

Two mechanisms sit alongside the periodic loop, both described below: a push webhook that pulls the moment someone pushes, and the `sync_now` tool for pulling or pushing on demand from inside a conversation. A deployment has one or the other: where a webhook can deliver, the server does not offer the tool.

## Push-Triggered Pull: Webhooks

The periodic loop leaves reads up to `GIT_PULL_INTERVAL_S` seconds behind the remote (default 600). In a multi-author vault, where a teammate or another instance commits from elsewhere, that window is what a webhook closes: the host delivers a push event, the server pulls and reindexes straight away, and staleness drops to delivery latency, a couple of seconds in practice.

GitHub and GitLab each get their own endpoint, mounted only when that host's credentials are set. Both endpoints run the same pull-and-reindex path and differ only in how a delivery proves it came from the host. Under stdio no HTTP server exists, so nothing is mounted and the settings have no effect.

### GitHub

Generate a secret and set it:

```
MARKDOWN_VAULT_MCP_GITHUB_WEBHOOK_SECRET=$(openssl rand -hex 32)
```

Setting the secret mounts `POST /github-webhook`. In the GitHub repository, add a webhook pointing at `https://<your-host>/github-webhook` with content type `application/json`, the same secret, and the `push` event selected.

Every delivery's `X-Hub-Signature-256` header is verified: HMAC-SHA256 over the raw body, compared in constant time.

### GitLab

GitLab authenticates webhooks two ways, and the version decides which one is available.

**Signing token, GitLab 19.0 and later.** The stronger form, and the one to prefer. GitLab generates this one; you do not invent it. In the webhook form select **Generate signing token**, then copy the value it shows, which starts with `whsec_` and is displayed only once:

```
MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SIGNING_TOKEN=whsec_...
```

GitLab signs each delivery with HMAC-SHA256 over the webhook id, the timestamp and the raw body, following the Standard Webhooks specification. The server checks the signature and rejects any delivery whose timestamp is more than five minutes from the current time, so a captured delivery cannot be replayed later.

A self-chosen string authenticates nothing here: the part after `whsec_` is the base64-encoded key GitLab signs with, so the server decodes it before checking a signature. A value that is not base64 is refused at startup, and one without the prefix logs a warning.

**Secret token, any version.** The original form, and the only one below 19.0. This one you do choose, and enter in the webhook form's **Secret token** field:

```
MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SECRET_TOKEN=$(openssl rand -hex 32)
```

GitLab sends this value in clear text in the `X-Gitlab-Token` header. It proves nothing about the body and never expires, so GitLab no longer recommends it for new webhooks. Reach for it when the GitLab version predates the signing token; the server logs a warning at startup when it is the only credential set.

Either setting mounts `POST /gitlab-webhook`. In the GitLab project, go to **Settings > Webhooks**, select **Add new webhook**, point the URL at `https://<your-host>/gitlab-webhook`, fill in the matching token field, and select the **Push events** trigger.

Setting both accepts either form, which is what makes a migration possible: add the signing token here, switch the webhook over in GitLab, then drop the secret token once deliveries are landing.

GitLab has no handshake event. Its **Test** button sends a real `Push Hook`, so a test delivery pulls exactly as a push does.

### What both endpoints do

- An invalid or missing credential returns 401 and no git operation runs.
- A push event is answered with 202 straight away, before any work. The hosts stop waiting after 10 seconds, and a large reindex can take longer. The 202 says that the push arrived, not that the vault has it. How the pull went is in the log.
- The server then pulls, and reindexes when HEAD differs from the revision the index last reflected. A push to a branch the vault does not track leaves HEAD where it was, so it costs a fetch and nothing more. A reindex that an earlier delivery or pull failed to complete is retried here rather than lost.
- After the pull, a push that a write left pending is retried, as it is after every periodic pull. A push the remote rejected because it was behind goes out once the delivery's pull has merged the remote's commits. A push the remote refuses again shows in the log and in [remote health](#when-the-clone-stops-reaching-its-remote).
- `ping`, GitHub's handshake delivery, answers `pong`; every other event returns 200 and does nothing.
- A pull that fails shows in the server log, not in the host's list of deliveries: see [When a pull fails](#when-a-pull-fails). Divergent history is not a failure: it is merged as described under [`sync_now`](#manual-sync-sync_now-tool) below.
- A delivery to a server that has no vault returns 503 and pulls nothing. That is a server still starting, one whose vault folder does not exist, or one waiting for another process to release the index. For the last two, the server logs the reason once, as an error at startup (`vault_directory_missing` or `vault_unavailable`).
- A delivery to a server with no managed remote is accepted like any other, and there is nothing to pull. Each one logs a warning naming the problem, and the server logs a warning once at startup.
- A delivery arriving while the initial index build is still running is handled, not dropped. The pull is a pure git operation and runs regardless of index state; only the reindex waits. The boot reconciliation pass that follows the build picks the pulled changes up when `MARKDOWN_VAULT_MCP_BOOT_REINDEX` is left at its default. With it off, the next periodic tick or delivery after the build reindexes them.

Managed mode only

Set these only where the server owns the remote. Outside managed mode the endpoint is inert: it verifies signatures and answers 202, but there is no remote to pull from, so every delivery is a no-op. The server says so at startup and on each delivery, because a webhook that is quietly doing nothing looks the same as one that is working.

This is a no-op rather than a failure as of 4.1. Before that the pull path ignored the sync switch unmanaged mode turns off and ran `git fetch origin` anyway: a checkout with no reachable `origin` failed that fetch and answered 503 on every push, and against a vault that was not a git repository at all the pull raised out of the handler.

### When a pull fails

The host has its answer before the pull starts, so its list of deliveries, and a test delivery, show a success also when the pull then fails. Look for the outcome in two places:

- The server log. A pull that worked logs `webhook_push_processed`. One that failed logs the warning `webhook_force_pull_not_applied` with a `reason`, or the error `webhook_force_pull_raised`.
- The `stats` tool and write results, which report a pull that could not bring in the remote's commits. A pull that could not reach the remote, or whose token the remote refused, shows only in the log. See [When the clone stops reaching its remote](#when-the-clone-stops-reaching-its-remote).

The next pull tries again, whatever starts it. Some causes last until you act: a remote that cannot be reached, a token the remote refuses, uncommitted edits where the pull would write, or histories the server cannot combine ([When the pull changes nothing](#when-the-pull-changes-nothing)). Two versions of the same file are not among them: the pull [keeps both](#when-both-sides-changed-the-same-file) and succeeds.

### After a failed delivery

A delivery fails when the server cannot be reached, or when it answers 401 (a wrong or missing credential) or 503 (no vault). The hosts do not send it again on their own. Nor do they after a pull that failed, or one that a restart of the server cut short. The vault catches up at the first of these:

- the next periodic pull, within `GIT_PULL_INTERVAL_S`, or the pull at the next server start. With `GIT_PULL_INTERVAL_S=0` neither happens;
- the next push, whose delivery pulls everything the vault is missing;
- a delivery you send again by hand. On GitHub, open **Recent Deliveries** in the settings of the webhook, select the delivery and click **Redeliver**. On GitLab, edit the webhook, select **View details** under **Recent events**, then **Resend Request**.

GitLab.com also stops sending to a webhook whose deliveries keep failing. A pull that fails does not count towards that. After four failed deliveries in a row it pauses the webhook, first for a minute and then for up to a day; pushes made during a pause are not delivered. After 40 failures it switches the webhook off until you click **Test** and the server accepts the delivery. GitLab Self-Managed does this only where an administrator turned it on.

### What to keep on beside a webhook

Keep `GIT_PULL_INTERVAL_S` enabled. The webhook narrows the staleness window; the loop is what catches the deliveries the webhook loses. With the loop off, a push the remote rejected as behind goes through only once a delivery has pulled the remote's commits in.

No `sync_now` tool where a webhook delivers

A server that mounts a webhook endpoint does not offer `sync_now`. The vault already follows its remote there, and a model that is offered the tool calls it anyway ([#2506](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2506)). The startup log says so once:

```
INFO markdown_vault_mcp._server_wiring: sync_tool_not_offered tools=sync_now reason=webhook_delivers
```

Naming `sync_now` in `MARKDOWN_VAULT_MCP_TOOLS_ALLOW` does not bring it back. To have the tool, unset the webhook credentials. Under `--transport stdio` no endpoint mounts, so the tool stays.

The server still pushes without the tool: after a write, at a clean shutdown, and after every periodic pull and every webhook delivery when a push is left pending. A push the remote rejected as behind is therefore retried by the delivery that merges the remote's commits, also with `GIT_PULL_INTERVAL_S=0`. Write responses and `stats` report the vault as not reaching its remote until that push goes through ([Remote health](#when-the-clone-stops-reaching-its-remote)).

The file watcher steps aside

A webhook credential on an HTTP or SSE transport disables the filesystem watcher, the same way `GIT_PULL_INTERVAL_S > 0` does. Git rewrites the working tree during a checkout, and a watcher firing mid-checkout would scan a partial tree. Reindexing stays driven by the webhook and the periodic loop. See [Change detection](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/configuration/#change-detection).

The endpoints exist only on those transports. Under `--transport stdio` the credential mounts no route, so the watcher stays on and the server logs a `webhook_transport_inert` warning at startup: nothing can deliver to that deployment, and the watcher is what keeps external edits visible.

The variables themselves are listed under [Change detection](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/configuration/#change-detection) in the configuration reference.

## Manual sync: `sync_now` tool

The periodic loops are time-based: pull every `MARKDOWN_VAULT_MCP_GIT_PULL_INTERVAL_S` seconds (default 600), push `MARKDOWN_VAULT_MCP_GIT_PUSH_DELAY_S` seconds after the last write (default 30). For workflows where the LLM needs to confirm "your changes are now on the remote" before telling the user to check another device, or wants to pull in remote edits *right now* before continuing the conversation, call `sync_now` directly. The server offers the tool on a managed vault that no webhook delivers to ([when it is hidden](#when-the-tool-is-offered)); with only the periodic pull, it stays:

```
sync_now(direction="both")
```

Use `direction="pull"` or `direction="push"` to skip a leg. In `direction="both"` mode the push leg only runs when the pull leg succeeded; otherwise `push` stays `null` and the LLM should inspect `pull.outcome` (and `pull.conflict_files`) before retrying.

The result's `revision` is the vault's revision after the call, in the form `get_history` returns and `read(revision=...)` takes.

The `pull` part of the result always says what the pull did, in `outcome`:

| `pull.outcome`                  | What happened                                                                                                                                                                                                     |
| ------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `up_to_date`                    | Nothing to bring in.                                                                                                                                                                                              |
| `advanced`                      | The remote's revisions were brought in; this copy had none of its own.                                                                                                                                            |
| `merged`                        | Both sides had new revisions, and they were combined without conflict.                                                                                                                                            |
| `conflicts_kept`                | Both sides changed the same files. The remote's version stands, and `conflict_files` lists the local versions kept beside it.                                                                                     |
| `blocked_by_unrecorded_changes` | This copy had no revisions of its own, and a file with changes that are not recorded yet is where the remote's revisions would go. Nothing moved. Record that file's changes or remove the file, then sync again. |
| `not_combined`                  | The two sides could not be combined. Nothing moved.                                                                                                                                                               |
| `unrelated_history`             | The remote's history shares nothing with this vault's. Nothing moved.                                                                                                                                             |
| `remote_unreachable`            | The remote could not be reached. Nothing moved.                                                                                                                                                                   |
| `no_remote`                     | The remote has no line of history for this vault to pull from.                                                                                                                                                    |
| `no_history`, `pull_disabled`   | This vault receives nothing: it keeps no history, or pulling is off.                                                                                                                                              |
| `would_advance`, `would_merge`  | Dry run only: what a real pull would start as.                                                                                                                                                                    |

Beside it are `applied`, `revisions_received`, and `revision_before` and `revision_after`, the vault's revision on either side of the pull. A dry run adds `would_change`.

The `push` part says what the push did, in `outcome` too:

| `push.outcome`       | What happened                                                                                                                  |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `published`          | The remote took this vault's revisions.                                                                                        |
| `nothing_to_publish` | The remote already had every revision.                                                                                         |
| `remote_has_newer`   | The remote holds revisions this vault has not received. Nothing was published; a sync in both directions brings them in first. |
| `failed`             | The remote did not accept the push. Nothing was published.                                                                     |
| `no_remote`          | The remote has no line of history for this vault to publish to.                                                                |
| `no_history`         | This vault keeps no history, so it has nothing to publish.                                                                     |
| `not_previewable`    | Dry run only: a push cannot be previewed.                                                                                      |

Beside it are `applied`, `revisions_published`, and `remote_revision_before` and `remote_revision_after`, the remote's revision on either side of the push. When the push was not applied, `hint` says what the caller can do next. The server writes that sentence: it names no branch and no address, and it never quotes the remote.

**The server log is where you see why a push was refused.** Where the tool is offered, have a connected client call `sync_now(direction="push")` for a real push; where a webhook delivers, the push after the next write logs the same words at `WARNING` ([Remote health](#when-the-clone-stops-reaching-its-remote)). When the call answers `outcome="failed"`, the remote's own words are on the `git_push_failed` line it logged:

```
ERROR markdown_vault_mcp.git.strategy: git_push_failed strategy=force_push error=remote: GitLab: You are not allowed to push code to protected branches on this project. ...
```

That is the fastest route from "the vault is not replicating" to the sentence that names the cause, and it is worth reaching for before inspecting the container or reproducing the push by hand.

Do not substitute `git push --dry-run` for it. A dry-run push negotiates with the remote but never runs its pre-receive hooks, which is where a protected branch does its rejecting, so it reports success against a remote that would refuse the real push. This is also why a `dry_run=true` `sync_now` returns `applied=false` with `outcome="not_previewable"` on the push leg rather than a prediction: there is no honest local answer to give.

`dry_run=true` previews what a pull *would* do (useful for "is there anything new on origin?") without risking an in-conversation conflict. The preview classifies the clone against the remote before predicting. A history that has moved on both locally and on the remote reports `outcome="would_merge"`, which is the signal that the real pull would merge. That merge may keep local versions of conflicting files beside the remote's, or fail outright: a dry run does not attempt it, so it reports `would_merge` for an unrelated remote history too. A clone with nothing to pull (up to date, or carrying only unpushed local commits) reports `would_change=false`. The push leg has no safe local "would this be accepted" probe, so a dry-run push always returns `applied=false` with `outcome="not_previewable"`.

### When both sides have new commits

If the clone and the remote have both gained commits since the last pull, the server merges them. It works the merge out without touching the files it serves:

- The pull records one merge commit with both sides as its parents. `pull.revisions_received` counts the commits that came from the remote.
- Local commits keep their identifiers. A revision you got earlier from `get_history`, or from a write that replaced a note, still reads back. History is no longer a single line.
- Nothing changes in the vault folder until the merge is recorded. One step then updates the files, the same step a fast-forward pull uses, so conflict markers and half-applied commits never appear there. Files that are not part of the merge are left alone.
- No commit hooks run for this pull: the merge commit is made without `pre-commit`, `commit-msg` or `pre-merge-commit`. The server never rebases, so `pre-rebase` and the hooks of a rebase's commits do not run either. `post-merge` still runs, as it does on a fast-forward pull. The merge commit is signed when `commit.gpgsign` is set.

When the two sides do not conflict, the pull reports `pull.outcome="merged"`.

### When both sides changed the same file

A file that both sides changed in ways Git cannot combine is a conflict. The same merge commit settles it, following the Syncthing-style flow of [#232](https://github.com/pvliesdonk/markdown-vault-mcp/issues/232):

- The pull succeeds: `pull.applied=true` and `pull.outcome="conflicts_kept"`.
- The remote's version stands at the file's path.
- The local version is kept beside it as `<name>.conflict-mcp-<timestamp><extension>`, and `pull.conflict_files` lists those files by their vault-relative paths. Each pull makes one such file per conflicting path, holding the local version as it was when the pull ran, however many local commits changed it.
- For a Markdown note, both files get two frontmatter keys: `x-markdown-vault-mcp-conflict-with` names the other file of the pair, and `x-markdown-vault-mcp-conflict-date` holds the time of the pull. A version whose frontmatter cannot be read, such as one with a YAML error, is kept exactly as it was, without the keys, and the server logs `git_conflict_note_left_unmarked`. The other version still gets them if its own frontmatter can be read.
- Any other file is kept byte for byte, with nothing added to either copy. That covers images and other attachments, and a Markdown note that is not valid UTF-8.
- If a file already has the name the kept copy would get, the kept copy gets `-2` after the timestamp, then `-3`, and nothing is overwritten.

A conflict where one side deleted the file follows the remote too:

- The remote deleted a file that was changed locally: the file is gone, and the local version is kept under the `.conflict-mcp-` name.
- The file was deleted locally and the remote changed it: the file is back as the remote has it, and no copy is kept. The pull reports `pull.outcome="merged"` when this was its only conflict.

The LLM (or a downstream agent) is expected to read each listed file, reconcile the local content against the remote, and `delete` the kept copy once merged.

### When the pull changes nothing

The server refuses the pull, changing nothing, in five situations:

- A file the merge would change has uncommitted edits. Commit or discard them and pull again.
- A file that Git neither tracks nor ignores sits where the pull would write a file. Move it, or commit it, and pull again.
- Another program's rebase or merge is unfinished in the working tree. Finish or abort it.
- `HEAD` is detached. Check out a branch.
- A conflict is not two versions of one file. Renames cause most of these, when both sides renamed the same file or one side renamed a file the other deleted. A file meeting a directory of the same name is another, and so is a file on one side meeting a symbolic link on the other. Resolve it in another clone of the repository by merging the two branches by hand and pushing the result. The next pull then succeeds.

Each refusal reports `pull.outcome="not_combined"`, and the log names the cause. The first two have a word of their own, `pull.outcome="blocked_by_unrecorded_changes"`, when the vault had no commits of its own to merge and the pull only had to move it forward to the remote's. When both sides have new commits they report `not_combined` like the rest.

A remote whose history shares nothing with the vault's is refused too, as `pull.outcome="unrelated_history"`. This happens when the remote was replaced by a repository started from scratch. The server does not merge the two: point the vault at the right remote, or start it from a fresh clone.

A local file that Git ignores does not stop a pull. Where it has the same name as a tracked file the pull brings in, the pull replaces it with the remote's file, as Git does.

The unfinished operation and the detached `HEAD` refuse every pull that would move the vault, including one that only has to fast-forward. A pull with nothing to bring in still succeeds there. A server that runs on a detached checkout, such as a clone checked out at a tag or a commit, no longer follows its remote: every periodic pull and webhook delivery is refused once the remote moves, and write responses carry the git health warning until a branch is checked out.

Writes landing during a pull

A write whose deferred git commit has not yet run when a pull starts is never lost. Before every real (non-dry-run) pull (periodic or `sync_now`), the server pauses new writes and drains the deferred-commit queue (a `dry_run` preview only fetches and never quiesces), so in the normal case the just-written file is committed first and the merge runs on a clean tree ([#571](https://github.com/pvliesdonk/markdown-vault-mcp/issues/571)). If that write and the remote touched the same file, the pull keeps both versions instead of failing. The drain is best-effort and time-bounded: if it cannot finish in time, the pull logs a warning and proceeds anyway; the write is still safely on disk and is committed on the next opportunity, at worst reverting to the pre-#571 behavior (a non-fast-forward push that the next reconcile resolves).

The full enumeration of `pull.outcome` and `push.outcome` values lives in the [`sync_now` tool reference](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/tools/git/#sync_now).

### When the tool is offered

`sync_now` is offered where a caller is how the vault syncs, and nowhere else:

| Deployment                                                               | `sync_now`                        | Startup log                                          |
| ------------------------------------------------------------------------ | --------------------------------- | ---------------------------------------------------- |
| No managed remote (`MARKDOWN_VAULT_MCP_GIT_REPO_URL` unset)              | not offered                       | `sync_tool_not_offered ... reason=no_managed_remote` |
| Managed remote, and a webhook credential on an HTTP or SSE transport     | not offered                       | `sync_tool_not_offered ... reason=webhook_delivers`  |
| Managed remote, webhook credential under `--transport stdio`             | offered                           | `webhook_transport_inert`                            |
| Managed remote, no webhook credential, with or without the periodic pull | offered                           |                                                      |
| Any of the offered rows with `MARKDOWN_VAULT_MCP_READ_ONLY=true`         | hidden with the other write tools |                                                      |

Where the tool is not offered, `MARKDOWN_VAULT_MCP_TOOLS_ALLOW` cannot bring it back: an allow-list that names it offers the other names only, and a call to it is answered as a call to any unknown tool is. Through 8.x a webhook vault offered the tool, as `git_sync`; a prompt or script that calls it there has to stop.

The tool was called `git_sync` through 8.x

`MARKDOWN_VAULT_MCP_TOOLS_ALLOW` and `MARKDOWN_VAULT_MCP_TOOLS_DENY` match tool names, and a name that matches no tool only logs a `tool_denylist_unmatched` or `tool_allowlist_unmatched` warning at startup. Change `git_sync` to `sync_now` in both: a deny-list that still names `git_sync` no longer hides the tool, and an allow-list that still names it no longer offers it. The result's `head_sha` is now `revision`, and `branch` is gone; the [migration notes](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/api/git/#the-sync-tool) list every name.

## Recurring conflicts on append-heavy notes

If several writers keep appending to the same note, first agree whether its entries can appear in any order. Prefer separate notes or coordinate writers when order matters. Do the same if existing entries are edited or metadata changes alongside the text. Keep the normal conflict handling for those files.

For an append-only note, Git's built-in `union` merge driver is an opt-in alternative. It combines lines from both sides instead of leaving conflict markers. It does not understand Markdown structure or YAML frontmatter, and it can silently retain competing edits. A successful sync does not establish that the combined note is correct. Git warns that added lines may appear in an arbitrary order; review the result. See [Git's merge-driver documentation](https://git-scm.com/docs/gitattributes#_built_in_merge_drivers).

To try this for one agreed note, add a matching entry to the vault repository's `.gitattributes`, using the path relative to that file. With `.gitattributes` at the repository root:

```
journal/append-only.md merge=union
```

Commit and share that file through your normal Git workflow before concurrent edits. Do not apply `merge=union` to all Markdown files: the attribute covers the whole file, including frontmatter, not just its appended section. Test it on disposable copies with the same clients and Git settings before adopting it for a shared vault. The server does not add this attribute for you.

### Where merge drivers apply

In managed mode, a pull that finds new commits on both sides merges them with Git's own merge machinery, and Git applies the repository's merge attributes as it does in any other merge. It reads them from the `.gitattributes` in the vault folder as it is on disk, not from the incoming commits. An attribute that arrives in a pull does not apply to that pull. If the same pull also brings a conflicting change to the file the attribute names, both versions are kept as for any conflict. The attribute applies from the next pull on. A conflict that Git resolves there never reaches the server's conflict handling.

If Git still reports conflicting files, the server does not call merge drivers again. It keeps the local versions beside the remote's ([Manual sync](#manual-sync-sync_now-tool) has the details). An attribute does not repair copies that were already kept.

In commit-only mode the server never pulls; the client that performs the merge decides whether the attribute is used. Check every writer: a Git client implemented without native Git need not support `.gitattributes`. Custom merge drivers also need their command configured on each participating host; committing the attribute alone does not install a driver. The built-in `union` driver needs no custom command.

## When the clone stops reaching its remote

A clone can end up unable to send its commits: another writer pushed first and the rejection stands, or the histories diverged in a way the server could not merge. Writes keep working (the commit lands, `read` serves it back), but nothing reaches the remote.

Three things make that visible.

**Every write tool says so.** While the clone is not reaching its remote, each write result carries a `remote` object with `state`, `reason`, `since`, and a `detail` sentence for the caller to act on. It appears once a push has failed or been rejected, or once a pull could not merge a divergence:

```
{"state": "unsynced", "reason": "remote_has_newer",
 "since": "2026-09-04T07:12:33+00:00",
 "detail": "This vault is not reaching its remote copy (remote_has_newer). ..."}
```

`reason` names what opened the condition, in words that name no engine. The log line for the same condition keeps the word an operator already searches for:

| `reason` in a result            | What happened                                                                                                  | `reason=` in the log         |
| ------------------------------- | -------------------------------------------------------------------------------------------------------------- | ---------------------------- |
| `failed`                        | A push did not reach the remote.                                                                               | `push_failed`                |
| `remote_has_newer`              | The remote holds changes this copy has not received, so it rejected the push.                                  | `non_fast_forward`           |
| `blocked_by_unrecorded_changes` | A pull had only the remote's revisions to bring in, and a file with unrecorded changes is where they would go. | `conflict_resolution_failed` |
| `not_combined`                  | A pull could not combine the two histories.                                                                    | `conflict_resolution_failed` |
| `unrelated_history`             | The remote's history shares nothing with this copy's.                                                          | `conflict_resolution_failed` |
| `unrecorded_changes`            | The vault's folder holds changes the server did not record.                                                    | `uncommitted_changes`        |

The key is absent, not null, when there is nothing to report: no git, no remote, or a clone that is reaching it. It reports the sync state known when the response was built, never the fate of that particular write: the commit runs off the request thread and the push is deferred, so the first write after a break can still answer clean and the next one warns. `sync_now` carries no such key, because it reports the sync outcome directly. This is the signal for a client whose only route to the repository is this server: it says the content is recorded in this copy only, so the client can keep its own copy instead of treating the note as saved.

**`stats` says so without a write.** The read-only `stats` tool and the `stats://vault` resource carry the same `remote` object, so a monitor or a client can check for a problem without changing the vault. Reading it starts no sync of its own: it returns what the server last observed. That sets three limits for `remote`:

- An absent `remote` is not an all-clear. It means the server knows of no problem it tracks, not that the other copies hold this vault's changes. The server learns of a problem only when it tries to send or receive changes, so nothing is known before the first such attempt.
- What the server observed resets when it restarts, because it is held in memory. Changes left unrecorded are checked again at startup. A problem sending changes shows again only once a new attempt runs into it, typically the next write or, where the tool is offered, a `sync_now` call.
- A failure to receive changes is reported only when the server cannot bring in or integrate what the other copy holds (`blocked_by_unrecorded_changes`, `not_combined` or `unrelated_history`). A copy that cannot be reached to receive from (a pull that ends in `remote_unreachable`) opens no `remote` object. `last_synchronized` shows it.

**`stats` dates the last synchronization.** Where the server pulls and pushes, `stats` and `stats://vault` also carry `last_synchronized`. It is the UTC time at which this copy was last known to hold all the changes on the remote.

```
{"last_synchronized": "2026-12-31T07:12:33+00:00"}
```

- A pull moves it, also when there was nothing new, and so does a push the remote accepted. While the remote cannot be reached, or refuses the token, it stands still. The server log says which of the two it is (`git_fetch_failed`).
- With a pull interval set, a time much older than that interval means that pulls are failing. A vault that pulls only on a webhook shows an old time whenever nobody else pushes, so an old time is not a fault by itself.
- Commits of this copy that cannot be pushed do not hold it back. The `remote` object reports those.
- It is `null` until the first pull or push after a start, and absent in commit-only and no-git mode, where the server does not synchronize.

**The log records the transition, not the cycle.** Entering that state logs once at `ERROR`:

```
ERROR markdown_vault_mcp.git.health: git_remote_unsynced kind=push reason=non_fast_forward ...
```

That line carries the cause alongside the reason code, because `push_failed` is the bucket every unrecognised git message lands in and names a state rather than a problem. Recovery logs once at `INFO` (`git_remote_resynced`), carrying when the outage started.

**The attempts are visible too, at the default level.** A rejected push logs at `WARNING` with the git stderr that says why, on the deferred and the startup path alike, as does a fetch that could not reach the remote:

```
WARNING markdown_vault_mcp.git.push_scheduler: git_push_failed cmd=... returncode=1 stderr=remote: GitLab: You are not allowed to push code to protected branches on this project.
```

Credentials are redacted. These lines were at `DEBUG` until [#1330](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1330), which meant a deployment running at `INFO` saw the transition and nothing else. Because every retry was equally silent, it could not tell a clone that was still retrying from one that had stopped. The level follows what caused the attempt: a push that a write, a `sync_now` flush, or startup caused warns, so the line repeats once per burst of writes and is the evidence the retries are happening. The pull loop's own retry of a still-pending push fires on its timer, and that one stays at `DEBUG` (a warning per tick, indefinitely, is the line #1287 removed), as does a pull-loop tick that finds a divergence it cannot merge. The retry a webhook delivery makes after its pull logs at `DEBUG` too. A pull that `sync_now` caused is the exception on that side too: when its merge is refused or fails, git's words log at `WARNING`. Whichever entry point ran the pull, those words reach the transition line as its `cause=`, so a pull that stopped for something other than a conflict is named once at `ERROR`. In [#1362](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1362) that something was a missing committer identity, and the only trace had been a line about a conflict-resolution loop. An unexpected exception on the push path stays loud for its own reason.

Alert on the transition lines rather than the per-attempt ones: a warning every sync cycle is easy to scroll past, which is how the incident behind [#1287](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1287) ran for hours before anyone noticed.

Both signals clear on their own once a push succeeds, or once a pull reconciles the divergence that raised them. A successful pull does not clear a failed push: reading from the remote is no evidence that anything reached it.

## Unmanaged / Commit-Only Mode

Use unmanaged mode when pull and push happen outside the server, but you still want MCP writes committed locally.

```
MARKDOWN_VAULT_MCP_SOURCE_DIR=/data/vault
MARKDOWN_VAULT_MCP_READ_ONLY=false
# No GIT_REPO_URL
# No GIT_TOKEN required
MARKDOWN_VAULT_MCP_GIT_COMMIT_NAME=markdown-vault-mcp
MARKDOWN_VAULT_MCP_GIT_COMMIT_EMAIL=noreply@markdown-vault-mcp
```

Behavior:

- If `SOURCE_DIR` is a git repo, writes are committed locally.
- No periodic pull.
- No push.

### Sharing a checkout with another process

The server's promises about commits hold when it is the only process that uses git in its checkout. A checkout it shares with another process that also runs git there, such as Obsidian's git plugin, a scheduled job or your own shell, keeps working, with no guarantee:

- A commit by either side can fail because the other holds git's index lock. The server logs the failure and the write stays on disk, uncommitted.
- The other process can take a write the server has not committed yet into its own commit, or discard it with a reset or a stash.
- If the other process switches branch, the server's commits follow it there.

These come from sharing one git checkout between processes, not from the server. If the server shares a working tree with another process that commits changes, choose which one makes commits there. To keep the existing process in charge, [turn version control off](#turning-version-control-off) in the server, or run the server read-only on that checkout and leave both `GIT_REPO_URL` and `GIT_TOKEN` unset. If both need to commit, give the server its own managed clone, so that each writer pushes and pulls through the same remote.

## No-Git Mode

Use no-git mode when you only need file persistence.

```
MARKDOWN_VAULT_MCP_SOURCE_DIR=/data/vault
MARKDOWN_VAULT_MCP_READ_ONLY=false
# No git env vars required
```

Behavior:

- Files are written to disk.
- No staging, commits, pulls, or pushes.

A folder that is in no git repository is in this mode without any setting.

### Turning version control off

A vault folder inside a git repository gets commit-only mode by default. To serve such a folder with writes on while something else makes every commit there (a scheduled job, a sync tool, your own shell), set:

```
MARKDOWN_VAULT_MCP_SOURCE_DIR=/data/vault
MARKDOWN_VAULT_MCP_READ_ONLY=false
MARKDOWN_VAULT_MCP_VERSION_CONTROL=none
```

Behavior:

- The server runs no git command: it does not look for a repository, commit, pull or push, and it logs no Git version at startup.
- A write lands on disk as an ordinary uncommitted change for the other process to commit.
- `get_history` and `get_diff` return nothing, a read at a revision is refused, and a write returns no `previous_revision`.
- `sync_now` isn't offered, and a webhook delivery pulls nothing.
- A write into a submodule or nested repository is no longer refused: the server records nothing anywhere, so there is no commit for it to miss.

`none` cannot be combined with `GIT_REPO_URL`: a repository URL asks the server to clone that repository and synchronise with it, so the server refuses to start with both set. `GIT_TOKEN` and the commit identity settings are ignored.

## Provider Username Reference

`MARKDOWN_VAULT_MCP_GIT_USERNAME` controls the HTTPS username prompt:

- GitHub: `x-access-token`
- GitLab: `oauth2`
- Bitbucket: account username

## Submodules and nested repositories in the vault

A git submodule or plain Git repository nested inside the vault is read-only. Its notes are indexed and searchable like any folder, but the vault's own repository cannot commit their changes. In managed and commit-only mode the write tools refuse a protected path and name the repository. This applies to `write`, `append`, `edit`, `delete`, `rename`, `move_folder`, attachment writes and OKF tools at their existing write checks. `replace_text` reports a note in such a repository as `refused` and writes the other notes.

- `create_upload_link` refuses a `ref` inside a protected repository before creating a link, for notes and attachments. Choose a destination outside that repository. Download links can still read its files.
- `fetch` refuses a `path` inside a protected repository before downloading anything. The save still applies the usual overwrite and etag checks.
- Change those files in their own repository instead.
- `move_folder` refuses to move a folder that holds a protected repository, but you can move a folder next to one.
- A `rename` or `move_folder` that would rewrite links inside a protected repository leaves those notes as they are and reports them: in `hint` for a rename, in `failed_links` for a folder move.
- A submodule whose folder is empty (never initialised) is refused too.
- Plain repositories need no `gitlink` or `.gitmodules` registration. Both `.git` directories and valid `.git` files are detected, including ones created after startup or with working trees Git cannot open. An unreadable `.git` file up to Git's 1 MiB limit raises an I/O error. Larger markers are inert. The vault's own repository is allowed.
- Bulk OKF link conversion skips protected notes. Index generation can link to their existing `index.md` but does not write it.

In no-git mode nothing is committed, so nothing is refused.

## Git LFS

If your vault tracks large files (PDFs, images) with [Git LFS](https://git-lfs.com), the server runs `git lfs pull` on startup to resolve LFS pointers into actual file content. This is enabled by default.

Set `MARKDOWN_VAULT_MCP_GIT_LFS=false` to skip the LFS pull. Use this when:

- Your vault does not use Git LFS
- `git-lfs` is not installed in your environment
- You want faster startup and don't need LFS-tracked attachments

A revision read does not go through LFS: `read(revision=)` of a note that git stored in LFS at that revision fails rather than returning the pointer text. See [Getting an overwritten note back](#getting-an-overwritten-note-back).

```
MARKDOWN_VAULT_MCP_GIT_LFS=false
```

## Legacy Compatibility

`GIT_TOKEN` without `GIT_REPO_URL` still works for backward compatibility and logs a deprecation warning.
