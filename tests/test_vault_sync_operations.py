"""What a vault offers its callers to synchronise it (#3199).

What a pull or a push does is the store's, and is tested there. These tests
cover the way from the vault to its store.
"""

from __future__ import annotations

from datetime import UTC, datetime
from subprocess import CalledProcessError
from typing import TYPE_CHECKING, Any
from unittest.mock import create_autospec

import pytest

from markdown_vault_core.git import GitWriteStrategy, VersionedStore
from markdown_vault_core.git.health import SyncHealthTracker
from markdown_vault_core.vault import Vault

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

# Medium: a vault opens its index and starts its writer thread.
pytestmark = pytest.mark.medium


@pytest.fixture
def vault_on(tmp_path: Path) -> Iterator[Callable[[Any], Vault]]:
    """Build vaults over a given store, and close them afterwards."""
    opened: list[Vault] = []

    def build(store: Any) -> Vault:
        opened.append(Vault(source_dir=tmp_path, git_strategy=store))
        return opened[-1]

    yield build
    for vault in opened:
        vault.close()


@pytest.mark.parametrize("managed", [True, False])
def test_a_vault_says_whether_it_keeps_a_copy_of_a_remote(
    vault_on: Callable[[Any], Vault], managed: bool
) -> None:
    store = create_autospec(VersionedStore, instance=True, is_managed=managed)

    assert vault_on(store).is_managed is managed


@pytest.mark.parametrize("operation", ["force_pull", "force_push"])
@pytest.mark.parametrize(
    ("arguments", "dry_run"), [({}, False), ({"dry_run": True}, True)]
)
def test_a_dry_run_reaches_the_store(
    vault_on: Callable[[Any], Vault],
    operation: str,
    arguments: dict[str, bool],
    dry_run: bool,
) -> None:
    """Lost on the way, a preview would change the vault or the remote."""
    store = create_autospec(VersionedStore, instance=True)

    result = getattr(vault_on(store), operation)(**arguments)

    asked = getattr(store, operation)
    asked.assert_called_once_with(dry_run=dry_run)
    assert result is asked.return_value


def test_a_vault_reports_what_its_store_observed(
    vault_on: Callable[[Any], Vault],
) -> None:
    tracker = SyncHealthTracker()
    tracker.push_failed("failed", "what the engine said")
    store = create_autospec(GitWriteStrategy, instance=True)
    store.sync_health.side_effect = tracker.snapshot

    health = vault_on(store).sync_health()

    assert health is not None
    assert health.reason == "failed"


def test_a_store_that_cannot_report_health_reports_nothing(
    vault_on: Callable[[Any], Vault],
) -> None:
    """The versioned-store interface does not ask for a health report."""
    store = create_autospec(VersionedStore, instance=True)

    assert vault_on(store).sync_health() is None


def test_a_vault_says_when_its_store_last_synchronized(
    vault_on: Callable[[Any], Vault],
) -> None:
    when = datetime(2026, 1, 1, tzinfo=UTC)
    store = create_autospec(
        GitWriteStrategy, instance=True, synchronizes=True, last_synchronized=when
    )
    vault = vault_on(store)

    assert vault.synchronizes is True
    assert vault.last_synchronized == when


def test_a_store_that_does_not_date_its_exchanges_makes_no_claim(
    vault_on: Callable[[Any], Vault],
) -> None:
    """The versioned-store interface does not ask for the date."""
    vault = vault_on(create_autospec(VersionedStore, instance=True))

    assert vault.synchronizes is False
    assert vault.last_synchronized is None


def test_only_a_strict_caller_hears_that_the_revision_cannot_be_read(
    vault_on: Callable[[Any], Vault],
) -> None:
    store = create_autospec(VersionedStore, instance=True)
    store.current_revision.side_effect = CalledProcessError(128, "git")
    vault = vault_on(store)

    assert vault.current_revision() is None
    with pytest.raises(CalledProcessError):
        vault.current_revision(strict=True)
