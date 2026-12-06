"""Tests for the OKF enforced-write layer (#964, design §6).

Covers the four pieces of the frontmatter-enforcement phase:

- The pure transforms in ``okf.py`` (:func:`apply_okf_write_stamp`,
  :func:`append_okf_verification`).
- The runtime seam in ``_okf_write.py`` (actor resolution, the enrichment
  builder, and the suppress contextvar).
- Config cross-validation (``OKF_WRITE`` requires ``OKF_MODE != off``).
- The write matrix end-to-end through a writable, OKF-active vault
  (body write / body edit / append / frontmatter-only edit restamp
  ``generated`` and keep ``verified`` as history; rename touches neither) and the ``okf_verify`` tool under both an authed and a
  no-auth server.
"""

from __future__ import annotations

import datetime as _dt
import re
from typing import TYPE_CHECKING, Any

import frontmatter as fm
import pytest
from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult
from fastmcp.exceptions import ToolError
from mcp.shared.exceptions import MCPError

from markdown_vault_mcp import _okf_write
from markdown_vault_mcp._okf_write import (
    OkfWriteIntent,
    build_okf_write_enrich,
    okf_write_intent,
    okf_write_suppressed,
    resolve_human_subject,
    tool_actor,
)
from markdown_vault_mcp.hashing import compute_etag
from markdown_vault_mcp.okf import (
    BundleMembership,
    OkfDetector,
    append_okf_verification,
    apply_okf_write_stamp,
)
from markdown_vault_mcp.scanner import parse_frontmatter
from markdown_vault_mcp.vault import Vault, VaultSettings
from tests.conftest import (
    _parse_tool_data,
    wait_for_mcp_writer_drain,
    wait_for_writer_drain,
)
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator
    from pathlib import Path

_NOW = _dt.datetime(2026, 8, 9, 14, 30, 5, tzinfo=_dt.UTC)
#: The stamp the spec's examples show: UTC, ``Z``, seconds (#1372).
_ISO = "2026-08-09T14:30:05Z"
_STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _assert_recent_utc_stamp(value: object) -> None:
    """A live stamp is a UTC instant in the spec's form, written just now."""
    assert isinstance(value, str) and _STAMP_RE.match(value), value
    written = _dt.datetime.fromisoformat(value)
    assert abs(_dt.datetime.now(_dt.UTC) - written) < _dt.timedelta(minutes=5)


# ---------------------------------------------------------------------------
# Pure transforms: apply_okf_write_stamp
# ---------------------------------------------------------------------------


#: The ``human:peter`` event the fixtures carry, as it reads back: a write
#: keeps it as history (OKF 0.3 §5.3; #2405).
_KEPT_VERIFIED = [{"by": "human:peter", "at": "2026-01-01"}]


class TestApplyOkfWriteStamp:
    @pytest.mark.parametrize("existing_stamp", [False, True])
    def test_preserves_sources_and_other_fields(self, existing_stamp: bool) -> None:
        stamp = "generated: {by: old, at: old}\n" if existing_stamp else ""
        text = (
            "---\nzeta: {zeta: 1, alpha: 2}\ntype: Playbook\n"
            + stamp
            + "verified: [{by: 'human:old', at: old}]\n"
            "sources: [{resource: 'https://example.com/a', id: a}]\n"
            "x_custom: 1\nalpha: false\n---\n\n# Body\n\nText."
        )
        before = fm.loads(text)
        post = fm.loads(
            apply_okf_write_stamp(
                text,
                actor="human:writer",
                now=_NOW,
                stored=text.replace("Text.", "Older text."),
            )
        )
        expected = (
            ["zeta", "type", "generated", "verified", "sources", "x_custom", "alpha"]
            if existing_stamp
            else [
                "zeta",
                "type",
                "verified",
                "sources",
                "x_custom",
                "alpha",
                "generated",
            ]
        )
        assert list(post.metadata) == expected
        assert post.metadata["generated"] == {"by": "human:writer", "at": _ISO}
        assert list(post.metadata["generated"]) == ["by", "at"]
        for key in ("zeta", "type", "verified", "sources", "x_custom", "alpha"):
            assert post.metadata[key] == before.metadata[key]
        assert list(post.metadata["zeta"]) == ["zeta", "alpha"]
        assert list(post.metadata["sources"][0]) == ["resource", "id"]
        assert post.content == before.content

    def test_keeps_unknown_keys_inside_generated(self) -> None:
        # OKF 0.3 §4.1: a producer "MUST keep the keys that it does not
        # know", inside ``generated`` too (#2484).
        text = (
            "---\ntype: Playbook\ngenerated:\n  x-model: foo\n  by: agent/1.0\n"
            "  at: '2026-01-01T00:00:00Z'\n  prompt_id: 42\n---\n\nNew text.\n"
        )
        out = apply_okf_write_stamp(
            text,
            actor="human:bob",
            now=_NOW,
            stored=text.replace("New text.", "Old text."),
        )
        generated = fm.loads(out).metadata["generated"]
        assert generated == {
            "x-model": "foo",
            "by": "human:bob",
            "at": _ISO,
            "prompt_id": 42,
        }
        assert list(generated) == ["x-model", "by", "at", "prompt_id"]

    def test_replaces_a_generated_that_is_not_a_mapping(self) -> None:
        text = "---\ntype: Playbook\ngenerated: yesterday\n---\n\nText.\n"
        out = apply_okf_write_stamp(text, actor="a/1", now=_NOW)
        assert fm.loads(out).metadata["generated"] == {"by": "a/1", "at": _ISO}

    def test_stamps_generated_on_a_note_without_frontmatter(self) -> None:
        out = apply_okf_write_stamp("# Note\n\nBody.\n", actor="a/1", now=_NOW)
        post = fm.loads(out)
        assert post.metadata["generated"] == {"by": "a/1", "at": _ISO}
        assert "Body." in post.content

    def test_keeps_verified_as_history_on_content_change(self) -> None:
        # OKF 0.3 §5.3: "Earlier events stay in the file as history." The
        # stamp moves generated.at; whether an event is current is the
        # reader's comparison, not the writer's deletion (#2405).
        text = (
            "---\n"
            "verified:\n"
            "  - by: human:peter\n"
            "    at: 2026-01-01\n"
            "title: T\n"
            "---\n"
            "# T\n"
        )
        stored = text.replace("# T\n", "# Older T\n")
        out = apply_okf_write_stamp(text, actor="human:x", now=_NOW, stored=stored)
        # The verified lines are kept byte for byte (#2419), so read them the
        # way the server does (YAML 1.2: the date stays a string).
        meta = parse_frontmatter(out).metadata
        assert meta["verified"] == _KEPT_VERIFIED
        assert meta["generated"] == {"by": "human:x", "at": _ISO}
        # Unrelated fields survive.
        assert meta["title"] == "T"

    def test_verified_comes_from_the_stored_note_not_the_written_text(
        self,
    ) -> None:
        # A write cannot record a review: only okf_verify adds an event.
        stored = "---\nverified:\n  - by: human:peter\n    at: 2026-01-01\n---\n# T\n"
        forged = (
            "---\nverified:\n  - by: human:peter\n    at: 2026-01-01\n"
            "  - by: human:alice\n    at: '2099-01-01T00:00:00Z'\n---\n# T\n"
        )
        out = apply_okf_write_stamp(forged, actor="a/1", now=_NOW, stored=stored)
        assert fm.loads(out).metadata["verified"] == _KEPT_VERIFIED

    def test_a_write_that_drops_verified_keeps_the_stored_history(self) -> None:
        stored = "---\nverified:\n  - by: human:peter\n    at: 2026-01-01\n---\n# T\n"
        out = apply_okf_write_stamp(
            "# T\n\nNew.\n", actor="a/1", now=_NOW, stored=stored
        )
        assert fm.loads(out).metadata["verified"] == _KEPT_VERIFIED

    @pytest.mark.parametrize(
        "stored",
        [None, "# T\n", "---\ntitle: [unclosed\n---\n# T\n"],
        ids=["new-note", "stored-without-verified", "stored-unparseable"],
    )
    def test_written_verified_is_dropped_without_stored_history(
        self, stored: str | None
    ) -> None:
        text = (
            "---\nverified: {by: 'human:alice', at: '2099-01-01T00:00:00Z'}\n---\n# T\n"
        )
        out = apply_okf_write_stamp(text, actor="a/1", now=_NOW, stored=stored)
        assert "verified" not in fm.loads(out).metadata

    def test_same_actor_same_instant_re_stamp_is_idempotent(self) -> None:
        # Once a note carries this exact actor/instant stamp, re-stamping is a byte-for-byte no-op — its YAML formatting is frozen.
        once = apply_okf_write_stamp("# T\n\nBody.\n", actor="t/1", now=_NOW)
        assert apply_okf_write_stamp(once, actor="t/1", now=_NOW) == once

    def test_a_local_offset_instant_is_written_as_utc(self) -> None:
        # 16:30:05 at +02:00 is 14:30:05Z; the stamp carries one spelling
        # for every deployment (OKF v0.2 §5 as amended 2026-08-21; #1372).
        local = _dt.datetime(
            2026, 8, 9, 16, 30, 5, tzinfo=_dt.timezone(_dt.timedelta(hours=2))
        )
        out = apply_okf_write_stamp("# Note\n", actor="a/1", now=local)
        assert fm.loads(out).metadata["generated"]["at"] == _ISO

    def test_a_naive_instant_is_refused(self) -> None:
        # A naive value would be read as the host's local time and silently
        # become an offset the caller never stated — the class of ambiguity
        # the amendment exists to remove. Callers pass an aware instant.
        with pytest.raises(ValueError, match="aware"):
            apply_okf_write_stamp(
                "# Note\n", actor="a/1", now=_dt.datetime(2026, 8, 9, 14, 30, 5)
            )

    def test_the_stamp_is_a_quoted_string_not_a_yaml_timestamp(self) -> None:
        # A datetime value would be re-dumped as ``2026-08-09 14:30:05+00:00``,
        # the corruption the amendment names; a string stays as written.
        out = apply_okf_write_stamp("# Note\n", actor="a/1", now=_NOW)
        assert "at: '2026-08-09T14:30:05Z'" in out
        assert isinstance(fm.loads(out).metadata["generated"]["at"], str)

    def test_human_actor_is_recorded_verbatim(self) -> None:
        out = apply_okf_write_stamp("body\n", actor="human:peter", now=_NOW)
        assert fm.loads(out).metadata["generated"]["by"] == "human:peter"


# ---------------------------------------------------------------------------
# Pure transforms: append_okf_verification
# ---------------------------------------------------------------------------


class TestAppendOkfVerification:
    @pytest.mark.parametrize("existing_verification", [False, True])
    def test_preserves_body_and_other_fields(self, existing_verification: bool) -> None:
        verification = (
            "verified: [{by: 'human:old', at: old}]\n" if existing_verification else ""
        )
        text = (
            "---\nzeta: {zeta: 1, alpha: 2}\n"
            + verification
            + "sources: [{resource: 'https://example.com', id: source}]\n"
            "title: T\nalpha: false\n---\n\n# T\n\nBody line."
        )
        before = fm.loads(text)
        post = fm.loads(append_okf_verification(text, subject="reviewer", now=_NOW))
        expected = (
            ["zeta", "verified", "sources", "title", "alpha"]
            if existing_verification
            else ["zeta", "sources", "title", "alpha", "verified"]
        )
        assert list(post.metadata) == expected
        assert post.metadata["verified"] == [
            *before.metadata.get("verified", []),
            {"by": "human:reviewer", "at": _ISO},
        ]
        for key in ("zeta", "sources", "title", "alpha"):
            assert post.metadata[key] == before.metadata[key]
        assert list(post.metadata["zeta"]) == ["zeta", "alpha"]
        assert list(post.metadata["sources"][0]) == ["resource", "id"]
        assert post.content == before.content

    def test_creates_verified_list_when_absent(self) -> None:
        out = append_okf_verification("# N\n", subject="peter", now=_NOW)
        meta = fm.loads(out).metadata
        assert meta["verified"] == [{"by": "human:peter", "at": _ISO}]

    def test_appends_to_existing_list(self) -> None:
        text = "---\nverified:\n  - by: human:alice\n    at: 2026-01-01\n---\n# N\n"
        meta = fm.loads(
            append_okf_verification(text, subject="peter", now=_NOW)
        ).metadata
        # The pre-existing unquoted YAML date round-trips as a date object; the
        # appended entry carries the ISO string we wrote.
        assert meta["verified"] == [
            {"by": "human:alice", "at": "2026-01-01"},
            {"by": "human:peter", "at": _ISO},
        ]

    def test_a_bare_mapping_is_kept_as_the_first_entry(self) -> None:
        # The spec's single-verifier shorthand is a one-element list; the
        # existing attestation must survive the append (#1357).
        text = "---\nverified:\n  by: human:alice\n  at: 2026-01-01\n---\n# N\n"
        meta = fm.loads(
            append_okf_verification(text, subject="peter", now=_NOW)
        ).metadata
        assert meta["verified"] == [
            {"by": "human:alice", "at": "2026-01-01"},
            {"by": "human:peter", "at": _ISO},
        ]

    def test_scalar_verified_is_kept_as_one_item(self) -> None:
        # OKF 0.3 §11.2 rule 2: a scalar is one item, so it stays in the list.
        text = "---\nverified: nonsense\n---\n# N\n"
        meta = fm.loads(
            append_okf_verification(text, subject="peter", now=_NOW)
        ).metadata
        assert meta["verified"] == ["nonsense", {"by": "human:peter", "at": _ISO}]

    @pytest.mark.parametrize("value", ["null", "''", "[]"])
    def test_absent_verified_starts_a_list(self, value: str) -> None:
        text = f"---\nverified: {value}\n---\n# N\n"
        meta = fm.loads(
            append_okf_verification(text, subject="peter", now=_NOW)
        ).metadata
        assert meta["verified"] == [{"by": "human:peter", "at": _ISO}]


# ---------------------------------------------------------------------------
# Actor resolution (_okf_write)
# ---------------------------------------------------------------------------


class TestActorResolution:
    def test_tool_actor_format(self) -> None:
        assert tool_actor("1.2.3") == "markdown-vault-mcp/1.2.3"

    def test_resolve_human_subject_present(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: "peter")
        monkeypatch.setattr(
            "markdown_vault_mcp._subject.get_claims", lambda: {"sub": "peter"}
        )
        assert resolve_human_subject() == "peter"

    @pytest.mark.parametrize("value", [None, "local"])
    def test_resolve_human_subject_unattributable(
        self, monkeypatch: pytest.MonkeyPatch, value: str | None
    ) -> None:
        monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: value)
        assert resolve_human_subject() is None


# ---------------------------------------------------------------------------
# Enrichment builder (_okf_write.build_okf_write_enrich)
# ---------------------------------------------------------------------------


def _active_detector(tmp_path: Path) -> OkfDetector:
    """An OKF detector forced active via mode='on'."""
    return OkfDetector(tmp_path, mode="on")


def _inactive_detector(tmp_path: Path) -> OkfDetector:
    """An auto-mode detector with no declaration and no grant (actions off)."""
    return OkfDetector(tmp_path, mode="auto")


#: The smallest concept: a non-reserved ``.md`` file with a ``type`` (§3.2).
_CONCEPT = "---\ntype: Note\n---\n# N\n"


class TestBuildOkfWriteEnrich:
    def test_returns_none_when_disabled(self, tmp_path: Path) -> None:
        assert (
            build_okf_write_enrich(
                okf_write=False,
                detector=_active_detector(tmp_path),
                version="1",
                membership=BundleMembership.of_files(tmp_path),
            )
            is None
        )

    def test_stamps_on_active_write(self, tmp_path: Path) -> None:
        enrich = build_okf_write_enrich(
            okf_write=True,
            detector=_active_detector(tmp_path),
            version="9.9",
            membership=BundleMembership.of_files(tmp_path),
        )
        assert enrich is not None
        meta = fm.loads(enrich(_CONCEPT, "write", path="n.md")).metadata
        # No request intent bound → default tool actor.
        assert meta["generated"]["by"] == "markdown-vault-mcp/9.9"

    def test_noop_on_delete_and_rename_ops(self, tmp_path: Path) -> None:
        enrich = build_okf_write_enrich(
            okf_write=True,
            detector=_active_detector(tmp_path),
            version="1",
            membership=BundleMembership.of_files(tmp_path),
        )
        assert enrich is not None
        assert enrich(_CONCEPT, "delete", path="n.md") == _CONCEPT
        assert enrich(_CONCEPT, "rename", path="n.md") == _CONCEPT

    def test_noop_when_server_actions_off(self, tmp_path: Path) -> None:
        enrich = build_okf_write_enrich(
            okf_write=True,
            detector=_inactive_detector(tmp_path),
            version="1",
            membership=BundleMembership.of_files(tmp_path),
        )
        assert enrich is not None
        assert enrich(_CONCEPT, "write", path="n.md") == _CONCEPT

    def test_granted_detector_stamps_without_declaration(self, tmp_path: Path) -> None:
        detector = OkfDetector(tmp_path, mode="auto", granted=True)
        enrich = build_okf_write_enrich(
            okf_write=True,
            detector=detector,
            version="1",
            membership=BundleMembership.of_files(tmp_path),
        )
        assert enrich is not None
        assert "generated" in fm.loads(enrich(_CONCEPT, "write", path="n.md")).metadata

    def test_suppress_intent_makes_it_a_noop(self, tmp_path: Path) -> None:
        enrich = build_okf_write_enrich(
            okf_write=True,
            detector=_active_detector(tmp_path),
            version="1",
            membership=BundleMembership.of_files(tmp_path),
        )
        assert enrich is not None
        with okf_write_suppressed():
            assert enrich(_CONCEPT, "write", path="n.md") == _CONCEPT

    def test_bound_intent_actor_is_used(self, tmp_path: Path) -> None:
        enrich = build_okf_write_enrich(
            okf_write=True,
            detector=_active_detector(tmp_path),
            version="1",
            membership=BundleMembership.of_files(tmp_path),
        )
        assert enrich is not None
        with okf_write_intent(OkfWriteIntent(actor="human:peter")):
            meta = fm.loads(enrich(_CONCEPT, "write", path="n.md")).metadata
        assert meta["generated"]["by"] == "human:peter"

    @pytest.mark.parametrize(
        ("path", "text"),
        [
            ("log.md", "# Log\n\n## 2026-11-28\n* entry\n"),
            ("sub/index.md", "---\ntype: Note\n---\n# Index\n"),
            ("index.md", "---\nokf_version: '0.3'\ntype: Note\n---\n# Root\n"),
            ("notes/readme.md", "# Readme\n"),
            ("skill/SKILL.md", "---\nname: s\ndescription: d\n---\n# S\n"),
            ("n.md", "---\ntype: ''\n---\n# N\n"),
            ("n.md", "---\ntype: '  '\n---\n# N\n"),
            ("n.md", "---\ntype:\n---\n# N\n"),
            ("n.md", "---\ntitle: [unclosed\n---\n# N\n"),
            ("n.txt", _CONCEPT),
            (".drafts/n.md", _CONCEPT),
            ("notes/.wip.md", _CONCEPT),
        ],
    )
    def test_a_file_that_is_not_a_concept_lands_as_given(
        self, tmp_path: Path, path: str, text: str
    ) -> None:
        # The stamp is for concepts: a non-reserved .md file whose written
        # frontmatter has a non-empty type (OKF 0.3 §3.2, #2486).
        enrich = build_okf_write_enrich(
            okf_write=True,
            detector=_active_detector(tmp_path),
            version="1",
            membership=BundleMembership.of_files(tmp_path),
        )
        assert enrich is not None
        assert enrich(text, "write", path=path) == text
        assert enrich(text, "edit", path=path, stored=text) == text

    def test_a_write_that_gives_a_file_a_type_is_stamped(self, tmp_path: Path) -> None:
        enrich = build_okf_write_enrich(
            okf_write=True,
            detector=_active_detector(tmp_path),
            version="1",
            membership=BundleMembership.of_files(tmp_path),
        )
        assert enrich is not None
        out = enrich(_CONCEPT, "edit", path="readme.md", stored="# Readme\n")
        assert "generated" in fm.loads(out).metadata


class TestIntentContextvar:
    def test_current_intent_defaults_none(self) -> None:
        assert _okf_write.current_okf_intent() is None

    def test_intent_reset_after_block(self) -> None:
        with okf_write_intent(OkfWriteIntent(actor="a")):
            assert _okf_write.current_okf_intent() == OkfWriteIntent(actor="a")
        assert _okf_write.current_okf_intent() is None

    def test_suppress_sets_suppress_flag(self) -> None:
        with okf_write_suppressed():
            intent = _okf_write.current_okf_intent()
            assert intent is not None and intent.suppress is True


# ---------------------------------------------------------------------------
# Config cross-validation
# ---------------------------------------------------------------------------


class TestConfigCrossValidation:
    def test_okf_write_requires_non_off_mode(self) -> None:
        from markdown_vault_mcp.config_sections.content import ContentConfig
        from markdown_vault_mcp.exceptions import ConfigurationError

        with pytest.raises(ConfigurationError, match="okf_write"):
            ContentConfig(okf_write=True, okf_mode="off")

    @pytest.mark.parametrize("mode", ["auto", "on"])
    def test_okf_write_allowed_with_active_modes(self, mode: str) -> None:
        from markdown_vault_mcp.config_sections.content import ContentConfig

        cfg = ContentConfig(okf_write=True, okf_mode=mode)
        assert cfg.okf_write is True

    @pytest.mark.parametrize("bad", ["nope", "ELICIT", "auth", ""])
    def test_okf_verify_rejects_unknown_value(self, bad: str) -> None:
        from markdown_vault_mcp.config_sections.content import ContentConfig
        from markdown_vault_mcp.exceptions import ConfigurationError

        with pytest.raises(ConfigurationError, match="okf_verify must be one of"):
            ContentConfig(okf_write=True, okf_verify=bad)

    @pytest.mark.parametrize("mode", ["off", "trust-auth"])
    def test_okf_verify_non_default_allowed_without_okf_write(self, mode: str) -> None:
        from markdown_vault_mcp.config_sections.content import ContentConfig

        # okf_verify follows the general write policy, not OKF_WRITE (#2380).
        assert ContentConfig(okf_write=False, okf_verify=mode).okf_verify == mode

    def test_okf_verify_default_allowed_without_okf_write(self) -> None:
        from markdown_vault_mcp.config_sections.content import ContentConfig

        assert ContentConfig(okf_write=False).okf_verify == "elicit"

    @pytest.mark.parametrize("mode", ["elicit", "off", "trust-auth"])
    def test_okf_verify_allowed_with_okf_write(self, mode: str) -> None:
        from markdown_vault_mcp.config_sections.content import ContentConfig

        cfg = ContentConfig(okf_write=True, okf_verify=mode)
        assert cfg.okf_verify == mode


# ---------------------------------------------------------------------------
# Invalidation matrix — end to end through a writable, OKF-active vault
# ---------------------------------------------------------------------------

_ROOT_INDEX = '---\nokf_version: "0.2"\ntitle: Root\n---\n# Root\n'

_VERIFIED_NOTE = (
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


def _meta(vault: Vault, path: str) -> dict[str, Any]:
    note = vault.reader.read(path)
    assert note is not None
    return dict(note.frontmatter)


@pytest.fixture
def enforced_vault(tmp_path: Path) -> Iterator[Vault]:
    """A writable vault that declares OKF and has OKF_WRITE enabled."""
    root = tmp_path / "vault"
    root.mkdir()
    (root / "index.md").write_text(_ROOT_INDEX, encoding="utf-8")
    col = Vault(
        source_dir=root,
        settings=VaultSettings(read_only=False, okf_mode="on", okf_write=True),
    )
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


class TestContentWriteMatrix:
    def test_body_write_keeps_verified_and_stamps(self, enforced_vault: Vault) -> None:
        (enforced_vault._source_dir / "note.md").write_text(
            _VERIFIED_NOTE, encoding="utf-8"
        )
        enforced_vault.index.build_index()
        # The written text drops `verified`; the stored history survives.
        enforced_vault.writer.write(
            "note.md", "---\ntype: Playbook\ntitle: Playbook\n---\n# New\n"
        )
        wait_for_writer_drain(enforced_vault)
        meta = _meta(enforced_vault, "note.md")
        assert meta["verified"] == _KEPT_VERIFIED
        assert meta["generated"]["by"].startswith("markdown-vault-mcp/")
        _assert_recent_utc_stamp(meta["generated"]["at"])

    def test_write_cannot_add_a_verification(self, enforced_vault: Vault) -> None:
        (enforced_vault._source_dir / "note.md").write_text(
            _VERIFIED_NOTE, encoding="utf-8"
        )
        enforced_vault.index.build_index()
        forged = _VERIFIED_NOTE.replace(
            "    at: 2026-01-01\n",
            "    at: 2026-01-01\n  - by: human:alice\n    at: '2099-01-01T00:00:00Z'\n",
        )
        enforced_vault.writer.write("note.md", forged)
        wait_for_writer_drain(enforced_vault)
        assert _meta(enforced_vault, "note.md")["verified"] == _KEPT_VERIFIED

    def test_new_note_is_written_without_supplied_verified(
        self, enforced_vault: Vault
    ) -> None:
        enforced_vault.writer.write("note.md", _VERIFIED_NOTE)
        wait_for_writer_drain(enforced_vault)
        meta = _meta(enforced_vault, "note.md")
        assert "verified" not in meta
        assert meta["generated"]["by"].startswith("markdown-vault-mcp/")

    def test_edit_cannot_add_a_verification(self, enforced_vault: Vault) -> None:
        (enforced_vault._source_dir / "note.md").write_text(
            _VERIFIED_NOTE, encoding="utf-8"
        )
        enforced_vault.index.build_index()
        enforced_vault.writer.edit(
            "note.md",
            old_text="    at: 2026-01-01\n",
            new_text="    at: 2026-01-01\n  - by: human:alice\n    at: '2099-01-01T00:00:00Z'\n",
        )
        wait_for_writer_drain(enforced_vault)
        assert _meta(enforced_vault, "note.md")["verified"] == _KEPT_VERIFIED

    def test_append_to_a_new_note_drops_supplied_verified(
        self, enforced_vault: Vault
    ) -> None:
        enforced_vault.writer.append("fresh.md", _VERIFIED_NOTE, create_if_missing=True)
        wait_for_writer_drain(enforced_vault)
        assert "verified" not in _meta(enforced_vault, "fresh.md")

    def test_write_over_a_non_utf8_note_drops_supplied_verified(
        self, enforced_vault: Vault
    ) -> None:
        # A stored file that is not text has no history to keep; the write
        # still lands, and the text's own `verified` does not.
        (enforced_vault._source_dir / "note.md").write_bytes(b"\xff\xfe\x00bad")
        enforced_vault.writer.write("note.md", _VERIFIED_NOTE)
        wait_for_writer_drain(enforced_vault)
        assert "verified" not in _meta(enforced_vault, "note.md")

    def test_body_edit_keeps_verified(self, enforced_vault: Vault) -> None:
        enforced_vault.writer.write("note.md", _VERIFIED_NOTE)
        wait_for_writer_drain(enforced_vault)
        # Re-establish a verified attestation without going through the enricher.
        (enforced_vault._source_dir / "note.md").write_text(
            _VERIFIED_NOTE, encoding="utf-8"
        )
        enforced_vault.writer.edit("note.md", old_text="Body.", new_text="Changed.")
        wait_for_writer_drain(enforced_vault)
        meta = _meta(enforced_vault, "note.md")
        assert meta["verified"] == _KEPT_VERIFIED
        assert meta["generated"]["by"].startswith("markdown-vault-mcp/")
        _assert_recent_utc_stamp(meta["generated"]["at"])

    def test_body_append_keeps_verified(self, enforced_vault: Vault) -> None:
        (enforced_vault._source_dir / "note.md").write_text(
            _VERIFIED_NOTE, encoding="utf-8"
        )
        enforced_vault.index.build_index()
        enforced_vault.writer.append("note.md", "Appended line.\n")
        wait_for_writer_drain(enforced_vault)
        meta = _meta(enforced_vault, "note.md")
        assert meta["verified"] == _KEPT_VERIFIED
        _assert_recent_utc_stamp(meta["generated"]["at"])
        assert meta["generated"]["by"].startswith("markdown-vault-mcp/")

    def test_frontmatter_only_edit_keeps_verified(self, enforced_vault: Vault) -> None:
        (enforced_vault._source_dir / "note.md").write_text(
            _VERIFIED_NOTE, encoding="utf-8"
        )
        enforced_vault.index.build_index()
        # Edit a frontmatter line only — still a content write, still restamped.
        enforced_vault.writer.edit(
            "note.md", old_text="title: Playbook", new_text="title: Renamed Playbook"
        )
        wait_for_writer_drain(enforced_vault)
        meta = _meta(enforced_vault, "note.md")
        assert meta["verified"] == _KEPT_VERIFIED
        assert meta["title"] == "Renamed Playbook"
        _assert_recent_utc_stamp(meta["generated"]["at"])

    def test_rename_preserves_verified(self, enforced_vault: Vault) -> None:
        (enforced_vault._source_dir / "note.md").write_text(
            _VERIFIED_NOTE, encoding="utf-8"
        )
        enforced_vault.index.build_index()
        enforced_vault.writer.rename("note.md", "renamed.md")
        wait_for_writer_drain(enforced_vault)
        meta = _meta(enforced_vault, "renamed.md")
        assert meta["verified"] == _KEPT_VERIFIED
        # Rename bypasses the enricher: generated is left untouched.
        assert meta["generated"] == {"by": "process:enrich"}


class TestUnparseableFrontmatterLandsAsGiven:
    """A block that does not parse makes no concept, so it is not stamped.

    The stamp is for concepts (#2486); #1454's refusal, "nowhere to record
    the provenance", no longer applies to a file that gets none.
    """

    MALFORMED_JSON = "{\n  not json,\n}\n# body\n"

    @pytest.mark.parametrize(
        "content", [MALFORMED_JSON, "---\ntitle: [unclosed\n---\n# b\n"]
    )
    def test_write_lands_byte_for_byte(
        self, enforced_vault: Vault, content: str
    ) -> None:
        enforced_vault.writer.write("bad.md", content)
        wait_for_writer_drain(enforced_vault)
        on_disk = (enforced_vault.source_dir / "bad.md").read_text(encoding="utf-8")
        assert on_disk == content

    def test_edit_of_a_malformed_note_lands_unstamped(
        self, enforced_vault: Vault
    ) -> None:
        (enforced_vault.source_dir / "bad.md").write_text(
            self.MALFORMED_JSON, encoding="utf-8"
        )
        enforced_vault.writer.edit("bad.md", old_text="# body", new_text="# other")
        wait_for_writer_drain(enforced_vault)
        on_disk = (enforced_vault.source_dir / "bad.md").read_text(encoding="utf-8")
        assert on_disk == self.MALFORMED_JSON.replace("# body", "# other")

    def test_a_parseable_concept_still_stamps(self, enforced_vault: Vault) -> None:
        enforced_vault.writer.write(
            "ok.md", '{\n"title": "T", "type": "Note"\n}\n# T\n'
        )
        wait_for_writer_drain(enforced_vault)
        assert _meta(enforced_vault, "ok.md")["generated"]["by"].startswith(
            "markdown-vault-mcp/"
        )


class TestOffModeIdentity:
    def test_write_is_byte_identical_when_okf_write_off(self, tmp_path: Path) -> None:
        root = tmp_path / "vault"
        root.mkdir()
        (root / "index.md").write_text(_ROOT_INDEX, encoding="utf-8")
        col = Vault(
            source_dir=root,
            settings=VaultSettings(read_only=False, okf_mode="on", okf_write=False),
        )
        try:
            col.index.build_index()
            col.writer.write("note.md", _VERIFIED_NOTE)
            wait_for_writer_drain(col)
            on_disk = (root / "note.md").read_text(encoding="utf-8")
        finally:
            col.close()
        # No enricher wired → the note lands exactly as written.
        assert on_disk == _VERIFIED_NOTE


# ---------------------------------------------------------------------------
# End to end through the MCP server (actor threading + okf_verify tool)
# ---------------------------------------------------------------------------

_PLAIN_NOTE = "# Plain\n\nSee [[playbook]].\n"


@pytest.fixture
def enforced_env(
    _clear_env: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Env for a writable, OKF-declared vault with the enforced-write layer on."""
    vault = tmp_path / "vault"
    (vault / "guides").mkdir(parents=True)
    (vault / "index.md").write_text(_ROOT_INDEX, encoding="utf-8")
    (vault / "guides" / "playbook.md").write_text(
        "---\ntitle: Playbook\n---\n# Playbook\n", encoding="utf-8"
    )
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_WRITE", "true")
    return vault


@pytest.fixture
def trust_auth_env(enforced_env: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Enforced-write vault with okf_verify pinned to the no-confirmation mode."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_VERIFY", "trust-auth")
    return enforced_env


async def _accept_review(
    _message: str, _response_type: Any, _params: Any, _context: Any
) -> bool:
    """Elicitation handler that affirmatively confirms the review."""
    return True


async def _accept_negative(
    _message: str, _response_type: Any, _params: Any, _context: Any
) -> bool:
    """Elicitation handler that accepts the form but answers 'no'."""
    return False


async def _decline_review(
    _message: str, _response_type: Any, _params: Any, _context: Any
) -> ElicitResult:
    """Elicitation handler that declines the elicitation outright."""
    return ElicitResult(action="decline")


def _verified_meta(path: Path) -> Any:
    """Return the ``verified`` frontmatter list for *path* (or None)."""
    return fm.loads(path.read_text(encoding="utf-8")).metadata.get("verified")


@pytest.mark.usefixtures("enforced_env")
class TestWriteToolThreadsActor:
    async def test_write_stamps_tool_actor_and_keeps_verified(
        self, enforced_env: Path
    ) -> None:
        # No auth configured → get_subject() is "local" → tool actor, not human.
        (enforced_env / "note.md").write_text(_VERIFIED_NOTE, encoding="utf-8")
        forged = _VERIFIED_NOTE.replace(
            "    at: 2026-01-01\n",
            "    at: 2026-01-01\n  - by: human:alice\n    at: '2099-01-01T00:00:00Z'\n",
        )
        # A real content change, so the stamp moves (a verified-only change
        # is a trivial edit that keeps generated, #2418).
        forged += "\nA new paragraph.\n"
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            etag = compute_etag(_VERIFIED_NOTE.encode())
            await client.call_tool(
                "write", {"path": "note.md", "content": forged, "if_match": etag}
            )
            await wait_for_mcp_writer_drain(client)
        meta = fm.loads((enforced_env / "note.md").read_text(encoding="utf-8")).metadata
        assert meta["verified"] == _KEPT_VERIFIED
        assert meta["generated"]["by"].startswith("markdown-vault-mcp/")
        _assert_recent_utc_stamp(meta["generated"]["at"])

    async def test_write_stamps_human_actor_when_authed(
        self, enforced_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: "peter")
        monkeypatch.setattr(
            "markdown_vault_mcp._subject.get_claims", lambda: {"sub": "peter"}
        )
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            await client.call_tool(
                "write",
                {"path": "note.md", "content": "---\ntype: Note\n---\n# N\n"},
            )
            await wait_for_mcp_writer_drain(client)
        meta = fm.loads((enforced_env / "note.md").read_text(encoding="utf-8")).metadata
        assert meta["generated"]["by"] == "human:peter"

    async def test_convert_links_migration_does_not_restamp(
        self, enforced_env: Path
    ) -> None:
        # A migration transform suppresses the enricher on every write it
        # issues (#1401), so converting a wikilink must not clear a note's
        # human verification nor stamp it — through this tool or the facade.
        (enforced_env / "guides" / "plain.md").write_text(
            "---\nverified:\n  - by: human:peter\n    at: 2026-01-01\n---\n"
            + _PLAIN_NOTE,
            encoding="utf-8",
        )
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            await client.call_tool("okf_convert_links", {})
            await wait_for_mcp_writer_drain(client)
        meta = fm.loads(
            (enforced_env / "guides" / "plain.md").read_text(encoding="utf-8")
        ).metadata
        # Read back with plain python-frontmatter (YAML 1.1), so the date is
        # a ``date`` here; the server itself reads it as the string (#2415).
        assert meta["verified"] == [{"by": "human:peter", "at": _dt.date(2026, 1, 1)}]
        assert "generated" not in meta


@pytest.mark.usefixtures("enforced_env")
class TestUnparseableFrontmatterTool:
    """An MCP write of a block that does not parse lands as given (#2486)."""

    async def test_unparseable_frontmatter_lands_unstamped(
        self, enforced_env: Path
    ) -> None:
        content = "{\n  not json,\n}\n# b\n"
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            await client.call_tool("write", {"path": "bad.md", "content": content})
            await wait_for_mcp_writer_drain(client)
        assert (enforced_env / "bad.md").read_text(encoding="utf-8") == content


@pytest.mark.usefixtures("enforced_env")
class TestFetchThreadsActor:
    async def test_fetch_stamps_human_actor_when_authed(
        self, enforced_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from unittest.mock import AsyncMock

        from markdown_vault_mcp._fetch import FetchResult

        # fetch writes .md notes through DocumentManager.write, so the enricher
        # fires; the provenance actor must be the authenticated caller (#964).
        monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: "peter")
        monkeypatch.setattr(
            "markdown_vault_mcp._subject.get_claims", lambda: {"sub": "peter"}
        )
        # The download is incidental here — only the actor threading on the
        # write path is under test — so fetch_url (a black-box library
        # boundary, #1028) is stubbed with a canned result.
        monkeypatch.setattr(
            "markdown_vault_mcp._tools.writer.fetch_url",
            AsyncMock(
                return_value=FetchResult(
                    body=b"---\ntype: Report\n---\n# Fetched\n\nBody.\n",
                    content_type="text/plain",
                    final_url="https://example.com/report.md",
                )
            ),
        )
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            await client.call_tool(
                "fetch",
                {"url": "https://example.com/report.md", "path": "notes/report.md"},
            )
            await wait_for_mcp_writer_drain(client)
        meta = fm.loads(
            (enforced_env / "notes" / "report.md").read_text(encoding="utf-8")
        ).metadata
        assert meta["generated"]["by"] == "human:peter"


@pytest.mark.usefixtures("trust_auth_env")
class TestOkfVerifyTrustAuth:
    """okf_verify under ``OKF_VERIFY=trust-auth`` — attribute to the auth subject."""

    async def test_refuses_without_auth(self) -> None:
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            with pytest.raises(ToolError, match="no human identity"):
                await client.call_tool("okf_verify", {"path": "guides/playbook.md"})

    async def test_appends_verification_when_authed(
        self, trust_auth_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: "peter")
        monkeypatch.setattr(
            "markdown_vault_mcp._subject.get_claims", lambda: {"sub": "peter"}
        )
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "okf_verify", {"path": "guides/playbook.md"}
            )
            await wait_for_mcp_writer_drain(client)
        payload = _parse_tool_data(result)
        assert payload["verifier"] == "human:peter"
        assert payload["verified_count"] == 1
        # okf_verify suppresses the enricher: verifying is not generating
        # (OKF 0.3 §5.2), so its own write leaves `generated` alone.
        meta = fm.loads(
            (trust_auth_env / "guides" / "playbook.md").read_text(encoding="utf-8")
        ).metadata
        (entry,) = meta["verified"]
        assert entry["by"] == "human:peter"
        _assert_recent_utc_stamp(entry["at"])

    async def test_reports_the_canonical_path(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: "peter")
        monkeypatch.setattr(
            "markdown_vault_mcp._subject.get_claims", lambda: {"sub": "peter"}
        )
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "okf_verify", {"path": "./guides//playbook.md"}
            )
            await wait_for_mcp_writer_drain(client)
        assert _parse_tool_data(result)["path"] == "guides/playbook.md"

    @pytest.mark.usefixtures("trust_auth_env")
    @pytest.mark.parametrize("subject", ["user:alice", "urn:uuid:123", "team/alice"])
    async def test_written_subject_remains_recorded_on_read(
        self, monkeypatch: pytest.MonkeyPatch, subject: str
    ) -> None:
        monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: subject)
        monkeypatch.setattr(
            "markdown_vault_mcp._subject.get_claims", lambda: {"sub": subject}
        )
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            await client.call_tool("okf_verify", {"path": "guides/playbook.md"})
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("read", {"path": "guides/playbook.md"})
        annotation = _parse_tool_data(result)["okf"]
        assert annotation["trust_tier"] == "human-reviewed"
        assert annotation["review"]["state"] == "recorded"
        assert annotation["review"]["recorded_entries"] == 1
        assert annotation["review"]["malformed_entries"] == 0
        assert annotation["recorded"]["verified"][0]["by"] == f"human:{subject}"

    async def test_missing_note_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: "peter")
        monkeypatch.setattr(
            "markdown_vault_mcp._subject.get_claims", lambda: {"sub": "peter"}
        )
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            with pytest.raises(ToolError, match="Document not found"):
                await client.call_tool("okf_verify", {"path": "nope.md"})

    async def test_aborts_on_concurrent_modification(
        self, trust_auth_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # okf_verify reads then writes with if_match=note.etag. Simulate a
        # concurrent write landing in that window by mutating the file from
        # inside the transform (which runs after the read); the etag no longer
        # matches, so the write is refused rather than clobbering the change.
        monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: "peter")
        monkeypatch.setattr(
            "markdown_vault_mcp._subject.get_claims", lambda: {"sub": "peter"}
        )
        import markdown_vault_mcp._tools.writer as writer_mod

        real_append = writer_mod.append_okf_verification

        def racing_append(text: str, *, subject: str, now: Any) -> str:
            (trust_auth_env / "guides" / "playbook.md").write_text(
                "---\ntitle: Raced\n---\n# Raced\n", encoding="utf-8"
            )
            return real_append(text, subject=subject, now=now)

        monkeypatch.setattr(writer_mod, "append_okf_verification", racing_append)
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            with pytest.raises(ToolError, match="changed while it was being verified"):
                await client.call_tool("okf_verify", {"path": "guides/playbook.md"})

    async def test_counts_a_bare_mapping_as_one(
        self, trust_auth_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # verified_count is the list length after the append; a bare-mapping
        # verified is one entry, not zero (#1357).
        monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: "peter")
        monkeypatch.setattr(
            "markdown_vault_mcp._subject.get_claims", lambda: {"sub": "peter"}
        )
        (trust_auth_env / "guides" / "playbook.md").write_text(
            "---\nverified:\n  by: human:alice\n  at: 2026-01-01\n---\n# P\n",
            encoding="utf-8",
        )
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "okf_verify", {"path": "guides/playbook.md"}
            )
            await wait_for_mcp_writer_drain(client)
        assert _parse_tool_data(result)["verified_count"] == 2


@pytest.mark.usefixtures("enforced_env")
class TestOkfVerifyElicit:
    """okf_verify under the default ``OKF_VERIFY=elicit`` — human elicitation gate."""

    async def test_legacy_connection_uses_server_initiated_elicitation(self) -> None:
        """Handshake-era clients retain server-initiated confirmation."""
        async with Client(
            make_server(), mode="legacy", elicitation_handler=_accept_review
        ) as client:
            result = await client.call_tool(
                "okf_verify", {"path": "guides/playbook.md"}
            )
            await wait_for_mcp_writer_drain(client)
        assert _parse_tool_data(result)["verifier"] == "human:local"

    async def test_writes_on_affirmative_elicitation(
        self, enforced_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # An affirmative elicitation reply attributes to the authenticated
        # subject and records the verification.
        monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: "peter")
        monkeypatch.setattr(
            "markdown_vault_mcp._subject.get_claims", lambda: {"sub": "peter"}
        )
        async with Client(make_server(), elicitation_handler=_accept_review) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "okf_verify", {"path": "guides/playbook.md"}
            )
            await wait_for_mcp_writer_drain(client)
        payload = _parse_tool_data(result)
        assert payload["verifier"] == "human:peter"
        assert payload["verified_count"] == 1
        (entry,) = _verified_meta(enforced_env / "guides" / "playbook.md")
        assert entry["by"] == "human:peter"
        _assert_recent_utc_stamp(entry["at"])

    async def test_no_auth_stamps_local_after_confirmation(self) -> None:
        # With no auth the elicitation — not the token — proves a human is
        # present, so the entry is attributed to the local sentinel.
        async with Client(make_server(), elicitation_handler=_accept_review) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "okf_verify", {"path": "guides/playbook.md"}
            )
            await wait_for_mcp_writer_drain(client)
        assert _parse_tool_data(result)["verifier"] == "human:local"

    async def test_declined_elicitation_writes_nothing(
        self, enforced_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: "peter")
        monkeypatch.setattr(
            "markdown_vault_mcp._subject.get_claims", lambda: {"sub": "peter"}
        )
        async with Client(make_server(), elicitation_handler=_decline_review) as client:
            await wait_for_mcp_writer_drain(client)
            with pytest.raises(ToolError, match="not confirmed"):
                await client.call_tool("okf_verify", {"path": "guides/playbook.md"})
            await wait_for_mcp_writer_drain(client)
        assert _verified_meta(enforced_env / "guides" / "playbook.md") is None

    async def test_negative_reply_writes_nothing(
        self, enforced_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Accepting the form but answering 'no' is not an affirmation.
        monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: "peter")
        monkeypatch.setattr(
            "markdown_vault_mcp._subject.get_claims", lambda: {"sub": "peter"}
        )
        async with Client(
            make_server(), elicitation_handler=_accept_negative
        ) as client:
            await wait_for_mcp_writer_drain(client)
            with pytest.raises(ToolError, match="not confirmed"):
                await client.call_tool("okf_verify", {"path": "guides/playbook.md"})
            await wait_for_mcp_writer_drain(client)
        assert _verified_meta(enforced_env / "guides" / "playbook.md") is None

    async def test_unsupported_client_fails_closed(
        self, enforced_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # On the modern protocol the client drives the returned input request;
        # with no handler it refuses before issuing a continuation call.
        monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: "peter")
        monkeypatch.setattr(
            "markdown_vault_mcp._subject.get_claims", lambda: {"sub": "peter"}
        )
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            with pytest.raises(MCPError, match="Elicitation not supported"):
                await client.call_tool("okf_verify", {"path": "guides/playbook.md"})
            await wait_for_mcp_writer_drain(client)
        assert _verified_meta(enforced_env / "guides" / "playbook.md") is None


@pytest.mark.usefixtures("enforced_env")
class TestOkfVerifyOff:
    """okf_verify under ``OKF_VERIFY=off`` — the tool is hidden entirely."""

    async def test_tool_absent_from_listing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_VERIFY", "off")
        async with Client(make_server()) as client:
            tools = await client.list_tools()
        assert "okf_verify" not in [t.name for t in tools]

    async def test_present_by_default(self) -> None:
        # Sanity check the complement: with the default mode the tool is listed.
        async with Client(make_server()) as client:
            tools = await client.list_tools()
        assert "okf_verify" in [t.name for t in tools]


@pytest.fixture(params=["single", "mapped"])
async def service_token(
    request: pytest.FixtureRequest, enforced_env: Path
) -> AsyncIterator[None]:
    """Bind a real static verifier result, including mapped subject labels."""
    from mcp.server.auth.middleware.auth_context import auth_context_var
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser

    from markdown_vault_mcp._auth import build_bearer_auth
    from markdown_vault_mcp.config_sections.server import ServerConfig

    tokens_file = enforced_env.parent / "tokens.toml"
    tokens_file.write_text(
        '[tokens]\n"test-only-1463" = "user:peter"\n', encoding="utf-8"
    )
    verifier = build_bearer_auth(
        ServerConfig(
            bearer_token="test-only-1463",
            bearer_tokens_file=tokens_file if request.param == "mapped" else None,
        )
    )
    assert verifier is not None
    token = await verifier.verify_token("test-only-1463")
    assert token is not None
    marker = auth_context_var.set(AuthenticatedUser(token))
    try:
        yield
    finally:
        auth_context_var.reset(marker)


@pytest.mark.usefixtures("service_token")
class TestServiceTokenOkf:
    async def test_write_uses_tool_provenance(self, enforced_env: Path) -> None:
        async with Client(make_server()) as client:
            await client.call_tool(
                "write",
                {"path": "service.md", "content": "---\ntype: Note\n---\n# S\n"},
            )
            await wait_for_mcp_writer_drain(client)
        meta = fm.loads(
            (enforced_env / "service.md").read_text(encoding="utf-8")
        ).metadata
        assert meta["generated"]["by"] == tool_actor(_okf_write.package_version())

    async def test_trust_auth_refuses_without_changing_note(
        self, enforced_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_VERIFY", "trust-auth")
        path = enforced_env / "guides" / "playbook.md"
        before = path.read_bytes()
        async with Client(make_server()) as client:
            with pytest.raises(ToolError, match="no human identity"):
                await client.call_tool("okf_verify", {"path": "guides/playbook.md"})
            await wait_for_mcp_writer_drain(client)
        assert path.read_bytes() == before

    @pytest.mark.parametrize("legacy", [False, True])
    async def test_elicit_attributes_confirmed_review_to_local_human(
        self, enforced_env: Path, legacy: bool
    ) -> None:
        async with Client(
            make_server(),
            mode="legacy" if legacy else "auto",
            elicitation_handler=_accept_review,
        ) as client:
            result = await client.call_tool(
                "okf_verify", {"path": "guides/playbook.md"}
            )
            await wait_for_mcp_writer_drain(client)
        assert _parse_tool_data(result)["verifier"] == "human:local"
        (entry,) = _verified_meta(enforced_env / "guides" / "playbook.md")
        assert entry["by"] == "human:local"

    async def test_elicit_decline_does_not_verify(self, enforced_env: Path) -> None:
        async with Client(make_server(), elicitation_handler=_decline_review) as client:
            with pytest.raises(ToolError, match="not confirmed"):
                await client.call_tool("okf_verify", {"path": "guides/playbook.md"})
            await wait_for_mcp_writer_drain(client)
        assert _verified_meta(enforced_env / "guides" / "playbook.md") is None
