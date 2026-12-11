"""Hypothesis profiles and the per-test example budget (#2795)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from hypothesis import settings

from tests.fixtures.hypothesis_budget import examples, load_profile_from_environment

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.mark.small
@pytest.mark.parametrize(
    ("loaded", "expected"),
    [(100, 20), (1000, 200), (10, 2), (1, 1)],
    ids=["default", "nightly", "fewer", "never-zero"],
)
def test_a_cap_scales_with_the_loaded_profile(loaded: int, expected: int) -> None:
    assert examples(20, loaded_max_examples=loaded) == expected


@pytest.mark.small
def test_the_nightly_profile_runs_ten_times_the_default() -> None:
    nightly = settings.get_profile("nightly")

    assert nightly.max_examples == 1000
    assert nightly.derandomize is False
    assert nightly.database is None


@pytest.fixture
def restore_profile() -> Iterator[None]:
    previous = settings.get_current_profile_name()
    yield
    settings.load_profile(previous)


@pytest.mark.small
@pytest.mark.usefixtures("restore_profile")
def test_the_environment_names_the_profile_to_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HYPOTHESIS_PROFILE", "nightly")

    load_profile_from_environment()

    assert settings.get_current_profile_name() == "nightly"
    assert examples(20) == 200


@pytest.mark.small
@pytest.mark.usefixtures("restore_profile")
def test_without_the_variable_the_loaded_profile_stays(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("HYPOTHESIS_PROFILE", raising=False)
    before = settings.get_current_profile_name()

    load_profile_from_environment()

    assert settings.get_current_profile_name() == before
