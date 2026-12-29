"""Pytest plugin that fails a test marked ``small`` when it leaves one process and one thread.

A small test (``docs/design/design.md`` § Testing Strategy, "Test sizes") may
not start a subprocess, open a network socket, start a thread, sleep or touch
the disk.
During the setup and call phases of a test marked ``small``, this plugin
replaces the calls that do those things with ones that fail the test, naming
the prohibited action. Everything is restored when the phase ends, whether
the test passed or failed. Tests without the marker are not affected.

The guard patches class attributes where it can (``subprocess.Popen.__init__``,
``threading.Thread.start``, ``socket.socket.__init__``,
``multiprocessing.process.BaseProcess.start``), so it also catches callers
that imported the name directly. ``os.spawn*`` is covered on POSIX, where it
starts its process through the patched ``os.fork``.

Disk access is refused where a file is opened (``open``, ``io.open``,
``os.open``), a folder is listed (``os.scandir``, ``os.listdir``) or the tree
changes (``os.mkdir``, ``os.unlink``, ``os.remove``, ``os.rmdir``,
``os.rename``, ``os.replace``), so ``pathlib`` is covered too. Reading the
interpreter's files, installed packages, this package's own files and any
``.py`` source stays allowed, and so do an open of an existing descriptor and
the folders ``importlib.metadata`` lists to look up a package's version.
Session-scoped fixtures set up without the disk check: they are shared
infrastructure, built once, such as pytest's base temporary directory and the
system's MIME types, which this plugin creates and loads up front. A small
test that reads what such a fixture wrote is still refused. It does not see:

- ``os.stat`` and the calls built on it (``Path.exists``, ``Path.resolve``);
- SQLite opening a database file, which does not go through Python's ``open``;
- ``time.sleep`` bound by ``from time import sleep`` before the test ran;
- threads started through ``_thread`` directly;
- the teardown phase;
- calls from threads other than the test's own, such as an xdist channel.

Unix-domain sockets are allowed, and so is wrapping a descriptor that
already exists: asyncio's event loop opens a socket pair for its self-pipe,
so a small async test keeps working.
"""

from __future__ import annotations

import builtins
import functools
import io
import mimetypes
import multiprocessing.process
import os
import socket
import subprocess
import sys
import sysconfig
import threading
import time
from contextlib import contextmanager
from pathlib import Path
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


# Flags of an os.open call that writes or creates.
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

# os functions that change the tree, and those that list a folder.
_TREE_CHANGES = ("mkdir", "unlink", "remove", "rmdir", "rename", "replace")
_LISTINGS = ("scandir", "listdir")


@functools.cache
def _read_only_roots() -> tuple[Path, ...]:
    """Return the folders a small test may read: interpreter, packages, this package.

    Returns:
        Absolute folder paths.
    """
    import markdown_vault_mcp

    paths = sysconfig.get_paths()
    roots = {
        sys.prefix,
        sys.base_prefix,
        paths["stdlib"],
        paths["purelib"],
        paths["platlib"],
        Path(markdown_vault_mcp.__file__).parent,
    }
    return tuple(Path(root).absolute() for root in roots)


def _readable(target: Any) -> bool:
    """Whether a small test may read *target*: code, or a file it already holds.

    Args:
        target: The path or descriptor passed to ``open`` or ``os.open``.

    Returns:
        ``True`` for a descriptor, a ``.py`` file, or a file under a
        read-only root.
    """
    if isinstance(target, int):
        return True
    try:
        # absolute(), not resolve(): no filesystem calls inside the guard.
        path = Path(os.fsdecode(target)).absolute()
    except TypeError:
        return True
    return path.suffix == ".py" or any(
        path.is_relative_to(root) for root in _read_only_roots()
    )


def _asked_by_importlib() -> bool:
    """Whether the guarded call this runs in was made by ``importlib``.

    ``importlib.metadata`` lists every folder on ``sys.path`` to find an
    installed package's version, and lists one again once it has changed.
    ``sys.path`` holds folders of this repository too, such as ``scripts``
    when a test module has put it there.

    Returns:
        ``True`` when the caller of the guarded function is ``importlib``.
    """
    caller = sys._getframe(2).f_globals.get("__name__", "")
    return caller.partition(".")[0] == "importlib"


def _guard_disk(patcher: pytest.MonkeyPatch, owner: int) -> None:
    """Refuse opening, listing or changing files on *owner*, except reads it may make.

    Args:
        patcher: The monkeypatch that restores the originals.
        owner: ``threading.get_ident()`` of the thread running the test.
    """
    original_open = builtins.open
    original_os_open = os.open

    def on_owner() -> bool:
        return threading.get_ident() == owner

    def guarded_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        # A descriptor is already open: wrapping it touches no disk.
        writes = not isinstance(file, int) and any(flag in mode for flag in "wax+")
        if on_owner() and (writes or not _readable(file)):
            _fail(f"opened a file (open {file!r}, mode {mode!r})")
        return original_open(file, mode, *args, **kwargs)

    def guarded_os_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if on_owner() and (flags & _WRITE_FLAGS or not _readable(path)):
            _fail(f"opened a file (os.open {path!r})")
        return original_os_open(path, flags, *args, **kwargs)

    patcher.setattr(builtins, "open", guarded_open)
    patcher.setattr(io, "open", guarded_open)
    patcher.setattr(os, "open", guarded_os_open)
    for name in _TREE_CHANGES:
        patcher.setattr(
            os, name, _refuse(f"changed the disk (os.{name})", getattr(os, name), owner)
        )
    for name in _LISTINGS:
        original = getattr(os, name)

        def listing(
            path: Any = ".", *, _original: Any = original, _name: str = name
        ) -> Any:
            # None means the working directory, as "." does.
            where = "." if path is None else path
            if on_owner() and not (_readable(where) or _asked_by_importlib()):
                _fail(f"listed a folder (os.{_name} {where!r})")
            return _original(path)

        patcher.setattr(os, name, listing)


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


class _DiskGuard:
    """The disk check of the running phase, which session fixtures suspend.

    Attributes:
        patcher: The monkeypatch holding the disk check, or ``None`` when no
            small test's phase is running or the check is suspended.
        owner: ``threading.get_ident()`` of the thread running the test.
    """

    patcher: pytest.MonkeyPatch | None = None
    owner: int = 0

    @classmethod
    def install(cls, owner: int) -> None:
        """Start the disk check for the thread *owner*."""
        cls.owner = owner
        cls.patcher = pytest.MonkeyPatch()
        _guard_disk(cls.patcher, owner)

    @classmethod
    def remove(cls) -> bool:
        """Stop the disk check; return whether one was running."""
        if cls.patcher is None:
            return False
        cls.patcher.undo()
        cls.patcher = None
        return True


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
    _DiskGuard.install(threading.get_ident())
    try:
        yield
    finally:
        _DiskGuard.remove()
        patcher.undo()


@pytest.hookimpl(wrapper=True)
def pytest_fixture_setup(
    fixturedef: pytest.FixtureDef[Any],
) -> Generator[None, Any, Any]:
    """Set up a session-scoped fixture without the disk check.

    Args:
        fixturedef: The fixture being set up.

    Yields:
        Control to the fixture's setup.
    """
    if fixturedef.scope != "session" or not _DiskGuard.remove():
        return (yield)
    owner = _DiskGuard.owner
    try:
        return (yield)
    finally:
        _DiskGuard.install(owner)


@pytest.fixture(scope="session", autouse=True)
def _size_guard_basetemp(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Create pytest's base temporary directory before any small test runs.

    Other autouse fixtures ask for it on every test; creating it here, in a
    session fixture, keeps that one-time write out of a small test's phase.
    """
    tmp_path_factory.getbasetemp()


@pytest.fixture(scope="session", autouse=True)
def _size_guard_mime_types() -> None:
    """Load the system's MIME types before any small test runs.

    ``mimetypes`` reads ``/etc/mime.types`` and its like on first use, once per
    process, so that read would fail whichever small test asked first.
    """
    mimetypes.init()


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
