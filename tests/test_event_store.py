"""``build_event_store``: what it adds to the key-value store behind it.

Which backend a URL selects is ``build_kv_store``'s, tested in
``tests/test_kv_store.py``.
"""

from __future__ import annotations

import pytest
from key_value.aio.wrappers.prefix_collections import PrefixCollectionsWrapper

from markdown_vault_mcp._kv_store import build_event_store
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.server import ServerConfig


@pytest.mark.small
def test_events_live_under_their_own_prefix():
    """The event store's collections live under the ``events`` prefix."""
    store = build_event_store(ServerConfig(kv_store_url="memory://"))
    storage = store._storage  # type: ignore[attr-defined]
    assert isinstance(storage, PrefixCollectionsWrapper)
    assert storage.prefix == "events"


@pytest.mark.small
def test_kv_store_url_reaches_the_project_config(monkeypatch):
    """The project's own environment prefix fills ``config.server``."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", "/tmp/vault")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_KV_STORE_URL", "memory://")
    assert ProjectConfig.from_env().server.kv_store_url == "memory://"


@pytest.mark.medium
class TestFileEventStorePersistence:
    """Integration test: events persist across EventStore recreations."""

    async def test_file_store_survives_restart(self, tmp_path):
        """Store an event, recreate the store, verify the event is retrievable."""
        store_dir = tmp_path / "events"
        url = f"file://{store_dir}"

        # First store instance — write an event (None message = priming event)
        store1 = build_event_store(ServerConfig(event_store_url=url))
        stream_id = "test-session-1"
        event_id = await store1.store_event(stream_id, None)
        assert event_id  # UUID string returned

        # Second store instance — same path, simulating restart
        store2 = build_event_store(ServerConfig(event_store_url=url))
        # Verify the event is retrievable by replaying after it
        replayed_events: list = []

        async def collect(event_id: str, data: dict | None) -> None:
            replayed_events.append((event_id, data))

        result_stream = await store2.replay_events_after(event_id, collect)
        # The stream should be found (returns stream_id, not None)
        assert result_stream == stream_id
