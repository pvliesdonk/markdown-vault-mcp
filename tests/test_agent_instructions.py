"""The files every coding agent loads: ``AGENTS.md`` and the skills it lists.

``AGENTS.md`` is the one instruction file that is always loaded, and
``CLAUDE.md`` only imports it. The skills live under ``.agents/skills/``;
Claude Code finds them through a symlink of the same name under
``.claude/skills/``.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

# Each test reads the repository's files.
pytestmark = pytest.mark.medium

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS = REPO_ROOT / ".agents" / "skills"
# Claude Code warns above this many characters of always-loaded instructions.
AGENTS_LIMIT = 40_000
STUB = (
    "@AGENTS.md\n\nProject instructions live in `AGENTS.md` (domain content between its "
    "`DOMAIN-START` / `DOMAIN-END` markers). This file is only the import; put content in `AGENTS.md`.\n"
)


def _agents_md() -> str:
    return (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")


def _skills() -> list[str]:
    return sorted(path.parent.name for path in SKILLS.glob("*/SKILL.md"))


def test_agents_md_stays_within_the_limit() -> None:
    size = len(_agents_md())
    assert size <= AGENTS_LIMIT, (
        f"AGENTS.md is {size} characters; Claude Code warns above {AGENTS_LIMIT}. "
        "Move detail into docs/ or a skill under .agents/skills/."
    )


def test_claude_md_is_only_the_import() -> None:
    assert (REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8") == STUB, (
        "CLAUDE.md must stay the @AGENTS.md stub; put content in AGENTS.md"
    )


def test_claude_code_finds_every_skill_through_a_symlink() -> None:
    links = {
        path.name: path.resolve()
        for path in (REPO_ROOT / ".claude" / "skills").iterdir()
        if path.is_symlink()
    }

    assert links == {name: SKILLS.resolve() / name for name in _skills()}


def test_agents_md_lists_every_skill() -> None:
    _, _, rest = _agents_md().partition("\n## Skills\n")
    section, _, _ = rest.partition("\n## ")

    assert sorted(re.findall(r"^- `([^`]+)`", section, re.M)) == _skills()


def test_the_grilling_skill_is_the_copy_its_notice_names() -> None:
    skill = SKILLS / "grilling"
    copy = (skill / "SKILL.md").read_bytes()
    blob = hashlib.sha1(b"blob %d\0" % len(copy) + copy, usedforsecurity=False)
    notice = (skill / "NOTICE.md").read_text(encoding="utf-8")
    assert f"- Git blob: `{blob.hexdigest()}`" in notice, (
        "SKILL.md of the grilling skill is not the file NOTICE.md names: it is "
        "someone else's and is replaced as a whole, with the notice, never edited"
    )
