"""Synthetic OKF notes and checks shared by the OKF test modules."""

from __future__ import annotations

import datetime as _dt
import re
from typing import TYPE_CHECKING
from unittest.mock import create_autospec

import pytest

from markdown_vault_core.okf import OkfDetector, OkfState

if TYPE_CHECKING:
    from pathlib import Path

#: A bundle root that declares OKF.
ROOT_INDEX = '---\nokf_version: "0.2"\ntitle: Root\n---\n# Root\n'

#: A concept with one recorded review and a producer that is not this server.
VERIFIED_NOTE = (
    "---\n"
    "type: Playbook\n"
    "title: Playbook\n"
    "verified:\n"
    "  - by: human:peter\n"
    "    at: 2026-01-01\n"
    "generated:\n"
    "  by: process:enrich\n"
    "---\n"
    "# Playbook\n\nBody.\n"
)

#: ``VERIFIED_NOTE``'s review as it reads back: a write keeps it as history
#: (OKF 0.3 §5.3; #2405).
KEPT_VERIFIED = [{"by": "human:peter", "at": "2026-01-01"}]

_STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def stub_detector(*, active: bool = True, server_actions: bool = True) -> OkfDetector:
    """A detector that answers with one state and reads no file."""
    detector = create_autospec(OkfDetector, instance=True)
    detector.state.return_value = OkfState(
        mode="auto",
        declared_version=None,
        active=active and server_actions,
        server_actions_active=server_actions,
    )
    return detector


def assert_recent_utc_stamp(value: object) -> None:
    """A live stamp is a UTC instant in the spec's form, written just now."""
    assert isinstance(value, str) and _STAMP_RE.match(value), value
    written = _dt.datetime.fromisoformat(value)
    assert abs(_dt.datetime.now(_dt.UTC) - written) < _dt.timedelta(minutes=5)


@pytest.fixture
def malformed_okf_note(okf_vault: Path) -> tuple[str, Path, bytes]:
    """Create a malformed provenance note and capture its original bytes."""
    path = "guides/malformed.md"
    raw = (
        "---\ntype: Note\nsources: https://example.com\n"
        "generated: codex at a date\n---\n# Malformed\n\n"
        "Zebra malformed provenance.\n\n## Steps\n\nZebra checklist.\n"
    )
    note = okf_vault / path
    note.write_text(raw, encoding="utf-8")
    return path, note, note.read_bytes()
