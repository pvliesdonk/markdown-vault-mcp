"""Importing vectors into the configured store from another store (#1505).

``test_embedding_import_build.py`` tests the build that copies them, and
``test_donor.py`` which stores may donate.
"""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple
from unittest.mock import patch

import numpy as np
import pytest

from markdown_vault_core import (
    ConfigurationError,
    EmbeddingImportRefused,
    EmbeddingImportReport,
    EmbeddingSource,
    StoreUnavailableError,
    Vault,
    VaultSettings,
    import_embeddings,
)
from markdown_vault_core.indexing.donor import Donor
from tests.fixtures.embedding_provider import CountingProvider
from tests.fixtures.sidecar_v5_1.notes import NOTES

if TYPE_CHECKING:
    from collections.abc import Iterator

    from tests.fixtures.postgres import PostgresSchema

# The import takes a vault, which starts a thread, and stores on disk.
_MEDIUM = pytest.mark.medium

_RELEASED = Path(__file__).parent / "fixtures" / "sidecar_v5_1"
_EDIT = NOTES["alpha.md"] + "\nEdited.\n"  # changes one of its chunks


class _Place(NamedTuple):
    """A folder with the notes and the stores, and the provider that embeds."""

    root: Path
    provider: CountingProvider

    @property
    def base(self) -> Path:
        """The base path of the configured store, beside the index."""
        return self.root / "index-db-embeddings"

    def note(self, name: str) -> Path:
        """Where the note called *name* is."""
        return self.root / "vault" / name

    def settings(self, store: str, **changes: Any) -> VaultSettings:
        """The settings of a vault that keeps its vectors in *store*."""
        fields: dict[str, Any] = {
            "index_path": self.root / "index.db",
            "read_only": False,
            "embedding_store": store,
        }
        return VaultSettings(**(fields | changes))

    def build(self, settings: VaultSettings) -> int:
        """Embed the notes into a store, and return how many chunks it holds."""
        vault = Vault(
            source_dir=self.root / "vault",
            settings=settings,
            embedding_provider=self.provider,
        )
        try:
            vault.index.build_index()
            vault.index.reindex()
            vault.index.build_embeddings()
            return int(vault.index.embeddings_status()["chunk_count"])
        finally:
            vault.close()
            self.provider.texts.clear()

    def import_into(
        self, settings: VaultSettings, source: EmbeddingSource, *, dry_run: bool = False
    ) -> EmbeddingImportReport:
        """Import from *source* into the store that *settings* names."""
        return import_embeddings(
            source,
            source_dir=self.root / "vault",
            settings=settings,
            embedding_provider=self.provider,
            dry_run=dry_run,
        )

    def preview(self, store: str, source: EmbeddingSource) -> EmbeddingImportReport:
        """Dry-run an import into *store*."""
        return self.import_into(self.settings(store), source, dry_run=True)

    def files(self, pattern: str = "*") -> dict[str, bytes]:
        """The files of the stores and the index, without what a reader leaves."""
        return {
            path.name: path.read_bytes()
            for path in self.root.glob(pattern)
            if path.is_file() and not path.name.endswith(("-wal", "-shm"))
        }


@pytest.fixture
def place(tmp_path: Path) -> _Place:
    for name, text in NOTES.items():
        path = tmp_path / "vault" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return _Place(tmp_path, CountingProvider())


@pytest.fixture
def written_elsewhere(place: _Place) -> Iterator[None]:
    """Hold the writer lock of the configured store, as a running server does."""
    fcntl = pytest.importorskip("fcntl")
    with place.base.with_suffix(".lock").open("w") as lock:
        # A lock belongs to an open file: the import's own does not share it.
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _release_to(base: Path) -> EmbeddingSource:
    """Copy the sidecar that v5.1.0 wrote to *base*, and name it as the source."""
    base.parent.mkdir(exist_ok=True)
    for suffix in (".json", ".npy"):
        shutil.copy(
            _RELEASED / f"index-db-embeddings{suffix}", base.with_suffix(suffix)
        )
    return EmbeddingSource("numpy", path=base)


@_MEDIUM
class TestAnImport:
    @pytest.mark.parametrize(
        ("source", "destination"), [("numpy", "sqlite"), ("sqlite", "numpy")]
    )
    def test_the_vectors_are_copied_and_the_source_is_unchanged(
        self, place: _Place, source: Any, destination: str
    ) -> None:
        place.build(place.settings(source))
        pattern = "*.v2.*" if source == "numpy" else "*embeddings.sqlite3"
        before = place.files(pattern)
        assert before
        into = place.settings(destination)
        assert place.import_into(
            into, EmbeddingSource(source)
        ) == EmbeddingImportReport(
            source=f"{source}:{place.base}",
            destination=f"{destination}:{place.base}",
            chunks=3,
            reused=3,
            embedded=0,
            refused_rows=0,
            dry_run=False,
            published=True,
        )
        assert place.provider.texts == []
        assert place.files(pattern) == before
        assert place.build(into) == 3

    def test_a_released_sidecar_is_no_numpy_store_at_the_same_place(
        self, place: _Place
    ) -> None:
        _release_to(place.base)
        released = place.files("index-db-embeddings.*")
        report = place.import_into(place.settings("numpy"), EmbeddingSource("numpy"))
        assert (report.reused, report.embedded) == (3, 0)
        assert place.files("index-db-embeddings.*").items() >= released.items()

    def test_an_edited_note_is_embedded(self, place: _Place) -> None:
        """The index is brought up to date first, as it was when last built."""
        place.build(place.settings("numpy"))
        place.note("alpha.md").write_text(_EDIT)
        report = place.import_into(place.settings("sqlite"), EmbeddingSource("numpy"))
        assert (report.reused, report.embedded) == (2, 1)

    def test_a_broken_vector_is_embedded_again_and_counted(self, place: _Place) -> None:
        source = _release_to(place.root / "released")
        matrix = np.load(place.root / "released.npy")
        matrix[0] = np.nan
        np.save(place.root / "released.npy", matrix)
        planned = place.preview("sqlite", source)
        assert (planned.reused, planned.embedded, planned.refused_rows) == (2, 1, 1)
        report = place.import_into(place.settings("sqlite"), source)
        assert (report.reused, report.embedded, report.refused_rows) == (2, 1, 1)

    def test_a_provider_that_fails_leaves_out_what_the_source_lacks(
        self, place: _Place
    ) -> None:
        place.build(place.settings("numpy"))
        place.note("alpha.md").write_text(_EDIT)
        place.provider.down = True
        report = place.import_into(place.settings("sqlite"), EmbeddingSource("numpy"))
        assert (report.reused, report.embedded, report.failed_batches) == (2, 0, 1)
        assert report.published

    def test_nothing_is_published_when_nothing_was_copied_or_embedded(
        self, place: _Place
    ) -> None:
        place.build(place.settings("numpy"))
        for name in NOTES:  # The source knows no note by its new name.
            place.note(name).rename(place.note(f"moved-{Path(name).name}"))
        place.provider.down = True
        report = place.import_into(place.settings("sqlite"), EmbeddingSource("numpy"))
        assert (report.reused, report.embedded, report.published) == (0, 0, False)

    def test_a_full_disk_leaves_the_store_as_it_was(self, place: _Place) -> None:
        """The vectors are staged in a temporary file before any is stored."""
        place.build(place.settings("numpy"))
        place.build(place.settings("sqlite"))
        before = place.files("*embeddings.sqlite3")
        full = OSError("disk full")
        settings = place.settings("sqlite")
        source = EmbeddingSource("numpy")
        with (
            patch("tempfile.TemporaryFile", autospec=True, side_effect=full),
            pytest.raises(OSError, match="disk full") as failure,
        ):
            place.import_into(settings, source)
        assert failure.value is full
        assert place.files("*embeddings.sqlite3") == before


@_MEDIUM
class TestADryRun:
    @pytest.mark.parametrize(
        ("source", "destination"), [("numpy", "sqlite"), ("sqlite", "numpy")]
    )
    def test_it_counts_and_writes_nothing(
        self, place: _Place, source: Any, destination: str
    ) -> None:
        place.build(place.settings(source))
        place.note("alpha.md").write_text(_EDIT)
        before = place.files()
        assert place.preview(
            destination, EmbeddingSource(source)
        ) == EmbeddingImportReport(
            source=f"{source}:{place.base}",
            destination=f"{destination}:{place.base}",
            chunks=3,
            reused=2,
            embedded=1,
            refused_rows=0,
            dry_run=True,
            published=False,
        )
        assert place.provider.texts == []
        assert place.files() == before

    def test_it_leaves_a_state_file_of_another_name_alone(self, place: _Place) -> None:
        place.build(place.settings("numpy"))
        settings = place.settings("sqlite", state_path=place.root / "state.json")
        before = place.files()
        place.import_into(settings, EmbeddingSource("numpy"), dry_run=True)
        assert place.files() == before

    def test_the_notes_are_split_as_the_vault_splits_them(self, place: _Place) -> None:
        place.build(place.settings("numpy"))
        report = import_embeddings(
            EmbeddingSource("numpy"),
            source_dir=place.root / "vault",
            settings=place.settings("sqlite"),
            embedding_provider=place.provider,
            chunk_strategy="whole",
            dry_run=True,
        )
        assert report.chunks == len(NOTES)

    def test_it_runs_beside_a_server(
        self, place: _Place, request: pytest.FixtureRequest
    ) -> None:
        place.build(place.settings("numpy"))
        request.getfixturevalue("written_elsewhere")
        assert place.preview("sqlite", EmbeddingSource("numpy")).reused == 3


def _refused(caplog: pytest.LogCaptureFixture) -> list[Any]:
    """The reasons logged for a refused import."""
    return [
        record.args
        for record in caplog.records
        if str(record.msg).startswith("embeddings_import_refused")
    ]


@_MEDIUM
class TestARefusal:
    """An import that may not run says why, and changes no store."""

    @pytest.mark.parametrize(
        ("store", "suffix"),
        [("numpy", None), ("numpy", ".npy"), ("sqlite", None), ("sqlite", ".sqlite3")],
    )
    def test_the_configured_store_is_no_source(
        self,
        place: _Place,
        caplog: pytest.LogCaptureFixture,
        store: Any,
        suffix: str | None,
    ) -> None:
        """A store has one base path, whatever file of it is named (#819)."""
        place.build(place.settings(store))
        before = place.files("*embeddings*")
        path = None if suffix is None else Path(f"{place.base}{suffix}")
        settings = place.settings(store)
        source = EmbeddingSource(store, path=path)
        with pytest.raises(
            EmbeddingImportRefused, match="is the configured store"
        ) as refusal:
            place.import_into(settings, source)
        assert refusal.value.reason == "same_store"
        assert _refused(caplog) == [("same_store",)]
        assert place.files("*embeddings*") == before

    @pytest.mark.usefixtures("written_elsewhere")
    def test_a_store_that_a_server_writes_is_refused(self, place: _Place) -> None:
        """That comes first: the source, which is missing, is not even opened."""
        settings = place.settings("sqlite")
        source = EmbeddingSource("numpy", path=place.root / "missing")
        with pytest.raises(
            EmbeddingImportRefused, match="is being written by another process"
        ) as refusal:
            place.import_into(settings, source)
        assert refusal.value.reason == "busy"
        assert place.files("*embeddings*").keys() == {"index-db-embeddings.lock"}

    def test_an_index_that_a_server_writes_is_refused(self, place: _Place) -> None:
        """A vault holds its index from the start, and its store from first use."""
        fcntl = pytest.importorskip("fcntl")
        place.build(place.settings("numpy"))
        settings = place.settings("sqlite")
        source = EmbeddingSource("numpy")
        locks = list(place.root.glob("index.db*lock*"))
        assert len(locks) == 1
        with locks[0].open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with pytest.raises(
                EmbeddingImportRefused, match="is being written by another process"
            ) as refusal:
                place.import_into(settings, source)
            assert place.preview("sqlite", source).reused == 3
        assert refusal.value.reason == "busy"
        assert "index.db" in str(refusal.value)

    def test_the_files_are_free_again_after_a_refusal(self, place: _Place) -> None:
        settings = place.settings("sqlite")
        source = EmbeddingSource("numpy", path=place.root / "missing")
        with (
            patch.object(
                Vault, "close", autospec=True, side_effect=Vault.close
            ) as close,
            pytest.raises(EmbeddingImportRefused),
        ):
            place.import_into(settings, source)
        close.assert_called_once()

    def test_a_vault_without_a_provider_is_refused(self, place: _Place) -> None:
        settings = place.settings("sqlite")
        source = EmbeddingSource("numpy")
        with pytest.raises(
            EmbeddingImportRefused, match="no embedding provider"
        ) as refusal:
            import_embeddings(
                source,
                source_dir=place.root / "vault",
                settings=settings,
                embedding_provider=None,
            )
        assert refusal.value.reason == "no_provider"

    def test_a_store_in_memory_is_refused(self, place: _Place) -> None:
        settings = place.settings("sqlite", index_path=None)
        source = _release_to(place.root / "released")
        with pytest.raises(EmbeddingImportRefused, match="in memory only") as refusal:
            place.import_into(settings, source)
        assert refusal.value.reason == "in_memory"

    @pytest.mark.parametrize(
        ("source", "reason", "said"),
        [
            ("missing", "source_empty", "holds no vectors; nothing to import."),
            ("bare-list", "identity_unknown", "so its vectors cannot be reused."),
            (
                "another-model",
                "identity_differs",
                "holds vectors of another embedding model (",
            ),
            ("damaged", "source_corrupt", "cannot be read: "),
            ("newer", "source_unsupported", "cannot be read: "),
        ],
    )
    def test_a_source_that_may_not_donate_is_named(
        self, place: _Place, source: str, reason: str, said: str
    ) -> None:
        base = place.root / "elsewhere" / "emb"
        if source != "missing":
            _release_to(base)
            payload = json.loads(base.with_suffix(".json").read_text())
            if source == "another-model":
                payload["index_metadata"]["model"] = "mock-dim-other"
            if source == "newer":
                payload["format_version"] = 99
            text = json.dumps(payload["rows"] if source == "bare-list" else payload)
            if source == "damaged":
                text = "{not json"
            base.with_suffix(".json").write_text(text)
        settings = place.settings("sqlite")
        origin = EmbeddingSource("numpy", path=base)
        with pytest.raises(EmbeddingImportRefused) as refusal:
            place.import_into(settings, origin)
        assert refusal.value.reason == reason
        message = str(refusal.value)
        assert message.startswith(f"numpy:{base} ")
        assert said in message
        assert ".." not in message

    def test_it_comes_before_anything_is_embedded(self, place: _Place) -> None:
        """Bringing the index up to date would embed the edit (#1505)."""
        place.build(place.settings("sqlite"))
        before = place.files("*embeddings.sqlite3")
        place.note("alpha.md").write_text(_EDIT)
        settings = place.settings("sqlite", exclude_patterns=["sub/*"])
        origin = EmbeddingSource("numpy", path=place.root / "missing")
        with pytest.raises(EmbeddingImportRefused):
            place.import_into(settings, origin)
        assert place.provider.texts == []
        assert place.files("*embeddings.sqlite3") == before

    @pytest.mark.parametrize("why", ["not-mounted", "excluded", "dry-run"])
    def test_a_vault_without_notes_is_refused(self, place: _Place, why: str) -> None:
        """The index keeps the notes of a folder that is empty (#1791)."""
        place.build(place.settings("numpy"))
        place.build(place.settings("sqlite"))
        before = place.files("*embeddings.sqlite3")
        settings = place.settings("sqlite")
        if why == "excluded":
            settings = place.settings("sqlite", exclude_patterns=["**"])
        else:
            shutil.rmtree(place.root / "vault")
            (place.root / "vault").mkdir()
        source = EmbeddingSource("numpy")
        with pytest.raises(EmbeddingImportRefused, match="holds no notes") as refusal:
            place.import_into(settings, source, dry_run=why == "dry-run")
        assert refusal.value.reason == "vault_empty"
        assert place.files("*embeddings.sqlite3") == before

    def test_a_source_that_is_lost_halfway_is_told_from_the_store(
        self, place: _Place
    ) -> None:
        place.build(place.settings("numpy"))
        lost = StoreUnavailableError("connection lost.", backend="numpy", location="x")
        settings = place.settings("sqlite")
        source = EmbeddingSource("numpy")
        with (
            patch.object(Donor, "vectors_for", autospec=True, side_effect=lost),
            patch.object(
                Donor, "close", autospec=True, side_effect=Donor.close
            ) as close,
            pytest.raises(EmbeddingImportRefused) as refusal,
        ):
            place.import_into(settings, source)
        assert refusal.value.reason == "source_unavailable"
        assert str(refusal.value) == (
            f"numpy:{place.base} cannot be read: connection lost. "
            "Nothing was published."
        )
        close.assert_called_once()


def _dsn(database: str = "x", *, port: int = 1) -> str:
    """A connection string for a server that is not there."""
    return f"postgresql://u:secret@127.0.0.1:{port}/{database}"


@pytest.mark.small
def test_a_source_does_not_show_its_connection_string() -> None:
    source = EmbeddingSource("postgres", schema="v", dsn=_dsn())
    assert "secret" not in repr(source)


@_MEDIUM
class TestAPostgresSide:
    """What an import decides while no server answers."""

    @pytest.fixture(autouse=True)
    def _needs_the_driver(self) -> None:
        pytest.importorskip("psycopg")

    @pytest.mark.parametrize(
        ("source", "reason"),
        [
            (EmbeddingSource("postgres", schema="v", dsn=" "), "no_source_dsn"),
            (EmbeddingSource("postgres", dsn=_dsn()), "no_source_schema"),
            (EmbeddingSource("postgres", schema="v"), "source_not_configured"),
        ],
        ids=["blank-connection", "no-schema", "no-connection-anywhere"],
    )
    def test_a_source_that_is_not_all_there_is_refused(
        self, place: _Place, source: EmbeddingSource, reason: str
    ) -> None:
        settings = place.settings("sqlite")
        with pytest.raises(EmbeddingImportRefused) as refusal:
            place.import_into(settings, source)
        assert refusal.value.reason == reason

    def test_a_blank_connection_is_not_the_configured_one(self, place: _Place) -> None:
        settings = self._beside(place, _dsn())
        source = EmbeddingSource("postgres", dsn="")
        with pytest.raises(EmbeddingImportRefused) as refusal:
            place.import_into(settings, source)
        assert refusal.value.reason == "no_source_dsn"

    def test_a_source_without_its_driver_is_refused(self, place: _Place) -> None:
        missing = ConfigurationError("The postgres store needs the postgres extra.")
        settings = place.settings("sqlite")
        origin = EmbeddingSource("postgres", schema="v", dsn=_dsn())
        with (
            patch(
                "markdown_vault_core.vault._postgres_backend",
                autospec=True,
                side_effect=missing,
            ),
            pytest.raises(EmbeddingImportRefused) as refusal,
        ):
            place.import_into(settings, origin)
        assert refusal.value.reason == "source_not_configured"
        assert str(refusal.value) == str(missing)

    def test_a_connection_string_is_never_shown(
        self, place: _Place, caplog: pytest.LogCaptureFixture
    ) -> None:
        settings = place.settings("sqlite")
        origin = EmbeddingSource("postgres", schema="v", dsn=_dsn())
        with (
            caplog.at_level(logging.DEBUG),
            pytest.raises(EmbeddingImportRefused) as refusal,
        ):
            place.import_into(settings, origin)
        assert refusal.value.reason == "source_unavailable"
        assert str(refusal.value).startswith("postgres:v cannot be read: ")
        assert "secret" not in str(refusal.value) + caplog.text

    def _beside(self, place: _Place, dsn: str) -> VaultSettings:
        """The settings of a vault that keeps its vectors in a server."""
        return place.settings(
            "postgres", embedding_postgres_dsn=dsn, embedding_postgres_schema="v"
        )

    def test_a_built_in_source_beside_a_server_needs_its_path(
        self, place: _Place
    ) -> None:
        settings = self._beside(place, _dsn())
        source = EmbeddingSource("numpy")
        with pytest.raises(
            EmbeddingImportRefused, match="no base path is known"
        ) as refusal:
            place.import_into(settings, source)
        assert refusal.value.reason == "no_source_path"

    @pytest.mark.parametrize(
        ("source", "schema", "reason"),
        [
            ("host=127.0.0.1 port=1 dbname=x user=b", None, "same_store"),
            ("host=127.0.0.2 port=1 dbname=x", None, "source_unavailable"),
            (_dsn(port=2), None, "source_unavailable"),
            (_dsn("y"), None, "source_unavailable"),
            (_dsn(), "w", "source_unavailable"),
        ],
        ids=[
            "another-user",
            "another-host",
            "another-port",
            "another-database",
            "another-schema",
        ],
    )
    def test_a_store_is_known_by_its_server_database_and_schema(
        self,
        place: _Place,
        source: str,
        schema: str | None,
        reason: str,
    ) -> None:
        settings = self._beside(place, _dsn())
        origin = EmbeddingSource("postgres", schema=schema, dsn=source)
        with pytest.raises(EmbeddingImportRefused) as refusal:
            place.import_into(settings, origin)
        assert refusal.value.reason == reason

    def test_a_port_that_is_left_out_is_the_usual_one(self, place: _Place) -> None:
        settings = self._beside(place, "postgresql://db.invalid/x")
        origin = EmbeddingSource("postgres", dsn="host=db.invalid port=5432 dbname=x")
        with pytest.raises(EmbeddingImportRefused) as refusal:
            place.import_into(settings, origin)
        assert refusal.value.reason == "same_store"

    def test_a_connection_string_that_does_not_parse_is_compared_as_it_is(
        self, place: _Place
    ) -> None:
        settings = self._beside(place, "not = a = dsn")
        origin = EmbeddingSource("postgres", dsn="not = a = dsn")
        with pytest.raises(EmbeddingImportRefused) as refusal:
            place.import_into(settings, origin)
        assert refusal.value.reason == "same_store"

    def test_a_server_gets_no_lock_file(
        self, place: _Place, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Its schema is no path; the server itself keeps other writers out."""
        monkeypatch.chdir(place.root)
        settings = self._beside(place, _dsn())
        origin = EmbeddingSource("numpy", path=place.root / "missing")
        with pytest.raises(EmbeddingImportRefused, match="holds no vectors"):
            place.import_into(settings, origin)
        assert "v.lock" not in place.files()


def _served(place: _Place, schema: PostgresSchema) -> VaultSettings:
    return place.settings(
        "postgres",
        embedding_postgres_dsn=schema.dsn,
        embedding_postgres_schema=schema.name,
    )


# The fixture marks these two large: the vectors are in a PostgreSQL server.
def test_vectors_move_into_a_server_and_back(
    place: _Place, postgres_schema: PostgresSchema
) -> None:
    served = _served(place, postgres_schema)
    place.build(place.settings("numpy"))
    into = place.import_into(served, EmbeddingSource("numpy", path=place.base))
    assert (into.reused, into.embedded) == (3, 0)
    assert into.destination == f"postgres:{postgres_schema.name}"
    beside = place.settings(
        "sqlite",
        embedding_postgres_dsn=postgres_schema.dsn,
        embedding_postgres_schema=postgres_schema.name,
    )
    back = place.import_into(beside, EmbeddingSource("postgres"))
    assert (back.reused, back.embedded) == (3, 0)
    assert place.provider.texts == []
    assert place.build(served) == 3  # The source keeps its rows.


def test_a_server_that_another_vault_writes_is_refused(
    place: _Place, postgres_schema: PostgresSchema
) -> None:
    served = _served(place, postgres_schema)
    place.build(place.settings("sqlite"))
    writer = Vault(
        source_dir=place.root / "vault",
        settings=served,
        embedding_provider=place.provider,
    )
    source = EmbeddingSource("sqlite", path=place.base)
    try:
        writer.index.build_index()
        writer.index.build_embeddings()
        with pytest.raises(
            EmbeddingImportRefused, match="is being written by another process"
        ) as refusal:
            place.import_into(served, source)
    finally:
        writer.close()
    assert refusal.value.reason == "busy"
