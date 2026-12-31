r"""The wikilink matcher is linear on a bracket run (#1343).

``\[\[([^\]|\n]+)(?:\|([^\]]+))?\]\]`` rescans forward from every ``[[``,
so a body of ``[`` that never closes costs O(n²): the issue measured
``extract_links`` at about 29 s on 40000 of them, and one such file stalls
a whole vault, because indexing runs single-threaded over one write queue.
The shape is not hypothetical — a bracketed-citation export gone wrong, or
pasted log or JSON that was never fenced.

``_find_wikilink`` uses shared forward stops rather than retrying each
opener. Since #1384, a target stops at ``]]``, not a single ``]``. The
correctness oracle below describes that updated grammar; timing cases
still guard the forward-only scan rather than the regex oracle.
"""

from __future__ import annotations

import itertools
import re
import time

import pytest

from markdown_vault_core.scanner import (
    _extract_wikilinks,
    _find_wikilink,
    extract_links,
)
from tests.fixtures.sizes import sized_lengths

SRC = "source.md"

#: Grammar oracle: a target holds single closing brackets, never a pair.
_WIKILINK_GRAMMAR = re.compile(r"\[\[((?:(?!\]\])[^|\n])+)(?:\|([^\]]+))?\]\]")


def _scan(text: str) -> list[tuple[int, str, str | None]]:
    """Every wikilink the scan finds, resuming as the caller does."""
    found: list[tuple[int, str, str | None]] = []
    pos = 0
    while (link := _find_wikilink(text, pos)) is not None:
        pos = link[0]
        # The scan also hands back where the span began, which
        # ``_blank_wikilinks`` needs and the grammar oracle never
        # reported; the comparison below is against the oracle, so it
        # stops at the three elements both produce.
        found.append(link[:3])
    return found


def _regex(text: str) -> list[tuple[int, str, str | None]]:
    """The same match sequence from the declarative grammar oracle."""
    return [(m.end(), m.group(1), m.group(2)) for m in _WIKILINK_GRAMMAR.finditer(text)]


# ---------------------------------------------------------------------------
# The bound
# ---------------------------------------------------------------------------


class TestTheScanIsLinear:
    """Timed on the scan, not on the whole extraction (#1534).

    These asserted on ``extract_links`` until the bound went red twice on
    CI, and the diagnosis that mattered was not "the runner is slow". The
    scan they guard costs **0.2-0.36 ms** on these inputs; the extraction
    around it costs **55-296 ms**, because the CommonMark bracket walk
    pushes every one of those ``[`` onto a delimiter stack. So the
    assertion was measuring a quantity 275x to 980x larger than the one
    under test, and almost all of it was other people's linear work.

    That is not a slack-bound problem, it is a wrong-instrument problem.
    A bound loose enough to survive the extraction's cost on a slow
    runner *under coverage* — which is how CI runs them — is nowhere near
    tight enough to say anything about the scan, and one tight enough to
    say something goes red whenever unrelated code gets slower. It did:
    adding a definition-blanking pass elsewhere in the scanner moved
    these by 1.3x without touching the scan at all.

    Timing the function named in the test fixes both ends. 0.3 ms against
    a 2 s bound is roughly 5000x of headroom, so runner speed and
    coverage instrumentation are both irrelevant, while the quadratic
    each case guards costs seconds and still crosses it comfortably.

    What is given up is end-to-end coverage of these inputs. That is the
    point: end-to-end is what made the test report on code it was not
    about. ``extract_links`` keeps its own correctness tests below.
    """

    #: 5000x the measured linear cost, and still crossed by every
    #: quadratic these cases were written for. Deliberately far from both,
    #: so the bound separates *growth* rather than policing a constant.
    BOUND = 2.0

    # Medium: the wall-clock bound below is this regression test's only
    # observable of the quadratic defect it guards (#2860, #2861).
    @pytest.mark.medium
    def test_the_issue_input_no_longer_stalls(self) -> None:
        # 40000 unmatched ``[`` — the issue's own headline case, measured
        # there at about 29 s. The scan now costs about 0.2 ms.
        started = time.perf_counter()
        assert _extract_wikilinks("[" * 40000, SRC, frozenset()) == []
        assert time.perf_counter() - started < self.BOUND

    # Medium: pure, but slower than the small budget of 100 ms.
    @pytest.mark.medium
    def test_the_whole_extraction_still_reads_that_input(self) -> None:
        # The end-to-end case the timing tests used to carry, kept as a
        # correctness check with no clock on it.
        assert extract_links("[" * 40000, SRC) == []

    # There is deliberately no growth-ratio test here, and the reason is
    # worth recording: one was written, and it went flaky on CI within a
    # day. Distinguishing linear (2x per doubling) from quadratic (4x)
    # needs roughly ±40% accuracy, and the linear scan over 20000 openers
    # takes about 50 microseconds — far too small a quantity to measure
    # that closely on a shared runner. It read 3.6x on a green commit
    # whose growth is provably 2x, which makes it an instrument that
    # reports on the runner rather than on the code.
    #
    # The wall clock below is the instrument that fits: the defect's
    # signature is four orders of magnitude (0.03 ms against 515 ms at
    # 32000), so a bound placed between them is crossed by the defect and
    # nowhere near the truth on a slow day. Its weakness is the honest
    # trade: a future regression milder than the bound would slip through
    # where a working ratio test would have caught it.

    # Medium: the wall-clock bound below is this regression test's only
    # observable of the quadratic defect it guards (#2860, #2861).
    @pytest.mark.medium
    @pytest.mark.parametrize(
        "region",
        ["[[a|" * 100000, "[[a|b" * 100000 + "]", "[[a]" * 100000],
        ids=["unterminated-alias", "alias-then-lone-bracket", "single-bracket-target"],
    )
    def test_unclosed_targets_and_aliases_do_not_stall(self, region: str) -> None:
        # The two shapes the scan's first version got wrong: a pipe ends a
        # target too, and the alias search that follows it resumed at the
        # pipe rather than past its own reading, so every opener re-ran it
        # (#1524 review). The second shape reaches the same blowup by a
        # different route, where the alias search succeeds and the ``]]``
        # test fails.
        #
        # 100000 rather than the 40000 the bare-opener case uses, because
        # a bound has to be one the defect would actually cross: the
        # quadratic version of this shape cost about 0.8 s at 40000. At
        # 100000 it costs several seconds, and the linear scan costs
        # about 0.3 ms.
        started = time.perf_counter()
        assert _extract_wikilinks(region, SRC, frozenset()) == []
        assert time.perf_counter() - started < self.BOUND

    @pytest.mark.small
    def test_an_unclosed_run_inside_real_prose_is_still_scanned(self) -> None:
        # The run must not swallow the links around it.
        note = "See [[real note]].\n\n" + "[" * 5000 + "\n\nAnd [[other]].\n"
        assert [link.target_path for link in extract_links(note, SRC)] == [
            "real note.md",
            "other.md",
        ]


# ---------------------------------------------------------------------------
# The property: the scan follows the grammar
# ---------------------------------------------------------------------------


class TestTheScanAgreesWithTheGrammar:
    @pytest.mark.parametrize(
        "length", sized_lengths(range(9), medium_from=7), ids=lambda n: f"len{n}"
    )
    def test_all_short_inputs_follow_the_grammar(self, length: int) -> None:
        # Exhaustive over the characters the pattern can distinguish: the
        # bracket that opens, the one that closes, the pipe that starts an
        # alias, the line ending the target may not hold, and a filler
        # standing for everything else. The whole sequence is compared, so
        # the scan's resume points are pinned against ``finditer``'s
        # non-overlapping ones.
        for chars in itertools.product("[]|\na", repeat=length):
            text = "".join(chars)
            assert _scan(text) == _regex(text), text

    @pytest.mark.small
    @pytest.mark.parametrize(
        "text",
        [
            "[[a]]",
            "[[a|b]]",
            "[[[a]]",
            "[[a]]]",
            "[[a|b|c]]",
            "[[a|b\nc]]",
            "[[a\nb]]",
            "[[]]",
            "[[a|]]",
            "[[a|b]",
            "[[a[[b]]",
            "[[a]] and [[b|c]]",
            "![[a]]",
            "no brackets at all",
        ],
        ids=[
            "plain",
            "alias",
            "three-openers",
            "three-closers",
            "pipe-in-alias",
            "line-ending-in-alias",
            "line-ending-in-target",
            "empty-target",
            "empty-alias",
            "unterminated",
            "nested-opener",
            "two-links",
            "embed",
            "none",
        ],
    )
    def test_the_named_shapes_agree_too(self, text: str) -> None:
        assert _scan(text) == _regex(text)

    @pytest.mark.small
    def test_the_leftmost_opener_still_wins(self) -> None:
        # ``[[[a]]`` links ``[a``, not ``a``: the pattern's leftmost match
        # starts at the first ``[[``, and the target class admits ``[``.
        # Spelled out because it is the one case where "leftmost" is
        # visible in the stored row.
        assert _scan("[[[a]]") == [(6, "[a", None)]

    @pytest.mark.small
    def test_a_note_of_real_wikilinks_indexes_identically(self) -> None:
        note = (
            "# Title\n\n"
            "See [[one]] and [[two|the second]].\n\n"
            "An embed ![[three]], a fragment [[four#Heading]], and a table\n"
            "cell [[five\\|aliased]].\n"
        )
        assert [
            (link.target_path, link.link_text, link.fragment)
            for link in extract_links(note, SRC)
        ] == [
            ("one.md", "one", None),
            ("two.md", "the second", None),
            ("three.md", "three", None),
            # ``link_text`` is the target as written, fragment included:
            # it is read before the ``#`` split, which is pre-existing and
            # unchanged here.
            ("four.md", "four#Heading", "Heading"),
            ("five.md", "aliased", None),
        ]


@pytest.mark.small
@pytest.mark.parametrize(
    ("text", "target", "display", "fragment"),
    [
        ("[[Sq]uare]]", "Sq]uare.md", "Sq]uare", None),
        ("[[]start]]", "]start.md", "]start", None),
        ("[[a]b]c]]", "a]b]c.md", "a]b]c", None),
        ("[[Sq]uare|Square]]", "Sq]uare.md", "Square", None),
        ("[[Sq]uare#Heading]]", "Sq]uare.md", "Sq]uare#Heading", "Heading"),
        ("[[Sq]uare.md]]", "Sq]uare.md", "Sq]uare.md", None),
    ],
)
def test_single_bracket_in_target(
    text: str, target: str, display: str, fragment: str | None
) -> None:
    """Only a closing pair ends a target, as observed on #1384."""
    links = extract_links(text, SRC)
    assert [(link.target_path, link.link_text, link.fragment) for link in links] == [
        (target, display, fragment)
    ]


@pytest.mark.small
@pytest.mark.parametrize(
    "text",
    [
        "[[a|text [[Sq]uare]]",
        "[[a|[[b|text [[Sq]uare]]",
        "[[a|[[b|] [[Sq]uare]]",
        "[[a|line\n[[Sq]uare]]",
    ],
)
def test_failed_alias_keeps_inner_single_bracket_target(text: str) -> None:
    """A failed alias cannot hide an opener whose target contains its bracket."""
    assert _scan(text) == _regex(text)
    assert [link.target_path for link in extract_links(text, SRC)] == ["Sq]uare.md"]


# Medium: the wall-clock bound below is this regression test's only
# observable of the quadratic defect it guards (#2860, #2861).
@pytest.mark.medium
def test_failed_alias_retries_share_the_same_closing_bracket() -> None:
    """Retrying inner targets remains linear after an outer alias fails."""
    text = "[[a|" * 100000 + "[[Sq]uare]]"
    started = time.perf_counter()
    assert _scan(text) == [(len(text), "Sq]uare", None)]
    assert time.perf_counter() - started < TestTheScanIsLinear.BOUND
