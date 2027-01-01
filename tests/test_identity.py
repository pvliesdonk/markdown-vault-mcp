"""Unit tests for who a change is recorded under and how that is bound (#1160)."""

from __future__ import annotations

import contextvars

import pytest

from markdown_vault_core._identity import (
    Principal,
    bound_principal,
    change_author,
    current_principal,
    same_author,
)


@pytest.mark.small
class TestPrincipalContextVar:
    """bound_principal / current_principal mirror the OKF intent contextvar."""

    def test_unbound_is_none(self) -> None:
        assert current_principal() is None

    def test_bound_value_is_visible_and_reset(self) -> None:
        p = Principal(display_name="s", email=None)
        with bound_principal(p):
            assert current_principal() is p
        assert current_principal() is None

    def test_nested_bindings_restore_outer(self) -> None:
        outer = Principal(display_name="o", email=None)
        inner = Principal(display_name="i", email=None)
        with bound_principal(outer):
            with bound_principal(inner):
                assert current_principal() is inner
            assert current_principal() is outer


def _named() -> tuple[str | None, str | None] | None:
    """Return the name and email a write fired now would be recorded under."""
    principal = current_principal()
    return None if principal is None else (principal.display_name, principal.email)


@pytest.mark.small
class TestChangeAuthor:
    """change_author: who the changes made in a block are recorded under (#3200)."""

    def test_it_names_the_author_for_the_block_only(self) -> None:
        with change_author(name="Ann", email="ann@example.com"):
            assert _named() == ("Ann", "ann@example.com")
        assert _named() is None

    def test_a_raising_block_still_ends_it(self) -> None:
        with pytest.raises(RuntimeError, match="boom"), change_author(name="Ann"):
            raise RuntimeError("boom")
        assert _named() is None

    @pytest.mark.parametrize("blank", [None, "", " \t"])
    def test_a_blank_part_counts_as_left_out(self, blank: str | None) -> None:
        """Git refuses a blank name; the configured one has to stand in."""
        with change_author(name=blank, email="ann@example.com"):
            assert _named() == (None, "ann@example.com")
        with change_author(name="Ann", email=blank):
            assert _named() == ("Ann", None)

    def test_blanks_around_a_part_are_dropped(self) -> None:
        """Otherwise one person counts as two authors and splits a group."""
        with change_author(name=" Ann ", email="ann@example.com\n"):
            assert _named() == ("Ann", "ann@example.com")

    def test_an_inner_block_replaces_the_author_whole(self) -> None:
        with change_author(name="Ann", email="ann@example.com"):
            with change_author(name="Bo"):
                assert _named() == ("Bo", None)
            assert _named() == ("Ann", "ann@example.com")

    def test_work_that_outlives_the_block_keeps_its_author(self) -> None:
        with change_author(name="Ann"):
            left_running = contextvars.copy_context()
        assert left_running.run(_named) == ("Ann", None)


@pytest.mark.small
@pytest.mark.parametrize(
    ("other", "same"),
    [
        (Principal("Ann", "ann@example.com"), True),
        (Principal("Bo", "ann@example.com"), False),
        (Principal("Ann", "bo@example.com"), False),
        (None, False),
    ],
    ids=["the same", "another name", "another email", "nobody"],
)
def test_the_same_author_is_the_same_name_and_email(
    other: Principal | None, same: bool
) -> None:
    ann = Principal("Ann", "ann@example.com")
    assert same_author(ann, other) is same
    assert same_author(other, ann) is same


@pytest.mark.small
def test_naming_nobody_is_the_same_as_no_author() -> None:
    assert same_author(Principal(None, None), None)
