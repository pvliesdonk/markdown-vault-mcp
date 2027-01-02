"""Tests for OKF detection and annotation derivation (`okf.py`)."""

from __future__ import annotations

import datetime as dt
import logging
from collections import UserDict
from copy import deepcopy
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

import frontmatter
import pytest

from markdown_vault_mcp import okf
from markdown_vault_mcp.exceptions import InvalidRequestError
from markdown_vault_mcp.vault import VaultSettings

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_vault_mcp.providers import EmbeddingProvider
    from markdown_vault_mcp.vault import Vault

from markdown_vault_mcp.okf import (
    OKF_STATUS_DEFAULT,
    TRUST_HUMAN,
    TRUST_MACHINE,
    TRUST_UNVERIFIED,
    OkfDetector,
    ReservedFrontmatterPolicy,
    derive_annotation,
    derive_stale,
    derive_trust_tier,
)

TODAY = dt.date(2026, 8, 7)
#: The instant the staleness tests run at: 10:00 in a +02:00 zone on TODAY.
NOW = dt.datetime(2026, 8, 7, 10, 0, tzinfo=dt.timezone(dt.timedelta(hours=2)))


@pytest.mark.small
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("index.md", True),
        ("log.md", True),
        ("folder/index.md", True),
        ("folder/deep/log.md", True),
        ("index.md/", True),
        ("folder/log.md/", True),
        ("folder/index.md/.", True),
        ("index.md/note.md", False),
        ("index.md.bak", False),
        ("Index.md", False),
        ("LOG.md", False),
        (r"folder\index.md", False),
    ],
)
def test_reserved_file_classification_uses_exact_posix_basename(
    path: str, expected: bool
) -> None:
    assert okf.is_okf_reserved_file(path) is expected


def _write_root_index(vault: Path, text: str) -> None:
    (vault / "index.md").write_text(text, encoding="utf-8")


class TestOkfDetector:
    @pytest.mark.medium
    def test_no_marker_auto_inactive(self, tmp_path: Path) -> None:
        state = OkfDetector(tmp_path, mode="auto").state()
        assert state.active is False
        assert state.declared_version is None
        assert state.mode == "auto"

    @pytest.mark.medium
    def test_declared_auto_active(self, tmp_path: Path) -> None:
        _write_root_index(tmp_path, '---\nokf_version: "0.2"\n---\n# Bundle\n')
        state = OkfDetector(tmp_path, mode="auto").state()
        assert state.active is True
        assert state.declared_version == "0.2"

    @pytest.mark.medium
    def test_malformed_json_root_index_reports_undeclared(self, tmp_path: Path) -> None:
        # The probe guards yaml.YAMLError only, so a `{` block the JSON
        # handler rejects escaped it and broke detection outright (#1408).
        (tmp_path / "index.md").write_text("{\n  not json,\n}\n# Bundle\n")
        state = OkfDetector(tmp_path, mode="auto").state()
        assert state.declared_version is None
        assert state.active is False

    @pytest.mark.medium
    def test_declaration_behind_a_bom_is_detected(self, tmp_path: Path) -> None:
        # A BOM before the opening delimiter used to hide the declaration, so
        # a declared bundle stayed inactive (#1407).
        (tmp_path / "index.md").write_bytes(
            b'\xef\xbb\xbf---\nokf_version: "0.2"\n---\n# Bundle\n'
        )
        state = OkfDetector(tmp_path, mode="auto").state()
        assert state.declared_version == "0.2"
        assert state.active is True

    @pytest.mark.medium
    def test_mode_off_ignores_marker(self, tmp_path: Path) -> None:
        _write_root_index(tmp_path, '---\nokf_version: "0.2"\n---\n')
        state = OkfDetector(tmp_path, mode="off").state()
        assert state.active is False
        assert state.declared_version is None

    @pytest.mark.medium
    def test_mode_on_forces_active_without_marker(self, tmp_path: Path) -> None:
        state = OkfDetector(tmp_path, mode="on").state()
        assert state.active is True
        assert state.server_actions_active is True
        assert state.declared_version is None

    @pytest.mark.medium
    def test_unquoted_yaml_scalar_version(self, tmp_path: Path) -> None:
        _write_root_index(tmp_path, "---\nokf_version: 0.2\n---\n")
        state = OkfDetector(tmp_path, mode="auto").state()
        assert state.declared_version == "0.2"
        assert state.active is True

    @pytest.mark.medium
    def test_unknown_version_warns_once_and_detects(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _write_root_index(tmp_path, '---\nokf_version: "9.9"\n---\n')
        detector = OkfDetector(tmp_path, mode="auto")
        with caplog.at_level(logging.WARNING):
            first = detector.state()
            second = detector.state()
        assert first.active is True and second.active is True
        warnings = [r for r in caplog.records if "okf_unknown_version" in r.message]
        assert len(warnings) == 1

    @pytest.mark.medium
    def test_current_version_detects_without_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        # OKF 0.3 is the version the server reads every bundle as (#2422).
        _write_root_index(tmp_path, '---\nokf_version: "0.3"\n---\n')
        with caplog.at_level(logging.WARNING):
            state = OkfDetector(tmp_path, mode="auto").state()
        assert state.active is True
        assert state.declared_version == "0.3"
        assert not [r for r in caplog.records if "okf_unknown_version" in r.message]

    @pytest.mark.medium
    @pytest.mark.parametrize("version", ["0.1", "0.2"])
    def test_earlier_version_detects_without_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, version: str
    ) -> None:
        # 0.3 names these versions (§12.1, §13) and says how to read their
        # values, so they are known; the declaration selects no rules.
        _write_root_index(tmp_path, f'---\nokf_version: "{version}"\n---\n')
        with caplog.at_level(logging.WARNING):
            state = OkfDetector(tmp_path, mode="auto").state()
        assert state.active is True
        assert not [r for r in caplog.records if "okf_unknown_version" in r.message]

    @pytest.mark.medium
    def test_invalid_frontmatter_is_not_detected(self, tmp_path: Path) -> None:
        _write_root_index(tmp_path, "---\n: [broken\n---\n")
        assert OkfDetector(tmp_path, mode="auto").state().active is False

    @pytest.mark.medium
    def test_missing_frontmatter_is_not_detected(self, tmp_path: Path) -> None:
        _write_root_index(tmp_path, "# Just a heading\n")
        assert OkfDetector(tmp_path, mode="auto").state().active is False

    @pytest.mark.medium
    def test_empty_version_is_not_detected(self, tmp_path: Path) -> None:
        _write_root_index(tmp_path, '---\nokf_version: "  "\n---\n')
        state = OkfDetector(tmp_path, mode="auto").state()
        assert state.declared_version is None
        assert state.active is False

    @pytest.mark.medium
    def test_non_scalar_version_is_not_detected(self, tmp_path: Path) -> None:
        _write_root_index(tmp_path, "---\nokf_version: [0.2]\n---\n")
        assert OkfDetector(tmp_path, mode="auto").state().declared_version is None

    @pytest.mark.medium
    def test_unreadable_file_is_not_detected(self, tmp_path: Path) -> None:
        (tmp_path / "index.md").write_bytes(b"\xff\xfe\x00broken")
        assert OkfDetector(tmp_path, mode="auto").state().active is False

    @pytest.mark.medium
    def test_mid_session_declaration_flips_state(self, tmp_path: Path) -> None:
        detector = OkfDetector(tmp_path, mode="auto")
        assert detector.state().active is False
        _write_root_index(tmp_path, '---\nokf_version: "0.2"\n---\n')
        assert detector.state().active is True

    @pytest.mark.small
    def test_mode_property(self, absent_dir: Path) -> None:
        assert OkfDetector(absent_dir, mode="on").mode == "on"

    @pytest.mark.medium
    def test_removed_declaration_keeps_read_semantics_on(self, tmp_path: Path) -> None:
        _write_root_index(tmp_path, '---\nokf_version: "0.3"\n---\n')
        detector = OkfDetector(tmp_path, mode="auto")
        assert detector.state().active is True
        (tmp_path / "index.md").unlink()
        state = detector.state()
        assert state.active is True
        assert state.declared_version is None

    @pytest.mark.medium
    def test_unparseable_root_index_does_not_flap(self, tmp_path: Path) -> None:
        _write_root_index(tmp_path, '---\nokf_version: "0.3"\n---\n')
        detector = OkfDetector(tmp_path, mode="auto")
        assert detector.state().active is True
        _write_root_index(tmp_path, '---\nokf_version: "0.3\n---\n')
        assert detector.state().active is True

    @pytest.mark.medium
    def test_latch_is_per_detector(self, tmp_path: Path) -> None:
        _write_root_index(tmp_path, '---\nokf_version: "0.3"\n---\n')
        assert OkfDetector(tmp_path, mode="auto").state().active is True
        (tmp_path / "index.md").unlink()
        assert OkfDetector(tmp_path, mode="auto").state().active is False

    @pytest.mark.medium
    def test_latch_logs_once(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _write_root_index(tmp_path, '---\nokf_version: "0.3"\n---\n')
        detector = OkfDetector(tmp_path, mode="auto")
        with caplog.at_level(logging.INFO, logger="markdown_vault_mcp.okf"):
            detector.state()
            detector.state()
        latched = [r for r in caplog.records if "okf_declaration_latched" in r.msg]
        assert len(latched) == 1

    @pytest.mark.medium
    def test_grant_keeps_server_actions_on_without_declaration(
        self, tmp_path: Path
    ) -> None:
        state = OkfDetector(tmp_path, mode="auto", granted=True).state()
        assert state.server_actions_active is True
        # Read semantics never depend on the switches.
        assert state.active is False

    @pytest.mark.medium
    def test_no_grant_and_no_declaration_keeps_server_actions_off(
        self, tmp_path: Path
    ) -> None:
        assert OkfDetector(tmp_path, mode="auto").state().server_actions_active is False

    @pytest.mark.medium
    def test_declaration_turns_server_actions_on(self, tmp_path: Path) -> None:
        _write_root_index(tmp_path, '---\nokf_version: "0.3"\n---\n')
        state = OkfDetector(tmp_path, mode="auto").state()
        assert state.server_actions_active is True

    @pytest.mark.small
    def test_off_mode_ignores_the_grant(self, absent_dir: Path) -> None:
        state = OkfDetector(absent_dir, mode="off", granted=True).state()
        assert state.active is False
        assert state.server_actions_active is False


class TestVaultIntegration:
    @pytest.mark.small
    def test_okf_stats_none_without_detector(self, absent_dir: Path) -> None:
        from markdown_vault_mcp.fts_index import FTSIndex
        from markdown_vault_mcp.managers.search import SearchManager

        manager = SearchManager(FTSIndex(db_path=":memory:"), absent_dir)
        assert manager.okf_stats() is None

    @pytest.mark.medium
    def test_extension_skipped_when_fields_already_indexed(
        self, tmp_path: Path
    ) -> None:
        from markdown_vault_mcp.okf import OKF_INDEXED_FIELDS
        from markdown_vault_mcp.vault import Vault

        _write_root_index(tmp_path, '---\nokf_version: "0.2"\n---\n')
        vault = Vault(
            source_dir=tmp_path,
            settings=VaultSettings(
                okf_mode="auto",
                indexed_frontmatter_fields=list(OKF_INDEXED_FIELDS),
            ),
        )
        try:
            fields = vault.reader.stats().indexed_frontmatter_fields
            assert fields == list(OKF_INDEXED_FIELDS)
        finally:
            vault.close()


@pytest.mark.small
@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({}, TRUST_UNVERIFIED),
        ({"verified": []}, TRUST_UNVERIFIED),
        ({"verified": "yes"}, TRUST_UNVERIFIED),
        ({"verified": ["human:alice"]}, TRUST_UNVERIFIED),  # malformed entries
        (
            {"verified": [{"by": "process:ci", "at": "2026-01-01T00:00:00Z"}]},
            TRUST_MACHINE,
        ),
        ({"verified": [{"at": "2026-01-01"}]}, TRUST_UNVERIFIED),
        # OKF 0.3 §5: a date-only `at` is valid, the start of that day in UTC.
        ({"verified": [{"by": "human:alice", "at": "2026-01-01"}]}, TRUST_HUMAN),
        ({"verified": {"by": "process:ci", "at": dt.date(2026, 1, 1)}}, TRUST_MACHINE),
        # A date-time without an offset stays invalid (§13.2).
        (
            {"verified": [{"by": "human:alice", "at": "2026-01-01T09:00"}]},
            TRUST_UNVERIFIED,
        ),
        # OKF 0.3 §7: a team: verifier is machine-confirmed (#2407).
        (
            {"verified": [{"by": "team:finance-fpa", "at": "2026-01-01T00:00:00Z"}]},
            TRUST_MACHINE,
        ),
        (
            {"verified": [{"by": "human:alice", "at": "2026-01-01T00:00:00Z"}]},
            TRUST_HUMAN,
        ),
        (
            {
                "verified": [
                    {"by": "process:ci", "at": "2026-01-01T00:00:00Z"},
                    {"by": "human:alice", "at": "2026-01-01T00:00:00Z"},
                ]
            },
            TRUST_HUMAN,
        ),
        (
            {"generated": {"by": "human:alice", "at": "2026-01-01T00:00:00Z"}},
            TRUST_UNVERIFIED,
        ),
        # A bare mapping is a one-element list (field reference, #1357).
        (
            {"verified": {"by": "human:alice", "at": "2026-01-01T00:00:00Z"}},
            TRUST_HUMAN,
        ),
        (
            {"verified": {"by": "process:ci", "at": "2026-01-01T00:00:00Z"}},
            TRUST_MACHINE,
        ),
    ],
)
def test_derive_trust_tier(metadata: dict, expected: str) -> None:
    assert derive_trust_tier(metadata) == expected


_GEN_AT = "2026-07-01T00:00:00Z"
_HUMAN_BEFORE = {"by": "human:a", "at": "2026-06-25T09:00:00Z"}
_HUMAN_SAME = {"by": "human:a", "at": _GEN_AT}
_HUMAN_AFTER = {"by": "human:a", "at": "2026-07-02T00:00:00Z"}
_PROCESS_AFTER = {"by": "process:ci", "at": "2026-07-02T00:00:00Z"}


@pytest.mark.small
@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        # OKF 0.3 §5.3: only an event at or after generated.at is current.
        (
            {"generated": {"by": "x/1", "at": _GEN_AT}, "verified": _HUMAN_BEFORE},
            TRUST_UNVERIFIED,
        ),
        (
            {"generated": {"by": "x/1", "at": _GEN_AT}, "verified": _HUMAN_SAME},
            TRUST_HUMAN,
        ),
        (
            {"generated": {"by": "x/1", "at": _GEN_AT}, "verified": _HUMAN_AFTER},
            TRUST_HUMAN,
        ),
        (
            {
                "generated": {"by": "x/1", "at": _GEN_AT},
                "verified": [_HUMAN_BEFORE, _PROCESS_AFTER],
            },
            TRUST_MACHINE,
        ),
        # Instants compare across offsets: 01:30+02:00 is 23:30Z the day before.
        (
            {
                "generated": {"by": "x/1", "at": _GEN_AT},
                "verified": {"by": "human:a", "at": "2026-07-01T01:30:00+02:00"},
            },
            TRUST_UNVERIFIED,
        ),
        (
            {
                "generated": {
                    "by": "x/1",
                    "at": dt.datetime(2026, 7, 1, tzinfo=dt.UTC),
                },
                "verified": {
                    "by": "human:a",
                    "at": dt.datetime(2026, 7, 1, 1, tzinfo=dt.UTC),
                },
            },
            TRUST_HUMAN,
        ),
        # generated absent: every event is current. §11.2: null, "" and []
        # are the same as an absent key.
        ({"verified": _HUMAN_BEFORE}, TRUST_HUMAN),
        ({"generated": None, "verified": _HUMAN_BEFORE}, TRUST_HUMAN),
        ({"generated": "", "verified": _HUMAN_BEFORE}, TRUST_HUMAN),
        ({"generated": [], "verified": _HUMAN_BEFORE}, TRUST_HUMAN),
        # Recorded interpretation (okf.md): generated present without a
        # usable at gives no comparison, so no event is current.
        ({"generated": {"by": "x/1"}, "verified": _HUMAN_AFTER}, TRUST_UNVERIFIED),
        (
            {"generated": {"by": "x/1", "at": "yesterday"}, "verified": _HUMAN_AFTER},
            TRUST_UNVERIFIED,
        ),
        ({"generated": "codex at a date", "verified": _HUMAN_AFTER}, TRUST_UNVERIFIED),
    ],
)
def test_trust_tier_counts_only_current_events(metadata: dict, expected: str) -> None:
    assert derive_trust_tier(metadata) == expected
    assert derive_annotation(metadata, now=NOW)["trust_tier"] == expected


@pytest.mark.small
def test_verification_cannot_promote_without_a_generation_time() -> None:
    """The recorded interpretation's cost: okf_verify's entry is not current."""
    from markdown_vault_mcp.okf import append_okf_verification

    text = "---\ngenerated:\n  by: x/1\n---\nBody\n"
    stamped = append_okf_verification(text, subject="alice", now=NOW)
    assert derive_trust_tier(frontmatter.loads(stamped).metadata) == TRUST_UNVERIFIED


@pytest.mark.small
def test_trust_tier_filter_skips_earlier_review() -> None:
    from markdown_vault_mcp.okf import matches_okf_filters

    earlier = {"generated": {"by": "x/1", "at": _GEN_AT}, "verified": _HUMAN_BEFORE}
    assert not matches_okf_filters(earlier, {"trust_tier": TRUST_HUMAN}, now=NOW)
    assert matches_okf_filters(earlier, {"trust_tier": TRUST_UNVERIFIED}, now=NOW)


@pytest.mark.small
@pytest.mark.parametrize(
    ("metadata", "current", "earlier", "currency"),
    [
        ({}, 0, 0, "no_generation"),
        ({"verified": [_HUMAN_BEFORE, None]}, 1, 0, "no_generation"),
        (
            {
                "generated": {"by": "x/1", "at": _GEN_AT},
                "verified": [_HUMAN_BEFORE, _HUMAN_SAME, _PROCESS_AFTER, None],
            },
            2,
            1,
            "generated_at",
        ),
        (
            {"generated": {"by": "x/1"}, "verified": [_HUMAN_BEFORE, _HUMAN_AFTER]},
            0,
            0,
            "no_generation_time",
        ),
    ],
)
def test_review_reports_current_and_earlier_events(
    metadata: dict, current: int, earlier: int, currency: str
) -> None:
    review = derive_annotation(metadata, now=NOW)["review"]
    assert review["current_entries"] == current
    assert review["earlier_entries"] == earlier
    assert review["currency"] == currency


@pytest.mark.small
@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({}, False),
        ({"stale_after": dt.date(2026, 8, 6)}, True),
        # Stale when today >= stale_after (field reference, #1357): the
        # date itself is the first stale day.
        ({"stale_after": dt.date(2026, 8, 7)}, True),
        ({"stale_after": dt.date(2026, 8, 8)}, False),
        ({"stale_after": "2026-08-07"}, True),
        ({"stale_after": dt.date(2027, 1, 1)}, False),
        ({"stale_after": "2026-01-01"}, True),
        ({"stale_after": " 2026-01-01 "}, True),
        # A value the server cannot parse is never fresh (OKF 0.3 §5.5,
        # #2410): it reads as stale.
        ({"stale_after": "not-a-date"}, True),
        ({"stale_after": "soon"}, True),
        ({"stale_after": 20260101}, True),
        # Null, an empty string and an empty list are an absent key
        # (§5.5, §11.2), not unparseable; an empty mapping is unparseable.
        ({"stale_after": None}, False),
        ({"stale_after": ""}, False),
        ({"stale_after": []}, False),
        ({"stale_after": {}}, True),
        # An instant with an offset is compared as one (OKF v0.2 as amended
        # 2026-08-21: "stale when now >= stale_after"; #1373). NOW is
        # 2026-08-07T08:00:00Z.
        ({"stale_after": dt.datetime(2026, 8, 7, 8, 0, tzinfo=dt.UTC)}, True),
        ({"stale_after": dt.datetime(2026, 8, 7, 8, 1, tzinfo=dt.UTC)}, False),
        ({"stale_after": "2026-08-07T08:00:00Z"}, True),
        ({"stale_after": "2026-08-07T08:00:01Z"}, False),
        ({"stale_after": "2026-08-07T10:00:00+02:00"}, True),
        ({"stale_after": "2026-08-08T00:30:00+02:00"}, False),
        # The offset decides, not the calendar day: 2026-08-07T02:00-08:00 is
        # 10:00Z, two hours after NOW.
        ({"stale_after": "2026-08-07T02:00:00-08:00"}, False),
        # A time with no offset is not a valid OKF timestamp (§5), so it
        # cannot be parsed and is never fresh (§5.5, #2410), even when it
        # lies in the future.
        ({"stale_after": dt.datetime(2026, 1, 1, 12, 0)}, True),
        ({"stale_after": "2026-01-01T12:00:00"}, True),
        ({"stale_after": "2099-01-01T00:00:00"}, True),
    ],
)
def test_derive_stale(metadata: dict, expected: bool) -> None:
    assert derive_stale(metadata, now=NOW) is expected


_PLUS_ONE = dt.timezone(dt.timedelta(hours=1))
_MINUS_ONE = dt.timezone(dt.timedelta(hours=-1))


@pytest.mark.small
@pytest.mark.parametrize(
    ("now", "expected"),
    [
        # OKF 0.3 §5: a date only is "The start of that day in UTC" (#2404).
        # 00:30+01:00 on the named day is still the day before in UTC.
        (dt.datetime(2026, 11, 21, 0, 30, tzinfo=_PLUS_ONE), False),
        (dt.datetime(2026, 11, 21, 1, 0, tzinfo=_PLUS_ONE), True),
        # 23:30-01:00 the day before is already 00:30Z on the named day.
        (dt.datetime(2026, 11, 20, 23, 30, tzinfo=_MINUS_ONE), True),
        (dt.datetime(2026, 11, 20, 22, 59, tzinfo=_MINUS_ONE), False),
    ],
)
@pytest.mark.parametrize(
    "frontmatter",
    ["stale_after: 2026-11-21\n", "stale_after: '2026-11-21'\n"],
    ids=["yaml-native", "quoted"],
)
def test_derive_stale_bare_date_is_the_utc_day_start(
    frontmatter: str, now: dt.datetime, expected: bool
) -> None:
    """A date only expires at 00:00 UTC of that day, whatever now's zone."""
    from markdown_vault_mcp.scanner import parse_frontmatter

    metadata = dict(parse_frontmatter(f"---\n{frontmatter}---\nbody\n").metadata)
    assert derive_stale(metadata, now=now) is expected
    freshness = derive_annotation(metadata, now=now)["freshness"]
    assert freshness == {
        "state": "expired" if expected else "unexpired",
        "basis": "utc_day_start",
    }


@pytest.mark.small
class TestDeriveAnnotation:
    def test_empty_metadata_defaults(self) -> None:
        annotation = derive_annotation({}, now=NOW)
        assert annotation == {
            "status": OKF_STATUS_DEFAULT,
            "stale": False,
            "trust_tier": TRUST_UNVERIFIED,
            "freshness": {"state": "missing", "basis": "no_expiry_supplied"},
            "review": {
                "state": "missing",
                "recorded_entries": 0,
                "malformed_entries": 0,
                "basis": "supplied_metadata_only",
                "current_entries": 0,
                "earlier_entries": 0,
                "currency": "no_generation",
            },
            "review_applicability": {"state": "none", "basis": "no_review_supplied"},
            "attribution": {
                "state": "missing",
                "recorded_entries": 0,
                "malformed_entries": 0,
                "basis": "supplied_metadata_only",
            },
            "generation": {"state": "missing", "basis": "supplied_metadata_only"},
        }

    def test_full_metadata(self) -> None:
        annotation = derive_annotation(
            {
                "type": " Playbook ",
                "status": "deprecated",
                "stale_after": "2020-01-01",
                "verified": [{"by": "human:peter", "at": "2026-01-01T00:00:00Z"}],
            },
            now=NOW,
        )
        assert annotation == {
            "type": "Playbook",
            "status": "deprecated",
            "stale": True,
            "trust_tier": TRUST_HUMAN,
            "freshness": {"state": "expired", "basis": "utc_day_start"},
            "review": {
                "state": "recorded",
                "recorded_entries": 1,
                "malformed_entries": 0,
                "basis": "supplied_metadata_only",
                "current_entries": 1,
                "earlier_entries": 0,
                "currency": "no_generation",
            },
            "review_applicability": {
                "state": "unknown",
                "basis": "no_snapshot_binding",
            },
            "attribution": {
                "state": "missing",
                "recorded_entries": 0,
                "malformed_entries": 0,
                "basis": "supplied_metadata_only",
            },
            "generation": {"state": "missing", "basis": "supplied_metadata_only"},
        }

    def test_unknown_status_passes_through(self) -> None:
        annotation = derive_annotation({"status": "archived"}, now=NOW)
        assert annotation["status"] == "archived"

    def test_non_string_type_omitted(self) -> None:
        annotation = derive_annotation({"type": 5}, now=NOW)
        assert "type" not in annotation

    @pytest.mark.parametrize("raw", [None, "", []])
    def test_absent_status_defaults(self, raw: object) -> None:
        # OKF 0.3 §11.2 rule 1: null, "" and [] are the same as absent.
        annotation = derive_annotation({"status": raw}, now=NOW)
        assert annotation["status"] == OKF_STATUS_DEFAULT

    @pytest.mark.parametrize(
        ("raw", "shown"),
        [
            (3, "3"),
            (1.5, "1.5"),
            (True, "true"),
            (False, "false"),
            (["stable"], '["stable"]'),
            ({"a": 1}, '{"a": 1}'),
            (dt.date(2026, 1, 2), "2026-01-02"),
            ("Stable", "Stable"),
            (" stable ", " stable "),
            ("  ", "  "),
        ],
    )
    def test_status_outside_vocabulary_is_raw_and_not_stable(
        self, raw: object, shown: str
    ) -> None:
        # OKF 0.3 §5.4: "A value that is not in this list is not `stable`.
        # ... Consumers SHOULD show the raw value." The tokens are exact.
        annotation = derive_annotation({"status": raw}, now=NOW)
        assert annotation["status"] == shown
        assert annotation["status"] != OKF_STATUS_DEFAULT


_ABSENT = object()


@pytest.mark.small
@pytest.mark.parametrize(
    ("metadata", "sources_bad", "generated_bad"),
    [
        (
            {"type": "Note", **({field: value} if value is not _ABSENT else {})},
            field == "sources" and sources_bad,
            field == "generated" and generated_bad,
        )
        for field in ("sources", "generated")
        for value, sources_bad, generated_bad in [
            (_ABSENT, False, False),
            # OKF 0.3 §11.2 rule 1: null, "" and [] are an absent key.
            (None, False, False),
            (False, True, True),
            (0, True, True),
            ("", False, False),
            ("https://example.com", True, True),
            ([], False, False),
            ([{}], True, True),
            ([{"resource": "https://a"}, {}], True, True),
            ([{}, "bad"], True, True),
            ([None], True, True),
            ({}, True, True),
            ({"at": "2026-11-14"}, True, True),
            # #2386, OKF §5.2: generated needs an actor `by`; `at` is optional
            # but, when present, must be an OKF §5 timestamp: a date-time with
            # an offset or a date (#2400). §5.1: every sources entry needs
            # `resource`.
            ({"by": None}, True, True),
            ({"by": ""}, True, True),
            ({"by": 7}, True, True),
            ({"by": "codex", "extension": True}, True, True),
            ({"by": "codex/1.0"}, True, False),
            ({"by": "codex/1.0", "at": "2026-11-14"}, True, False),
            ({"by": "codex/1.0", "at": "2026-11-14T09:00:00"}, True, True),
            ({"by": "codex/1.0", "at": "2026-11-14T09:00:00Z"}, True, False),
        ]
    ]
    + [
        ({"sources": []}, False, False),
        ({"sources": "https://a"}, True, False),
        ({"sources": [{"resource": "https://a"}, "bad"]}, True, False),
        # Direct library input: UserDict is not produced by a YAML fixture.
        ({"sources": [UserDict()], "generated": UserDict({"by": None})}, True, True),
        ({"sources": [UserDict({"resource": "https://a"})]}, False, False),
        (
            {"sources": [{"resource": "https://a"}, {"resource": "https://b"}]},
            False,
            False,
        ),
        ({"sources": [{"resource": "https://a", "id": "a"}]}, False, False),
    ],
)
def test_provenance_shape_matrix(
    metadata: dict[str, Any], sources_bad: bool, generated_bad: bool
) -> None:
    original = deepcopy(metadata)
    for include_sources in (False, True):
        annotation = derive_annotation(
            metadata, now=NOW, include_sources=include_sources
        )
        assert (annotation["attribution"]["malformed_entries"] > 0) is sources_bad
        assert (annotation["generation"]["state"] == "malformed") is generated_bad
        assert "malformed_sources" not in annotation
        assert "malformed_generated" not in annotation
        sources = metadata.get("sources")
        # OKF 0.3 §11.2 rule 2: one item is a list with one item.
        if sources not in (None, "", []) and not isinstance(sources, list):
            sources = [sources]
        if isinstance(sources, list) and sources:
            if include_sources:
                assert annotation["sources"] == sources
                assert "sources_count" not in annotation
            else:
                assert annotation["sources_count"] == len(sources)
                assert "sources" not in annotation
        else:
            assert "sources" not in annotation
            assert "sources_count" not in annotation
        assert "generated" not in annotation
        assert metadata == original


@pytest.mark.small
class TestOkfConfig:
    def test_invalid_mode_rejected(self) -> None:
        from markdown_vault_mcp.config_sections.content import ContentConfig
        from markdown_vault_mcp.exceptions import ConfigurationError

        with pytest.raises(ConfigurationError, match="okf_mode"):
            ContentConfig(okf_mode="banana")

    @pytest.mark.parametrize("mode", ["auto", "off", "on"])
    def test_valid_modes_accepted(self, mode: str) -> None:
        from markdown_vault_mcp.config_sections.content import ContentConfig

        assert ContentConfig(okf_mode=mode).okf_mode == mode

    def test_from_env_normalizes_case_and_whitespace(
        self, monkeypatch: pytest.MonkeyPatch, absent_dir: Path
    ) -> None:
        from markdown_vault_mcp.config import ProjectConfig

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(absent_dir))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_MODE", " ON ")
        config = ProjectConfig.from_env()
        assert config.okf_mode == "on"
        assert config.content.okf_mode == "on"

    def test_from_env_defaults_to_auto(
        self, monkeypatch: pytest.MonkeyPatch, absent_dir: Path
    ) -> None:
        from markdown_vault_mcp.config import ProjectConfig

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(absent_dir))
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_OKF_MODE", raising=False)
        assert ProjectConfig.from_env().content.okf_mode == "auto"


def _guidance(**kwargs: object) -> str:
    """Render the domain snippets the way the instructions builder serialises them.

    ``finalize_instructions`` joins snippets with a blank line, so this is the
    domain half of the text the server actually emits — minus the identity,
    documentation and job-polling snippets other contributors add.
    """
    from markdown_vault_mcp._instructions import GuidanceConfig, _domain_snippets

    return "\n\n".join(
        s.text
        for s in _domain_snippets(GuidanceConfig(**kwargs))  # type: ignore[arg-type]
    )


@pytest.mark.small
class TestOkfInstructions:
    def test_off_omits_okf_guidance(self) -> None:
        assert "OKF" not in _guidance(read_only=True, okf_mode="off")

    @pytest.mark.parametrize("mode", ["auto", "on"])
    def test_permitting_modes_emit_okf_guidance(self, mode: str) -> None:
        text = _guidance(read_only=True, okf_mode=mode)
        assert "OKF" in text
        assert "'stats' reports an OKF bundle" in text
        assert (
            "consider lifecycle status, freshness, recorded review claims, "
            "and review applicability separately" in text
        )
        assert "Treat missing reviews as gaps in review evidence." in text
        assert "weigh notes by trust tier" not in text

    def test_maintained_vault_does_not_ask_the_agent_to_update_navigation(
        self,
    ) -> None:
        # With index upkeep on the server regenerates each written folder's
        # index.md wholesale, so an agent that followed "update index.md"
        # lost its edit on the next write into that folder (#1431).
        text = _guidance(
            read_only=False,
            okf_mode="on",
            okf_maintain_index=True,
            okf_maintain_log=True,
            okf_generated_indexes=("**",),
        )
        assert "update 'log.md'/'index.md'" not in text
        assert "and 'index.md' in folders matching '**', to the server" in text

    def test_unmaintained_vault_still_asks_the_agent_to_update_navigation(
        self,
    ) -> None:
        # Without the maintainer nobody else keeps the reserved files current.
        text = _guidance(read_only=False, okf_mode="on")
        assert "update 'log.md'/'index.md'" in text

    def test_default_omits_okf_guidance(self) -> None:
        assert "OKF" not in _guidance(read_only=True)


@pytest.mark.small
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("true", True),
        ("TRUE ", True),
        ("1", True),
        ("yes", True),
        ("false", False),
        ("0", False),
        ("No", False),
    ],
)
def test_parse_stale_filter(value: str, expected: bool) -> None:
    from markdown_vault_mcp.okf import parse_stale_filter

    assert parse_stale_filter(value) is expected


@pytest.mark.small
def test_parse_stale_filter_rejects_garbage() -> None:
    from markdown_vault_mcp.okf import parse_stale_filter

    with pytest.raises(InvalidRequestError, match="stale filter"):
        parse_stale_filter("banana")


@pytest.mark.small
@pytest.mark.parametrize(
    ("metadata", "okf_filters", "expected"),
    [
        ({}, {"type": None}, True),
        ({"type": None}, {"type": None}, True),
        ({"type": ""}, {"type": None}, True),
        ({"type": "  "}, {"type": None}, True),
        ({"type": 42}, {"type": None}, True),
        ({"type": "Playbook"}, {"type": None}, False),
        ({}, {"status": "stable"}, True),  # absent status means stable
        ({"status": "draft"}, {"status": "stable"}, False),
        ({"status": "deprecated"}, {"status": "deprecated"}, True),
        ({"status": "archived"}, {"status": "archived"}, True),  # unknown passes
        ({"status": 3}, {"status": "stable"}, False),  # OKF 0.3 §5.4
        ({"status": 3}, {"status": "3"}, True),  # raw value shown as text
        ({"status": True}, {"status": "stable"}, False),
        ({"status": "Stable"}, {"status": "stable"}, False),  # exact token
        ({"status": None}, {"status": "stable"}, True),  # §11.2 rule 1
        ({}, {"stale": "false"}, True),
        ({"stale_after": "2000-01-01"}, {"stale": "true"}, True),
        ({"stale_after": "2999-01-01"}, {"stale": "true"}, False),
        # An unparseable value is never fresh (§5.5, #2410).
        ({"stale_after": "soon"}, {"stale": "false"}, False),
        ({"stale_after": "soon"}, {"stale": "true"}, True),
        ({"stale_after": "2026-01-01T00:00:00"}, {"stale": "false"}, False),
        ({}, {"trust_tier": "unverified"}, True),
        (
            {"verified": [{"by": "human:a", "at": "2026-01-01T00:00:00Z"}]},
            {"trust_tier": "human-reviewed"},
            True,
        ),
        ({"verified": [{"by": "process:x"}]}, {"trust_tier": "human-reviewed"}, False),
        (
            {"type": "Playbook", "stale_after": "2000-01-01"},
            {"stale": "true", "status": "stable"},
            True,
        ),
        (
            {"status": "deprecated", "stale_after": "2000-01-01"},
            {"stale": "true", "status": "stable"},
            False,
        ),
    ],
)
def test_matches_okf_filters(
    metadata: dict, okf_filters: dict[str, str | None], expected: bool
) -> None:
    from markdown_vault_mcp.okf import matches_okf_filters

    assert matches_okf_filters(metadata, okf_filters, now=NOW) is expected


@pytest.mark.small
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("untyped.md", True),
        ("sub/untyped.md", True),
        ("index.md", False),  # reserved (§3.1)
        ("sub/index.md", False),
        ("log.md", False),
        (".hidden/untyped.md", False),  # not a bundle member (§3.2 rule 4)
        ("notes/.wip.md", False),
    ],
)
def test_null_type_matches_untyped_members_only(path: str, expected: bool) -> None:
    from markdown_vault_mcp.okf import matches_okf_filters

    assert matches_okf_filters({}, {"type": None}, path=path, now=NOW) is expected


PLAYBOOK_NOTE = """---
type: Playbook
status: deprecated
stale_after: 2000-01-01
verified:
  - by: human:peter
    at: "2026-01-01T00:00:00Z"
---
# Playbook

Zebra steps.

## Checklist

Zebra checklist details.
"""

PLAIN_NOTE = """# Plain

Zebra notes. See [Playbook](playbook.md).
"""


def _build_filter_vault(root: Path, *, declared: bool) -> None:
    (root / "guides").mkdir(parents=True)
    if declared:
        _write_root_index(root, '---\nokf_version: "0.2"\n---\n# Bundle\n')
    (root / "guides" / "playbook.md").write_text(PLAYBOOK_NOTE, encoding="utf-8")
    (root / "guides" / "plain.md").write_text(PLAIN_NOTE, encoding="utf-8")


@pytest.mark.medium
class TestOkfFilters:
    def _vault(
        self,
        root: Path,
        *,
        settings: VaultSettings | None = None,
        embedding_provider: EmbeddingProvider | None = None,
    ) -> Vault:
        from markdown_vault_mcp.vault import Vault

        vault = Vault(
            source_dir=root, settings=settings, embedding_provider=embedding_provider
        )
        vault.index.build_index()
        return vault

    def test_keyword_filters_on_declared_vault(self, tmp_path: Path) -> None:
        _build_filter_vault(tmp_path, declared=True)
        vault = self._vault(tmp_path)
        try:
            paths = lambda rs: sorted(r.path for r in rs)  # noqa: E731
            search = vault.reader.search
            assert paths(search("zebra", filters={"stale": "true"})) == [
                "guides/playbook.md"
            ]
            assert paths(search("zebra", filters={"status": "stable"})) == [
                "guides/plain.md"
            ]
            assert paths(search("zebra", filters={"trust_tier": "human-reviewed"})) == [
                "guides/playbook.md"
            ]
            assert paths(
                search("zebra", filters={"type": "Playbook", "stale": "true"})
            ) == ["guides/playbook.md"]
            assert (
                search("zebra", filters={"status": "deprecated", "stale": "false"})
                == []
            )
        finally:
            vault.close()

    def test_filters_inert_without_declaration(self, tmp_path: Path) -> None:
        _build_filter_vault(tmp_path, declared=False)
        vault = self._vault(tmp_path)
        try:
            # Plain tag semantics: no 'stale' tag exists, so no matches —
            # and no error either.
            assert vault.reader.search("zebra", filters={"stale": "true"}) == []
        finally:
            vault.close()

    def test_list_documents_filters(self, tmp_path: Path) -> None:
        _build_filter_vault(tmp_path, declared=True)
        (tmp_path / "guides" / "img.png").write_bytes(b"\x89PNG\r\n")
        vault = self._vault(tmp_path)
        try:
            listing = vault.reader.list_documents(filters={"status": "deprecated"})
            assert [n.path for n in listing] == ["guides/playbook.md"]
            stale = vault.reader.list_documents(filters={"stale": "true"})
            assert [n.path for n in stale] == ["guides/playbook.md"]
            with_attachments = vault.reader.list_documents(include_attachments=True)
            assert any(n.path.endswith(".png") for n in with_attachments)
            filtered = vault.reader.list_documents(
                include_attachments=True, filters={"stale": "false"}
            )
            assert not any(n.path.endswith(".png") for n in filtered)
        finally:
            vault.close()

    def test_semantic_and_hybrid_filters(
        self, tmp_path: Path, mock_provider: EmbeddingProvider
    ) -> None:
        root = tmp_path / "vault"
        _build_filter_vault(root, declared=True)
        vault = self._vault(
            root,
            settings=VaultSettings(embeddings_path=tmp_path / "embeddings"),
            embedding_provider=mock_provider,
        )
        try:
            vault.index.build_embeddings()
            for mode in ("semantic", "hybrid"):
                results = vault.reader.search(
                    "zebra", mode=mode, filters={"stale": "false"}
                )
                assert results, mode
                assert all(r.path != "guides/playbook.md" for r in results), mode
            # get_similar has its own split/widen/post-filter call site.
            similar = vault.reader.get_similar(
                "guides/plain.md", filters={"stale": "true"}
            )
            assert [r.path for r in similar] == ["guides/playbook.md"]
            none_similar = vault.reader.get_similar(
                "guides/plain.md",
                filters={"trust_tier": "human-reviewed", "status": "stable"},
            )
            assert none_similar == []
        finally:
            vault.close()

    def test_graph_nodes_carry_note_type_when_declared(self, tmp_path: Path) -> None:
        _build_filter_vault(tmp_path, declared=True)
        vault = self._vault(tmp_path)
        try:
            view = vault.graph.get_neighborhood("guides/plain.md")
            by_id = {n.id: n for n in view.nodes}
            assert by_id["guides/playbook.md"].note_type == "Playbook"
            assert by_id["guides/plain.md"].note_type is None
        finally:
            vault.close()

    def test_filters_plain_without_detector(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.fts_index import FTSIndex
        from markdown_vault_mcp.managers.search import SearchManager
        from markdown_vault_mcp.scanner import scan_directory

        _build_filter_vault(tmp_path, declared=True)
        fts = FTSIndex(db_path=":memory:")
        for note in scan_directory(tmp_path):
            fts.upsert_note(note)
        manager = SearchManager(fts, tmp_path)
        # No detector wired: 'stale' is a plain frontmatter key nothing
        # carries, so the listing is empty rather than OKF-evaluated.
        assert manager.list(filters={"stale": "true"}) == []

    def test_graph_nodes_untyped_without_declaration(self, tmp_path: Path) -> None:
        _build_filter_vault(tmp_path, declared=False)
        vault = self._vault(tmp_path)
        try:
            view = vault.graph.get_neighborhood("guides/plain.md")
            assert all(n.note_type is None for n in view.nodes)
        finally:
            vault.close()


@pytest.mark.small
def test_graph_view_payload_emits_note_type_only_when_set() -> None:
    from markdown_vault_mcp._vault_apps import _graph_view_payload
    from markdown_vault_mcp.types import GraphNode, GraphView

    view = GraphView(
        nodes=[
            GraphNode(id="a.md", label="A", group="note", folder="", backlink_count=0),
            GraphNode(
                id="b.md",
                label="B",
                group="note",
                folder="",
                backlink_count=1,
                note_type="Playbook",
            ),
        ],
        edges=[],
    )
    payload = _graph_view_payload(view, include_truncated=False)
    assert "note_type" not in payload["nodes"][0]
    assert payload["nodes"][1]["note_type"] == "Playbook"


def _build_audit_vault(root: Path) -> None:
    """A mixed-conformance bundle exercising every audit rule."""
    (root / "guides").mkdir(parents=True)
    (root / "junk").mkdir()
    _write_root_index(root, '---\nokf_version: "0.2"\n---\n# Bundle\n')
    (root / "guides" / "good.md").write_text(
        "---\ntype: Playbook\ntitle: Good\ndescription: A conformant note.\n---\n"
        "# Good\n",
        encoding="utf-8",
    )
    (root / "guides" / "untyped.md").write_text(
        "---\ntitle: Untyped\n---\n# Untyped\nSee [[good]].\n", encoding="utf-8"
    )
    (root / "guides" / "broken.md").write_text(
        "---\n: [broken\n---\n# Broken\n", encoding="utf-8"
    )
    (root / "guides" / "misplaced.md").write_text(
        '---\ntype: Note\nokf_version: "0.2"\n---\n# Misplaced\n', encoding="utf-8"
    )
    (root / "guides" / "odd-status.md").write_text(
        "---\ntype: Note\nstatus: archived\n---\n# Odd\n", encoding="utf-8"
    )
    (root / "guides" / "index.md").write_text(
        "---\ntitle: Guides\n---\n# Guides\n", encoding="utf-8"
    )
    (root / "guides" / "log.md").write_text(
        "# Log\n\n## 2026-08-07\n\n- **Update**: fine\n", encoding="utf-8"
    )
    (root / "junk" / "log.md").write_text(
        "# Log\n\n## Not A Date\n\n- broken\n", encoding="utf-8"
    )
    (root / "junk" / "excluded.md").write_text("# No type here\n", encoding="utf-8")


class TestOkfAudit:
    @pytest.mark.medium
    def test_provenance_audit_boundaries(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.okf import OkfFinding, audit_bundle

        malformed = (
            "---\ntype: Note\nsources: [{id: x}]\ngenerated: false\n---\n# Note\n"
        )
        for path in ("z.md", "b.md", "a.md", "index.md", "log.md", "extra.md"):
            (tmp_path / path).write_text(malformed, encoding="utf-8")
        (tmp_path / "b.md").write_text(
            "---\ntype: Note\nsources: https://example.com\n"
            "generated: codex at a date\n---\n# Zebra\n",
            encoding="utf-8",
        )
        for path, provenance in (
            ("sources-only.md", "sources: https://example.com\n"),
            ("sources-only-2.md", "sources: {id: x}\n"),
            ("absent-sources.md", "sources: null\ngenerated: ''\n"),
            ("generated-only.md", "generated: codex at a date\n"),
            ("neither.md", ""),
            (
                "valid.md",
                "sources: []\ngenerated: {by: codex/1.0, at: '2026-11-14T09:00:00Z'}\n",
            ),
        ):
            (tmp_path / path).write_text(
                f"---\ntype: Note\n{provenance}---\n# Note\n", encoding="utf-8"
            )
        (tmp_path / "broken.md").write_text(
            "---\nsources: [\ngenerated: false\n---\n", encoding="utf-8"
        )
        report = audit_bundle(tmp_path, example_cap=1)
        assert report.malformed_sources == OkfFinding(6, ("a.md",))
        assert report.malformed_generated == OkfFinding(5, ("a.md",))
        assert report.unparseable_frontmatter == OkfFinding(1, ("broken.md",))
        assert report.total_notes == 11
        assert report.conformant_notes == 10
        assert report.missing_type.count == 0
        empty = audit_bundle(tmp_path / "missing")
        assert empty.malformed_sources == empty.malformed_generated == OkfFinding(0, ())
        no_examples = audit_bundle(tmp_path, example_cap=0)
        assert no_examples.malformed_sources == OkfFinding(6, ())
        assert no_examples.malformed_generated == OkfFinding(5, ())

    @pytest.mark.medium
    def test_mixed_vault_report(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.okf import OkfDetector, audit_bundle

        _build_audit_vault(tmp_path)
        report = audit_bundle(tmp_path, detector=OkfDetector(tmp_path, mode="auto"))
        assert report.active is True
        assert report.declared_version == "0.2"
        # Concepts and possible concepts: good, broken, misplaced, odd-status.
        # untyped and junk/excluded have no type: not concepts (§3.2).
        assert report.total_notes == 4
        assert report.conformant_notes == 3  # good, misplaced, odd-status
        assert report.missing_type.count == 2  # untyped, junk/excluded
        assert report.unparseable_frontmatter.examples == ("guides/broken.md",)
        # okf_version on a concept is an extension key under OKF 0.3 §4.1
        # (#2427): no finding.
        assert not hasattr(report, "misplaced_okf_version")
        assert report.unknown_status.examples == ("guides/odd-status.md",)
        assert report.log_heading_shape.examples == ("junk/log.md",)
        assert report.index_frontmatter.examples == ("guides/index.md",)
        assert report.root_index_missing is False
        # Concept rules skip the non-concept untyped.md and its wikilink.
        assert report.wikilink_files.count == 0
        assert report.missing_recommended.examples == (
            "guides/misplaced.md",
            "guides/odd-status.md",
        )

    @pytest.mark.medium
    def test_unknown_status_counts_every_value_outside_vocabulary(
        self, tmp_path: Path
    ) -> None:
        from markdown_vault_mcp.okf import audit_bundle

        statuses = {
            "int.md": "3",
            "bool.md": "true",
            "list.md": "[stable]",
            "case.md": "Stable",
            "padded.md": '" stable "',
            "null.md": "null",
            "empty.md": '""',
            "ok.md": "draft",
        }
        for name, value in statuses.items():
            (tmp_path / name).write_text(
                f"---\ntype: Note\nstatus: {value}\n---\n# N\n", encoding="utf-8"
            )
        report = audit_bundle(tmp_path)
        assert report.unknown_status.count == 5
        assert set(report.unknown_status.examples) == {
            "int.md",
            "bool.md",
            "list.md",
            "case.md",
            "padded.md",
        }

    @pytest.mark.medium
    def test_example_cap(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.okf import audit_bundle

        for i in range(5):
            (tmp_path / f"n{i}.md").write_text("# untyped\n", encoding="utf-8")
        report = audit_bundle(tmp_path, example_cap=2)
        assert report.missing_type.count == 5
        assert len(report.missing_type.examples) == 2

    @pytest.mark.small
    def test_missing_vault_dir_zero_report(self, absent_dir: Path) -> None:
        from markdown_vault_mcp.okf import audit_bundle

        report = audit_bundle(absent_dir / "nope")
        assert report.total_notes == 0
        assert report.root_index_missing is True
        assert report.mode == "off"
        assert report.active is False

    @pytest.mark.medium
    def test_undeclared_vault_reports_inactive(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.okf import OkfDetector, audit_bundle

        (tmp_path / "note.md").write_text("---\ntype: Note\n---\n# N\n")
        report = audit_bundle(tmp_path, detector=OkfDetector(tmp_path, mode="auto"))
        assert report.active is False
        assert report.conformant_notes == 1
        assert report.root_index_missing is True

    @pytest.mark.medium
    def test_note_behind_a_bom_is_audited_on_its_frontmatter(
        self, tmp_path: Path
    ) -> None:
        # The audit's own read used to keep the BOM, so a conformant note
        # audited as missing_type and the ratio understated the bundle (#1407).
        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / "good.md").write_bytes(
            b"\xef\xbb\xbf---\ntype: Playbook\n---\n# Good\n"
        )
        report = audit_bundle(tmp_path)
        assert report.conformant_notes == 1
        assert report.missing_type.count == 0

    @pytest.mark.medium
    def test_malformed_json_block_is_a_finding_not_a_crash(
        self, tmp_path: Path
    ) -> None:
        # python-frontmatter picks its handler by the opening delimiter, so a
        # `{` block raises JSONDecodeError where YAML raises YAMLError. That
        # escaped the audit and failed the whole tool call, naming no path
        # (#1408). One bad note must not take down the bundle's report.
        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / "good.md").write_text("---\ntype: Note\n---\n# G\n")
        (tmp_path / "bad.md").write_text("{\n  not json,\n}\n# body\n")
        report = audit_bundle(tmp_path)
        assert report.unparseable_frontmatter.examples == ("bad.md",)
        # The rest of the bundle is still audited: both files were examined,
        # and the readable one was not swept up in the failure.
        assert report.total_notes == 2
        assert report.missing_type.count == 0

    @pytest.mark.medium
    def test_well_formed_json_frontmatter_still_parses(self, tmp_path: Path) -> None:
        # The guard normalises the JSON handler's *failures*; a block it reads
        # is as valid here as a YAML one (#1408).
        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / "note.md").write_text('{\n"type": "Note"\n}\n# N\n')
        assert audit_bundle(tmp_path).conformant_notes == 1

    @pytest.mark.medium
    def test_unreadable_file_skipped(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / "good.md").write_text("---\ntype: Note\n---\n# G\n")
        (tmp_path / "binary.md").write_bytes(b"\xff\xfe\x00broken")
        report = audit_bundle(tmp_path)
        assert report.total_notes == 1
        assert report.conformant_notes == 1

    @pytest.mark.small
    def test_facet_without_wired_audit_raises(self, absent_dir: Path) -> None:
        from markdown_vault_mcp.facets.reader import ReaderFacet
        from markdown_vault_mcp.fts_index import FTSIndex
        from markdown_vault_mcp.managers.search import SearchManager

        facet = ReaderFacet(
            search_mgr=SearchManager(FTSIndex(db_path=":memory:"), absent_dir),
            doc_mgr=None,  # type: ignore[arg-type] — unused by okf_validate
            git_query_mgr=None,  # type: ignore[arg-type] — unused
            require_built=lambda: None,
        )
        with pytest.raises(RuntimeError, match="okf_validate"):
            facet.okf_validate()

    @pytest.mark.medium
    def test_vault_audit_includes_retrieval_exclusions(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.vault import Vault

        _write_root_index(tmp_path, '---\nokf_version: "0.2"\n---\n# Bundle\n')
        (tmp_path / "excluded").mkdir()
        (tmp_path / ".obsidian").mkdir()
        (tmp_path / "excluded" / "index.md").write_text(
            "---\ntitle: Excluded\n---\n# Excluded\n", encoding="utf-8"
        )
        paths = ("excluded/broken.md", "single.md")
        for path in (*paths, "_conventions.md"):
            (tmp_path / path).write_text("---\n: [broken\n---\n", encoding="utf-8")
        for path in (".obsidian/broken.md", ".hidden.md"):
            (tmp_path / path).write_text("---\n: [broken\n---\n", encoding="utf-8")
        for path in ("visible.md", "excluded/valid.md"):
            (tmp_path / path).write_text(
                "---\ntype: Note\n---\nuniqueterm\n", encoding="utf-8"
            )
        vault = Vault(
            source_dir=tmp_path,
            settings=VaultSettings(
                exclude_patterns=["excluded/**", "single.md", ".obsidian/**"],
            ),
        )
        try:
            vault.index.build_index()
            assert [
                item.path for item in vault.reader.search("uniqueterm", mode="keyword")
            ] == ["visible.md"]
            assert vault.reader.stats().document_count == 2  # and the root index
            report = vault.reader.okf_validate()
            assert report.active is True
            # `_conventions.md` is vault metadata, never a member (#1442).
            assert report.total_notes == 4
            assert report.conformant_notes == 2
            assert report.unparseable_frontmatter.examples == tuple(sorted(paths))
            assert report.index_frontmatter.examples == ("excluded/index.md",)
        finally:
            vault.close()

    @pytest.mark.medium
    def test_audit_does_not_walk_dot_subtrees(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import os

        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / ".hidden" / "nested").mkdir(parents=True)
        (tmp_path / ".hidden" / "nested" / "note.md").write_text("# Hidden\n")
        (tmp_path / "visible").mkdir()
        (tmp_path / "visible" / "note.md").write_text("# Visible\n")
        visited: list[str] = []
        scandir = os.scandir

        def record_scandir(path: str) -> os.ScandirIterator[str]:
            visited.append(path)
            return scandir(path)

        monkeypatch.setattr(os, "scandir", record_scandir)
        audit_bundle(tmp_path)
        assert str(tmp_path / "visible") in visited
        assert str(tmp_path / ".hidden") not in visited

    @pytest.mark.small
    def test_report_still_constructs_without_the_newer_finding(self) -> None:
        from markdown_vault_mcp.okf import OkfAuditReport, OkfFinding

        none = OkfFinding(count=0, examples=())
        sentinel = OkfFinding(1, ("index.md",))
        # The positional signature up to missing_recommended. #2427 removed
        # misplaced_okf_version from it; the report is not public library
        # interface (tests/public_import_surface.txt).
        legacy = (
            "auto",
            "0.2",
            True,
            0,
            0,
            none,
            none,
            none,
            none,
            False,
            none,
            none,
        )
        report = OkfAuditReport(*legacy)
        with_index = OkfAuditReport(*legacy, sentinel)
        assert report.index_frontmatter == none
        assert with_index.index_frontmatter == sentinel
        for constructed in (report, with_index):
            assert (
                constructed.malformed_sources == constructed.malformed_generated == none
            )
            assert asdict(constructed)["malformed_sources"] == {
                "count": 0,
                "examples": (),
            }
            assert asdict(constructed)["malformed_generated"] == {
                "count": 0,
                "examples": (),
            }


@pytest.mark.medium
class TestIndexFrontmatterAudit:
    """#1396: an index file carries no frontmatter but the root's okf_version."""

    @pytest.mark.parametrize(
        "text",
        [
            "# Bundle\n\n- [A](/a.md)\n",
            '---\nokf_version: "0.2"\n---\n# Bundle\n',
            "---\nokf_version:\n---\n# Bundle\n",
            '{\n"okf_version": "0.2"\n}\n# Bundle\n',
            "---\ntitle: Bundle\n# Bundle\n",
        ],
        ids=["body-only", "declaration", "null-version", "json", "unclosed"],
    )
    def test_root_index_without_a_finding(self, tmp_path: Path, text: str) -> None:
        from markdown_vault_mcp.okf import audit_bundle

        _write_root_index(tmp_path, text)
        assert audit_bundle(tmp_path).index_frontmatter.count == 0

    @pytest.mark.parametrize(
        "text",
        [
            '---\nokf_version: "0.3"\ntitle: Bundle\n---\n# Bundle\n',
            "---\ntitle: Bundle\n---\n# Bundle\n",
            '---\nokf_version: "0.3"\ntitle: Acme\ndescription: Retail tables.\n'
            "license: CC-BY-4.0\nx-acme-owner: data-team\n---\n# Bundle\n",
            "---\n---\n# Bundle\n",
            "---\n# only a comment\n---\n# Bundle\n",
            '\n---\nokf_version: "0.2"\ntitle: Bundle\n---\n# Bundle\n',
        ],
        ids=[
            "extra-key",
            "title-only",
            "bundle-metadata",
            "empty",
            "comment-only",
            "leading-blank-line",
        ],
    )
    def test_root_index_may_carry_bundle_metadata(
        self, tmp_path: Path, text: str
    ) -> None:
        # OKF 0.3 §8.1: the root index MAY carry okf_version, title,
        # description, license and extension keys (#2414).
        from markdown_vault_mcp.okf import audit_bundle

        _write_root_index(tmp_path, text)
        report = audit_bundle(tmp_path)
        assert report.index_frontmatter.count == 0
        assert report.unparseable_frontmatter.count == 0
        assert report.total_notes == 0

    @pytest.mark.parametrize(
        "text",
        ["---\n- a\n- b\n---\n# Bundle\n", "---\n: [broken\n---\n# Bundle\n"],
        ids=["sequence", "malformed"],
    )
    def test_root_index_block_not_a_mapping_is_unparseable(
        self, tmp_path: Path, text: str
    ) -> None:
        # §11.1 rule 1 covers every .md file, reserved ones included (#2413).
        from markdown_vault_mcp.okf import audit_bundle

        _write_root_index(tmp_path, text)
        report = audit_bundle(tmp_path)
        assert report.unparseable_frontmatter.examples == ("index.md",)
        assert report.index_frontmatter.count == 0
        # A reserved file is not a note: the concept counts do not move.
        assert report.total_notes == 0

    @pytest.mark.parametrize(
        "text",
        [
            "---\ntitle: Guides\n---\n# Guides\n",
            "---\n---\n# Guides\n",
            "---\n: [broken\n---\n# Guides\n",
            "---\n- a\n---\n# Guides\n",
        ],
        ids=["title", "empty", "malformed", "list"],
    )
    def test_folder_index_with_a_block(self, tmp_path: Path, text: str) -> None:
        # §8: an index file in a subdirectory has no frontmatter.
        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / "guides").mkdir()
        (tmp_path / "guides" / "index.md").write_text(text, encoding="utf-8")
        report = audit_bundle(tmp_path)
        assert report.index_frontmatter.examples == ("guides/index.md",)
        assert report.nested_bundle_roots.examples == ("guides/index.md",)
        assert report.total_notes == 0

    @pytest.mark.parametrize(
        "text",
        ["# Guides\n\n- [A](/guides/a.md)\n", "# Guides\n\n---\n\nMore.\n"],
        ids=["body-only", "thematic-break"],
    )
    def test_folder_index_without_a_block(self, tmp_path: Path, text: str) -> None:
        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / "guides").mkdir()
        (tmp_path / "guides" / "index.md").write_text(text, encoding="utf-8")
        assert audit_bundle(tmp_path).index_frontmatter.count == 0

    def test_folder_index_declaring_okf_version_is_one_finding(
        self, tmp_path: Path
    ) -> None:
        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / "guides").mkdir()
        (tmp_path / "guides" / "index.md").write_text(
            '---\nokf_version: "0.2"\n---\n# Guides\n', encoding="utf-8"
        )
        report = audit_bundle(tmp_path)
        # §8: a folder index has no frontmatter, okf_version included; it is
        # one finding, not two (#2427).
        assert report.index_frontmatter.examples == ("guides/index.md",)
        assert report.unparseable_frontmatter.count == 0

    def test_folder_index_finding_behind_a_bom(self, tmp_path: Path) -> None:
        # The rule reads presence from the same string the reader does, so it
        # sees a BOM-prefixed index as soon as the reader does (#1407).
        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / "guides").mkdir()
        (tmp_path / "guides" / "index.md").write_bytes(
            b"\xef\xbb\xbf---\ntitle: Guides\n---\n# Guides\n"
        )
        assert audit_bundle(tmp_path).index_frontmatter.examples == ("guides/index.md",)


@pytest.mark.medium
class TestLogFileAudit:
    """#2413: OKF 0.3 §9 and §11.1 rule 2 hold every log.md to its format."""

    def test_log_frontmatter_is_a_log_finding(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / "log.md").write_text(
            "---\ntitle: Log\n---\n# Log\n\n## 2026-08-07\n\n- fine\n",
            encoding="utf-8",
        )
        report = audit_bundle(tmp_path)
        assert report.log_frontmatter.examples == ("log.md",)
        assert report.index_frontmatter.count == 0
        assert report.unparseable_frontmatter.count == 0
        assert report.log_heading_shape.count == 0

    def test_unparseable_log_block_is_both_findings(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / "sub").mkdir()
        (tmp_path / "sub" / "log.md").write_text(
            "---\n: [broken\n---\n# Log\n\n## 2026-08-07\n", encoding="utf-8"
        )
        report = audit_bundle(tmp_path)
        assert report.unparseable_frontmatter.examples == ("sub/log.md",)
        assert report.log_frontmatter.examples == ("sub/log.md",)
        assert report.total_notes == 0

    def test_body_only_log_with_date_headings_has_no_finding(
        self, tmp_path: Path
    ) -> None:
        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / "log.md").write_text(
            "# Log\n\n## 2026-08-07\n\n- fine\n", encoding="utf-8"
        )
        report = audit_bundle(tmp_path)
        assert report.log_frontmatter.count == 0
        assert report.log_heading_shape.count == 0

    def test_non_date_heading_is_reported(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / "log.md").write_text(
            "# Log\n\n## Last week\n\n- vague\n", encoding="utf-8"
        )
        assert audit_bundle(tmp_path).log_heading_shape.examples == ("log.md",)


@pytest.mark.medium
class TestNonConceptAudit:
    """#2406: OKF 0.3 §3.2, a file without frontmatter or type is no concept."""

    def test_typeless_files_are_warned_about_not_counted(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / "concept.md").write_text(
            "---\ntype: Playbook\n---\n# Concept\n", encoding="utf-8"
        )
        (tmp_path / "README.md").write_text("# Read me\n", encoding="utf-8")
        (tmp_path / "AGENTS.md").write_text(
            "---\ntitle: Agents\n---\n# Agents\nSee [[concept]].\n",
            encoding="utf-8",
        )
        report = audit_bundle(tmp_path)
        assert report.total_notes == report.conformant_notes == 1
        assert report.missing_type.examples == ("AGENTS.md", "README.md")
        # Consumers skip a non-concept: no concept or evidence rule sees it.
        assert report.wikilink_files.count == 0
        assert report.missing_recommended.examples == ("concept.md",)
        assert report.missing_freshness.examples == ("concept.md",)
        assert report.evidence_unavailable.count == 0

    def test_dot_paths_are_not_part_of_the_bundle(self, tmp_path: Path) -> None:
        # OKF 0.3 §3.2 rule 4: "Files and directories whose names start with
        # `.` are not part of the bundle" (#2451).
        from markdown_vault_mcp.okf import audit_bundle

        for rel in (".dot.md", ".hidden/x.md", "guides/.nested/log.md"):
            (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / rel).write_text("---\ntype: Note\n---\n# X\n", encoding="utf-8")
        (tmp_path / "concept.md").write_text(
            "---\ntype: Playbook\n---\n# Concept\n", encoding="utf-8"
        )
        report = audit_bundle(tmp_path)
        assert report.total_notes == 1
        assert report.missing_recommended.examples == ("concept.md",)
        assert report.log_frontmatter.count == 0

    def test_note_block_that_is_not_a_mapping_is_unparseable(
        self, tmp_path: Path
    ) -> None:
        # §11.1 rule 1: the block must parse as a YAML mapping; a sequence
        # parses to no keys, so it must not pass as a typeless non-concept.
        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / "list.md").write_text("---\n- a\n---\n# L\n", encoding="utf-8")
        report = audit_bundle(tmp_path)
        assert report.unparseable_frontmatter.examples == ("list.md",)
        assert report.missing_type.count == 0
        assert report.total_notes == 1
        assert report.conformant_notes == 0


# --- Phase 4 (#963): migration transform pure helpers -----------------------


def _wl(raw_target, target_path, *, text=None, fragment=None, exists=True):
    from markdown_vault_mcp.types import OutlinkInfo

    return OutlinkInfo(
        target_path=target_path,
        link_text=text if text is not None else raw_target,
        link_type="wikilink",
        fragment=fragment,
        raw_target=raw_target,
        exists=exists,
    )


@pytest.mark.small
class TestConvertWikilinks:
    def test_basic_and_aliased_and_skipped(self) -> None:
        from markdown_vault_mcp.okf import convert_wikilinks_to_markdown

        content = "See [[note]] and [[folder/other|Other]] and [[missing]]."
        outlinks = [
            _wl("note", "guides/note.md"),
            _wl("folder/other", "folder/other.md", text="Other"),
            _wl("missing", "missing.md", exists=False),
        ]
        new, conv, skip = convert_wikilinks_to_markdown(content, outlinks)
        assert new == (
            "See [note](/guides/note.md) and [Other](/folder/other.md) and [[missing]]."
        )
        assert conv == 2
        assert skip == 1

    def test_fragment_preserved_and_stripped_from_display(self) -> None:
        from markdown_vault_mcp.okf import convert_wikilinks_to_markdown

        content = "[[note#Section]]"
        outlinks = [_wl("note#Section", "guides/note.md", fragment="Section")]
        new, conv, _ = convert_wikilinks_to_markdown(content, outlinks)
        assert new == "[note](/guides/note.md#Section)"
        assert conv == 1

    def test_repeated_target_converts_all_occurrences(self) -> None:
        from markdown_vault_mcp.okf import convert_wikilinks_to_markdown

        content = "[[a]] then [[a]] again"
        outlinks = [_wl("a", "a.md"), _wl("a", "a.md")]
        new, conv, _ = convert_wikilinks_to_markdown(content, outlinks)
        assert new == "[a](/a.md) then [a](/a.md) again"
        assert conv == 2

    def test_markdown_links_untouched(self) -> None:
        from markdown_vault_mcp.okf import convert_wikilinks_to_markdown
        from markdown_vault_mcp.types import OutlinkInfo

        content = "[already](/a.md)"
        outlinks = [
            OutlinkInfo(
                target_path="a.md",
                link_text="already",
                link_type="markdown",
                raw_target="/a.md",
                exists=True,
            )
        ]
        new, conv, skip = convert_wikilinks_to_markdown(content, outlinks)
        assert new == content
        assert conv == 0 and skip == 0


@pytest.mark.small
class TestBuildIndexMarkdown:
    def test_entries_with_and_without_description(self) -> None:
        from markdown_vault_mcp.okf import build_index_markdown

        body = build_index_markdown(
            "Guides",
            [
                ("Playbook", "/guides/playbook.md", "A guide."),
                ("Plain", "/guides/plain.md", None),
            ],
        )
        assert body == (
            "# Guides\n\n"
            "- [Playbook](/guides/playbook.md) - A guide.\n"
            "- [Plain](/guides/plain.md)\n"
        )

    def test_empty(self) -> None:
        from markdown_vault_mcp.okf import build_index_markdown

        assert build_index_markdown("Index", []) == "# Index\n\n"


@pytest.mark.small
class TestBuildLogMarkdown:
    def _entry(self, ts, revision, msg):
        from markdown_vault_mcp.types import HistoryEntry

        return HistoryEntry(
            revision=revision * 5,
            timestamp=ts,
            author="Tester <t@example.com>",
            message=msg,
            paths_changed=[],
        )

    def test_groups_by_date_newest_first(self) -> None:
        from markdown_vault_mcp.okf import build_log_markdown

        entries = [
            self._entry("2026-08-07T12:00:00+00:00", "aaaaaaa", "second"),
            self._entry("2026-08-07T09:00:00+00:00", "bbbbbbb", "first"),
            self._entry("2026-08-06T09:00:00+00:00", "ccccccc", "older"),
        ]
        body, commits, dates = build_log_markdown(entries)
        assert commits == 3
        assert dates == 2
        assert body == (
            "# Log\n\n"
            "## 2026-08-07\n\n- **second**\n- **first**\n\n"
            "## 2026-08-06\n\n- **older**\n"
        )

    def test_empty_history(self) -> None:
        from markdown_vault_mcp.okf import build_log_markdown

        body, commits, dates = build_log_markdown([])
        assert body == "# Log\n"
        assert commits == 0 and dates == 0


class TestLogSeededBeforeRevisionsWereDropped:
    """#2502: a log seeded earlier names an abbreviated id on every line.

    OKF 0.3 §9: "Log entries are prose." Nothing reads the id back, so such a
    log stays as it was written.
    """

    OLD = (
        "# Log\n\n"
        "## 2026-08-07\n\n- **second** (aaaaaaa)\n- **first** (bbbbbbb)\n\n"
        "## 2026-08-06\n\n- **older** (ccccccc)\n"
    )

    @pytest.mark.medium
    def test_it_still_conforms(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.okf import audit_bundle

        (tmp_path / "log.md").write_text(self.OLD, encoding="utf-8")
        report = audit_bundle(tmp_path)
        assert report.log_heading_shape.count == 0
        assert report.log_frontmatter.count == 0

    @pytest.mark.small
    def test_a_later_entry_leaves_its_lines_as_written(self) -> None:
        from markdown_vault_mcp.okf import append_okf_log_entry

        out = append_okf_log_entry(self.OLD, date="2026-08-09", summary="new")
        assert out == self.OLD.replace(
            "# Log\n\n", "# Log\n\n## 2026-08-09\n\n- new\n\n", 1
        )


@pytest.mark.small
class TestAppendOkfLogEntry:
    def test_creates_fresh_log_when_absent(self) -> None:
        from markdown_vault_mcp.okf import append_okf_log_entry

        out = append_okf_log_entry(None, date="2026-08-09", summary="**Update**: x")
        assert out == "# Log\n\n## 2026-08-09\n\n- **Update**: x\n"

    def test_blank_text_treated_as_absent(self) -> None:
        from markdown_vault_mcp.okf import append_okf_log_entry

        out = append_okf_log_entry("   \n", date="2026-08-09", summary="y")
        assert out == "# Log\n\n## 2026-08-09\n\n- y\n"

    def test_appends_to_existing_same_day_section(self) -> None:
        from markdown_vault_mcp.okf import append_okf_log_entry

        text = "# Log\n\n## 2026-08-09\n\n- first\n"
        out = append_okf_log_entry(text, date="2026-08-09", summary="second")
        assert out == "# Log\n\n## 2026-08-09\n\n- first\n- second\n"

    def test_same_day_append_skips_trailing_blank_before_next_section(self) -> None:
        from markdown_vault_mcp.okf import append_okf_log_entry

        # The new bullet joins today's section, not the blank gap before the
        # older section below it.
        text = "# Log\n\n## 2026-08-09\n\n- first\n\n## 2026-08-01\n\n- old\n"
        out = append_okf_log_entry(text, date="2026-08-09", summary="second")
        assert out == (
            "# Log\n\n## 2026-08-09\n\n- first\n- second\n\n## 2026-08-01\n\n- old\n"
        )

    def test_inserts_new_day_section_on_top(self) -> None:
        from markdown_vault_mcp.okf import append_okf_log_entry

        text = "# Log\n\n## 2026-08-01\n\n- old\n"
        out = append_okf_log_entry(text, date="2026-08-09", summary="new")
        assert out == ("# Log\n\n## 2026-08-09\n\n- new\n\n## 2026-08-01\n\n- old\n")

    def test_preserves_older_sections_and_prose(self) -> None:
        from markdown_vault_mcp.okf import append_okf_log_entry

        text = (
            "# Log\n\n"
            "## 2026-08-05\n\n"
            "- hand-written note\n"
            "Some prose under the date.\n\n"
            "## 2026-08-01\n\n- older\n"
        )
        out = append_okf_log_entry(text, date="2026-08-09", summary="new")
        # The new section is on top; every prior line survives verbatim.
        assert out.startswith("# Log\n\n## 2026-08-09\n\n- new\n\n## 2026-08-05")
        assert "hand-written note" in out
        assert "Some prose under the date." in out
        assert out.rstrip().endswith("## 2026-08-01\n\n- older")

    def test_header_only_log_gains_a_section(self) -> None:
        from markdown_vault_mcp.okf import append_okf_log_entry

        out = append_okf_log_entry("# Log\n", date="2026-08-09", summary="x")
        assert out == "# Log\n\n## 2026-08-09\n\n- x\n"


@pytest.mark.small
class TestReservedFrontmatterPolicy:
    """The gate the generated reserved files must survive (#1174, #1175).

    ``index.md`` and ``log.md`` are written by the server, but
    ``required_frontmatter`` is set by the operator — so without this policy
    the server generates files its own indexer then skips as
    ``missing_frontmatter``.
    """

    def test_unconfigured_vault_gets_no_frontmatter(self) -> None:
        """No required fields → body-only files, exactly as before the fix.

        Closing the defect must cost a vault that never had it any churn: a
        frontmatter block on every generated file would rewrite (and, on a
        git vault, commit) the reserved files of every existing bundle.
        """
        assert ReservedFrontmatterPolicy().build(None, title="Log") is None

    def test_existing_frontmatter_is_preserved_unconfigured(self) -> None:
        """Preservation does not depend on a required field being configured."""
        policy = ReservedFrontmatterPolicy()
        assert policy.build({"okf_version": "0.2"}, title="Index") == {
            "okf_version": "0.2"
        }

    def test_title_field_is_seeded_with_the_derived_title(self) -> None:
        policy = ReservedFrontmatterPolicy(required_fields=("title",))
        assert policy.build(None, title="Log") == {"title": "Log"}

    def test_other_required_fields_are_seeded_as_null(self) -> None:
        """The gate tests presence, not value, and the server knows no value."""
        policy = ReservedFrontmatterPolicy(required_fields=("title", "type"))
        assert policy.build(None, title="guides") == {"title": "guides", "type": None}

    def test_existing_values_win_over_seeded_ones(self) -> None:
        """A hand-authored title survives regeneration untouched."""
        policy = ReservedFrontmatterPolicy(required_fields=("title",))
        assert policy.build({"title": "Change history"}, title="Log") == {
            "title": "Change history"
        }

    def test_root_declaration_survives_alongside_a_seeded_field(self) -> None:
        policy = ReservedFrontmatterPolicy(required_fields=("title",))
        assert policy.build({"okf_version": "0.2"}, title="Index") == {
            "okf_version": "0.2",
            "title": "Index",
        }

    def test_okf_version_is_never_synthesized(self) -> None:
        """A generated folder index never gains ``okf_version``.

        Only the bundle-root ``index.md`` declares the version (§8.1).
        """
        policy = ReservedFrontmatterPolicy(required_fields=("title",))
        assert "okf_version" not in policy.build(None, title="guides")

    def test_custom_title_field_is_honoured(self) -> None:
        """The seeded key follows the vault's configured ``title_field``."""
        policy = ReservedFrontmatterPolicy(
            title_field="heading", required_fields=("heading",)
        )
        assert policy.build(None, title="Log") == {"heading": "Log"}
