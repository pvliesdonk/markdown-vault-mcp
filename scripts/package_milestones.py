#!/usr/bin/env python3
"""Warn about or close release packages using documented GitHub APIs.

GitHub behavior: docs/design/reference/github-planning-objects.md.
Packages are open milestones named NNN content-name. Packages are an
intended order, not a promise about which cut ships what, so a stable cut
closes every package that is done by then, at any ordinal: all members
closed, at least one completed or merged, none closed after the release
tag's commit. The title stays; the description records the version. A
partly shipped package stays open with its members. The tag-time bound
makes a rerun or a later manual run for the same version idempotent.
Failures are advisory, and a member listing short of the milestone's own
counts never closes a package.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

PACKAGE = re.compile(r"^([0-9]{3}) (\S.*)$")
# Titles the previous helper stamped at a cut; one still open was never finished.
STAMPED = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+ ")
# GitHub's owner/name shape; the value starts every `gh api` path below.
REPO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?/[A-Za-z0-9._-]+")
# Seconds before each re-read of a member listing short of the milestone's counts.
RELISTS = (5, 15, 30)
# What a refused, failed or malformed API answer raises.
FAILURES = (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError)


def api(path: str, *, fields: dict[str, Any] | None = None) -> Any:
    """Read all pages, or PATCH typed JSON and return the server response."""
    if path.startswith("-"):
        # `gh api` would parse it as an option, not an endpoint (#694).
        raise ValueError(f"API path {path!r} must not start with '-'")
    command = ["gh", "api", path]
    if fields is None:
        command += ["--paginate", "--slurp"]
    else:
        command += ["--method", "PATCH", "--input", "-"]
    result = subprocess.run(
        command,
        input=None if fields is None else json.dumps(fields),
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    data = json.loads(result.stdout)
    return [item for page in data for item in page] if fields is None else data


def report(message: str, *, warning: bool = False) -> None:
    """Write safe workflow annotations and a durable job summary."""
    # Tracker titles are data: prevent newlines from becoming workflow commands.
    escaped = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::{'warning' if warning else 'notice'}::{escaped}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as stream:
            stream.write(f"- {message.replace(chr(10), ' ').replace(chr(13), ' ')}\n")


def timestamp(value: str) -> datetime:
    """Parse a GitHub or git timestamp; fromisoformat reads `Z` only from 3.11."""
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def tag_time(version: str) -> datetime:
    """Return the commit time of this release's tag, which bounds what it ships."""
    result = subprocess.run(
        ["git", "log", "-1", "--format=%cI", f"refs/tags/v{version}"],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return timestamp(result.stdout.strip())


def packages(milestones: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return open packages in ordinal order."""
    return sorted(
        (
            m
            for m in milestones
            if m["state"] == "open" and PACKAGE.fullmatch(m["title"])
        ),
        key=lambda m: m["title"],
    )


def members(package: dict[str, Any], repo: str) -> list[dict[str, Any]]:
    """List a package's issues and PRs, refusing a listing short of its counts."""
    path = f"repos/{repo}/issues?milestone={package['number']}&state=all"
    counted = package["open_issues"] + package["closed_issues"]
    # The filtered listing once returned none of a milestone's three open
    # issues while the milestone still counted them
    # (fastmcp-server-template#885). Never decide on, or close over, members the
    # listing missed.
    for delay in (0, *RELISTS):
        if delay:
            time.sleep(delay)
        items: list[dict[str, Any]] = api(f"{path}&per_page=100")
        if len(items) >= counted:
            return items
    raise ValueError(
        f"Listed {len(items)} of {counted} items in {package['title']} "
        f"after {len(RELISTS) + 1} reads; retry the package bookkeeping"
    )


def done_by(package: dict[str, Any], repo: str, cut: datetime | None) -> bool:
    """Whether every member closed by `cut` (None: now) and one of them shipped."""
    if package["open_issues"] or not package["closed_issues"]:
        return False
    items = members(package, repo)
    if any(item["state"] != "closed" for item in items):
        return False
    # Exact bound on purpose: members close through their own merges, which
    # precede the release PR's merge commit the tag points at. Slack would
    # credit work merged just after the tag; a member closed by the release
    # PR itself (kept out of packages by the releasing skill) waits one cut.
    if cut and any(timestamp(item["closed_at"]) > cut for item in items):
        return False
    return any(
        item["pull_request"].get("merged_at")
        if "pull_request" in item
        else item.get("state_reason") == "completed"
        for item in items
    )


def each_package(
    milestones: list[dict[str, Any]], action: Callable[[dict[str, Any]], None]
) -> None:
    """Apply `action` to every open package; raise what failed only at the end."""
    failures = []
    for package in packages(milestones):
        try:
            action(package)
        except FAILURES as exc:
            failures.append(f"{package['title']}: {exc}")
    if failures:
        raise ValueError("; ".join(failures))


def warn(milestones: list[dict[str, Any]], repo: str) -> None:
    """Say which packages a stable cut now would close and which stay open."""
    for milestone in milestones:
        if milestone["state"] == "open" and STAMPED.match(milestone["title"]):
            report(
                f"Milestone {milestone['title']} was stamped by an earlier "
                "release but left open; rename it back to NNN name or close it",
                warning=True,
            )

    def announce(package: dict[str, Any]) -> None:
        if done_by(package, repo, None):
            report(f"Package {package['title']} is done; a stable cut closes it")
        elif package["open_issues"]:
            report(
                f"Package {package['title']}: {package['open_issues']} open "
                "item(s); a stable cut leaves it open"
            )
        elif package["closed_issues"]:
            report(
                f"Package {package['title']}: every item closed, none completed "
                "or merged; no cut closes it, so close it by hand"
            )

    each_package(milestones, announce)


def close(milestones: list[dict[str, Any]], repo: str, version: str) -> None:
    """Close every package done by this release's tag, recording the version."""
    cut = tag_time(version)
    note = f"Released in v{version}."

    def close_done(package: dict[str, Any]) -> None:
        if not done_by(package, repo, cut):
            return
        description = (package.get("description") or "").rstrip()
        fields = {
            "state": "closed",
            "description": f"{description}\n\n{note}" if description else note,
        }
        closed = api(f"repos/{repo}/milestones/{package['number']}", fields=fields)
        if closed["state"] != "closed":
            raise ValueError(f"Closing {package['title']} was not applied; retry")
        report(f"v{version}: closed package {package['title']}")

    each_package(milestones, close_done)


def run(mode: str, repo: str, version: str = "") -> None:
    """Apply the package convention; callers restrict close to stable trunk."""
    if not REPO.fullmatch(repo):
        raise ValueError(f"--repo {repo!r} is not an owner/name repository")
    if mode == "close" and not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Package closure requires a stable X.Y.Z version")
    milestones = api(f"repos/{repo}/milestones?state=all&per_page=100")
    if mode == "warn":
        warn(milestones, repo)
    else:
        close(milestones, repo, version)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("warn", "close"))
    parser.add_argument("--repo", required=True)
    parser.add_argument("--version", default="")
    args = parser.parse_args()
    try:
        run(args.mode, args.repo, args.version)
    except FAILURES as exc:
        report(f"Package bookkeeping incomplete: {exc}", warning=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
