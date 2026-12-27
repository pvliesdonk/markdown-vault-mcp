"""Vale configuration contract.

`.vale.ini` activates the vocabulary layers the prose needs, names each style
pack by one release (`docs/design/reference/vale-style-packages.md`), and
applies no style to the agent skills
(`docs/design/reference/vale-format-sections.md`).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_vale_ini_activates_the_template_vocabulary() -> None:
    ini = (REPO_ROOT / ".vale.ini").read_text(encoding="utf-8")
    m = re.search(r"^Vocab\s*=\s*(.+)$", ini, re.M)
    assert m, ".vale.ini has no `Vocab =` line"
    layers = {v.strip() for v in m.group(1).split(",")}
    assert "Template" in layers, (
        f"`Vocab = {m.group(1).strip()}` does not list the template layer; set it to "
        "`Vocab = Base, Template` so terms the template's prose needs "
        "(vocabularies/Template/accept.txt, re-rendered on every update) are accepted"
    )
    assert (
        REPO_ROOT / ".vale/styles/config/vocabularies/Template/accept.txt"
    ).is_file()


_RELEASE_URL = re.compile(
    r"https://github\.com/[\w.-]+/[\w.-]+/releases/download/v\d[\w.-]*/[\w.-]+\.zip"
)


@pytest.mark.medium  # reads `.vale.ini`, which a small test may not open
def test_every_style_pack_is_pinned_to_one_release() -> None:
    """A bare pack name resolves to the newest release at each `vale sync` (#2939).

    This checks the form of each entry alone. Whether the pinned Vale loads
    the release an entry names shows in CI's `Docs Prose (Vale)` job, which
    downloads the packs again on the run that follows a change to `.vale.ini`.
    """
    ini = (REPO_ROOT / ".vale.ini").read_text(encoding="utf-8")
    m = re.search(r"^Packages\s*=\s*(.+)$", ini, re.M)
    assert m, ".vale.ini has no `Packages =` line"
    entries = [entry.strip() for entry in m.group(1).split(",")]
    unpinned = [entry for entry in entries if not _RELEASE_URL.fullmatch(entry)]
    assert not unpinned, (
        f"`Packages` names {unpinned} without a release: write each pack as "
        "`https://github.com/<owner>/<pack>/releases/download/v<version>/<pack>.zip`, "
        "so that every `vale sync` downloads the rules the pinned Vale was checked with"
    )


def _sections(ini: str) -> list[tuple[str, list[str]]]:
    """Return each `[section]` of an INI text with its settings, in file order."""
    sections: list[tuple[str, list[str]]] = []
    for raw in ini.splitlines():
        line = raw.strip()
        if header := re.fullmatch(r"\[(.+)\]", line):
            sections.append((header.group(1), []))
        elif sections and line and not line.startswith("#"):
            sections[-1][1].append(re.sub(r"\s*=\s*", "=", line))
    return sections


@pytest.mark.medium  # reads `.vale.ini`, which a small test may not open
def test_no_style_applies_to_an_agent_skill() -> None:
    """The skills section is the last one, and it names no style (#3006).

    Vale gives a file the `BasedOnStyles` of the last section that matches
    it, so a section written after this one, or a style named in it, would
    put the docs styles back on the skills.

    This checks the form of the section, not what Vale does with it. It does
    not see a rule that `[*.md]` switches on by name, which the pinned Vale
    still runs on the skills.
    """
    ini = (REPO_ROOT / ".vale.ini").read_text(encoding="utf-8")
    pattern, settings = _sections(ini)[-1]
    assert pattern == "**/{.agents,.claude}/skills/**", (
        f"the last section of .vale.ini is `[{pattern}]`; keep the agent "
        "skills section last, or a later section's styles apply to them"
    )
    assert settings == ["BasedOnStyles="], (
        f"the agent skills section sets {settings}; it holds `BasedOnStyles =` "
        "with nothing after it, and no other key"
    )
