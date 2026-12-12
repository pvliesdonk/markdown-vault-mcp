"""Size markers for parametrized cases whose cost grows with a parameter.

An exhaustive sweep over every input up to some length is cheap at short
lengths and slow at long ones. A small test finishes in under 100 ms
(``docs/design/design.md`` § Testing Strategy, "Test sizes"), so the long
lengths of such a sweep are medium. The size guard reads the closest
``small`` marker, so a test sized this way carries no size marker on its
function or class: each case carries its own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterable

    from _pytest.mark.structures import ParameterSet


def sized_lengths(lengths: Iterable[int], *, medium_from: int) -> list[ParameterSet]:
    """Mark each length small, or medium from *medium_from* on.

    Args:
        lengths: The sweep's lengths, in order.
        medium_from: The first length whose case takes 50 ms or more on a
            developer machine, half the small budget, leaving room for a
            slower CI runner.

    Returns:
        One ``pytest.param`` per length, carrying its size marker.
    """
    return [
        pytest.param(
            length,
            marks=pytest.mark.medium if length >= medium_from else pytest.mark.small,
        )
        for length in lengths
    ]
