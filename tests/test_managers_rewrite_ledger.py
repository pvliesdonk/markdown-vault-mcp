"""``LinkRewriteLedger``: which stale etags its record accounts for (#1492).

What a rename does with the answer is in ``test_managers_document_rename.py``.
"""

from __future__ import annotations

import pytest

from markdown_vault_core.managers._rewrite_ledger import LinkRewriteLedger
from tests.fixtures.clock import FakeClock

pytestmark = pytest.mark.small


def test_a_chain_of_rewrites_leads_back_to_the_etag() -> None:
    ledger = LinkRewriteLedger()
    ledger.record("b.md", "h0", "h1")
    ledger.record("b.md", "h1", "h2")
    assert ledger.rewrites_since("b.md", etag="h0", current="h2") == 2
    assert ledger.rewrites_since("b.md", etag="h1", current="h2") == 1
    assert ledger.rewrites_since("b.md", etag="h2", current="h2") == 0


@pytest.mark.parametrize(
    ("path", "etag", "current"),
    [
        ("b.md", "h0", "h2"),
        ("b.md", "h1", "h3"),
        ("a.md", "h1", "h2"),
    ],
    ids=["a change before it", "a change after it", "another note"],
)
def test_a_rewrite_accounts_for_no_other_change(
    path: str, etag: str, current: str
) -> None:
    ledger = LinkRewriteLedger()
    ledger.record("b.md", "h1", "h2")
    assert ledger.rewrites_since(path, etag=etag, current=current) is None


def test_a_note_renamed_away_and_back_ends_the_walk() -> None:
    ledger = LinkRewriteLedger()
    ledger.record("b.md", "h1", "h2")
    ledger.record("b.md", "h2", "h1")
    assert ledger.rewrites_since("b.md", etag="h0", current="h2") is None


def test_a_rewrite_counts_until_its_time_is_up() -> None:
    clock = FakeClock()
    ledger = LinkRewriteLedger(ttl_s=300.0, clock=clock.monotonic)
    ledger.record("b.md", "h0", "h1")
    clock.advance(300.0)
    assert ledger.rewrites_since("b.md", etag="h0", current="h1") == 1
    clock.advance(1.0)
    assert ledger.rewrites_since("b.md", etag="h0", current="h1") is None


def test_the_same_result_again_counts_from_then_on() -> None:
    clock = FakeClock()
    ledger = LinkRewriteLedger(ttl_s=300.0, clock=clock.monotonic)
    ledger.record("b.md", "h0", "h1")
    clock.advance(100.0)
    ledger.record("c.md", "h0", "h1")
    clock.advance(100.0)
    ledger.record("b.md", "h9", "h1")
    clock.advance(250.0)
    assert ledger.rewrites_since("b.md", etag="h0", current="h1") is None
    assert ledger.rewrites_since("b.md", etag="h9", current="h1") == 1
    # The one recorded in between is older now, and its time is up.
    assert ledger.rewrites_since("c.md", etag="h0", current="h1") is None


def test_a_full_record_drops_the_oldest() -> None:
    ledger = LinkRewriteLedger(capacity=2)
    for path in ("a.md", "b.md", "c.md"):
        ledger.record(path, "h0", "h1")
    held = {
        path: ledger.rewrites_since(path, etag="h0", current="h1")
        for path in ("a.md", "b.md", "c.md")
    }
    assert held == {"a.md": None, "b.md": 1, "c.md": 1}
