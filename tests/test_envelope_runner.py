"""The measurement harness end to end on a tiny vault (#1895).

Each phase runs in its own process, as in a real run; the vault, the vector
width and the counts are small enough to keep this a smoke test.
"""

from __future__ import annotations

import json
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from scripts.envelope import __main__ as cli
from scripts.envelope import probes, synth, worker

from markdown_vault_core import scanner
from markdown_vault_core.facets.index import IndexFacet
from tests.fixtures.process_memory import MIB, FakeProcessMemory

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="reads /proc"
)

_KINDS = set(worker.KINDS)


def _run(
    tmp_path: Path, backend: str, *extra: str, kill_after: int = 2
) -> dict[str, Any]:
    out = tmp_path / "out"
    code = cli.main(
        [
            "--notes", "30", "--dim", "16", "--queries", "3", "--discard", "1",
            "--edits", "4", "--kill-after", str(kill_after), "--backends", backend,
            "--out", str(out), *extra,
        ]
    )  # fmt: skip
    assert code == 0
    (path,) = out.glob("*.json")
    result: dict[str, Any] = json.loads(path.read_text())
    return result


@pytest.mark.medium
@pytest.mark.parametrize(
    ("backend", "search", "kill_after"),
    [("numpy", "resident", 2), ("sqlite", "streamed", 0)],
)
def test_a_run_measures_every_phase(
    tmp_path: Path,
    backend: str,
    search: str,
    kill_after: int,
    capsys: pytest.CaptureFixture[str],
) -> None:
    handler = signal.getsignal(signal.SIGTERM)
    result = _run(tmp_path, backend, kill_after=kill_after)
    assert signal.getsignal(signal.SIGTERM) is handler
    assert result["size"] == "custom"
    assert result["notes"] == 30
    assert result["chunks"] == 30 * synth.CHUNKS_PER_NOTE
    (config,) = result["configs"]
    assert (config["backend"], config["search"]) == (backend, search)

    build = config["build"]
    assert isinstance(build["peak_anon"], int)
    assert build["peak_resident"] >= build["peak_anon"] > 0

    memory = config["memory"]
    assert memory["store_closed_at_baseline"] is True
    for key in ("adds_anon", "adds_resident", "process_anon", "mapped_files"):
        assert isinstance(memory[key], int)
    assert memory["page_cache"] is None or memory["page_cache"] > 0
    partial = json.loads(
        (tmp_path / "out" / "work" / backend / "partial.json").read_text()
    )
    assert partial["recovery"] == config["recovery"]

    status = config["status"]
    assert status["search_mode"] == search
    assert status["stored_bytes"] > 0
    assert status["measured_store_bytes"] == status["stored_bytes"]
    vectors = 30 * synth.CHUNKS_PER_NOTE * 16 * 4
    assert status["resident_vector_bytes"] == (vectors if search == "resident" else 0)

    latency = config["latency"]
    assert set(latency["warm"]) == _KINDS
    assert set(latency["cold"]) == _KINDS
    assert all(0 < s["p50"] <= s["p95"] for s in latency["warm"].values())
    assert set(latency["eviction"]) == _KINDS

    edits = config["edits"]
    assert edits["count"] == 4
    assert edits["texts_embedded"]["max"] == 1  # only the rewritten section
    assert edits["note_vector_bytes"]["max"] == synth.CHUNKS_PER_NOTE * 16 * 4
    assert edits["wchar"]["median"] > 0

    restart = config["restart"]
    assert restart["texts_embedded"] == 0
    assert 0 < restart["seconds"] < restart["wall_seconds"]
    recovery = config["recovery"]
    assert recovery["finished_edits"] == kill_after  # never a stale count
    assert recovery["texts_embedded"] == recovery["texts_allowed"] == 1
    assert recovery["texts_beyond_allowed"] == 0
    assert recovery["moved_aside"] is False

    printed = capsys.readouterr()
    assert f"{backend} ({search})" in printed.out
    (path,) = (tmp_path / "out").glob("*.json")
    warning = cli.cold_warning(result["environment"]) or ""
    assert printed.err == f"{warning}wrote {path}\n"


@pytest.mark.medium
def test_the_work_folder_of_another_tool_is_refused(tmp_path: Path) -> None:
    work = tmp_path / "out" / "work"
    work.mkdir(parents=True)
    (work / "precious.txt").write_text("keep me")
    with pytest.raises(SystemExit, match="not made by the envelope harness"):
        cli.main(
            ["--notes", "3", "--backends", "numpy", "--out", str(tmp_path / "out")]
        )
    assert (work / "precious.txt").read_text() == "keep me"


@pytest.mark.small
def test_an_unknown_backend_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["--backends", "faiss", "--out", "unused"])
    assert "unknown backend faiss; choose from numpy" in capsys.readouterr().err


@pytest.mark.small
def test_a_memory_backed_work_folder_is_flagged() -> None:
    assert "not cold" in (cli.cold_warning({"filesystem": "tmpfs"}) or "")
    assert cli.cold_warning({"filesystem": "ext2/ext3"}) is None


def _config(tmp_path: Path, backend: str = "numpy") -> dict[str, Any]:
    synth.generate_vault(tmp_path / "vault", notes=8, seed=3)
    return {
        "work": str(tmp_path), "backend": backend, "search": cli.BACKENDS[backend],
        "dim": 16, "batch_size": 64, "drain_timeout_s": 60, "phase_timeout_s": 600,
    }  # fmt: skip


@pytest.mark.medium
@pytest.mark.parametrize(
    ("owner", "name"),
    [
        # Reading a note and its metadata, in build_index's scan.
        (scanner, "parse_note_categorized"),
        # Embedding, in build_embeddings.
        (synth.StandInProvider, "embed"),
    ],
)
def test_the_build_reports_a_peak_freed_before_it_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, owner: object, name: str
) -> None:
    memory, real = FakeProcessMemory(), getattr(owner, name)
    monkeypatch.setattr(probes, "parse_status", memory)

    def spike(*args: Any, **kwargs: Any) -> Any:
        memory.spike(64 * MIB)
        monkeypatch.setattr(owner, name, real)
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, spike)
    build = worker.build(_config(tmp_path))
    assert build["peak_anon"] == 64 * MIB + memory.SHARED
    assert build["peak_resident"] == build["peak_anon"] + memory.FILES


@pytest.mark.medium
@pytest.mark.parametrize("backend", ["numpy", "sqlite"])
def test_the_status_sits_beside_the_measured_store(
    tmp_path: Path, backend: str
) -> None:
    config = {**_config(tmp_path, backend), "discard": 1, "queries": 2}
    worker.build(config)
    status = worker.memory(config)["status"]
    assert status["search_mode"] == cli.BACKENDS[backend]
    assert status["measured_store_bytes"] == status["stored_bytes"] > 0


@pytest.mark.medium
def test_a_failed_status_read_keeps_the_memory_figures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = {**_config(tmp_path), "discard": 1, "queries": 2}
    worker.build(config)

    def unreadable(_self: object) -> dict[str, Any]:
        raise OSError("the sidecar cannot be statted")

    monkeypatch.setattr(IndexFacet, "embeddings_status", unreadable)
    figures = worker.memory(config)
    assert figures["status"] == {"error": "OSError"}
    assert isinstance(figures["memory"]["adds_anon"], int)
    assert set(figures["warm"]) == _KINDS


@pytest.mark.medium
@pytest.mark.parametrize(
    ("resident", "eviction"),
    [(None, "unconfirmed"), (0, "confirmed"), (4096, "resident 4096 bytes")],
)
def test_a_cold_search_says_whether_its_files_left_the_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    resident: int | None,
    eviction: str,
) -> None:
    config = {**_config(tmp_path, "sqlite"), "kind": "semantic"}
    worker.build(config)
    checked: list[str] = []

    def resident_bytes(paths: list[Path]) -> int | None:
        checked.extend(path.name for path in paths)
        return resident

    monkeypatch.setattr(probes, "resident_bytes", resident_bytes)
    assert worker.cold(config)["eviction"] == eviction
    assert "index.db" in checked
    # SQLite maps this one, and a mapped page cannot leave.
    assert not [name for name in checked if name.endswith("-shm")]


@pytest.mark.medium
def test_the_filtered_search_stays_in_its_folder(tmp_path: Path) -> None:
    config = _config(tmp_path)
    worker.build(config)
    vault = worker._vault(config, synth.StandInProvider(config["dim"]))
    try:
        vault.index.build_index()
        found = worker._searches(vault, config)["filtered"](0)
    finally:
        vault.close()
    assert {result.folder for result in found} == {synth.FILTER_FOLDER}


@pytest.mark.medium
def test_a_restart_embeds_a_note_changed_while_the_server_was_down(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    worker.build(config)
    note = tmp_path / "vault" / synth.FILTER_FOLDER / "note-000000.md"
    note.write_text(note.read_text() + "\nkalolo mimine rurusa\n")
    assert worker.restart(config)["texts_embedded"] == 1


@pytest.mark.medium
def test_a_restart_reports_a_corrupt_store_moved_aside(tmp_path: Path) -> None:
    config = _config(tmp_path)
    worker.build(config)
    (tmp_path / "index-db-embeddings.v2.json").write_text("{not json")
    assert worker.restart(config)["moved_aside"] is True


@pytest.mark.small
def test_an_edit_that_never_drains_fails_instead_of_hanging() -> None:
    class _Stuck:
        class index:
            @staticmethod
            def wait_for_drain(timeout: float | None = None) -> bool:
                del timeout
                return False

    stuck, config = _Stuck(), {"drain_timeout_s": 5}
    with pytest.raises(RuntimeError, match="did not drain within 5 s"):
        worker._drain(stuck, config)  # type: ignore[arg-type]


@pytest.mark.medium
def test_a_phase_that_outlasts_its_timeout_is_stopped(tmp_path: Path) -> None:
    config = {**_config(tmp_path), "phase_timeout_s": 0.01}
    with pytest.raises(SystemExit, match="did not finish within"):
        cli._spawn("build", config)


@pytest.mark.small
@pytest.mark.parametrize(
    ("args", "why"),
    [
        (["--edits", "0"], "argument --edits: must be at least 1"),
        (["--queries", "0"], "argument --queries: must be at least 1"),
        (["--edits", "3", "--kill-after", "3"], "--kill-after must be below --edits"),
    ],
)
def test_counts_that_cannot_be_measured_are_refused(
    capsys: pytest.CaptureFixture[str], args: list[str], why: str
) -> None:
    with pytest.raises(SystemExit) as refused:
        cli.main(["--notes", "3", "--out", "unused", *args])
    # argparse prints its reason; the harness's own ends the process with it.
    assert why in f"{refused.value}{capsys.readouterr().err}"


@pytest.mark.small
def test_an_out_folder_inside_the_repository_is_refused() -> None:
    with pytest.raises(SystemExit, match="inside the repository"):
        cli.main(["--notes", "3", "--out", str(cli.REPO / "envelope-out")])


def _fake_spawn(finished: int) -> Any:
    def spawn(
        phase: str, config: dict[str, Any], *, expect_kill: bool = False, **_: Any
    ) -> tuple[dict[str, Any], float]:
        del phase
        if expect_kill:
            (Path(config["work"]) / "edits-finished").write_text(str(finished))
            return {}, 1.0
        return {"seconds": 0.5, "texts_embedded": 1, "moved_aside": False}, 1.0

    return spawn


@pytest.mark.medium
def test_a_kill_the_harness_did_not_make_fails_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "_spawn", _fake_spawn(finished=3))
    config = {**_config(tmp_path), "kill_after": 5, "edits": 10}
    with pytest.raises(SystemExit, match="killed after 3 edits, not 5"):
        cli._recovery(config, texts_per_edit=1)


@pytest.mark.medium
def test_recovery_allows_what_an_edit_was_measured_to_embed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "_spawn", _fake_spawn(finished=5))
    config = {**_config(tmp_path), "kill_after": 5, "edits": 10}
    recovery = cli._recovery(config, texts_per_edit=2)
    assert recovery["texts_allowed"] == 2
    assert recovery["texts_beyond_allowed"] == 0


def _exits_silently(argv: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")


@pytest.mark.medium
def test_a_phase_that_prints_nothing_fails_clearly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli.subprocess, "run", _exits_silently)
    config = _config(tmp_path)
    with pytest.raises(SystemExit, match="printed no figures"):
        cli._spawn("build", config)


@pytest.mark.medium
def test_a_phase_that_was_to_kill_itself_and_did_not_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli.subprocess, "run", _exits_silently)
    with pytest.raises(SystemExit, match="was to kill itself but finished"):
        cli._spawn("edits", _config(tmp_path), expect_kill=True)
