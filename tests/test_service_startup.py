"""How the service starts and stops, with a vault and without one.

A service without a vault still starts, so the tool listing and instructions
stay reachable; whatever asks for the vault then gets the reason. The service
builds its vault itself, so these tests replace ``domain.Vault`` where the
vault is not the point.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock, call, create_autospec

import pytest

from markdown_vault_mcp import domain
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.domain import (
    Service,
    get_vault_singleton,
    set_vault_singleton,
)
from markdown_vault_mcp.exceptions import ConfigurationError, StoreBusyError
from markdown_vault_mcp.vault import Vault
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.keyword_index_holder import Holder

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

LOGGER = "markdown_vault_mcp.domain"
BUSY = StoreBusyError(
    "Keyword index at /x is being written by another process.",
    backend="sqlite",
    location="/x",
)


@pytest.fixture(autouse=True)
def _no_singleton() -> Iterator[None]:
    set_vault_singleton(None)
    yield
    set_vault_singleton(None)


@pytest.fixture
def retry_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Try a held index again without a pause."""
    monkeypatch.setattr(domain, "_INDEX_BUSY_RETRY_S", 0)


def _config(source_dir: Path, index_path: Path | None = None) -> ProjectConfig:
    """A vault without git and without a file watcher."""
    return ProjectConfig(
        source_dir=source_dir,
        index_path=index_path,
        version_control="none",
        file_watcher=False,
    )


def _vaults(monkeypatch: pytest.MonkeyPatch, *outcomes: object) -> Mock:
    """Answer each attempt to build a vault with the next of *outcomes*."""
    built = Mock(side_effect=outcomes)
    monkeypatch.setattr(domain, "Vault", built)
    return built


def _stub_vault() -> Mock:
    vault: Mock = create_autospec(Vault, instance=True)
    return vault


async def _background_work() -> None:
    """Wait for the task that opens the vault later."""
    others = asyncio.all_tasks() - {asyncio.current_task()}
    _, unfinished = await asyncio.wait(others, timeout=10)
    assert not unfinished


def _busy() -> object:
    raise BUSY


async def _stop_during_a_build(
    root: Path, monkeypatch: pytest.MonkeyPatch, end: Callable[[], object]
) -> list[dict[str, Any]]:
    """Stop a service while it builds its vault, which then ends with *end*.

    Returns:
        The callbacks that raised. A build that failed is not one: newer
        Pythons report it to the loop themselves.
    """
    loop = asyncio.get_running_loop()
    # One thread: work handed to it after the build also ends after it.
    loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
    faults: list[dict[str, Any]] = []
    loop.set_exception_handler(lambda _loop, context: faults.append(context))
    building, stopped = asyncio.Event(), threading.Event()

    def build_late() -> object:
        loop.call_soon_threadsafe(building.set)
        assert stopped.wait(timeout=10)
        return end()

    attempts = iter([_busy, build_late])
    monkeypatch.setattr(domain, "Vault", lambda **_options: next(attempts)())
    service = Service(_config(root))
    await service.start()
    await asyncio.wait_for(building.wait(), timeout=10)
    await service.stop()
    stopped.set()
    await asyncio.to_thread(lambda: None)
    return [fault for fault in faults if "handle" in fault]


def _logged(caplog: pytest.LogCaptureFixture, event: str) -> list[tuple[int, object]]:
    """The level and the arguments of each *event* the service logged."""
    return [
        (record.levelno, record.args)
        for record in caplog.records
        if record.name == LOGGER and record.msg.startswith(event)
    ]


@pytest.mark.small
class TestWithoutADirectory:
    async def test_it_starts_and_says_what_to_set(
        self, absent_dir: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        service = Service(_config(absent_dir))
        with caplog.at_level(logging.ERROR, logger=LOGGER):
            await service.start()
        assert _logged(caplog, "vault_") == [(logging.ERROR, (absent_dir,))]
        assert service.startup_error is not None
        with pytest.raises(ConfigurationError, match="MARKDOWN_VAULT_MCP_SOURCE_DIR"):
            _ = service.vault
        with pytest.raises(ConfigurationError, match="MARKDOWN_VAULT_MCP_SOURCE_DIR"):
            get_vault_singleton()

    async def test_one_it_may_not_look_at_is_told_from_a_missing_one(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The name is longer than a file system takes, so looking fails."""
        refused = Path("/" + "x" * 300)
        service = Service(_config(refused))
        with caplog.at_level(logging.ERROR, logger=LOGGER):
            await service.start()
        assert service.startup_error is not None
        assert "cannot be accessed" in service.startup_error
        assert _logged(caplog, "vault_directory_unreadable") == [
            (logging.ERROR, (refused, service.startup_error))
        ]

    async def test_stopping_it_forgets_the_reason(self, absent_dir: Path) -> None:
        service = Service(_config(absent_dir))
        await service.start()
        await service.stop()
        with pytest.raises(RuntimeError, match="not initialised"):
            get_vault_singleton()

    def test_before_the_start_there_is_no_vault(self, absent_dir: Path) -> None:
        with pytest.raises(RuntimeError, match="call start"):
            _ = Service(_config(absent_dir)).vault


@pytest.mark.medium
@pytest.mark.parametrize("folder", [".", "absent"])
async def test_start_logs_the_sqlite_runtime_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, folder: str
) -> None:
    service = Service(_config(tmp_path / folder))
    with caplog.at_level(logging.INFO, logger=LOGGER):
        await service.start()
    await service.stop()
    assert _logged(caplog, "sqlite_runtime") == [
        (logging.INFO, (sqlite3.sqlite_version,))
    ]


@pytest.mark.medium
async def test_a_directory_is_served_until_the_service_stops(tmp_path: Path) -> None:
    service = Service(_config(tmp_path))
    await service.start()
    try:
        assert service.startup_error is None
        assert service.vault.source_dir == tmp_path
        assert get_vault_singleton() is service.vault
    finally:
        await service.stop()
    with pytest.raises(RuntimeError, match="not initialised"):
        get_vault_singleton()


@pytest.mark.medium
async def test_the_remote_is_read_before_the_index_is_built(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    done = Mock()
    vault = _stub_vault()
    vault.sync_from_remote_before_index = done.sync
    vault.index.build_index_async = done.build
    _vaults(monkeypatch, vault)
    service = Service(_config(tmp_path))
    await service.start()
    await service.stop()
    assert done.mock_calls == [call.sync(), call.build()]


@pytest.mark.medium
@pytest.mark.parametrize(
    "provider", [MockEmbeddingProvider(), None], ids=["one", "none"]
)
async def test_the_notes_are_embedded_after_the_index_when_there_is_a_provider(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    provider: MockEmbeddingProvider | None,
) -> None:
    vault = _stub_vault()
    built = _vaults(monkeypatch, vault)
    real = domain.to_vault_instances
    monkeypatch.setattr(
        domain,
        "to_vault_instances",
        lambda config: dataclasses.replace(real(config), embedding_provider=provider),
    )
    service = Service(_config(tmp_path))
    await service.start()
    await service.stop()
    embedded = [] if provider is None else [call.build_embeddings_async()]
    assert vault.index.mock_calls == [
        call.build_index_async(),
        call.reindex_async(),
        *embedded,
    ]
    assert built.call_args.kwargs["embedding_provider"] is provider


@pytest.mark.medium
async def test_stopping_closes_the_vault_and_then_what_was_built_for_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A push behind the vault's last commits is flushed after them (#1765)."""
    closed = Mock()
    vault = _stub_vault()
    vault.close = closed.vault
    _vaults(monkeypatch, vault)
    real = domain.to_vault_instances

    def instances(config: ProjectConfig) -> object:
        built = real(config)
        store = Mock(wraps=built.git_strategy, close=closed.store)
        return dataclasses.replace(built, git_strategy=store, on_write=store)

    monkeypatch.setattr(domain, "to_vault_instances", instances)
    service = Service(_config(tmp_path))
    await service.start()
    await service.stop()
    assert closed.mock_calls == [call.vault(), call.store()]


@pytest.mark.medium
@pytest.mark.usefixtures("retry_at_once")
class TestAnIndexAnotherProcessHolds:
    async def test_the_vault_opens_once_it_is_released(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        index = tmp_path / "state" / "index.db"
        root = tmp_path / "vault"
        root.mkdir()
        held = Holder(index)
        service = Service(_config(root, index))
        try:
            with caplog.at_level(logging.INFO, logger=LOGGER):
                await service.start()
                reason = service.startup_error
                assert reason is not None
                assert f"Keyword index at {index}" in reason
                assert "being written by another process" in reason
                assert "opens the vault once that process exits" in reason
                with pytest.raises(ConfigurationError, match="another process"):
                    get_vault_singleton()
                held.stop()
                await _background_work()
            assert service.startup_error is None
            assert get_vault_singleton() is service.vault
        finally:
            held.stop()
            await service.stop()
        ((level, args),) = _logged(caplog, "vault_unavailable reason=index_busy")
        assert level == logging.ERROR
        assert isinstance(args, tuple)
        assert args[0] == str(index)
        assert len(_logged(caplog, "vault_available")) == 1

    async def test_a_service_stopped_before_that_leaves_the_index_free(
        self, tmp_path: Path
    ) -> None:
        index = tmp_path / "state" / "index.db"
        root = tmp_path / "vault"
        root.mkdir()
        held = Holder(index)
        try:
            service = Service(_config(root, index))
            await service.start()
            await service.stop()
            assert service.startup_error is not None
        finally:
            held.stop()
        Holder(index).stop()  # fails when the index still has an owner


@pytest.mark.medium
@pytest.mark.usefixtures("retry_at_once")
class TestTheWaitForAHeldIndex:
    """The attempts after the first run on another thread."""

    async def test_it_goes_on_while_the_index_is_held(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        vault = _stub_vault()
        _vaults(monkeypatch, BUSY, BUSY, BUSY, vault)
        service = Service(_config(tmp_path))
        with caplog.at_level(logging.INFO, logger=LOGGER):
            await service.start()
            await _background_work()
        assert service.vault is vault
        vault.start.assert_called_once_with()
        assert len(_logged(caplog, "vault_unavailable")) == 1
        # Another attempt is not another start (#1896).
        assert len(_logged(caplog, "sqlite_runtime")) == 1
        await service.stop()

    async def test_another_fault_ends_it_and_becomes_the_reason(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _vaults(monkeypatch, BUSY, RuntimeError("the disk went away"))
        service = Service(_config(tmp_path))
        with caplog.at_level(logging.ERROR, logger=LOGGER):
            await service.start()
            await _background_work()
        assert service.startup_error == "the disk went away"
        with pytest.raises(ConfigurationError, match="the disk went away"):
            get_vault_singleton()
        assert len(_logged(caplog, "vault_unavailable reason=open_failed")) == 1
        await service.stop()

    async def test_a_vault_that_does_not_start_is_logged_and_closed_at_the_stop(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        vault = _stub_vault()
        vault.start.side_effect = RuntimeError("no more threads")
        _vaults(monkeypatch, BUSY, vault)
        service = Service(_config(tmp_path))
        with caplog.at_level(logging.ERROR, logger=LOGGER):
            await service.start()
            await _background_work()
        assert len(_logged(caplog, "vault_start_failed")) == 1
        vault.close.assert_not_called()
        await service.stop()
        vault.close.assert_called_once_with()

    async def test_a_vault_built_after_the_stop_is_closed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        vault = _stub_vault()
        assert await _stop_during_a_build(tmp_path, monkeypatch, lambda: vault) == []
        vault.close.assert_called_once_with()

    async def test_a_build_that_fails_after_the_stop_leaves_nothing_to_close(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert await _stop_during_a_build(tmp_path, monkeypatch, _busy) == []


@pytest.mark.small
async def test_a_cancelled_build_leaves_nothing_to_close() -> None:
    """A stop leaves a running build alone, so no service test cancels one."""
    cancelled: asyncio.Future[Vault] = asyncio.get_running_loop().create_future()
    cancelled.cancel()
    domain._close_built_vault(cancelled)
