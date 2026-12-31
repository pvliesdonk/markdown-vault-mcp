"""One process writes a built-in vector store at a time (#1505 child 6a).

A lock belongs to an open file description, so a second description in this
process conflicts with the store's as another process's does. Most tests take
the other side of the lock that way (:func:`_held_elsewhere`, :func:`_is_free`).
The two that start a real process are the refusal itself and a killed writer.
"""

from __future__ import annotations

import contextlib
import fcntl
import logging
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core.exceptions import (
    StoreBusyError,
    StoreCorruptError,
    StoreUnavailableError,
)
from markdown_vault_core.stores import _writer_lock
from markdown_vault_core.stores.numpy_sidecar import NumpySidecarBackend
from markdown_vault_core.stores.sqlite_vectors import SqliteVectorBackend
from markdown_vault_core.types import ANY_TOKEN
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.vector_store_contract import IDENT, doc

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.medium  # the lock file and its lock are the behaviour

BACKENDS = {"numpy": NumpySidecarBackend, "sqlite": SqliteVectorBackend}
_ROOT = str(Path(__file__).resolve().parents[1])

_HOLDER = textwrap.dedent(
    """
    import sys
    from pathlib import Path
    from markdown_vault_core.stores.numpy_sidecar import NumpySidecarBackend
    from markdown_vault_core.stores.sqlite_vectors import SqliteVectorBackend
    from tests.fixtures.vector_store_contract import IDENT
    backend = {"numpy": NumpySidecarBackend, "sqlite": SqliteVectorBackend}[sys.argv[1]]
    store = backend().open(Path(sys.argv[2]), IDENT)
    print("held", flush=True)
    sys.stdin.readline()
    store.close()
    """
)


class Holder:
    """Another process holding a writer open on a base path."""

    def __init__(self, name: str, base: Path) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-c", _HOLDER, name, str(base)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            cwd=_ROOT,  # so ``tests.fixtures`` is this repository's
        )
        assert self.process.stdout is not None
        assert self.process.stdout.readline().strip() == "held"

    @property
    def pid(self) -> int:
        return self.process.pid

    def stop(self) -> None:
        if self.process.poll() is None:
            assert self.process.stdin is not None
            self.process.stdin.write("\n")
            self.process.stdin.flush()
        self.process.wait(timeout=30)

    def kill(self) -> None:
        self.process.kill()
        self.process.wait(timeout=30)


@contextlib.contextmanager
def _held_elsewhere(lock: Path, pid: int | None = None) -> Iterator[None]:
    """Hold *lock* through another open file description, naming *pid* in it."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if pid is not None:
            os.write(fd, f"{pid}\n".encode())
        yield
    finally:
        os.close(fd)


def _is_free(base: Path) -> bool:
    """Whether another process could take the lock of the store at *base* now."""
    fd = os.open(base.with_suffix(".lock"), os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)
    return True


@pytest.fixture(params=sorted(BACKENDS))
def name(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture
def base(tmp_path: Path) -> Path:
    return tmp_path / "emb"


def _backend(name: str) -> Any:
    return BACKENDS[name]()


def test_a_second_process_may_not_write(name: str, base: Path) -> None:
    holder = Holder(name, base)
    backend = _backend(name)
    try:
        with pytest.raises(StoreBusyError, match="stop that process first") as failure:
            backend.open(base, IDENT)
    finally:
        holder.stop()
    assert isinstance(failure.value, StoreUnavailableError)
    assert f"(pid {holder.pid})" in str(failure.value)


def test_a_fresh_store_may_not_be_written_beside_another_writer(
    name: str, base: Path
) -> None:
    backend = _backend(name)
    with _held_elsewhere(base.with_suffix(".lock")), pytest.raises(StoreBusyError):
        backend.open_fresh(base, IDENT)


def test_a_killed_writer_leaves_no_lock(name: str, base: Path) -> None:
    Holder(name, base).kill()
    store = _backend(name).open(base, IDENT)
    store.close()
    assert base.with_suffix(".lock").exists()  # never deleted, only unlocked


def test_one_process_never_blocks_itself(name: str, base: Path) -> None:
    backend = _backend(name)
    first = backend.open(base, IDENT)
    second = backend.open(base, IDENT)
    fresh = backend.open_fresh(base, IDENT)
    fresh.replace_document(doc("a.md", [[1, 0, 0]]), expected_token=ANY_TOKEN)
    first.close()
    assert not _is_free(base)  # two writers still hold it
    second.close()
    assert not _is_free(base)
    fresh.close()
    assert _is_free(base)  # free once the last one closed


def test_a_reader_is_never_blocked(name: str, base: Path) -> None:
    with _held_elsewhere(base.with_suffix(".lock")):
        reader = _backend(name).open(base, IDENT, owns_files=False)
        reader.close()


def test_a_failed_open_releases_the_lock(name: str, base: Path) -> None:
    base.with_suffix(".v2.json" if name == "numpy" else ".sqlite3").write_text(
        "{not json"
    )
    backend = _backend(name)
    with pytest.raises(StoreCorruptError):
        backend.open(base, IDENT)
    assert _is_free(base)


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores permissions"
)
def test_an_unlockable_directory_writes_as_before(
    name: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    folder = tmp_path / "ro"
    folder.mkdir()
    folder.chmod(0o555)
    try:
        with caplog.at_level(logging.DEBUG, logger="markdown_vault_core.stores"):
            store = _backend(name).open(folder / "emb", IDENT)
        assert store.count == 0
        store.close()
    finally:
        folder.chmod(0o755)
    assert [
        r.args for r in caplog.records if r.msg.startswith("writer_lock_skipped")
    ] == [(str(folder / "emb.lock"), "unwritable")]


def test_without_supported_api_the_writer_proceeds(
    name: str,
    base: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(_writer_lock, "fcntl", None)
    monkeypatch.setattr(_writer_lock, "msvcrt", None)
    with caplog.at_level(logging.DEBUG, logger="markdown_vault_core.stores"):
        _backend(name).open(base, IDENT).close()
    reasons = [
        r.args[1] for r in caplog.records if r.msg.startswith("writer_lock_skipped")
    ]
    assert reasons == ["unsupported"]


def test_the_lock_file_is_named_like_the_store(name: str, tmp_path: Path) -> None:
    store = _backend(name).open(tmp_path / "emb.npy", IDENT)
    store.close()
    assert (tmp_path / "emb.lock").is_file()  # with_suffix, as #819 names files


def test_the_holder_writes_its_pid(name: str, base: Path) -> None:
    store = _backend(name).open(base, IDENT)
    assert base.with_suffix(".lock").read_text() == f"{os.getpid()}\n"
    store.close()


def test_an_unclosed_store_releases_its_share_when_collected(
    name: str, base: Path
) -> None:
    import gc

    store = _backend(name).open(base, IDENT)
    del store
    gc.collect()
    assert _is_free(base)


def test_a_file_system_without_locks_writes_as_before(
    name: str,
    base: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import errno

    def no_locks(_fd: int, _op: int) -> None:
        raise OSError(errno.ENOLCK, "no locks available")

    monkeypatch.setattr(_writer_lock.fcntl, "flock", no_locks)
    with caplog.at_level(logging.DEBUG, logger="markdown_vault_core.stores"):
        _backend(name).open(base, IDENT).close()
    assert [
        r.args[1] for r in caplog.records if r.msg.startswith("writer_lock_skipped")
    ] == ["unwritable"]


def test_a_holder_that_wrote_no_pid_is_named_generically(name: str, base: Path) -> None:
    backend = _backend(name)
    with (
        _held_elsewhere(base.with_suffix(".lock")),
        pytest.raises(StoreBusyError, match=r"written by another process; stop"),
    ):
        backend.open(base, IDENT)


def test_a_fresh_open_that_fails_releases_the_lock(
    base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from markdown_vault_core.stores import numpy_sidecar

    def refused(_base: Path) -> int:
        raise PermissionError("stat refused")

    monkeypatch.setattr(numpy_sidecar, "_highest_seq", refused)
    base.parent.mkdir(parents=True, exist_ok=True)
    backend = NumpySidecarBackend()
    with pytest.raises(PermissionError):
        backend.open_fresh(base, IDENT)
    assert _is_free(base)


def test_a_writer_opened_before_its_directory_exists_is_locked(
    name: str, tmp_path: Path
) -> None:
    base = tmp_path / "not" / "yet" / "emb"
    store = _backend(name).open(base, IDENT)
    try:
        assert base.with_suffix(".lock").is_file()
        assert not _is_free(base)
    finally:
        store.close()


def test_a_slot_keeps_the_lock_while_it_swaps_in_a_fresh_store(
    name: str, base: Path
) -> None:
    from markdown_vault_core.managers._vector_slot import VectorStoreSlot

    seen: list[bool] = []
    real = BACKENDS[name]

    class Watching(real):  # type: ignore[valid-type,misc]
        def open_fresh(self, location: Any, identity: Any) -> Any:
            seen.append(_is_free(base))  # no gap another process could take
            return super().open_fresh(location, identity)

    slot = VectorStoreSlot(
        backend=Watching(),
        location=base,
        provider=MockEmbeddingProvider(dim=3),
        text_format="v1",
    )
    try:
        slot.get(rebuild=None)
        slot.fresh()
    finally:
        slot.close()
    assert seen == [False]


def test_a_stale_pid_is_not_named(name: str, base: Path) -> None:
    store = _backend(name).open(base, IDENT)
    store.close()
    assert base.with_suffix(".lock").read_text() == ""  # cleared on the last release


def test_its_own_pid_is_not_named(name: str, base: Path) -> None:
    backend = _backend(name)
    with (
        _held_elsewhere(base.with_suffix(".lock"), pid=os.getpid()),
        pytest.raises(StoreBusyError) as failure,
    ):
        backend.open(base, IDENT)
    assert "(pid " not in str(failure.value)


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores permissions"
)
def test_a_lock_file_this_user_cannot_write_still_locks(name: str, base: Path) -> None:
    base.parent.mkdir(parents=True, exist_ok=True)
    lock = base.with_suffix(".lock")
    lock.write_text("")
    lock.chmod(0o444)  # left by another user, say root through docker exec
    store = _backend(name).open(base, IDENT)
    try:
        assert not _is_free(base)
    finally:
        store.close()


def test_a_close_that_raises_still_releases(
    base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = NumpySidecarBackend().open(base, IDENT)
    store.replace_document(doc("a.md", [[1, 0, 0]]), expected_token=ANY_TOKEN)

    def full(*_a: Any, **_k: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store, "checkpoint", full)
    with pytest.raises(OSError, match="disk full"):
        store.close()
    assert _is_free(base)


def test_a_store_that_fails_to_construct_gives_its_share_back(
    name: str, base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from markdown_vault_core.stores import numpy_sidecar, sqlite_vectors

    module = numpy_sidecar if name == "numpy" else sqlite_vectors
    cls = module.NumpySidecarStore if name == "numpy" else module.SqliteVectorStore

    def broken(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("constructor failed")

    monkeypatch.setattr(module, cls.__name__, broken)
    backend = _backend(name)
    with pytest.raises(RuntimeError, match="constructor failed"):
        backend.open_fresh(base, IDENT)
    assert _is_free(base)


def test_a_forked_child_does_not_think_it_holds_the_lock(name: str, base: Path) -> None:
    store = _backend(name).open(base, IDENT)
    try:
        read, write = os.pipe()
        pid = os.fork()
        if pid == 0:  # pragma: no cover - the child reports through the pipe
            os.close(read)
            os.write(write, str(len(_writer_lock._HELD)).encode())
            os._exit(0)
        os.close(write)
        reported = os.read(read, 16).decode()
        os.close(read)
        os.waitpid(pid, 0)
    finally:
        store.close()
    assert reported == "0"


def test_a_finalizer_inside_a_lock_operation_does_not_deadlock(
    name: str, base: Path
) -> None:
    store = _backend(name).open(base, IDENT)
    share = store._writer_lock  # type: ignore[attr-defined]
    with _writer_lock._GUARD:  # as if cyclic GC ran while this thread held it
        _writer_lock.release_from_finalizer(share)  # returns: no deadlock
    _backend(name).open(base.parent / "other", IDENT).close()
    # The next lock operation returned the share the finalizer left.
    assert _is_free(base)
    store.close()


def test_holding_an_in_memory_store_locks_nothing(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    _backend(name).hold_writer(":memory:").release()
    assert list(tmp_path.iterdir()) == []


def test_a_named_lock_file_is_used_as_given(tmp_path: Path) -> None:
    db = tmp_path / "index.db"
    share = _writer_lock.hold_writer_lock(
        db, backend="sqlite", lock_file=Path(f"{db}.lock")
    )
    try:
        assert (tmp_path / "index.db.lock").is_file()
        assert not (tmp_path / "index.lock").exists()
    finally:
        share.release()


def test_the_refusal_names_the_label(tmp_path: Path) -> None:
    db = tmp_path / "index.db"
    lock = tmp_path / "index.db.lock"
    with _held_elsewhere(lock), pytest.raises(StoreBusyError) as failure:
        _writer_lock.hold_writer_lock(
            db, backend="sqlite", lock_file=lock, label="Keyword index"
        )
    assert str(failure.value).startswith(
        f"Keyword index at {db} is being written by another process"
    )
    assert failure.value.location == str(db)
    assert failure.value.backend == "sqlite"
