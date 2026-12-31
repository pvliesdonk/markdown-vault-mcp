"""The real clock and the fake pass one contract (#2860)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from markdown_vault_core._clock import SYSTEM_CLOCK, Clock
from tests.fixtures.clock import FakeClock
from tests.fixtures.clock_contract import ClockContract


@pytest.mark.medium  # the real clock really sleeps
class TestSystemClock(ClockContract):
    @pytest.fixture
    def clock(self) -> Clock:
        return SYSTEM_CLOCK


@pytest.mark.small
class TestFakeClock(ClockContract):
    @pytest.fixture
    def clock(self) -> Clock:
        return FakeClock()


@pytest.mark.small
def test_the_fake_records_each_sleep_and_advances_only_when_asked() -> None:
    clock = FakeClock(datetime(2026, 3, 1, tzinfo=UTC))
    clock.sleep(0.5)
    clock.advance(2.0)
    clock.sleep(-1.0)
    assert clock.sleeps == [0.5, -1.0]
    assert clock.monotonic() == 2.5
    assert clock.now() == datetime(2026, 3, 1, 0, 0, 2, 500000, tzinfo=UTC)


@pytest.mark.small
def test_the_fake_refuses_a_naive_start_and_going_back() -> None:
    with pytest.raises(ValueError, match="aware"):
        FakeClock(datetime(2026, 3, 1))
    with pytest.raises(ValueError, match="back"):
        FakeClock().advance(-1.0)
