"""A vault built without a store keeps no history, as a served one does (#2504).

``Vault(git_strategy=None)`` gets the store a served vault has with
``MARKDOWN_VAULT_MCP_VERSION_CONTROL=none``, so the two answer alike.  Every
test here runs with process launching refused: neither vault asks git.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import subprocess
import threading
from concurrent.futures import Future
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from markdown_vault_mcp._tools._common import attach_remote_health
from markdown_vault_mcp._tools.git import _resolve_managed_strategy
from markdown_vault_mcp._webhooks import github_provider, make_webhook_handler
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections import VaultSettings
from markdown_vault_mcp.config_sections._assembly import (
    to_vault_instances,
    to_vault_settings,
)
from markdown_vault_mcp.exceptions import InvalidRequestError
from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy, PullResult
from markdown_vault_mcp.git._engines import NO_VERSION_CONTROL
from markdown_vault_mcp.vault import Vault

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

_PREFIX = "MARKDOWN_VAULT_MCP_"
_SECRET = "not-a-real-secret"
_NO_HISTORY = (
    "Reading a note at a revision needs a vault that keeps a history; "
    "this vault keeps no history."
)


def _seed(root: Path) -> Path:
    """Create a vault folder with a note, a folder and an attachment."""
    root.mkdir()
    (root / "seed.md").write_text("# Seed\n\n## Part\n\nhello\n", encoding="utf-8")
    (root / "sub").mkdir()
    (root / "sub" / "in.md").write_text("# In\n", encoding="utf-8")
    (root / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n0")
    return root


@pytest.fixture(autouse=True)
def no_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any attempt to launch a process."""

    def refuse(*args: object, **_kwargs: object) -> None:
        raise AssertionError(f"a process was launched: {args}")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)


@pytest.fixture
def library(tmp_path: Path) -> Iterator[Vault]:
    """A writable vault a library caller built without a store."""
    vault = Vault(
        source_dir=_seed(tmp_path / "library"), settings=VaultSettings(read_only=False)
    )
    vault.index.build_index()
    try:
        yield vault
    finally:
        vault.close()


@pytest.fixture
def served(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Vault]:
    """A writable vault assembled as the server does, version control off."""
    monkeypatch.setenv(_PREFIX + "SOURCE_DIR", str(_seed(tmp_path / "served")))
    monkeypatch.setenv(_PREFIX + "READ_ONLY", "false")
    monkeypatch.setenv(_PREFIX + "WRITE_PROTECT_EXISTING", "false")
    monkeypatch.setenv(_PREFIX + "VERSION_CONTROL", "none")
    config = ProjectConfig.from_env()
    instances = to_vault_instances(config)
    vault = Vault(
        source_dir=config.source_dir,
        settings=to_vault_settings(config, instances=instances),
        git_strategy=instances.git_strategy,
        on_write=instances.on_write,
    )
    vault.index.build_index()
    try:
        yield vault
    finally:
        vault.close()
        instances.close()


def _answer(vault: Vault, ask: Callable[[Vault], object]) -> tuple[str, str]:
    """Return what *ask* gets from *vault*: its result, or its refusal."""
    try:
        result = ask(vault)
    except Exception as exc:
        kind, text = type(exc).__name__, str(exc)
    else:
        kind, text = "ok", repr(result)
    return kind, text.replace(str(vault._source_dir), "<vault>")


def _webhook(vault: Vault) -> tuple[int, Any]:
    """Deliver a signed push to the webhook handler serving *vault*."""
    handler = make_webhook_handler(github_provider(_SECRET))
    app = Starlette(routes=[Route("/hook", handler, methods=["POST"])])
    body = json.dumps({"ref": "refs/heads/main", "commits": []}).encode()
    digest = hmac.new(_SECRET.encode(), body, hashlib.sha256).hexdigest()
    with patch("markdown_vault_mcp._webhooks.get_vault_singleton", return_value=vault):
        response = TestClient(app, raise_server_exceptions=False).post(
            "/hook",
            content=body,
            headers={
                "X-Hub-Signature-256": f"sha256={digest}",
                "X-GitHub-Event": "push",
                "Content-Type": "application/json",
            },
        )
    return response.status_code, response.json()


def _sync_gate(vault: Vault) -> str:
    return type(_resolve_managed_strategy(vault)).__name__


_QUESTIONS: dict[str, Callable[[Vault], object]] = {
    "write": lambda v: v.writer.write("a.md", "# A\n\none\n"),
    "overwrite": lambda v: v.writer.write("seed.md", "# Seed\n\nagain\n"),
    "edit": lambda v: v.writer.edit("seed.md", "hello", "bye"),
    "rename": lambda v: v.writer.rename("seed.md", "moved.md"),
    "delete": lambda v: v.writer.delete("seed.md"),
    "history": lambda v: v.reader.get_history(),
    "history of a note": lambda v: v.reader.get_history("seed.md"),
    "history of a folder": lambda v: v.reader.get_history("sub"),
    "history of a missing note": lambda v: v.reader.get_history("gone.md"),
    "history, bad since": lambda v: v.reader.get_history(since="garbage"),
    "history, bad until": lambda v: v.reader.get_history("gone.md", until="31 Feb"),
    "history, outside": lambda v: v.reader.get_history("../x.md"),
    "history, not a note": lambda v: v.reader.get_history("seed.exe"),
    "history, NUL": lambda v: v.reader.get_history("a\x00.md"),
    "diff": lambda v: v.reader.get_diff("seed.md", since_revision="abcd1234"),
    "diff per commit": lambda v: v.reader.get_diff(
        "seed.md", since_timestamp="1 week ago", per_revision=True
    ),
    "diff of a missing note": lambda v: v.reader.get_diff(
        "gone.md", since_revision="abcd1234"
    ),
    "diff, neither base": lambda v: v.reader.get_diff("seed.md"),
    "diff, both bases": lambda v: v.reader.get_diff(
        "seed.md", since_revision="abcd1234", since_timestamp="today"
    ),
    "diff, bad revision": lambda v: v.reader.get_diff("seed.md", since_revision="zzzz"),
    "diff, bad date": lambda v: v.reader.get_diff("seed.md", since_timestamp="x"),
    "diff, outside": lambda v: v.reader.get_diff("../x.md", since_revision="abcd1234"),
    "diff of a missing note, bad revision": lambda v: v.reader.get_diff(
        "gone.md", since_revision="zzzz"
    ),
    "revision read": lambda v: v.reader.read_revision("seed.md", "abcd1234"),
    "revision read of a section": lambda v: v.reader.read_revision(
        "seed.md", "abcd1234", section="Part"
    ),
    "revision read of a missing note": lambda v: v.reader.read_revision(
        "gone.md", "abcd1234"
    ),
    "revision read, bad revision": lambda v: v.reader.read_revision("seed.md", "xyz"),
    "revision read of an attachment": lambda v: v.reader.read_revision(
        "pic.png", "abcd1234"
    ),
    "missing at revision": lambda v: v._git_query_mgr.missing_at_revision(
        "gone.md", "abcd1234"
    ),
    "breadcrumb": lambda v: v._git_query_mgr.committed_revision("seed.md"),
    "head": lambda v: v.current_revision(),
    "reconcile": lambda v: v.reconcile_index_with_revision(source="test"),
    "sync before index": lambda v: v.sync_from_remote_before_index(),
    "start": lambda v: v.start(),
    "stop": lambda v: v.stop(),
    "forced pull": lambda v: v.force_pull(),
    "webhook": _webhook,
    "remote health": lambda v: attach_remote_health(v, {"path": "a.md"}),
    "sync tool": _sync_gate,
}


@pytest.mark.medium
@pytest.mark.parametrize("question", sorted(_QUESTIONS))
def test_it_answers_as_a_served_vault_with_version_control_off(
    library: Vault, served: Vault, question: str
) -> None:
    ask = _QUESTIONS[question]
    assert _answer(library, ask) == _answer(served, ask)


@pytest.mark.medium
class TestWhatChangedForALibraryCaller:
    """The answers a vault built without a store gives since #2504."""

    def test_history_checks_its_arguments_before_answering_empty(
        self, library: Vault
    ) -> None:
        assert library.reader.get_history("seed.md", since="1 week ago") == []
        with pytest.raises(InvalidRequestError, match="since 'garbage' is not"):
            library.reader.get_history("seed.md", since="garbage")
        with pytest.raises(InvalidRequestError, match=r"must be a \.md note"):
            library.reader.get_history("seed.exe")

    def test_diff_checks_its_arguments_before_answering_empty(
        self, library: Vault
    ) -> None:
        assert library.reader.get_diff("seed.md", since_revision="abcd1234") == ""
        assert library.reader.get_diff("seed.md", since_timestamp="today") == ""
        with pytest.raises(InvalidRequestError, match="Exactly one of"):
            library.reader.get_diff("seed.md")
        with pytest.raises(
            InvalidRequestError,
            match="since_revision 'zzzz' is not a revision this vault issued",
        ):
            library.reader.get_diff("gone.md", since_revision="zzzz")

    def test_a_revision_read_checks_its_arguments_then_says_there_is_no_history(
        self, library: Vault
    ) -> None:
        with pytest.raises(
            InvalidRequestError,
            match="revision 'xyz' is not a revision this vault issued",
        ):
            library.reader.read_revision("seed.md", "xyz")
        with pytest.raises(InvalidRequestError, match="are for markdown notes"):
            library.reader.read_revision("pic.png", "abcd1234")
        with pytest.raises(InvalidRequestError) as existing:
            library.reader.read_revision("seed.md", "abcd1234")
        with pytest.raises(InvalidRequestError) as missing:
            library.reader.read_revision("gone.md", "abcd1234")
        assert str(existing.value) == str(missing.value) == _NO_HISTORY

    def test_a_missing_note_at_a_revision_is_refused_for_the_missing_history(
        self, library: Vault
    ) -> None:
        with pytest.raises(InvalidRequestError) as refused:
            library._git_query_mgr.missing_at_revision("gone.md", "abcd1234")
        assert str(refused.value) == _NO_HISTORY

    def test_a_forced_pull_reports_that_pulling_is_off(self, library: Vault) -> None:
        assert library.force_pull() == PullResult(
            applied=False,
            revisions_received=0,
            revision_before="",
            revision_after="",
            outcome="pull_disabled",
        )

    def test_the_webhook_settles_the_delivery(
        self, library: Vault, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO, logger="markdown_vault_mcp._webhooks"):
            answer = _webhook(library)
        assert answer == (200, {"ok": True, "message": "pull disabled"})
        assert [(r.levelname, str(r.msg).split()[0]) for r in caplog.records] == [
            ("WARNING", "webhook_pull_disabled")
        ]

    def test_its_reconciler_never_reindexes(self, library: Vault) -> None:
        assert library.current_revision() is None
        assert library.reconcile_index_with_revision(source="test") == "current"
        library.mark_index_reconciled(None)
        library.writer.write("a.md", "# A\n")
        assert library.reconcile_index_with_revision(source="test") == "current"

    def test_its_reconciler_defers_to_an_adopted_reindex(
        self, library: Vault, served: Vault
    ) -> None:
        for vault in (library, served):
            pending: Future[Any] = Future()
            vault.adopt_boot_reindex(pending, None)
            assert vault.reconcile_index_with_revision(source="test") == "deferred"
            pending.set_result(None)
            assert vault.reconcile_index_with_revision(source="test") == "current"

    def test_an_overwrite_carries_no_breadcrumb(self, library: Vault) -> None:
        result = library.writer.write("seed.md", "# Seed\n\nagain\n")
        assert (result.created, result.previous_revision) == (False, None)


@pytest.mark.medium
class TestTheStoreTheVaultBuilt:
    """It is the vault's own: quiet, threadless, and closed with the vault."""

    def test_it_is_the_store_of_a_vault_with_version_control_off(
        self, library: Vault, served: Vault
    ) -> None:
        own, given = library._git_strategy, served._git_strategy
        assert isinstance(own, GitWriteStrategy)
        assert isinstance(given, GitWriteStrategy)
        assert own._engines is given._engines is NO_VERSION_CONTROL
        assert (own._enable_pull, own._enable_push, own.is_managed) == (
            given._enable_pull,
            given._enable_push,
            given.is_managed,
        )

    def test_building_and_closing_the_vault_leaves_no_thread(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        timers: list[object] = []
        monkeypatch.setattr(
            threading.Timer, "start", lambda self: timers.append(self), raising=True
        )
        before = set(threading.enumerate())
        vault = Vault(
            source_dir=_seed(tmp_path / "v"), settings=VaultSettings(read_only=False)
        )
        vault.index.build_index()
        vault.writer.write("a.md", "# A\n")
        vault.start()
        assert vault.force_pull().applied is False
        alive = {t.name for t in set(threading.enumerate()) - before}
        vault.close()
        # The index writer is the vault's own thread; the store adds none,
        # and nothing commits, so no write-callback worker starts either.
        assert alive == {"markdown-vault-mcp.writer"}
        assert set(threading.enumerate()) - before == set()
        assert timers == []

    def test_closing_the_vault_closes_the_store_it_built(self, tmp_path: Path) -> None:
        vault = Vault(source_dir=_seed(tmp_path / "v"))
        store = vault._git_strategy
        assert isinstance(store, GitWriteStrategy)
        assert store._closed is False
        vault.close()
        assert store._closed is True
        vault.close()

    def test_closing_the_vault_leaves_a_store_it_was_given(
        self, tmp_path: Path
    ) -> None:
        store = GitWriteStrategy(
            settings=GitWriteSettings(
                engines=NO_VERSION_CONTROL, enable_pull=False, enable_push=False
            )
        )
        vault = Vault(source_dir=_seed(tmp_path / "v"), git_strategy=store)
        vault.close()
        assert store._closed is False
        store.close()

    def test_it_says_nothing_about_a_guard_nobody_asked_for(
        self, library: Vault, served: Vault, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO, logger="markdown_vault_mcp.git"):
            library.writer.write("a.md", "# A\n")
            quiet = [str(r.msg).split()[0] for r in caplog.records]
            served.writer.write("a.md", "# A\n")
        assert quiet == []
        assert [str(r.msg).split()[0] for r in caplog.records] == [
            "submodule_guard_inactive"
        ]

    def test_a_folder_inside_a_repository_is_not_looked_at(
        self, tmp_path: Path
    ) -> None:
        root = _seed(tmp_path / "v")
        (root / ".git").mkdir()
        vault = Vault(source_dir=root, settings=VaultSettings(read_only=False))
        try:
            vault.index.build_index()
            vault.writer.write("a.md", "# A\n")
            assert vault.reader.get_history() == []
            assert vault.current_revision() is None
        finally:
            vault.close()
