"""The OKF write stamp and the hook that applies it (#964, design §6).

The transforms in ``okf.py`` (:func:`apply_okf_write_stamp`,
:func:`append_okf_verification`), and in ``_okf_write.py`` the write hook, the
producer a caller names. ``test_okf_write_vault.py`` checks
the hook on a ``Vault``'s writes, ``test_okf_write_tools.py`` the MCP tools.
"""

from __future__ import annotations

import datetime as _dt

import frontmatter as fm
import pytest

from markdown_vault_core import _okf_write
from markdown_vault_core._okf_write import (
    build_okf_write_enrich,
    okf_producer,
    okf_write_suppressed,
    tool_actor,
)
from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.okf import (
    append_okf_verification,
    apply_okf_write_stamp,
)
from markdown_vault_core.scanner import parse_frontmatter
from tests.fixtures.okf import KEPT_VERIFIED, VERIFIED_NOTE, stub_detector

_NOW = _dt.datetime(2026, 8, 9, 14, 30, 5, tzinfo=_dt.UTC)
#: The stamp the spec's examples show: UTC, ``Z``, seconds (#1372).
_ISO = "2026-08-09T14:30:05Z"

#: The smallest concept: a non-reserved ``.md`` file with a ``type`` (§3.2).
_CONCEPT = "---\ntype: Note\n---\n# N\n"


@pytest.mark.small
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
        assert meta["verified"] == KEPT_VERIFIED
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
        assert fm.loads(out).metadata["verified"] == KEPT_VERIFIED

    def test_a_write_that_drops_verified_keeps_the_stored_history(self) -> None:
        stored = "---\nverified:\n  - by: human:peter\n    at: 2026-01-01\n---\n# T\n"
        out = apply_okf_write_stamp(
            "# T\n\nNew.\n", actor="a/1", now=_NOW, stored=stored
        )
        assert fm.loads(out).metadata["verified"] == KEPT_VERIFIED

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

    def test_a_change_to_the_frontmatter_alone_restamps(self) -> None:
        out = apply_okf_write_stamp(
            VERIFIED_NOTE.replace("title: Playbook", "title: Renamed"),
            actor="a/1",
            now=_NOW,
            stored=VERIFIED_NOTE,
        )
        meta = parse_frontmatter(out).metadata
        assert meta["title"] == "Renamed"
        assert meta["verified"] == KEPT_VERIFIED
        assert meta["generated"] == {"by": "a/1", "at": _ISO}


@pytest.mark.small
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

    def test_a_block_written_whole_keeps_every_property(self) -> None:
        """#2951: CRLF line endings rule out the splice, so the block is dumped."""
        text = "---\r\nhandler: x\r\ncontent: y\r\n2025: 400\r\n---\r\nBody\r\n"
        out = append_okf_verification(text, subject="peter", now=_NOW)
        assert out.startswith("---\nhandler: x\ncontent: y\n2025: 400\nverified:\n")
        assert out.endswith("---\n\nBody")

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


@pytest.mark.small
class TestActorResolution:
    def test_tool_actor_format(self) -> None:
        assert tool_actor("1.2.3") == "markdown-vault-mcp/1.2.3"


@pytest.mark.small
class TestBuildOkfWriteEnrich:
    def test_returns_none_when_disabled(self) -> None:
        assert (
            build_okf_write_enrich(
                okf_write=False, detector=stub_detector(), version="1"
            )
            is None
        )

    def test_stamps_on_active_write(self) -> None:
        enrich = build_okf_write_enrich(
            okf_write=True, detector=stub_detector(), version="9.9"
        )
        assert enrich is not None
        meta = fm.loads(enrich(_CONCEPT, "write", path="n.md")).metadata
        # No request intent bound → default tool actor.
        assert meta["generated"]["by"] == "markdown-vault-mcp/9.9"

    def test_noop_on_delete_and_rename_ops(self) -> None:
        enrich = build_okf_write_enrich(
            okf_write=True, detector=stub_detector(), version="1"
        )
        assert enrich is not None
        assert enrich(_CONCEPT, "delete", path="n.md") == _CONCEPT
        assert enrich(_CONCEPT, "rename", path="n.md") == _CONCEPT

    def test_noop_when_server_actions_off(self) -> None:
        enrich = build_okf_write_enrich(
            okf_write=True, detector=stub_detector(server_actions=False), version="1"
        )
        assert enrich is not None
        assert enrich(_CONCEPT, "write", path="n.md") == _CONCEPT

    def test_a_grant_stamps_while_read_semantics_are_off(self) -> None:
        enrich = build_okf_write_enrich(
            okf_write=True, detector=stub_detector(active=False), version="1"
        )
        assert enrich is not None
        assert "generated" in fm.loads(enrich(_CONCEPT, "write", path="n.md")).metadata

    def test_suppress_intent_makes_it_a_noop(self) -> None:
        enrich = build_okf_write_enrich(
            okf_write=True, detector=stub_detector(), version="1"
        )
        assert enrich is not None
        with okf_write_suppressed():
            assert enrich(_CONCEPT, "write", path="n.md") == _CONCEPT

    def test_the_named_producer_is_stamped(self) -> None:
        enrich = build_okf_write_enrich(
            okf_write=True, detector=stub_detector(), version="1"
        )
        assert enrich is not None
        with okf_producer(" agent/2 "):
            meta = fm.loads(enrich(_CONCEPT, "write", path="n.md")).metadata
        assert meta["generated"]["by"] == "agent/2"

    def test_a_suppressed_write_stays_unstamped_under_a_named_producer(self) -> None:
        enrich = build_okf_write_enrich(
            okf_write=True, detector=stub_detector(), version="1"
        )
        assert enrich is not None
        with okf_producer("agent/2"), okf_write_suppressed():
            assert enrich(_CONCEPT, "write", path="n.md") == _CONCEPT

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
            ("n.md", "{\n  not json,\n}\n# N\n"),
            ("n.txt", _CONCEPT),
            (".drafts/n.md", _CONCEPT),
            ("notes/.wip.md", _CONCEPT),
        ],
    )
    def test_a_file_that_is_not_a_concept_lands_as_given(
        self, path: str, text: str
    ) -> None:
        # The stamp is for concepts: a non-reserved .md file whose written
        # frontmatter has a non-empty type (OKF 0.3 §3.2, #2486).
        enrich = build_okf_write_enrich(
            okf_write=True, detector=stub_detector(), version="1"
        )
        assert enrich is not None
        assert enrich(text, "write", path=path) == text
        assert enrich(text, "edit", path=path, stored=text) == text

    def test_a_write_that_gives_a_file_a_type_is_stamped(self) -> None:
        enrich = build_okf_write_enrich(
            okf_write=True, detector=stub_detector(), version="1"
        )
        assert enrich is not None
        out = enrich(_CONCEPT, "edit", path="readme.md", stored="# Readme\n")
        assert "generated" in fm.loads(out).metadata

    def test_a_concept_with_json_frontmatter_is_stamped(self) -> None:
        enrich = build_okf_write_enrich(
            okf_write=True, detector=stub_detector(), version="1"
        )
        assert enrich is not None
        out = enrich('{\n"title": "T", "type": "Note"\n}\n# T\n', "write", path="n.md")
        assert fm.loads(out).metadata["generated"]["by"] == tool_actor("1")


def _producer() -> str | None:
    """Return the producer a write made now would be stamped with."""
    intent = _okf_write.current_okf_intent()
    return None if intent is None else intent.actor


@pytest.mark.small
class TestOkfProducer:
    """okf_producer: who wrote the text of the notes saved in a block (#2020)."""

    def test_it_names_the_producer_for_the_block_only(self) -> None:
        with okf_producer("human:ann"):
            assert _producer() == "human:ann"
            with okf_producer("agent/2"):
                assert _producer() == "agent/2"
            assert _producer() == "human:ann"
        assert _producer() is None

    @pytest.mark.parametrize("by", ["", "  ", "Ann Jansen"])
    def test_a_name_in_neither_form_is_refused(self, by: str) -> None:
        """OKF 0.3 §7: an actor is ``<producer>/<version>`` or ``<scheme>:<id>``."""
        block = okf_producer(by)
        with pytest.raises(InvalidRequestError, match="<producer>/<version>"):
            block.__enter__()

    def test_suppress_sets_suppress_flag(self) -> None:
        with okf_write_suppressed():
            intent = _okf_write.current_okf_intent()
            assert intent is not None and intent.suppress is True


@pytest.mark.small
@pytest.mark.parametrize("nl", ["\n", "\r\n"], ids=["lf", "crlf"])
@pytest.mark.parametrize(
    "text",
    [
        "---\n\n- Recall batch 7\n- Do not ship\n\n---\nAgenda follows.\n",
        "---\nDo not ship batch 7.\n---\nAgenda follows.\n",
    ],
    ids=["list", "sentence"],
)
def test_text_between_two_rules_survives_the_okf_writes(text: str, nl: str) -> None:
    """The writes put their block above it and lose none of it (#3071)."""
    stored = text.replace("\n", nl)

    for written, key in (
        (append_okf_verification(stored, subject="peter", now=_NOW), "verified"),
        (apply_okf_write_stamp(stored, actor="human:writer", now=_NOW), "generated"),
    ):
        post = parse_frontmatter(written)
        assert list(post.metadata) == [key]
        assert post.content == text.strip()
