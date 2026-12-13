"""Virtual loop time keeps the asyncio timing a unit relies on (#2889).

A small test runs its asyncio deadlines on the ``virtual_loop_time`` fixture
(``tests/fixtures/loop_time.py``), which fast-forwards the event loop's own
clock. These cases run once on a real loop and once on virtual time, so the
fake cannot promise timing the real loop does not give.
"""

from __future__ import annotations

import asyncio

import pytest

_WAIT_S = 0.05


class LoopTimeContract:
    """The asyncio timing behaviour units depend on."""

    async def test_sleep_moves_loop_time_on_by_at_least_the_wait(self) -> None:
        loop = asyncio.get_running_loop()
        before = loop.time()
        await asyncio.sleep(_WAIT_S)
        assert loop.time() - before >= _WAIT_S

    async def test_a_wait_returns_what_is_still_pending_at_its_timeout(self) -> None:
        slow = asyncio.ensure_future(asyncio.sleep(10 * _WAIT_S))
        done, pending = await asyncio.wait({slow}, timeout=_WAIT_S)
        assert (done, pending) == (set(), {slow})
        slow.cancel()

    async def test_wait_for_raises_timeout_and_cancels_the_work(self) -> None:
        slow = asyncio.ensure_future(asyncio.sleep(10 * _WAIT_S))
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(slow, timeout=_WAIT_S)
        assert slow.cancelled()

    async def test_sleepers_wake_in_due_order(self) -> None:
        woke: list[str] = []

        async def sleeper(name: str, delay: float) -> None:
            await asyncio.sleep(delay)
            woke.append(name)

        await asyncio.gather(sleeper("late", 2 * _WAIT_S), sleeper("early", _WAIT_S))
        assert woke == ["early", "late"]


@pytest.mark.medium  # waits in real time
class TestRealLoop(LoopTimeContract):
    pass


@pytest.mark.small
@pytest.mark.usefixtures("virtual_loop_time")
class TestVirtualLoop(LoopTimeContract):
    pass
