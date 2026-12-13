"""Virtual event-loop time for small asyncio tests (#2889).

A test that requests :func:`virtual_loop_time` runs on looptime's virtual
clock: whenever the event loop would wait, it moves its own time on instead,
so ``asyncio.sleep``, ``asyncio.wait(timeout=)`` and ``loop.time()`` cost no
real time. Nothing else is faked; ``time.monotonic()`` and ``time.time()``
stay real.

looptime's own pytest plugin is switched off (``-p no:looptime_plugin``
and its two sibling entry points, in the pytest configuration): it inspects every test, and for a synchronous one it
calls ``get_event_loop()``, whose DeprecationWarning fails this suite. The
fixture patches the running loop itself instead, and only for the tests that
ask for it.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import looptime
import pytest

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


@pytest.fixture
async def virtual_loop_time() -> AsyncIterator[asyncio.AbstractEventLoop]:
    """Run the rest of the test on virtual loop time; yields the loop."""
    running = asyncio.get_running_loop()
    # Start virtual time where real time is, so loop time never goes back.
    loop = looptime.patch_event_loop(running, start=running.time(), _enabled=False)
    with loop.looptime_enabled():
        yield loop
