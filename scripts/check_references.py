#!/usr/bin/env python3
"""Every reference under ``docs/design/reference/`` is an OKF concept: dated, sourced, pinned.

A reference records how something outside the repository behaves (a markdown
dialect, git, a file format, a vendor API) so an agent reads it instead of
re-deriving it from parametric memory.  The ``researching-references`` skill
describes how one is written; the directory is an Open Knowledge Format
(OKF v0.3) bundle, and this script enforces the part of that contract which
can be checked mechanically:

* the YAML frontmatter carries every key in ``REQUIRED_KEYS``; ``type`` is
  ``Reference``; ``generated`` is ``{by, at}`` with an actor and an OKF 0.3
  §5 timestamp; ``stale_after`` is one too.  A timestamp is an ISO 8601
  datetime with an explicit offset or a calendar date (``YYYY-MM-DD``, "the
  start of that day in UTC"); a datetime without an offset is invalid;
  ``status``, when present, is one of OKF's ``draft`` / ``stable`` /
  ``deprecated``; ``verified`` is a list of ``{by, at}`` entries, or one such
  mapping, which OKF says to read as a one-element list; a ``superseded_by``
  names a file under the reference root;
* ``sources`` is a non-empty list, each entry with an ``id``, a ``resource``
  and an ``accessed`` calendar date;
* every ``[source: id]`` marker in the body names a declared source, and every
  ``[pins: tests/x.py::test_y]`` marker names a pytest node that exists;
* the bundle root carries an ``index.md`` declaring ``okf_version``, and a
  ``log.md``, if present, uses ``## YYYY-MM-DD`` headings.

A passed ``stale_after`` is *reported*, not failed, unless ``--strict`` is
given: staleness is a reason to re-research, and a build must not turn red on
a day nobody changed anything.  The comparison is at day granularity in UTC:
a page is stale from the UTC calendar day its ``stale_after`` instant falls
in, so a check that runs once a day never reports it a day late.  ``tests/test_reference_docs.py`` runs the
non-strict form in CI and surfaces staleness as a warning.

Exit status 1 with one line per finding; 0 when clean.  ``README.md``,
``index.md`` and ``log.md`` under the reference root are OKF's reserved and
navigation files, not references, and are skipped by the per-page checks.
"""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

DEFAULT_ROOT = Path("docs/design/reference")
SKIPPED_NAMES = frozenset({"README.md", "index.md", "log.md"})
REFERENCE_TYPE = "Reference"
OKF_VERSION = "0.3"
REQUIRED_KEYS: tuple[str, ...] = (
    "type",
    "title",
    "description",
    "subject_version",
    "valid_for",
    "generated",
    "stale_after",
    "sources",
)
STATUSES = frozenset({"draft", "stable", "deprecated"})
MARKER_KINDS = ("source", "observed", "unverified", "pins")

_FRONTMATTER_RE = re.compile(r"\A---\n(?P<yaml>.*?)\n---\n(?P<body>.*)\Z", re.DOTALL)
_MARKER_RE = re.compile(
    r"\[(?P<kind>source|observed|unverified|pins)(?::(?P<arg>[^\]]*))?\]"
)
# A pin names a pytest node: a file under tests/, optional Test* classes, and a
# test_* function.  Anything else (a helper, production code) would let CI
# certify a claim that no test covers.
_PIN_RE = re.compile(
    r"^(?P<file>tests/[^:\s]+\.py)::(?P<name>(?:Test[A-Za-z0-9_]*::)*test[A-Za-z0-9_]*)$"
)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
# OKF 0.3 §7: an actor is `<scheme>:<id>` with an opaque id, or
# `<producer>/<version>`; it defines no grammar for either part, so any
# string with a `:` or `/` is one (#2430, as the server reads it since #2407).
_ACTOR_SEPARATORS = (":", "/")


def _is_actor(by: str) -> bool:
    """Whether *by* has either OKF actor form."""
    return any(separator in by for separator in _ACTOR_SEPARATORS)


# The date is stripped where it is read: a trailing `\s*` after a lazy capture
# backtracks quadratically on a long run of spaces.
_LOG_HEADING_RE = re.compile(r"^## (?P<date>.*)$", re.MULTILINE)


@dataclass(frozen=True)
class Reference:
    """One parsed reference page."""

    path: Path
    meta: dict[str, Any]
    body: str

    @property
    def markers(self) -> tuple[tuple[str, str], ...]:
        """``(kind, argument)`` for every marker in the body, in order.

        HTML comments are skipped first: the page template carries
        marker-shaped examples inside ``<!-- ... -->`` guidance, and those are
        instructions to the writer, not claims.
        """
        visible = _HTML_COMMENT_RE.sub("", self.body)
        return tuple(
            (m.group("kind"), (m.group("arg") or "").strip())
            for m in _MARKER_RE.finditer(visible)
        )

    def count(self, kind: str) -> int:
        """Number of markers of ``kind`` in the body."""
        return sum(1 for k, _ in self.markers if k == kind)

    @property
    def status(self) -> str:
        """OKF lifecycle status; absent means ``stable``."""
        return str(self.meta.get("status") or "stable")

    @property
    def trust_tier(self) -> str:
        """OKF 0.3 §5.3 trust tier: unverified, machine-confirmed, human-reviewed.

        Only current events count: an ``at`` equal to or later than
        ``generated.at``, or any event when ``generated`` is absent. When
        ``generated`` is present without a usable ``at``, no event is current,
        as the server reads it (#2409, #2430).
        """
        entries = [
            e
            for e in _verified_entries(self.meta)
            if _is_actor(str(e.get("by") or "")) and _is_current(self.meta, e)
        ]
        if any(str(e["by"]).startswith("human:") for e in entries):
            return "human-reviewed"
        return "machine-confirmed" if entries else "unverified"


def _is_current(meta: dict[str, Any], entry: dict[str, Any]) -> bool:
    """Whether a ``verified`` event is current under OKF 0.3 §5.3."""
    generated = meta.get("generated")
    if generated is None or generated in ("", []):
        return True
    since = _as_instant(generated.get("at")) if isinstance(generated, dict) else None
    at = _as_instant(entry.get("at"))
    return since is not None and at is not None and at >= since


def parse_reference(path: Path, text: str) -> Reference:
    """Split ``text`` into frontmatter and body.

    Raises:
        ValueError: when the file has no frontmatter block or it is not a
            YAML mapping.
    """
    m = _FRONTMATTER_RE.match(text)
    if not m:
        raise ValueError("no YAML frontmatter block (--- ... ---) at the top")
    try:
        meta = yaml.safe_load(m.group("yaml"))
    except yaml.YAMLError as exc:  # pragma: no cover - message shape is PyYAML's
        raise ValueError(f"frontmatter is not valid YAML: {exc}") from exc
    if not isinstance(meta, dict):
        raise ValueError("frontmatter must be a YAML mapping")
    return Reference(path=path, meta=meta, body=m.group("body"))


# The contract spells dates ``YYYY-MM-DD``. ``date.fromisoformat`` also accepts
# the basic (``20270306``) and week (``2027-W10-6``) ISO spellings from Python
# 3.11 on, which a date-only consumer may not, so the text is checked first.
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# RFC 3339 §5.6 ``date-time``, the only other form OKF 0.3 §5 admits
# (#2428); ``markdown_vault_core.okf`` reads the same grammar, and
# ``tests/test_okf_rfc3339.py`` holds the two to it
# (``docs/design/reference/rfc3339-timestamps.md``).
_DATE_TIME_RE = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2}):(\d{2})"
    r"(?:\.(\d+))?(?:([Zz])|([+-])(\d{2}):(\d{2}))"
)


def _as_day(value: object) -> dt.date | None:
    """A calendar date only (``YYYY-MM-DD``); a datetime is rejected."""
    if isinstance(value, dt.datetime):
        return None
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str) and _DAY_RE.match(value):
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _date_time_from_text(text: str) -> dt.datetime | None:
    """An RFC 3339 ``date-time`` string as an aware instant, else ``None``.

    A ``time-second`` of 60 (a leap second) names the next second; fraction
    digits past microseconds are dropped.
    """
    match = _DATE_TIME_RE.fullmatch(text)
    if match is None:
        return None
    year, month, day, hour, minute, second = (int(g) for g in match.groups()[:6])
    fraction, zulu, sign, off_hour, off_minute = match.groups()[6:]
    if second > 60 or int(off_hour or 0) > 23 or int(off_minute or 0) > 59:
        return None
    micro = int((fraction or "0")[:6].ljust(6, "0"))
    offset = dt.timedelta(hours=int(off_hour or 0), minutes=int(off_minute or 0))
    zone = dt.UTC if zulu else dt.timezone(offset if sign == "+" else -offset)
    try:
        base = dt.datetime(year, month, day, hour, minute, min(second, 59), micro, zone)
    except ValueError:
        return None
    return base + dt.timedelta(seconds=1) if second == 60 else base


def _instant_from_text(text: str) -> dt.datetime | None:
    """The string half of :func:`_as_instant`: ``YYYY-MM-DD`` or a ``date-time``."""
    if _DAY_RE.match(text):
        try:
            day = dt.date.fromisoformat(text)
        except ValueError:
            return None
        return dt.datetime.combine(day, dt.time.min, tzinfo=dt.UTC)
    return _date_time_from_text(text)


def _as_instant(value: object) -> dt.datetime | None:
    """An OKF 0.3 §5 timestamp as an aware instant, or ``None`` when it is not one.

    Accepts a calendar date (midnight UTC) or a datetime with an explicit
    offset: YAML's own datetime, or a string in the RFC 3339 ``date-time``
    form (#2428). A
    datetime without an offset is rejected: OKF 0.3 says it "stays invalid"
    (§13.2). Used for ``stale_after``, ``generated.at`` and ``verified[].at``.
    """
    if isinstance(value, dt.datetime):
        return value if value.tzinfo is not None else None
    if isinstance(value, dt.date):
        return dt.datetime.combine(value, dt.time.min, tzinfo=dt.UTC)
    return _instant_from_text(value) if isinstance(value, str) else None


def _verified_list(meta: dict[str, Any]) -> list[Any] | None:
    """``verified`` as a list; a bare mapping is a one-element list (OKF §5.2)."""
    value = meta.get("verified")
    if value is None:
        return None
    if isinstance(value, dict):
        return [value]
    return value if isinstance(value, list) else None


def _verified_entries(meta: dict[str, Any]) -> list[dict[str, Any]]:
    value = _verified_list(meta)
    if value is None:
        return []
    return [e for e in value if isinstance(e, dict)]


def _check_keys(ref: Reference) -> list[str]:
    # A key written as `sources:` with nothing after it parses to None, which
    # is as absent as a missing key; report it the same way.
    problems = [
        f"missing frontmatter key `{k}`"
        for k in REQUIRED_KEYS
        if ref.meta.get(k) is None
    ]
    if ref.meta.get("type") is not None and ref.meta["type"] != REFERENCE_TYPE:
        problems.append(f"`type` must be {REFERENCE_TYPE!r}, got {ref.meta['type']!r}")
    if "stale_after" in ref.meta and _as_instant(ref.meta["stale_after"]) is None:
        problems.append(
            "`stale_after` must be an ISO 8601 datetime with an explicit offset "
            "(YYYY-MM-DDTHH:MM:SS+HH:MM) or a calendar date (YYYY-MM-DD), "
            f"got {ref.meta['stale_after']!r}"
        )
    for key in ("title", "description", "subject_version", "valid_for"):
        if key in ref.meta and not str(ref.meta[key]).strip():
            problems.append(f"`{key}` must not be empty")
    return problems


def _check_actor_entry(label: str, entry: object) -> list[str]:
    """``{by, at}`` shape shared by ``generated`` and each ``verified`` entry."""
    if not isinstance(entry, dict):
        return [f"`{label}` must be a mapping with `by` and `at`"]
    problems: list[str] = []
    by = str(entry.get("by") or "")
    if not _is_actor(by):
        problems.append(
            f"`{label}.by` must follow the OKF actor convention "
            f"(<scheme>:<id> or <producer>/<version>), got {by!r}"
        )
    if _as_instant(entry.get("at")) is None:
        problems.append(
            f"`{label}.at` must be an ISO 8601 datetime with an explicit offset "
            f"or a calendar date (YYYY-MM-DD), got {entry.get('at')!r}"
        )
    return problems


def _check_trust(ref: Reference) -> list[str]:
    problems: list[str] = []
    if ref.meta.get("generated") is not None:
        problems += _check_actor_entry("generated", ref.meta["generated"])
    if ref.meta.get("verified") is None:
        return problems
    value = _verified_list(ref.meta)
    if value is None:
        return [
            *problems,
            "`verified` must be a list of `{by, at}` mappings, or one such mapping",
        ]
    for i, entry in enumerate(value):
        problems += _check_actor_entry(f"verified[{i}]", entry)
    return problems


def _check_status(ref: Reference, root: Path) -> list[str]:
    status = ref.meta.get("status")
    if status is not None and status not in STATUSES:
        return [f"`status` must be one of {sorted(STATUSES)}, got {status!r}"]
    target = ref.meta.get("superseded_by")
    if target is None:
        if status == "deprecated":
            return [
                "`status: deprecated` requires `superseded_by: <file under the reference root>`; "
                "a deprecated page with no successor is re-researched, not retired"
            ]
        return []
    return _check_successor(str(target), status, root)


def _check_successor(target: str, status: object, root: Path) -> list[str]:
    resolved = (root / target).resolve()
    if not resolved.is_relative_to(root.resolve()):
        return [f"`superseded_by` names {target!r}, which is outside {root}"]
    if not resolved.is_file():
        return [f"`superseded_by` names {target!r}, which does not exist under {root}"]
    if status != "deprecated":
        return ["`superseded_by` is only meaningful with `status: deprecated`"]
    return []


def _check_sources(ref: Reference) -> tuple[list[str], set[str]]:
    sources = ref.meta.get("sources")
    if not isinstance(sources, list) or not sources:
        return ["`sources` must be a non-empty list"], set()
    problems: list[str] = []
    ids: set[str] = set()
    for i, entry in enumerate(sources):
        if not isinstance(entry, dict):
            problems.append(
                f"sources[{i}] must be a mapping with id, resource, accessed (title recommended)"
            )
            continue
        sid = str(entry.get("id") or "").strip()
        if not sid:
            problems.append(f"sources[{i}] has no `id`")
        elif sid in ids:
            problems.append(f"sources[{i}] duplicates id {sid!r}")
        else:
            ids.add(sid)
        if not str(entry.get("resource") or "").strip():
            problems.append(
                f"sources[{i}] ({sid or '?'}) has no `resource` (OKF's URI field)"
            )
        if _as_day(entry.get("accessed")) is None:
            problems.append(
                f"sources[{i}] ({sid or '?'}) needs a calendar `accessed` date (YYYY-MM-DD)"
            )
    return problems, ids


def _check_markers(ref: Reference, source_ids: set[str], repo_root: Path) -> list[str]:
    problems: list[str] = []
    for kind, arg in ref.markers:
        if kind == "source":
            if not arg:
                problems.append("`[source]` marker without a source id")
            elif arg not in source_ids:
                problems.append(f"`[source: {arg}]` names no declared source")
        elif kind == "observed" and not arg:
            problems.append(
                "`[observed]` marker without its evidence: say what was run or which fixture"
            )
        elif kind == "pins":
            problems.extend(
                _check_pin(pin.strip(), repo_root)
                for pin in arg.split(",")
                if pin.strip()
            )
            if not arg.strip():
                problems.append("`[pins]` marker without a test id")
    if ref.count("source") == 0 and ref.count("observed") == 0:
        problems.append(
            "no `[source: id]` or `[observed: how]` claim at all — this is memory, not a reference"
        )
    return [p for p in problems if p]


def _check_pin(pin: str, repo_root: Path) -> str:
    m = _PIN_RE.match(pin)
    if not m:
        return (
            f"`[pins: {pin}]` is not of the form tests/file.py::test_name "
            "(optionally tests/file.py::TestClass::test_name)"
        )
    test_file = repo_root / m.group("file")
    if not test_file.resolve().is_relative_to((repo_root / "tests").resolve()):
        return f"`[pins: {pin}]` names a path that resolves outside tests/"
    if not test_file.is_file():
        return f"`[pins: {pin}]` names {m.group('file')}, which does not exist"
    qualname = m.group("name")
    if not _defined(test_file.read_text(encoding="utf-8"), qualname.split("::")):
        return f"`[pins: {pin}]` names {qualname!r}, which is not defined in {m.group('file')}"
    return ""


def _defined(source: str, parts: list[str]) -> bool:
    """Whether ``Class::...::function`` exists in ``source`` with that nesting."""
    try:
        body: list[ast.stmt] = ast.parse(source).body
    except SyntaxError:
        return False
    for part in parts[:-1]:
        classes = [n for n in body if isinstance(n, ast.ClassDef) and n.name == part]
        if not classes:
            return False
        body = classes[0].body
    return any(
        isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) and n.name == parts[-1]
        for n in body
    )


def findings(ref: Reference, *, repo_root: Path, root: Path) -> list[str]:
    """Contract violations for one reference, each prefixed with its path."""
    problems = _check_keys(ref)
    problems += _check_trust(ref)
    problems += _check_status(ref, root)
    source_problems, ids = _check_sources(ref)
    problems += source_problems
    problems += _check_markers(ref, ids, repo_root)
    return [f"{ref.path}: {p}" for p in problems]


def _declared_okf_version(index: Path) -> object | None:
    """The root ``index.md``'s ``okf_version``; ``None`` when unreadable."""
    m = _FRONTMATTER_RE.match(index.read_text(encoding="utf-8"))
    if not m:
        return None
    try:
        meta = yaml.safe_load(m.group("yaml"))
    except yaml.YAMLError:
        return None
    return meta.get("okf_version", "") if isinstance(meta, dict) else None


def bundle_findings(root: Path) -> list[str]:
    """OKF bundle-level violations: the root ``index.md`` marker and ``log.md`` headings."""
    if not discover(root):
        return []
    problems: list[str] = []
    index = root / "index.md"
    if not index.is_file():
        problems.append(
            f"{index}: missing; an OKF bundle root declares `okf_version` there"
        )
    else:
        declared = _declared_okf_version(index)
        if declared is None:
            problems.append(f"{index}: frontmatter is missing or not valid YAML")
        elif str(declared) != OKF_VERSION:
            problems.append(
                f'{index}: must declare `okf_version: "{OKF_VERSION}"` in its frontmatter'
            )
    log = root / "log.md"
    if log.is_file():
        for hm in _LOG_HEADING_RE.finditer(log.read_text(encoding="utf-8")):
            date = hm.group("date").strip()
            if _as_day(date) is None:
                problems.append(
                    f"{log}: heading `## {date}` is not a `## YYYY-MM-DD` date"
                )
    return problems


def expiry(ref: Reference, today: dt.date) -> str | None:
    """Why the reference should be re-researched, or ``None`` if it is current."""
    if ref.status == "deprecated":
        return None
    stale_after = _as_instant(ref.meta.get("stale_after"))
    if stale_after is None:
        return None
    # Day granularity, in UTC: stale from the calendar day the instant falls
    # in. ``now >= stale_after`` is the spec's rule; a check that runs once a
    # day cannot do better than the day, and this errs towards early rather
    # than a day late.
    stale_day = stale_after.astimezone(dt.UTC).date()
    if today >= stale_day:
        # A bare date reports as the date; an instant reports in canonical
        # ISO form (a YAML-parsed ``Z`` comes back as ``+00:00``).
        raw = ref.meta.get("stale_after")
        spelt = stale_day.isoformat() if _as_day(raw) else stale_after.isoformat()
        return f"stale since {spelt} (`stale_after`)"
    return None


def discover(root: Path) -> list[Path]:
    """Reference pages under ``root`` (absent root → empty), reserved files skipped."""
    if not root.is_dir():
        return []
    return sorted(p for p in root.glob("*.md") if p.name not in SKIPPED_NAMES)


def load(path: Path) -> tuple[Reference | None, str | None]:
    """Parse ``path``; the second item is the finding when parsing fails."""
    try:
        return parse_reference(path, path.read_text(encoding="utf-8")), None
    except ValueError as exc:
        return None, f"{path}: {exc}"


def summary_line(ref: Reference, today: dt.date) -> str:
    """One report line: status, trust, dates, marker counts, expiry reason."""
    meta = ref.meta
    generated: dict[str, Any] = (
        meta["generated"] if isinstance(meta.get("generated"), dict) else {}
    )
    counts = ", ".join(f"{ref.count(k)} {k}" for k in MARKER_KINDS)
    line = (
        f"{ref.path}: status={ref.status} trust={ref.trust_tier} "
        f"subject_version={meta.get('subject_version')} valid_for={meta.get('valid_for')!s} "
        f"generated={generated.get('at')} stale_after={meta.get('stale_after')} [{counts}]"
    )
    reason = expiry(ref, today)
    return f"{line}  <- RE-RESEARCH: {reason}" if reason else line


def main(argv: list[str] | None = None) -> int:
    """CLI entry point.  See the module docstring for the contract."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_ROOT,
        help="reference directory (default: docs/design/reference)",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path.cwd(),
        help="repository root that `[pins: ...]` paths are relative to",
    )
    parser.add_argument(
        "--strict", action="store_true", help="also fail on a passed stale_after date"
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="print findings only, no per-reference summary",
    )
    args = parser.parse_args(argv)
    # The UTC calendar day, to match how ``expiry`` reads ``stale_after``;
    # the local date lags it on a machine behind UTC and would report a
    # page stale a day late.
    today = dt.datetime.now(dt.UTC).date()

    problems: list[str] = bundle_findings(args.root)
    for path in discover(args.root):
        ref, problem = load(path)
        if ref is None:
            problems.append(problem or f"{path}: unreadable")
            continue
        problems += findings(ref, repo_root=args.repo_root, root=args.root)
        reason = expiry(ref, today)
        if args.strict and reason:
            problems.append(f"{path}: {reason}")
        if not args.quiet:
            print(summary_line(ref, today))
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
