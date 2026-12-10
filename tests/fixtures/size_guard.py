"""Pytest plugin that fails a test marked ``small`` when it leaves one process and one thread.

A small test (``docs/design/design.md`` § Testing Strategy, "Test sizes") may
not start a subprocess, open a network socket, start a thread or sleep.
During the setup and call phases of a test marked ``small``, this plugin
replaces the calls that do those things with ones that fail the test, naming
the prohibited action. Everything is restored when the phase ends, whether
the test passed or failed. Tests without the marker are not affected.

The guard patches class attributes where it can (``subprocess.Popen.__init__``,
``threading.Thread.start``, ``socket.socket.__init__``,
``multiprocessing.process.BaseProcess.start``), so it also catches callers
that imported the name directly. ``os.spawn*`` is covered on POSIX, where it
starts its process through the patched ``os.fork``. It does not see:

- disk access, which waits for the in-memory filesystem fake;
- ``time.sleep`` bound by ``from time import sleep`` before the test ran;
- threads started through ``_thread`` directly;
- the teardown phase;
- calls from threads other than the test's own, such as an xdist channel.

Unix-domain sockets are allowed, and so is wrapping a descriptor that
already exists: asyncio's event loop opens a socket pair for its self-pipe,
so a small async test keeps working.
"""

from __future__ import annotations

import multiprocessing.process
import os
import socket
import subprocess
import threading
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, NoReturn

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator

_NETWORK_FAMILIES = frozenset({socket.AF_INET, socket.AF_INET6})
_ADVICE = (
    "mark the test medium, or replace the collaborator with a double "
    "from tests/fixtures/"
)

# Module-level process starters, patched when the platform has them.
# subprocess.Popen does not go through these, so it is patched separately.
_OS_PROCESS_STARTERS = ("fork", "forkpty", "system", "posix_spawn", "posix_spawnp")


def _fail(action: str) -> NoReturn:
    """Fail the running small test for attempting *action*.

    ``pytest.fail`` raises a ``BaseException``, so code under test that
    catches ``Exception`` cannot swallow the failure.

    Args:
        action: What the test attempted, as it appears in the message.
    """
    pytest.fail(f"small test {action}; {_ADVICE}", pytrace=True)


def _refuse(
    action: str, original: Callable[..., Any], owner: int
) -> Callable[..., Any]:
    """Return a replacement for *original* that fails the test for *action*.

    Only the test's own thread is refused: the patch is process-wide, and a
    thread that was already running (an xdist channel, a leftover writer)
    keeps the original.

    Args:
        action: What the test attempted, as it appears in the message.
        original: The callable being replaced.
        owner: ``threading.get_ident()`` of the thread running the test.

    Returns:
        A callable that fails the test on *owner* and calls *original* elsewhere.
    """

    def refused(*args: Any, **kwargs: Any) -> Any:
        if threading.get_ident() == owner:
            _fail(action)
        return original(*args, **kwargs)

    return refused


def _guard_socket(patcher: pytest.MonkeyPatch, owner: int) -> None:
    """Refuse creating or connecting an AF_INET or AF_INET6 socket on *owner*.

    Args:
        patcher: The monkeypatch that restores the originals.
        owner: ``threading.get_ident()`` of the thread running the test.
    """
    original_init = socket.socket.__init__
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def on_owner(family: int) -> bool:
        return family in _NETWORK_FAMILIES and threading.get_ident() == owner

    def guarded_init(
        self: socket.socket,
        family: int = -1,
        type: int = -1,
        proto: int = -1,
        fileno: int | None = None,
    ) -> None:
        # socket.socket defaults an unspecified family to AF_INET when it
        # does not wrap an existing descriptor.
        resolved = socket.AF_INET if family == -1 else family
        if fileno is None and on_owner(resolved):
            _fail(f"opened a network socket (socket.socket, family {resolved!r})")
        original_init(self, family, type, proto, fileno)

    def guarded_connect(self: socket.socket, address: Any) -> None:
        if on_owner(self.family):
            _fail(f"connected a network socket (socket.connect to {address!r})")
        original_connect(self, address)

    def guarded_connect_ex(self: socket.socket, address: Any) -> int:
        if on_owner(self.family):
            _fail(f"connected a network socket (socket.connect_ex to {address!r})")
        return original_connect_ex(self, address)

    patcher.setattr(socket.socket, "__init__", guarded_init)
    patcher.setattr(socket.socket, "connect", guarded_connect)
    patcher.setattr(socket.socket, "connect_ex", guarded_connect_ex)


def _install(patcher: pytest.MonkeyPatch) -> None:
    """Replace every prohibited call with one that fails the test.

    Args:
        patcher: The monkeypatch that restores the originals.
    """
    owner = threading.get_ident()
    targets: list[tuple[object, str, str]] = [
        (subprocess.Popen, "__init__", "started a subprocess (subprocess.Popen)"),
        (threading.Thread, "start", "started a thread (threading.Thread.start)"),
        (time, "sleep", "slept (time.sleep)"),
        # Every start method goes through BaseProcess.start; forkserver, the
        # Linux default from Python 3.14, starts a process without os.fork.
        (
            multiprocessing.process.BaseProcess,
            "start",
            "started a subprocess (multiprocessing.Process.start)",
        ),
    ]
    targets += [
        (os, name, f"started a subprocess (os.{name})")
        for name in _OS_PROCESS_STARTERS
        if hasattr(os, name)
    ]
    for target, name, action in targets:
        patcher.setattr(target, name, _refuse(action, getattr(target, name), owner))
    _guard_socket(patcher, owner)


@contextmanager
def _phase(item: pytest.Item) -> Iterator[None]:
    """Replace the prohibited calls for one test phase, if *item* is small.

    Args:
        item: The test item whose phase is running.

    Yields:
        Nothing; the originals are restored when the block exits.
    """
    if item.get_closest_marker("small") is None:
        yield
        return
    patcher = pytest.MonkeyPatch()
    _install(patcher)
    try:
        yield
    finally:
        patcher.undo()


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> Generator[None, None, None]:
    """Guard the fixture setup of a small test.

    Args:
        item: The test item being set up.

    Yields:
        Control to the remaining setup hooks.
    """
    with _phase(item):
        return (yield)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_call(item: pytest.Item) -> Generator[None, None, None]:
    """Guard the body of a small test.

    Args:
        item: The test item being run.

    Yields:
        Control to the remaining call hooks.
    """
    with _phase(item):
        return (yield)
