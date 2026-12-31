"""The embedding-identity check the SQLite and PostgreSQL stores share (#1504)."""

from __future__ import annotations

import pytest

from markdown_vault_core.exceptions import StoreCorruptError, StoreIncompatibleError
from markdown_vault_core.stores._identity import (
    identity_from_mapping,
    identity_mapping,
    served_identity,
)
from markdown_vault_core.types import EmbeddingIdentity

_ID = EmbeddingIdentity("ollama", "nomic", "", "v1", 768)


_WHERE = {"backend": "test", "where": "here"}


@pytest.mark.small
def test_identity_round_trips_through_a_mapping() -> None:
    assert identity_from_mapping(identity_mapping(_ID), **_WHERE) == _ID


@pytest.mark.small
@pytest.mark.parametrize(
    "data",
    [
        "not a mapping",
        {"provider": "ollama"},
        {**identity_mapping(_ID), "dimension": "768"},
        {**identity_mapping(_ID), "dimension": -1},
        {**identity_mapping(_ID), "dimension": True},
        {**identity_mapping(_ID), "model": 5},
    ],
)
def test_a_malformed_identity_is_corrupt(data: object) -> None:
    with pytest.raises(StoreCorruptError, match="malformed identity") as failure:
        identity_from_mapping(data, **_WHERE)
    assert (failure.value.backend, failure.value.location) == ("test", "here")


@pytest.mark.small
def test_the_same_identity_is_served() -> None:
    assert served_identity(_ID, _ID, **_WHERE) == _ID


@pytest.mark.small
def test_a_wanted_dimension_of_zero_takes_the_stored_one() -> None:
    wanted = EmbeddingIdentity("ollama", "nomic", "", "v1", 0)
    assert served_identity(_ID, wanted, **_WHERE).dimension == 768


@pytest.mark.small
def test_a_stored_dimension_of_zero_takes_the_wanted_one() -> None:
    stored = EmbeddingIdentity("ollama", "nomic", "", "v1", 0)
    assert served_identity(stored, _ID, **_WHERE).dimension == 768


@pytest.mark.small
@pytest.mark.parametrize(
    "other",
    [
        EmbeddingIdentity("openai", "nomic", "", "v1", 768),
        EmbeddingIdentity("ollama", "other", "", "v1", 768),
        EmbeddingIdentity("ollama", "nomic", "q8", "v1", 768),
        EmbeddingIdentity("ollama", "nomic", "", "v2", 768),
        EmbeddingIdentity("ollama", "nomic", "", "v1", 1024),
    ],
)
def test_another_identity_is_incompatible(other: EmbeddingIdentity) -> None:
    with pytest.raises(StoreIncompatibleError, match="Vector store at here holds"):
        served_identity(_ID, other, **_WHERE)


@pytest.mark.small
def test_the_sqlite_store_reads_invalid_identity_json_as_corrupt() -> None:
    from markdown_vault_core.stores import sqlite_vectors

    with pytest.raises(StoreCorruptError, match="malformed identity"):
        sqlite_vectors._stored_identity("{not json", "here")


@pytest.mark.small
def test_the_sqlite_store_parses_stored_identity_json() -> None:
    import json

    from markdown_vault_core.stores import sqlite_vectors

    raw = json.dumps(identity_mapping(_ID))
    assert sqlite_vectors._stored_identity(raw, "here") == _ID
