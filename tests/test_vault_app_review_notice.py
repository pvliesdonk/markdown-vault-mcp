"""What the vault apps say of a recorded review of a note (#2385).

A review is not bound to the text it was given for, so a view shows the field
with a notice. The functions of the views run here, under Node.js.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

import markdown_vault_mcp
from markdown_vault_core.okf import derive_annotation

_VIEWS = Path(markdown_vault_mcp.__file__).parent / "static" / "spa" / "views"
_NOTICE = "Supplied verified field. Review applicability to current content: unknown."

# What each view calls to show the frontmatter of a note.
_RENDERERS = {
    "note": (
        ["escHtml", "propEntries", "showsReviewNotice", "renderProps"],
        "renderProps(fm, okf)",
    ),
    "context": (
        ["escapeHtml", "showsReviewNotice", "renderChips", "renderFrontmatter"],
        "renderChips(fm, okf) + renderFrontmatter(fm)",
    ),
}


def _shown(view: str, notes: list[tuple[dict[str, Any], Any]]) -> list[str]:
    """What *view* shows for each frontmatter and ``okf`` answer in *notes*."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to run the functions of the page")
    source = (_VIEWS / f"{view}.js").read_text(encoding="utf-8")
    names, call = _RENDERERS[view]
    functions = []
    for name in names:
        found = re.search(rf"(?ms)^  function {name}\(.*?^  }}", source)
        assert found is not None, name
        functions.append(found.group())
    script = f"""
        const PROPS_SHOWN = 3; const CHEVRON = '';
        {"".join(functions)}
        const notes = {json.dumps(notes)};
        console.log(JSON.stringify(notes.map(([fm, okf]) => {call})));
    """
    run = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    shown: list[str] = json.loads(run.stdout)
    return shown


_REVIEW = {"verified": [{"by": "human:<reviewer>", "at": "2099-01-01"}]}
_FIELDS = {"type": "Reference", "title": "T", "status": "<draft>"}


@pytest.mark.medium
@pytest.mark.parametrize("view", _RENDERERS)
def test_the_notice_is_there_unless_the_server_rules_a_review_out(view: str) -> None:
    tier = {"trust_tier": "unverified"}
    cases: dict[str, tuple[dict[str, Any], Any, bool]] = {
        "review": (_REVIEW, derive_annotation(_REVIEW), True),
        "no review": ({"title": "T"}, derive_annotation({}), False),
        "empty review": ({"verified": []}, derive_annotation({"verified": []}), False),
        "malformed": ({"verified": "x"}, derive_annotation({"verified": "x"}), True),
        "vault without OKF": (_REVIEW, None, False),
        "OKF a list": (_REVIEW, [], False),
        "OKF a text": (_REVIEW, "okf", False),
        "not told": (_REVIEW, tier, True),
        "unreadable": (_REVIEW, {**tier, "review_applicability": "none"}, True),
        "null": (_REVIEW, {**tier, "review_applicability": None}, True),
        "other state": (
            _REVIEW,
            {**tier, "review_applicability": {"state": "other"}},
            True,
        ),
        "not told, no review": ({"title": "T"}, tier, False),
    }
    shown = _shown(view, [(fm, okf) for fm, okf, _ in cases.values()])
    noticed = {name: _NOTICE in html for name, html in zip(cases, shown, strict=True)}
    assert noticed == {name: notice for name, (_, _, notice) in cases.items()}


@pytest.mark.medium
@pytest.mark.parametrize("view", _RENDERERS)
def test_the_fields_are_shown_as_they_were_written(view: str) -> None:
    fm = {**_FIELDS, **_REVIEW}
    [shown] = _shown(view, [(fm, derive_annotation(fm))])
    assert "human:&lt;reviewer&gt;" in shown
    assert "2099-01-01" in shown
    assert "&lt;draft&gt;" in shown
    # A view can show a field twice, and has to escape it each time.
    assert "<draft>" not in shown
    assert "<reviewer>" not in shown
    # The classification is the server's word, and says more than the field.
    assert "human-reviewed" not in shown


@pytest.mark.medium
def test_the_notice_is_in_sight_when_the_field_is_folded_away() -> None:
    fm = {**_FIELDS, **_REVIEW}
    [shown] = _shown("note", [(fm, derive_annotation(fm))])
    assert shown.index(_NOTICE) < shown.index('id="preview-props"')
    folded = shown.partition("prop-extra")[2]
    assert "verified" in folded
