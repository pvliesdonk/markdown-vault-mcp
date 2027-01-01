"""Git integration package.

What the git command line actually does where this package relies on it is
recorded with sources and dates under ``docs/design/reference/``, one page per
consumer:

* ``git-push-and-remotes.md`` (refusal messages and their locale status,
  ``--porcelain``, askpass, URL forms, ``safe.directory``, ``symbolic-ref``)
  is read by ``health``, ``push_scheduler``, ``_run``, ``bootstrap`` and
  the startup operations of ``_cli_engine``;
* ``git-staging-and-commits.md`` (pathspec magic, ``add``/``check-ignore``,
  ``commit --only`` and identity, ancestry, rebase state) is read by
  ``strategy``, ``_cli_engine`` (the unfinished-operation check, the
  clone) and the pathspec part of ``_run``;
* ``git-recording-plumbing.md`` (``hash-object --path``, a private index,
  ``update-index --index-info``, ``git commit`` against it, hooks) is read
  by the recording operations of ``_cli_engine``;
* ``git-merge-plumbing.md`` (``merge-tree --write-tree -z`` and its conflict
  types, ``commit-tree`` with two parents, ``merge --ff-only`` as the step
  that moves the checkout) is read by the exchange operations of
  ``_cli_engine`` that integrate a diverged pull;
* ``git-history-queries.md`` (``log -z`` framing, ``--follow`` and renames,
  ``--since``/``--until``, ``ls-tree -l``, LFS pointers) is read by ``query``
  and ``_cli_engine``;
* ``git-submodules.md`` (gitlinks, gitfiles, what ``status`` reports of a
  submodule) is read by ``submodules`` and the nesting operations of
  ``_cli_engine``.

No module but ``_cli_engine`` and ``_run`` runs git (#1310), and no module
but ``_engines`` builds the engine: the others ask its builder (#2749).
``tests/test_git_only_in_the_engine.py`` holds both lines.

A vault whose folder is in no repository has an engine as well:
``_no_history`` holds the one that records nothing, has no history and says
so, and the builder hands it out for a root that was not found (#2748).
The history policy, the store's write, startup and sync paths, the push
scheduler and the submodule guard's default ask that engine
``keeps_history()`` where such a vault has an answer of its own: a forced
sync has nothing to sync with, and a head read raises
:class:`~markdown_vault_core.exceptions.NoHistoryError`.  Root discovery,
managed mode and the query credentials still read the missing root
themselves; ``docs/design/design.md`` says why.

Consult the relevant page before matching a new stderr string or adding a git
invocation; a behaviour the reference does not settle is research first, not
a guess.

``markdown_vault_core.git`` was historically a single 2721-LOC module. It is now a
package; this ``__init__`` preserves the public and test-relied-upon import
surface so existing ``from markdown_vault_core.git import X`` imports keep
resolving.

``import subprocess`` is intentional and load-bearing: tests patch
``markdown_vault_core.git.subprocess.run`` (and ``from markdown_vault_core.git import
subprocess``). Because ``markdown_vault_core.git.subprocess`` is the stdlib
``subprocess`` module object (a ``sys.modules`` singleton), patching ``.run`` on it
applies globally, so the calls ``_cli_engine`` and ``_run`` make are still
intercepted. Keeping the attribute here preserves those patch targets.

Symbols that a submodule looks up via its own module globals (e.g.
``_stage_and_commit`` in ``strategy``; ``_push`` in ``push_scheduler`` since
#893) are patched by tests at their real
home -- ``markdown_vault_core.git.<submodule>.<name>`` -- not via this package
namespace.  "Patch where the name is used."

This package deliberately imports nothing from ``fastmcp`` (#1160): the author
of a change is passed in as a
:class:`~markdown_vault_core._identity.Principal`, so the git layer stays
usable without MCP. A guard test asserts the absence.
"""

from __future__ import annotations

import subprocess  # noqa: F401 -- preserves the `markdown_vault_core.git.subprocess` patch target

from markdown_vault_core.git._run import (
    _find_git_root,  # noqa: F401 -- re-exported for the historic import surface
)
from markdown_vault_core.git.bootstrap import RepoBootstrap
from markdown_vault_core.git.health import SyncHealth, SyncHealthTracker
from markdown_vault_core.git.interfaces import (
    HistorySource,
    RevisionReader,
    Syncer,
    SyncHealthReporter,
    SyncTimeReporter,
    VersionedStore,
    Versioner,
)
from markdown_vault_core.git.push_scheduler import PushScheduler
from markdown_vault_core.git.strategy import (  # noqa: F401 -- re-exported for the historic import surface
    GitWriteSettings,
    GitWriteStrategy,
    _stage_and_commit,
)
from markdown_vault_core.git.types import (
    PULL_OUTCOME_ADVANCED,
    PULL_OUTCOME_BLOCKED_BY_UNRECORDED_CHANGES,
    PULL_OUTCOME_CONFLICTS_KEPT,
    PULL_OUTCOME_MERGED,
    PULL_OUTCOME_NO_HISTORY,
    PULL_OUTCOME_NO_REMOTE,
    PULL_OUTCOME_NOT_COMBINED,
    PULL_OUTCOME_PULL_DISABLED,
    PULL_OUTCOME_REMOTE_UNREACHABLE,
    PULL_OUTCOME_UNRELATED_HISTORY,
    PULL_OUTCOME_UP_TO_DATE,
    PULL_OUTCOME_WOULD_ADVANCE,
    PULL_OUTCOME_WOULD_MERGE,
    PUSH_OUTCOME_FAILED,
    PUSH_OUTCOME_NO_HISTORY,
    PUSH_OUTCOME_NO_REMOTE,
    PUSH_OUTCOME_NOT_PREVIEWABLE,
    PUSH_OUTCOME_NOTHING_TO_PUBLISH,
    PUSH_OUTCOME_PUBLISHED,
    PUSH_OUTCOME_REMOTE_HAS_NEWER,
    REMOTE_STATE_UNSYNCED,
    PullOutcome,
    PullResult,
    PushOutcome,
    PushResult,
    RevisionQuery,
    VersionControl,
)

__all__ = [
    "PULL_OUTCOME_ADVANCED",
    "PULL_OUTCOME_BLOCKED_BY_UNRECORDED_CHANGES",
    "PULL_OUTCOME_CONFLICTS_KEPT",
    "PULL_OUTCOME_MERGED",
    "PULL_OUTCOME_NOT_COMBINED",
    "PULL_OUTCOME_NO_HISTORY",
    "PULL_OUTCOME_NO_REMOTE",
    "PULL_OUTCOME_PULL_DISABLED",
    "PULL_OUTCOME_REMOTE_UNREACHABLE",
    "PULL_OUTCOME_UNRELATED_HISTORY",
    "PULL_OUTCOME_UP_TO_DATE",
    "PULL_OUTCOME_WOULD_ADVANCE",
    "PULL_OUTCOME_WOULD_MERGE",
    "PUSH_OUTCOME_FAILED",
    "PUSH_OUTCOME_NOTHING_TO_PUBLISH",
    "PUSH_OUTCOME_NOT_PREVIEWABLE",
    "PUSH_OUTCOME_NO_HISTORY",
    "PUSH_OUTCOME_NO_REMOTE",
    "PUSH_OUTCOME_PUBLISHED",
    "PUSH_OUTCOME_REMOTE_HAS_NEWER",
    "REMOTE_STATE_UNSYNCED",
    "GitWriteSettings",
    "GitWriteStrategy",
    "HistorySource",
    "PullOutcome",
    "PullResult",
    "PushOutcome",
    "PushResult",
    "PushScheduler",
    "RepoBootstrap",
    "RevisionQuery",
    "RevisionReader",
    "SyncHealth",
    "SyncHealthReporter",
    "SyncHealthTracker",
    "SyncTimeReporter",
    "Syncer",
    "VersionControl",
    "VersionedStore",
    "Versioner",
]
