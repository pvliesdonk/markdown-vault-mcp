"""References under ``docs/design/reference/`` honour their contract (template-owned).

A reference records how something outside this repository behaves so an agent
reads it instead of re-deriving it from memory; the ``researching-references``
skill says how one is written.  ``scripts/check_references.py`` is the
mechanical half of that contract, and this test runs it: every reference has
the required frontmatter, every ``[source: id]`` names a declared source, and
every ``[pins: tests/x.py::test_y]`` names a test that exists, and the
directory is an OKF v0.3 bundle (root ``index.md`` with ``okf_version``).  A
passed ``stale_after`` date is a warning, not a failure — staleness means
re-research, and the build must not turn red on a day nobody changed
anything.  A project with no ``docs/design/reference/`` directory passes
trivially.
"""

from __future__ import annotations

import datetime as dt
import json
import warnings
from pathlib import Path

import pytest
from scripts.check_references import (
    DEFAULT_ROOT,
    OKF_VERSION,
    Reference,
    _check_actor_entry,
    bundle_findings,
    discover,
    expiry,
    findings,
    load,
    main,
    parse_reference,
)

from markdown_vault_core.okf import audit_bundle, derive_trust_tier
from markdown_vault_core.scanner import parse_frontmatter

REPO_ROOT = Path(__file__).resolve().parents[1]
ROOT = REPO_ROOT / DEFAULT_ROOT


@pytest.mark.medium
def test_references_are_dated_sourced_and_pinned() -> None:
    problems: list[str] = bundle_findings(ROOT)
    for path in discover(ROOT):
        ref, problem = load(path)
        if ref is None:
            problems.append(problem or f"{path}: unreadable")
            continue
        problems += findings(ref, repo_root=REPO_ROOT, root=ROOT)
    assert not problems, "\n".join(problems)


# A run fails on any warning. An expired page is only reported: the date passes
# on a day nobody changed anything (#3171).
_REPORTED = pytest.mark.filterwarnings("default:.* is stale since:UserWarning")


def _report_expired(references: list[Reference], today: dt.date) -> None:
    for ref in references:
        reason = expiry(ref, today)
        if reason:
            warnings.warn(
                f"{ref.path.relative_to(REPO_ROOT)} is {reason} — re-research it "
                "with the researching-references skill rather than trusting it",
                stacklevel=1,
            )


@pytest.mark.medium
@_REPORTED
def test_expired_references_are_surfaced_as_warnings() -> None:
    loaded = [ref for ref, _ in map(load, discover(ROOT)) if ref is not None]
    # UTC, matching how the checker reads ``stale_after`` (see its ``main``).
    _report_expired(loaded, dt.datetime.now(dt.UTC).date())


@pytest.mark.small
@_REPORTED
def test_an_expired_reference_is_reported_without_failing_the_run() -> None:
    meta: dict[str, object] = {"stale_after": "2026-11-21"}
    reference = Reference(path=ROOT / "x.md", meta=meta, body="")

    # Where a warning is an error, the call raises instead of being recorded.
    with warnings.catch_warnings(record=True) as reported:
        _report_expired([reference], dt.date(2026, 11, 20))
        assert reported == []
        _report_expired([reference], dt.date(2026, 11, 21))

    (entry,) = reported
    expired = "docs/design/reference/x.md is stale since 2026-11-21"
    assert expired in str(entry.message)


@pytest.mark.small
def test_a_deprecated_reference_does_not_expire() -> None:
    meta = {"stale_after": "2026-11-21", "status": "deprecated"}
    reference = Reference(path=Path("x.md"), meta=meta, body="")

    assert expiry(reference, dt.date(2027, 1, 1)) is None


@pytest.mark.small
@pytest.mark.parametrize(
    ("at", "valid"),
    [
        (dt.date(2026, 9, 12), True),
        ("2026-09-12", True),
        ("2026-09-12T10:00:00+02:00", True),
        (dt.datetime(2026, 9, 12, 10, tzinfo=dt.UTC), True),
        # OKF 0.3 §13.2: "A date-time without an offset stays invalid."
        ("2026-09-12T10:00:00", False),
        (dt.datetime(2026, 9, 12, 10), False),
        ("12 September 2026", False),
    ],
)
def test_checker_reads_at_as_an_okf_timestamp(at: object, valid: bool) -> None:
    problems = _check_actor_entry("verified[0]", {"by": "human:a", "at": at})
    assert (not problems) is valid, problems


@pytest.mark.medium
def test_server_reads_every_reference_page_as_recorded() -> None:
    # The checker and the server agree on a valid record (#2400): a page the
    # checker passes reads as recorded, not malformed, through the server.
    if not ROOT.is_dir():
        pytest.skip("no reference bundle")
    report = audit_bundle(ROOT)
    assert report.malformed_generated.count == 0, report.malformed_generated
    assert report.malformed_review.count == 0, report.malformed_review
    assert report.malformed_freshness.count == 0, report.malformed_freshness


@pytest.mark.small
@pytest.mark.parametrize(
    "by", ["team:docs", "svc:bot", "human:a b", "process:x\ty", "agent/1.0"]
)
def test_checker_accepts_any_okf_actor(by: str) -> None:
    # OKF 0.3 §7: "Consumers MUST accept other schemes" (#2430).
    assert _check_actor_entry("verified[0]", {"by": by, "at": "2026-11-21"}) == []


@pytest.mark.small
def test_checker_rejects_a_string_with_neither_actor_form() -> None:
    assert _check_actor_entry("verified[0]", {"by": "Jane Doe", "at": "2026-11-21"})


@pytest.mark.small
@pytest.mark.parametrize(
    ("generated_at", "verified_at", "tier"),
    [
        ("2026-11-21T10:00:00Z", "2026-11-21T11:00:00Z", "human-reviewed"),
        ("2026-11-21T10:00:00Z", "2026-11-21T10:00:00Z", "human-reviewed"),
        ("2026-11-21T10:00:00Z", "2026-11-21T09:00:00Z", "unverified"),
        (None, "2026-11-21T09:00:00Z", "human-reviewed"),
    ],
)
def test_checker_counts_only_current_reviews(
    generated_at: str | None, verified_at: str, tier: str
) -> None:
    # OKF 0.3 §5.3: "Consumers MUST calculate the trust tier only from
    # current events" (#2430).
    meta: dict[str, object] = {"verified": [{"by": "human:a", "at": verified_at}]}
    if generated_at is not None:
        meta["generated"] = {"by": "process:x", "at": generated_at}
    assert Reference(path=Path("x.md"), meta=meta, body="").trust_tier == tier


@pytest.mark.medium
def test_checker_and_server_agree_on_every_page_trust_tier() -> None:
    # One rule set: the bundle's own checker reads trust as the server does.
    if not ROOT.is_dir():
        pytest.skip("no reference bundle")
    for path in discover(ROOT):
        ref, problem = load(path)
        assert ref is not None, problem
        text = path.read_text(encoding="utf-8")
        server = derive_trust_tier(dict(parse_frontmatter(text).metadata))
        assert ref.trust_tier == server, path


SOURCE = {"id": "spec", "resource": "https://example.org", "accessed": "2026-11-21"}
META: dict[str, object] = {
    "type": "Reference",
    "title": "A format",
    "description": "How it behaves.",
    "subject_version": "1.0",
    "valid_for": "1.x",
    "generated": {"by": "agent/1.0", "at": "2026-11-21"},
    "stale_after": "2027-05-21",
    "sources": [SOURCE],
}
CLAIM = "It does this. [source: spec]\n"


def _problems(body: str = CLAIM, root: Path = ROOT, **changed: object) -> list[str]:
    """The checker's findings on a sound page with *changed* frontmatter."""
    reference = Reference(path=Path("x.md"), meta=META | changed, body=body)
    return findings(reference, repo_root=REPO_ROOT, root=root)


@pytest.mark.small
def test_a_sound_page_has_no_problem() -> None:
    assert _problems() == []


@pytest.mark.small
@pytest.mark.parametrize(
    ("changed", "problem"),
    [
        ({"title": None}, "missing frontmatter key `title`"),
        ({"title": " "}, "`title` must not be empty"),
        ({"type": "Note"}, "`type` must be 'Reference'"),
        ({"stale_after": "next year"}, "`stale_after` must be"),
        ({"generated": "me"}, "`generated` must be a mapping"),
        ({"verified": "yes"}, "`verified` must be a list"),
        ({"verified": {"by": "human:a"}}, "`verified[0].at` must be"),
        ({"status": "old"}, "`status` must be one of"),
        ({"status": "deprecated"}, "requires `superseded_by"),
        ({"sources": [SOURCE, "spec"]}, "sources[1] must be a mapping"),
        ({"sources": [SOURCE, SOURCE]}, "sources[1] duplicates id 'spec'"),
        ({"sources": [SOURCE, SOURCE | {"id": ""}]}, "sources[1] has no `id`"),
        ({"sources": [SOURCE | {"resource": ""}]}, "(spec) has no `resource`"),
        ({"sources": [SOURCE | {"accessed": "May"}]}, "a calendar `accessed` date"),
    ],
)
def test_a_problem_in_the_frontmatter(changed: dict[str, object], problem: str) -> None:
    (found,) = _problems(**changed)
    assert problem in found


@pytest.mark.small
def test_a_page_without_sources_is_refused() -> None:
    assert _problems("Seen. [observed: ran it]", sources=[]) == [
        "x.md: `sources` must be a non-empty list"
    ]


@pytest.mark.small
@pytest.mark.parametrize(
    ("body", "problem"),
    [
        ("No marker.", "this is memory, not a reference"),
        ("<!-- [source: spec] -->", "this is memory, not a reference"),
        (CLAIM + "[source]", "`[source]` marker without a source id"),
        (CLAIM + "[source: other]", "`[source: other]` names no declared source"),
        (CLAIM + "[observed]", "`[observed]` marker without its evidence"),
        (CLAIM + "[pins]", "`[pins]` marker without a test id"),
        (CLAIM + "[pins: tests/x.py]", "is not of the form"),
        (CLAIM + "[pins: tests/../scripts/x.py::test_y]", "resolves outside tests/"),
        (CLAIM + "[pins: tests/absent.py::test_y]", "which does not exist"),
        (CLAIM + "[pins: tests/conftest.py::test_y]", "which is not defined in"),
        (
            CLAIM + "[pins: tests/test_package_imports.py::TestAbsent::test_y]",
            "which is not defined in",
        ),
    ],
)
def test_a_problem_in_a_claim(body: str, problem: str) -> None:
    (found,) = _problems(body)
    assert problem in found


@pytest.mark.small
def test_a_claim_may_name_the_tests_that_hold_it() -> None:
    module = "tests/test_reference_docs.py::test_a_sound_page_has_no_problem"
    method = "tests/test_package_imports.py::TestMinimalRoot::test_version_is_a_string"

    assert _problems(f"{CLAIM}[pins: {module}, {method}]") == []


@pytest.mark.medium  # looks the successor up on disk
def test_the_successor_of_a_page(tmp_path: Path) -> None:
    root = tmp_path / "reference"
    root.mkdir()
    (root / "new.md").touch()
    (tmp_path / "outside.md").touch()

    def problems(status: str, target: str) -> str:
        return "".join(_problems(root=root, status=status, superseded_by=target))

    assert problems("deprecated", "new.md") == ""
    assert "only meaningful with" in problems("stable", "new.md")
    assert "which does not exist" in problems("deprecated", "absent.md")
    assert "which is outside" in problems("deprecated", "../outside.md")


@pytest.mark.small
@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("# No frontmatter\n", "no YAML frontmatter block"),
        ("---\na: [\n---\n", "not valid YAML"),
        ("---\n- a\n---\n", "must be a YAML mapping"),
    ],
)
def test_a_page_the_checker_cannot_read(text: str, problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        parse_reference(Path("x.md"), text)


INDEX = f'---\nokf_version: "{OKF_VERSION}"\n---\n'


@pytest.mark.medium
@pytest.mark.parametrize(
    ("index", "log", "problem"),
    [
        (INDEX, "## 2026-11-21\n", ""),
        (None, None, "index.md: missing"),
        ("# Index\n", None, "missing or not valid YAML"),
        ("---\na: [\n---\n", None, "missing or not valid YAML"),
        ("---\nokf_version: '0.2'\n---\n", None, "must declare `okf_version"),
        (INDEX, "## Yesterday\n", "`## Yesterday` is not a"),
    ],
    ids=["sound", "no-index", "no-frontmatter", "bad-yaml", "old-version", "log"],
)
def test_the_bundle_files_beside_the_pages(
    tmp_path: Path, index: str | None, log: str | None, problem: str
) -> None:
    for name, text in {"x.md": "", "index.md": index, "log.md": log}.items():
        if text is not None:
            (tmp_path / name).write_text(text, encoding="utf-8")

    found = bundle_findings(tmp_path)

    assert len(found) == bool(problem)
    assert problem in "".join(found)


@pytest.mark.medium
def test_only_the_strict_command_fails_on_an_expired_page(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "index.md").write_text(INDEX, encoding="utf-8")
    page = f"---\n{json.dumps(META | {'stale_after': '2026-01-01'})}\n---\n{CLAIM}"
    (tmp_path / "x.md").write_text(page, encoding="utf-8")
    command = ["--root", str(tmp_path), "--repo-root", str(REPO_ROOT)]

    assert main(command) == 0
    assert "RE-RESEARCH: stale since 2026-01-01" in capsys.readouterr().out
    assert main([*command, "--strict"]) == 1
    assert "x.md: stale since 2026-01-01" in capsys.readouterr().err
