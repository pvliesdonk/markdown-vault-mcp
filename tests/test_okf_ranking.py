"""Tests for OKF ranking downweights (#965, design §5, phase 6).

- The factor policy :func:`okf_downweight_factor` (deprecated / stale /
  reserved composition, ordering deprecated < stale < normal).
- The re-ranker :func:`apply_okf_downweight` (score scaling, re-sort,
  positive-only, no mutation).
- :class:`SearchManager`: every search mode applies the factors on an active
  bundle, and an inactive one ranks as a vault without OKF.
- One search through a ``Vault``, which wires its own detector in.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core.fts_index import FTSIndex
from markdown_vault_core.managers._ranking import apply_okf_downweight
from markdown_vault_core.okf import (
    OKF_DEPRECATED_WEIGHT,
    OKF_RESERVED_WEIGHT,
    OKF_STALE_WEIGHT,
    derive_annotation,
    okf_downweight_factor,
)
from markdown_vault_core.vault import Vault, VaultSettings
from tests.fixtures.okf import stub_detector
from tests.fixtures.search_manager import ranked_vectors, search_manager

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_vault_core.managers.search import SearchManager
    from markdown_vault_core.okf import OkfDetector


# ---------------------------------------------------------------------------
# Pure factor policy
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestOkfDownweightFactor:
    def test_normal_note_is_unchanged(self) -> None:
        assert (
            okf_downweight_factor({"status": "stable", "stale": False}, "n.md") == 1.0
        )

    def test_deprecated(self) -> None:
        f = okf_downweight_factor({"status": "deprecated", "stale": False}, "n.md")
        assert f == OKF_DEPRECATED_WEIGHT

    def test_stale(self) -> None:
        f = okf_downweight_factor({"status": "stable", "stale": True}, "n.md")
        assert f == OKF_STALE_WEIGHT

    @pytest.mark.parametrize("value", ["soon", "2026-01-01T00:00:00"])
    def test_unparseable_stale_after_is_downweighted(self, value: str) -> None:
        # Never fresh (OKF 0.3 §5.5, #2410), so it ranks as stale.
        annotation = derive_annotation({"stale_after": value})
        assert okf_downweight_factor(annotation, "n.md") == OKF_STALE_WEIGHT

    @pytest.mark.parametrize("name", ["index.md", "log.md", "guides/log.md"])
    def test_reserved_file(self, name: str) -> None:
        f = okf_downweight_factor({"status": "stable", "stale": False}, name)
        assert f == OKF_RESERVED_WEIGHT

    def test_deprecated_and_stale_compose(self) -> None:
        # A note that is both sinks below either alone.
        f = okf_downweight_factor({"status": "deprecated", "stale": True}, "n.md")
        assert f == OKF_DEPRECATED_WEIGHT * OKF_STALE_WEIGHT

    def test_ordering_deprecated_below_stale_below_normal(self) -> None:
        normal = okf_downweight_factor({"status": "stable", "stale": False}, "n.md")
        stale = okf_downweight_factor({"status": "stable", "stale": True}, "n.md")
        deprecated = okf_downweight_factor(
            {"status": "deprecated", "stale": False}, "n.md"
        )
        assert deprecated < stale < normal


# ---------------------------------------------------------------------------
# Pure re-ranker
# ---------------------------------------------------------------------------


@dataclass
class _Row:
    """Stand-in for FTSResult / _SemanticRow / _GroupableFTS (path + score)."""

    path: str
    score: float


def _factor_map(mapping: dict[str, float]) -> object:
    return lambda path: mapping.get(path, 1.0)


@pytest.mark.small
class TestApplyOkfDownweight:
    def test_all_unity_is_order_preserving(self) -> None:
        rows = [_Row("a.md", 1.0), _Row("b.md", 0.5)]
        out = apply_okf_downweight(rows, factor_for=lambda _p: 1.0)
        assert [(r.path, r.score) for r in out] == [("a.md", 1.0), ("b.md", 0.5)]

    def test_scales_and_resorts(self) -> None:
        rows = [_Row("dep.md", 1.0), _Row("norm.md", 0.9)]
        out = apply_okf_downweight(rows, factor_for=_factor_map({"dep.md": 0.5}))
        # dep.md 1.0*0.5=0.5 drops below norm.md 0.9.
        assert [r.path for r in out] == ["norm.md", "dep.md"]
        assert out[0].score == 0.9
        assert out[1].score == 0.5

    def test_only_positive_scores_scaled(self) -> None:
        rows = [_Row("neg.md", -0.3)]
        out = apply_okf_downweight(rows, factor_for=lambda _p: 0.5)
        # A negative score is left untouched so a demoting factor can't promote it.
        assert out[0].score == -0.3

    def test_input_not_mutated(self) -> None:
        rows = [_Row("x.md", 1.0)]
        apply_okf_downweight(rows, factor_for=lambda _p: 0.5)
        assert rows[0].score == 1.0

    def test_empty_rows(self) -> None:
        assert apply_okf_downweight([], factor_for=lambda _p: 0.5) == []


# ---------------------------------------------------------------------------
# SearchManager: which searches apply the factors, and when
# ---------------------------------------------------------------------------

# Same body for every note, so their base relevance is identical and the
# factors are the only differentiator.
_BODY = "# N\n\nZebra migration checklist steps and further zebra details here.\n"
_CORPUS = {
    "normal.md": _BODY,
    "stale.md": f"---\nstale_after: 2000-01-01\n---\n{_BODY}",
    "deprecated.md": f"---\nstatus: deprecated\n---\n{_BODY}",
    "index.md": _BODY,
    "log.md": _BODY,
    # Not part of the bundle (OKF 0.3 §3.2 rule 4): it has no lifecycle.
    ".drafts/old.md": f"---\nstatus: deprecated\n---\n{_BODY}",
}
_FACTORS = {
    "normal.md": 1.0,
    "stale.md": OKF_STALE_WEIGHT,
    "deprecated.md": OKF_DEPRECATED_WEIGHT,
    "index.md": OKF_RESERVED_WEIGHT,
    "log.md": OKF_RESERVED_WEIGHT,
    ".drafts/old.md": 1.0,
}


def _scores(manager: SearchManager, mode: str) -> dict[str, float]:
    results = manager.search("zebra", mode=mode, limit=10)
    scores = [result.score for result in results]
    assert scores == sorted(scores, reverse=True)
    return {result.path: result.score for result in results}


def _corpus_manager(okf_detector: OkfDetector | None) -> SearchManager:
    return search_manager(
        _CORPUS,
        okf_detector=okf_detector,
        vectors=ranked_vectors([(path, 0.9) for path in _CORPUS]),
    )


@pytest.mark.small
class TestSearchAppliesTheFactors:
    @pytest.mark.parametrize("mode", ["keyword", "semantic", "hybrid"])
    def test_an_active_bundle_scales_each_note_by_its_factor(self, mode: str) -> None:
        plain = _scores(_corpus_manager(None), mode)
        ranked = _scores(_corpus_manager(stub_detector()), mode)
        assert ranked == pytest.approx(
            {path: plain[path] * factor for path, factor in _FACTORS.items()}
        )

    @pytest.mark.parametrize("mode", ["keyword", "semantic", "hybrid"])
    def test_an_inactive_detector_changes_no_score(self, mode: str) -> None:
        plain = _scores(_corpus_manager(None), mode)
        inactive = _scores(_corpus_manager(stub_detector(active=False)), mode)
        assert inactive == plain

    def test_more_hits_in_a_note_cost_no_more_lookups(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        lookup, calls = FTSIndex.get_note, []

        def counting(index: FTSIndex, path: str) -> Any:
            calls.append(path)
            return lookup(index, path)

        monkeypatch.setattr(FTSIndex, "get_note", counting)

        def lookups(hits: int) -> int:
            calls.clear()
            manager = search_manager(
                {"n.md": _BODY},
                okf_detector=stub_detector(),
                vectors=ranked_vectors([("n.md", 0.9)] * hits),
            )
            assert [r.path for r in manager.search("zebra", mode="semantic")] == [
                "n.md"
            ]
            return len(calls)

        assert lookups(4) == lookups(1) > 0


@pytest.mark.medium
def test_a_declared_vault_ranks_by_the_factors(tmp_path: Path) -> None:
    (tmp_path / "index.md").write_text('---\nokf_version: "0.3"\n---\n# Root\n')
    for path in ("normal.md", "deprecated.md"):
        (tmp_path / path).write_text(_CORPUS[path], encoding="utf-8")
    vault = Vault(source_dir=tmp_path, settings=VaultSettings())
    try:
        vault.index.build_index()
        scores = {r.path: r.score for r in vault.reader.search("zebra")}
    finally:
        vault.close()
    assert scores["deprecated.md"] == pytest.approx(
        scores["normal.md"] * OKF_DEPRECATED_WEIGHT
    )
