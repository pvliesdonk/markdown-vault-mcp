"""Tests for the size markers and the small-test guard in ``tests/fixtures/size_guard.py``."""

from __future__ import annotations

import asyncio
import builtins
import mimetypes
import multiprocessing.process
import os
import socket
import subprocess
import threading
import time
import tomllib
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
# pytest-playwright keeps a process-global assertion scope, which an
# in-process inner run would nest; the inner runs need no browser.
# pytest-randomly would shuffle the inner runs, whose collection order the
# selection test asserts.
_GUARD = (
    "-p",
    "tests.fixtures.size_guard",
    "-p",
    "no:playwright",
    "-p",
    "no:randomly",
)

# Captured at import, before any guarded phase runs.
_ORIGINALS = {
    "subprocess.Popen.__init__": subprocess.Popen.__init__,
    "socket.socket.__init__": socket.socket.__init__,
    "socket.socket.connect": socket.socket.connect,
    "socket.socket.connect_ex": socket.socket.connect_ex,
    "threading.Thread.start": threading.Thread.start,
    "time.sleep": time.sleep,
    "os.system": os.system,
    "multiprocessing.process.BaseProcess.start": (
        multiprocessing.process.BaseProcess.start
    ),
    "builtins.open": builtins.open,
    "os.open": os.open,
    "os.mkdir": os.mkdir,
    "os.listdir": os.listdir,
}


def _current() -> dict[str, object]:
    return {
        "subprocess.Popen.__init__": subprocess.Popen.__init__,
        "socket.socket.__init__": socket.socket.__init__,
        "socket.socket.connect": socket.socket.connect,
        "socket.socket.connect_ex": socket.socket.connect_ex,
        "threading.Thread.start": threading.Thread.start,
        "time.sleep": time.sleep,
        "os.system": os.system,
        "multiprocessing.process.BaseProcess.start": (
            multiprocessing.process.BaseProcess.start
        ),
        "builtins.open": builtins.open,
        "os.open": os.open,
        "os.mkdir": os.mkdir,
        "os.listdir": os.listdir,
    }


@pytest.fixture
def inner(pytester: pytest.Pytester) -> pytest.Pytester:
    """A pytester project configured with this repository's markers."""
    config = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text())
    markers = config["tool"]["pytest"]["ini_options"]["markers"]
    lines = "\n".join(f"    {marker}" for marker in markers)
    pytester.makeini(
        f"[pytest]\naddopts = --strict-markers\nasyncio_mode = auto\nasyncio_default_fixture_loop_scope = function\nmarkers =\n{lines}\n"
    )
    return pytester


_PROHIBITED = {
    "subprocess": (
        "subprocess.run(['true'])",
        "started a subprocess (subprocess.Popen)",
    ),
    "os_system": ("os.system('true')", "started a subprocess (os.system)"),
    "inet_socket": (
        "socket.socket(socket.AF_INET, socket.SOCK_STREAM)",
        "opened a network socket",
    ),
    "inet6_socket": (
        "socket.socket(socket.AF_INET6, socket.SOCK_STREAM)",
        "opened a network socket",
    ),
    "thread": (
        "threading.Thread(target=lambda: None).start()",
        "started a thread (threading.Thread.start)",
    ),
    "sleep": ("time.sleep(0)", "slept (time.sleep)"),
    # Under the forkserver start method (Linux default from Python 3.14) a
    # process starts without os.fork, so the guard must refuse it itself.
    "multiprocessing": (
        "p = multiprocessing.Process(target=print); p.start(); p.join()",
        "started a subprocess (multiprocessing.Process.start)",
    ),
    "write_file": ("open('out.txt', 'w').close()", "opened a file (open 'out.txt'"),
    "read_file": ("open('tox.ini').read()", "opened a file (open 'tox.ini'"),
    "pathlib_write": (
        "pathlib.Path('out.txt').write_text('x')",
        "opened a file (open PosixPath('out.txt')",
    ),
    "temp_file": ("os.close(tempfile.mkstemp()[0])", "opened a file (os.open"),
    "make_folder": (
        "os.makedirs('made', exist_ok=True)",
        "changed the disk (os.mkdir)",
    ),
    "list_folder": ("os.listdir('.')", "listed a folder (os.listdir '.')"),
    "list_cwd": ("os.scandir(None)", "listed a folder (os.scandir '.')"),
}

_IMPORTS = (
    "import multiprocessing, os, pathlib, socket, subprocess, tempfile, threading, time\n"
    "import pytest\n"
)


@pytest.mark.medium
@pytest.mark.parametrize("action", sorted(_PROHIBITED))
def test_small_test_fails_on_prohibited_action(
    inner: pytest.Pytester, action: str
) -> None:
    statement, message = _PROHIBITED[action]
    inner.makepyfile(
        f"{_IMPORTS}\n@pytest.mark.small\ndef test_it():\n    {statement}\n"
    )

    result = inner.runpytest(*_GUARD)

    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines([f"*small test {message}*"])
    assert _current() == _ORIGINALS


@pytest.mark.medium
def test_unmarked_and_medium_tests_may_do_prohibited_actions(
    inner: pytest.Pytester,
) -> None:
    body = "".join(f"    {statement}\n" for statement, _ in _PROHIBITED.values())
    inner.makepyfile(
        f"{_IMPORTS}\ndef test_unmarked():\n{body}\n"
        f"@pytest.mark.medium\ndef test_medium():\n{body}"
    )

    result = inner.runpytest(*_GUARD)

    result.assert_outcomes(passed=2)


@pytest.mark.medium
def test_small_tests_may_read_code_and_installed_files(inner: pytest.Pytester) -> None:
    inner.makepyfile(
        f"""{_IMPORTS}
import markdown_vault_mcp

@pytest.mark.small
def test_reads():
    with open(os.__file__) as stdlib_source:
        assert stdlib_source.read(1)
    with open(markdown_vault_mcp.__file__) as own_source:
        assert own_source.read(1)
    assert os.listdir(os.path.dirname(os.__file__))
    read_end, write_end = os.pipe()
    with open(read_end, "rb") as pipe, open(write_end, "wb") as feed:
        feed.write(b"x")
"""
    )

    result = inner.runpytest(*_GUARD)

    result.assert_outcomes(passed=1)


@pytest.mark.medium
def test_a_small_test_may_look_up_a_package_version(inner: pytest.Pytester) -> None:
    # The lookup lists each `sys.path` folder it has not listed since the
    # folder last changed, this one among them.
    folder = inner.mkdir("on_the_path")
    inner.makepyfile(
        f"""{_IMPORTS}
from importlib.metadata import version

@pytest.mark.small
def test_version(monkeypatch):
    monkeypatch.syspath_prepend({str(folder)!r})
    assert version("pytest")

@pytest.mark.small
def test_listing_it_directly():
    os.listdir({str(folder)!r})
"""
    )

    result = inner.runpytest(*_GUARD)

    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(["*listed a folder (os.listdir*on_the_path*"])


@pytest.mark.medium
def test_a_small_test_may_not_use_tmp_path(inner: pytest.Pytester) -> None:
    inner.makepyfile(
        f"{_IMPORTS}\n@pytest.mark.small\ndef test_it(tmp_path):\n    pass\n"
    )

    result = inner.runpytest(*_GUARD)

    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*small test changed the disk (os.mkdir)*"])


@pytest.mark.medium
def test_session_fixtures_may_write_but_small_tests_may_not_read_it(
    inner: pytest.Pytester,
) -> None:
    inner.makepyfile(
        f"""{_IMPORTS}
@pytest.fixture(scope="session")
def written(tmp_path_factory):
    path = tmp_path_factory.mktemp("shared") / "note.md"
    path.write_text("x")
    return path

@pytest.mark.small
def test_it(written):
    written.read_text()
"""
    )

    result = inner.runpytest(*_GUARD)

    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*small test opened a file (open *note.md*"])


@pytest.mark.medium  # writes the inner test file and the MIME table
def test_a_small_test_may_guess_a_mime_type_first(
    inner: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one-time load happens before it, whichever test runs first."""
    table = inner.makefile(".types", known="image/x-known known\n")
    monkeypatch.setattr(mimetypes, "knownfiles", [str(table)])
    # What guess_type() loads the table for; this process has loaded one.
    monkeypatch.setattr(mimetypes, "_db", None)
    inner.makepyfile("""
import mimetypes
import pytest

@pytest.mark.small
def test_it():
    assert mimetypes.guess_type("a.known") == ("image/x-known", None)
""")
    inner.runpytest(*_GUARD).assert_outcomes(passed=1)


@pytest.mark.medium
def test_connecting_an_existing_network_socket_fails(inner: pytest.Pytester) -> None:
    inner.makepyfile(
        f"""{_IMPORTS}
SOCK = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

@pytest.mark.small
def test_it():
    SOCK.connect_ex(("127.0.0.1", 9))
"""
    )

    result = inner.runpytest(*_GUARD)

    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*small test connected a network socket*"])


@pytest.mark.medium
def test_violation_in_fixture_setup_errors_the_test(inner: pytest.Pytester) -> None:
    inner.makepyfile(
        f"""{_IMPORTS}
@pytest.fixture
def napping():
    time.sleep(0)

@pytest.mark.small
def test_it(napping):
    pass
"""
    )

    result = inner.runpytest(*_GUARD)

    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*small test slept (time.sleep)*"])


@pytest.mark.medium
def test_threads_already_running_are_not_refused(inner: pytest.Pytester) -> None:
    inner.makepyfile(
        f"""{_IMPORTS}
GO = threading.Event()
SLEPT = []

def worker():
    GO.wait(5)
    time.sleep(0)
    SLEPT.append(True)

WORKER = threading.Thread(target=worker)
WORKER.start()

@pytest.mark.small
def test_it():
    GO.set()
    WORKER.join(5)
    assert SLEPT == [True]
"""
    )

    result = inner.runpytest(*_GUARD)

    result.assert_outcomes(passed=1)


@pytest.mark.medium
def test_catching_exception_does_not_hide_a_violation(inner: pytest.Pytester) -> None:
    inner.makepyfile(
        f"""{_IMPORTS}
@pytest.mark.small
def test_it():
    try:
        time.sleep(0)
    except Exception:
        pass
"""
    )

    result = inner.runpytest(*_GUARD)

    result.assert_outcomes(failed=1)


@pytest.mark.medium
def test_small_tests_that_stay_in_process_pass(inner: pytest.Pytester) -> None:
    inner.makepyfile(
        f"""{_IMPORTS}
import asyncio

@pytest.mark.small
def test_computation():
    assert sorted([3, 1, 2]) == [1, 2, 3]

@pytest.mark.small
def test_unix_socket():
    socket.socket(socket.AF_UNIX, socket.SOCK_STREAM).close()

@pytest.mark.small
def test_unix_socket_pair():
    left, right = socket.socketpair()
    left.close()
    right.close()

@pytest.mark.small
async def test_event_loop():
    await asyncio.sleep(0)
    assert asyncio.get_running_loop().is_running()
"""
    )

    result = inner.runpytest(*_GUARD)

    result.assert_outcomes(passed=4)


@pytest.mark.medium
def test_guard_restores_originals_between_tests(inner: pytest.Pytester) -> None:
    inner.makepyfile(
        f"""{_IMPORTS}
ORIGINAL_SLEEP = time.sleep
ORIGINAL_START = threading.Thread.start

@pytest.mark.small
def test_a_violates():
    time.sleep(0)

def test_b_sees_originals():
    assert time.sleep is ORIGINAL_SLEEP
    assert threading.Thread.start is ORIGINAL_START
"""
    )

    result = inner.runpytest(*_GUARD)

    result.assert_outcomes(failed=1, passed=1)
    assert _current() == _ORIGINALS


@pytest.mark.medium
@pytest.mark.parametrize(
    ("selection", "selected"),
    [
        ("small", ["test_small"]),
        ("not large", ["test_small", "test_medium", "test_unmarked"]),
    ],
)
def test_size_markers_select_tests(
    inner: pytest.Pytester, selection: str, selected: list[str]
) -> None:
    inner.makepyfile(
        """import pytest

@pytest.mark.small
def test_small():
    pass

@pytest.mark.medium
def test_medium():
    pass

@pytest.mark.large
def test_large():
    pass

def test_unmarked():
    pass
"""
    )

    result = inner.runpytest(*_GUARD, "-m", selection, "--collect-only", "-q")

    collected = [line.rsplit("::", 1)[1] for line in result.outlines if "::" in line]
    assert collected == selected


@pytest.mark.small
def test_small_marker_is_registered_in_this_suite() -> None:
    assert sorted([3, 1, 2]) == [1, 2, 3]


@pytest.mark.small
async def test_small_async_test_runs_under_this_suite_event_loop() -> None:
    await asyncio.sleep(0)
    assert asyncio.get_running_loop().is_running()
