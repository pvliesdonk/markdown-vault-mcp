"""Vale configuration contract.

`.vale.ini` activates the vocabulary layers the prose needs, and names each
style pack by one release
(`docs/design/reference/vale-style-packages.md`).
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
