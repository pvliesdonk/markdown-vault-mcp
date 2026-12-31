"""Deferred-push scheduling for the git write strategy.

Extracted verbatim from :mod:`markdown_vault_core.git.strategy` (#893):
:class:`PushScheduler` owns the idle push timer and the pending-push flag,
plus the push execution paths (:meth:`PushScheduler.do_push_safe`,
:meth:`PushScheduler.do_push`, :meth:`PushScheduler.push_if_unpushed`,
:meth:`PushScheduler.flush`).  It shares the strategy-wide lock with
:class:`~markdown_vault_core.git.strategy.GitWriteStrategy` — the same object,
so the documented lock-ordering contracts of the pull/write paths still hold.

The module-level :func:`_push` helper (publishing through the exchange port
with ``GIT_ASKPASS`` credentials) also lives here; tests patch it as
``markdown_vault_core.git.push_scheduler._push``.
"""

from __future__ import annotations

import contextlib
import logging
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar

from markdown_vault_core._scheduler import THREAD_SCHEDULER
from markdown_vault_core.git._engine import EngineCommandError
from markdown_vault_core.git._engines import GIT_COMMAND_LINE
from markdown_vault_core.git._run import _build_askpass_env, redact
from markdown_vault_core.git.health import one_line, push_failure_reason
from markdown_vault_core.git.types import PUSH_OUTCOME_FAILED

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable

    from markdown_vault_core._scheduler import Scheduled, Scheduler
    from markdown_vault_core.git._engine import Engine
    from markdown_vault_core.git._engines import EngineBuilder
    from markdown_vault_core.git.bootstrap import RepoBootstrap
    from markdown_vault_core.git.health import SyncHealthTracker

logger = logging.getLogger(__name__)

_Result = TypeVar("_Result")


class PushBackendError(Exception):
    """Sanitized failure from an injected backend operation."""


class PushScheduler:
    """Idle-timer push deferral and push execution for GitWriteStrategy.

    A collaborator composed into
    :class:`~markdown_vault_core.git.strategy.GitWriteStrategy` (#893).  It
    owns the shared push state — the idle timer and the ``push_pending``
    flag — and executes pushes under the strategy-wide lock.  The strategy's
    pull loop, and a webhook delivery's pull (#2506), retry a failed deferred
    push through :meth:`do_push_safe` (#957), and the strategy's public
    ``flush`` / ``close`` delegate their timer/pending mechanics to
    :meth:`flush`.
    Every push outcome is reported to the strategy's sync-health tracker
    (#1287), which is what tells a write's caller that its commits are not
    reaching the remote.

    Args:
        lock: The strategy-wide lock, shared with the strategy's pull/write
            paths and :class:`~markdown_vault_core.git.bootstrap.RepoBootstrap`.
            The SAME object must be passed to every collaborator; this class
            introduces no lock of its own.
        bootstrap: The repo-bootstrap collaborator; supplies the memoised
            git root and the token/username credentials for push auth.
        health: The strategy's sync-health tracker (#1287).  Every push
            outcome is reported to it, so the MCP write path can tell a
            caller that its commits are not leaving the host.
        enable_push: Whether deferred push behaviour is enabled at all.
        push_delay_s: Seconds of idle before the timer pushes.  ``0``
            disables the timer (push only on ``flush``/``close``).
        push: Operation for direct composition; raise on failure. Defaults to
            the git CLI. The backend must redact its own credentials.
        has_unpushed: Probe for direct composition; raise on failure. Defaults
            to the git CLI. The backend must redact its own credentials.
        scheduler: Where the idle timer runs; the thread scheduler by default,
            the fake in a small test (#2890).
    """

    def __init__(
        self,
        *,
        lock: threading.Lock,
        bootstrap: RepoBootstrap,
        health: SyncHealthTracker,
        enable_push: bool,
        push_delay_s: float,
        push: Callable[[Path], None] | None = None,
        has_unpushed: Callable[[Path], bool] | None = None,
        scheduler: Scheduler = THREAD_SCHEDULER,
    ) -> None:
        self._push = push
        self._has_unpushed = has_unpushed
        self._scheduler = scheduler
        self._lock = lock
        self._bootstrap = bootstrap
        self._health = health
        self._enable_push = enable_push
        self._push_delay_s = push_delay_s
        self._push_pending = False
        self._timer: Scheduled | None = None

    def _history(self) -> Engine:
        """Return the engine of the history the vault was found in.

        The bootstrap looks for the root and keeps what it found; until it
        has found one, and for a vault in no history, the builder returns
        the engine that keeps none, which has nothing to publish.
        """
        return self._engines.engine(self._bootstrap.git_root)

    @property
    def _token(self) -> str | None:
        """PAT for HTTPS push auth, read from the bootstrap."""
        return self._bootstrap.token

    @property
    def _username(self) -> str:
        """Username used with token auth, read from the bootstrap."""
        return self._bootstrap.username

    @property
    def _engines(self) -> EngineBuilder:
        """What builds the vault's engine, read from the bootstrap."""
        return self._bootstrap.engines

    def _redact(self, text: str) -> str:
        """Replace the configured PAT with ``***`` so it never reaches logs."""
        return redact(text, self._token)

    def schedule_push(self) -> None:
        """Reset the idle push timer."""
        with self._lock:
            self._push_pending = True
            if self._timer is not None:
                self._timer.cancel()
            if self._push_delay_s > 0:
                self._timer = self._scheduler.call_later(
                    self._push_delay_s, self.do_push_safe
                )

    def do_push_safe(self, *, retry: bool = False) -> None:
        """Push wrapper that catches and logs errors.

        The outcome itself is recorded by :meth:`do_push`, while the shared
        lock still orders it against every other push (PR #1300); this wrapper
        only logs.  The level follows what caused the attempt (#1330):

        * An attempt a write, a flush, or startup caused logs a rejection at
          WARNING with the git stderr that says why, matching what the pull
          leg already does for a failed fetch.  It was at DEBUG, and
          deployments run at INFO, so an operator saw the tracker's one
          transition line naming the generic ``push_failed`` bucket and
          nothing about the cause.  Each write is one attempt, so this line
          repeats once per burst of writes and is the evidence that retries
          are happening.
        * A *retry* — the pull loop re-attempting a still-pending push on
          every tick (#957), or a webhook delivery doing so after its pull
          (#2506) — logs at DEBUG.  That attempt fires with no caller
          action, and a warning per tick is the repeating line that let the
          incident behind #1287 run unnoticed.

        An *unexpected* exception stays at ERROR with its traceback, since it
        means a bug on the push path rather than a remote that has moved on.

        Args:
            retry: ``True`` when the attempt is the retry that follows a
                pull (the loop's tick or a webhook delivery) rather than one
                a write, flush, or startup caused.
        """
        try:
            self.do_push()
        except (subprocess.CalledProcessError, EngineCommandError) as exc:
            logger.log(
                logging.DEBUG if retry else logging.WARNING,
                "git_push_failed cmd=%s returncode=%d stderr=%s",
                exc.cmd,
                exc.returncode,
                one_line(self._redact(exc.stderr or "")),
            )
        except PushBackendError as exc:
            logger.log(
                logging.DEBUG if retry else logging.WARNING,
                "git_push_failed error=%s",
                one_line(str(exc)),
            )
        except Exception:
            logger.error("git_push_unexpected_error", exc_info=True)

    def do_push(self) -> None:
        """Execute the push and clear the pending flag on success.

        ``_push_pending`` is cleared *after* the push (the injected ``push``
        callable, or the CLI ``_push()``) returns without raising. On failure the flag stays set so the periodic pull loop,
        or a webhook delivery (#2506),
        retries the push after its merge resolves any non-fast-forward
        divergence (#957); previously the flag was cleared before the push,
        so a failed deferred push left commits local with no retry until the
        next write or startup.

        Both outcomes reach the sync-health tracker from inside the lock, so
        two pushes publish in the order they ran (PR #1300).  Recording after
        the lock was released let an earlier push's success clear the failure
        of the push that ran after it, leaving a caller unwarned while its
        commits were stranded.  The exception is re-raised for
        :meth:`do_push_safe` to log.
        """
        with self._lock:
            history = self._history()
            if (
                not self._enable_push
                or not self._push_pending
                or not history.keeps_history()
            ):
                return
            try:
                self._run_push(history.root)
            except (subprocess.CalledProcessError, EngineCommandError) as exc:
                # The stderr travels with the reason: ``push_failed`` is the
                # bucket every unrecognised message lands in, so the reason
                # alone names a state and not a cause (#1330).
                stderr = self._redact(exc.stderr or "")
                self._health.push_failed(push_failure_reason(stderr), stderr.strip())
                raise
            except PushBackendError as exc:
                self._health.push_failed(push_failure_reason(str(exc)), str(exc))
                raise
            except Exception as exc:
                # Redacted like the stderr arm: an exception raised while
                # building the push command can echo the remote URL.
                self._health.push_failed(
                    PUSH_OUTCOME_FAILED, self._redact(str(exc)) or None
                )
                raise
            self._push_pending = False
            self._health.push_succeeded()
            logger.info("git_push_succeeded")

    def push_if_unpushed(self) -> None:
        """On startup, push any local commits ahead of the remote.

        Runs WITHOUT taking the lock — the strategy's one-time write init
        calls it while already holding the shared lock.
        """
        history = self._history()
        if not self._enable_push or not history.keeps_history():
            return
        git_root = history.root

        try:
            if self._has_unpushed is None:
                unpushed = _has_unpushed_commits(git_root, self._engines)
            else:
                unpushed = self._call_backend(self._has_unpushed, git_root)
        except PushBackendError as exc:
            logger.warning("git_startup_push_failed error=%s", one_line(str(exc)))
            return
        if unpushed:
            logger.info("git_startup_push_pending")
            try:
                self._run_push(git_root)
            except (subprocess.CalledProcessError, EngineCommandError) as exc:
                sanitized_stderr = self._redact(exc.stderr or "")
                # WARNING for the same reason as the deferred-push leg
                # (#1330): a startup push that cannot reach the remote is the
                # first evidence an operator gets, and DEBUG hid it.
                logger.warning(
                    "git_startup_push_failed cmd=%s returncode=%d stderr=%s",
                    exc.cmd,
                    exc.returncode,
                    one_line(sanitized_stderr),
                )
                self._health.push_failed(
                    push_failure_reason(sanitized_stderr), sanitized_stderr.strip()
                )
            except PushBackendError as exc:
                self._startup_backend_failed(exc)
            else:
                self._health.push_succeeded()

    def _startup_backend_failed(self, exc: PushBackendError) -> None:
        """Record a sanitized backend failure while the caller holds the lock."""
        logger.warning("git_startup_push_failed error=%s", one_line(str(exc)))
        self._health.push_failed(push_failure_reason(str(exc)), str(exc))

    def _call_backend(self, fn: Callable[[Path], _Result], git_root: Path) -> _Result:
        """Wrap injected errors without exposing exception context."""
        try:
            return fn(git_root)
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            if isinstance(exc, subprocess.CalledProcessError):
                detail = f"{type(exc).__name__}: exit status {exc.returncode} stderr={exc.stderr or ''}"
            detail = self._redact(detail)
        raise PushBackendError(detail) from None

    def _run_push(self, git_root: Path) -> None:
        """Run the injected operation or resolve the CLI helper at call time."""
        if self._push is not None:
            self._call_backend(self._push, git_root)
        else:
            _push(git_root, self._token, self._username, engines=self._engines)

    def flush(self) -> None:
        """Block until any pending push completes.

        Cancels the idle timer and pushes immediately if there are
        pending local commits.  :meth:`do_push` asks the vault's engine, so
        a vault that keeps no history pushes nothing here either.
        """
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            pending = self._push_pending

        if pending:
            self.do_push_safe()


def _has_unpushed_commits(
    git_root: Path, engines: EngineBuilder = GIT_COMMAND_LINE
) -> bool:
    """Ask the vault's engine whether there are local commits to push."""
    engine = engines.engine(git_root)
    try:
        counterpart = engine.counterpart()
        if counterpart is None:
            logger.debug("git_push_no_remote_ref")
            return False
        return engine.has_unpublished(counterpart)
    except FileNotFoundError:
        logger.debug("git_push_skipped reason=git_not_found")
        return False
    except EngineCommandError:
        logger.debug("git_push_no_remote_ref")
        return False


def _push(
    git_root: Path,
    token: str | None,
    username: str = "x-access-token",
    *,
    engines: EngineBuilder = GIT_COMMAND_LINE,
) -> None:
    """Push to the default remote, using GIT_ASKPASS for token auth.

    When a token is supplied a temporary helper script is written to a
    private temporary file (mode 0o700).  Git reads credentials from this
    script via ``GIT_ASKPASS`` so the token is never present in any
    process's command-line arguments and is therefore not visible in
    ``/proc/<pid>/cmdline``.  The script is deleted in a ``finally`` block
    regardless of push outcome.

    Args:
        git_root: Git repository root.
        token: Optional PAT for HTTPS push.  If ``None``, relies on SSH
            keys or pre-configured git credentials.
        username: Username used for HTTPS auth prompts when *token* is set.
        engines: What builds the engine that publishes.

    Raises:
        EngineCommandError: When the push fails, carrying git's stderr.
    """
    if not token:
        engines.engine(git_root).publish()
        return

    env = _build_askpass_env(token, username)
    script_path_str = env["GIT_ASKPASS"]
    script_path = Path(script_path_str)
    try:
        engines.engine(git_root, env).publish()
    finally:
        with contextlib.suppress(OSError):
            script_path.unlink()
