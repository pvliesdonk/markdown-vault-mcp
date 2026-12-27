"""The weekly check that live repository protection matches its files (#2935).

``scripts/check_protection.py`` compares the rulesets and the merge settings
GitHub returns with ``.github/rulesets/*.json`` and
``.github/repository-settings.json``; ``protection-check.yml`` fetches the
live state for it and only reads.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from scripts.check_protection import Json, differences, evaluate, main

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "protection-check.yml"
# The flags that make `gh api` send something other than a plain GET.
WRITE_FLAGS = ("-X", "--method", "-f", "-F", "--field", "--raw-field", "--input")

SETTINGS: Json = {"allow_squash_merge": True, "allow_merge_commit": False}

RULESET: Json = {
    "name": "protect-main",
    "enforcement": "active",
    "rules": [
        {"type": "deletion"},
        {
            "type": "required_status_checks",
            "parameters": {"required_status_checks": [{"context": "CI Success"}]},
        },
    ],
}

# As GitHub returns it: the same rules in another order, with fields of its own.
LIVE_RULESET: Json = {
    "id": 7,
    "name": "protect-main",
    "enforcement": "active",
    "_links": {"self": {"href": "https://api.github.com/repos/o/r/rulesets/7"}},
    "rules": [
        {
            "type": "required_status_checks",
            "parameters": {
                "required_status_checks": [
                    {"context": "CI Success", "integration_id": None}
                ]
            },
        },
        {"type": "deletion"},
    ],
}

NO_MATCH_FOR_THE_CHECK_RULE = (
    'ruleset protect-main.rules: no live item matches {"type": "required_status_checks", '
    '"parameters": {"required_status_checks": [{"context": "CI Success"}]}}'
)

LIVE_SETTINGS: Json = {
    "name": "r",
    "allow_squash_merge": True,
    "allow_merge_commit": False,
}


@pytest.mark.small
def test_live_state_with_extra_fields_and_another_order_matches() -> None:
    assert evaluate(SETTINGS, [RULESET], LIVE_SETTINGS, [LIVE_RULESET]) == []


@pytest.mark.small
def test_a_setting_changed_by_hand_is_reported() -> None:
    live: Json = {"allow_squash_merge": True, "allow_merge_commit": True}

    assert evaluate(SETTINGS, [], live, []) == [
        "settings.allow_merge_commit: expected false, found true"
    ]


@pytest.mark.small
def test_a_missing_key_is_reported() -> None:
    assert differences({"a": 1}, {}, "x") == ["x.a: missing, expected 1"]
    # An empty list is a value the file sets: a live ruleset without the key
    # has not been read as having an empty bypass list.
    assert differences({"bypass_actors": []}, {}, "x") == [
        "x.bypass_actors: missing, expected []"
    ]


@pytest.mark.small
def test_an_unapplied_ruleset_is_reported() -> None:
    assert evaluate({}, [RULESET], {}, []) == ["ruleset protect-main: not applied"]


@pytest.mark.small
def test_a_live_ruleset_no_file_names_is_reported() -> None:
    assert evaluate({}, [], {}, [LIVE_RULESET]) == [
        "ruleset protect-main: live, but no file names it"
    ]


@pytest.mark.small
def test_a_required_check_added_by_hand_is_reported() -> None:
    live = json.loads(json.dumps(LIVE_RULESET))
    live["rules"][0]["parameters"]["required_status_checks"].append(
        {"context": "Other"}
    )

    assert evaluate({}, [RULESET], {}, [live]) == [
        (
            "ruleset protect-main.rules[required_status_checks].parameters.required_status_checks: "
            'expected [{"context": "CI Success"}], '
            'found [{"context": "CI Success", "integration_id": null}, {"context": "Other"}]'
        )
    ]


@pytest.mark.small
def test_a_rule_replaced_by_hand_is_reported() -> None:
    live = json.loads(json.dumps(LIVE_RULESET))
    live["rules"] = [{"type": "deletion"}, {"type": "non_fast_forward"}]

    assert evaluate({}, [RULESET], {}, [live]) == [NO_MATCH_FOR_THE_CHECK_RULE]


@pytest.mark.small
@pytest.mark.parametrize(
    ("expected", "live", "message"),
    [
        ({"a": 1}, [1], "x: expected an object, found [1]"),
        ([1], {"a": 1}, 'x: expected a list, found {"a": 1}'),
        ([1], [1, 2], "x: expected [1], found [1, 2]"),
        ("active", "evaluate", 'x: expected "active", found "evaluate"'),
        # Equal in Python, but not the same JSON value.
        (False, 0, "x: expected false, found 0"),
    ],
)
def test_a_value_of_another_shape_or_value_is_reported(
    expected: Json, live: Json, message: str
) -> None:
    assert differences(expected, live, "x") == [message]


@pytest.mark.small
@pytest.mark.parametrize(
    ("rulesets", "live", "kind", "error"),
    [
        ([{"target": "branch"}], [], TypeError, "a file ruleset has no name"),
        (
            [RULESET, RULESET],
            [],
            ValueError,
            "two file rulesets are named protect-main",
        ),
        ([], {"name": "x"}, TypeError, "the live rulesets are not a list"),
    ],
)
def test_rulesets_that_cannot_be_matched_by_name_are_refused(
    rulesets: list[Json], live: Json, kind: type[Exception], error: str
) -> None:
    with pytest.raises(kind, match=error):
        evaluate({}, rulesets, {}, live)


def _files(root: Path) -> Path:
    """Write the settings and ruleset files under root, as the repository holds them."""
    (root / ".github/rulesets").mkdir(parents=True)
    (root / ".github/repository-settings.json").write_text(
        json.dumps(SETTINGS), encoding="utf-8"
    )
    (root / ".github/rulesets/protect-main.json").write_text(
        json.dumps(RULESET), encoding="utf-8"
    )
    return root


def _live(settings: Json, rulesets: Json) -> io.StringIO:
    """The live state as the workflow gives it on standard input."""
    return io.StringIO(json.dumps({"settings": settings, "rulesets": rulesets}))


@pytest.mark.medium
def test_main_reads_the_files_and_passes_when_they_match(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(root=_files(tmp_path), live=_live(LIVE_SETTINGS, [LIVE_RULESET])) == 0
    assert (
        capsys.readouterr().out
        == "The live settings and 1 ruleset(s) match the files.\n"
    )


@pytest.mark.medium
def test_main_fails_and_names_each_difference(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live = _live({"allow_squash_merge": True}, [])
    messages = [
        "settings.allow_merge_commit: missing, expected false",
        "ruleset protect-main: not applied",
    ]

    assert main(root=_files(tmp_path), live=live) == 1
    captured = capsys.readouterr()
    assert captured.err.splitlines() == messages
    # One annotation each, which GitHub shows on the run's summary page.
    assert captured.out.splitlines() == [
        f"::error title=Protection check::{message}" for message in messages
    ]


@pytest.mark.medium
@pytest.mark.parametrize(
    ("content", "error"),
    [
        (None, "No such file or directory"),
        (b"{", "not JSON"),
        (b"\xff", "not JSON"),
    ],
)
def test_main_reports_a_file_it_cannot_use(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    content: bytes | None,
    error: str,
) -> None:
    root = _files(tmp_path)
    ruleset = root / ".github/rulesets/protect-main.json"
    if content is None:
        (root / ".github/repository-settings.json").unlink()
    else:
        ruleset.write_bytes(content)

    assert main(root=root, live=_live(LIVE_SETTINGS, [])) == 2
    captured = capsys.readouterr()
    assert error in captured.err
    # The run's summary page shows why the check could not be made.
    assert captured.out == (
        f"::error title=Protection check::{captured.err.rstrip()}\n"
    )


@pytest.mark.medium
@pytest.mark.parametrize(
    ("live", "error"),
    [
        ("{", "the live state: not JSON"),
        ("[]", "the live state is not an object"),
        (
            '{"settings": {}, "rulesets": {"name": "x"}}',
            "the live rulesets are not a list",
        ),
    ],
)
def test_main_reports_a_live_state_it_cannot_use(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], live: str, error: str
) -> None:
    assert main(root=_files(tmp_path), live=io.StringIO(live)) == 2
    assert error in capsys.readouterr().err


@pytest.mark.small
def test_a_list_matches_when_only_one_pairing_of_items_fits() -> None:
    # The first expected item fits both live items, the second only the first.
    expected: Json = [{"a": 1}, {"a": 1, "b": 2}]
    live: Json = [{"a": 1, "b": 2}, {"a": 1, "b": 3}]

    assert differences(expected, live, "x") == []


@pytest.mark.small
def test_one_live_item_is_not_matched_twice() -> None:
    expected: Json = [{"context": "CI Success"}, {"context": "CI Success"}]
    live: Json = [{"context": "CI Success"}, {"context": "Other"}]

    assert differences(expected, live, "x") == [
        'x: no live item matches {"context": "CI Success"}'
    ]


def _workflow() -> dict[Any, Any]:
    return dict(yaml.safe_load(WORKFLOW.read_text(encoding="utf-8")))


@pytest.mark.medium
def test_the_checked_in_files_match_themselves(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The files of this repository, given back as the live state: the script
    # finds and parses each one, and no two rulesets share a name.
    settings = json.loads(
        (ROOT / ".github/repository-settings.json").read_text(encoding="utf-8")
    )
    rulesets = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((ROOT / ".github/rulesets").glob("*.json"))
    ]

    assert main(root=ROOT, live=_live(settings, rulesets)) == 0
    assert f"{len(rulesets)} ruleset(s) match" in capsys.readouterr().out


@pytest.mark.medium
def test_a_line_break_cannot_end_an_annotation_early(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _files(tmp_path)
    ruleset = dict(RULESET, name="a\nb\rc 100%")
    (root / ".github/rulesets/protect-main.json").write_text(
        json.dumps(ruleset), encoding="utf-8"
    )

    assert main(root=root, live=_live(LIVE_SETTINGS, [])) == 1
    assert capsys.readouterr().out == (
        "::error title=Protection check::ruleset a%0Ab%0Dc 100%25: not applied\n"
    )


@pytest.mark.medium
def test_the_check_runs_weekly_and_on_demand_and_on_nothing_else() -> None:
    # PyYAML reads the bare key `on` as the boolean True.
    triggers = _workflow()[True]

    # bootstrap.yml applies the files on a push to `main`, and a pull request
    # changes no live state, so neither event leaves anything to compare.
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert len(triggers["schedule"]) == 1
    # Minute, hour, any day of the month, any month, one day of the week.
    minute, hour, day, month, weekday = triggers["schedule"][0]["cron"].split()
    assert (day, month) == ("*", "*")
    assert minute.isdigit()
    assert hour.isdigit()
    assert weekday.isdigit()


@pytest.mark.medium
def test_the_check_only_reads() -> None:
    workflow = _workflow()
    runs = [
        step["run"]
        for job in workflow["jobs"].values()
        for step in job["steps"]
        if "run" in step
    ]
    calls = [line for run in runs for line in run.splitlines() if "gh api" in line]

    assert workflow["permissions"] == {"contents": "read"}
    assert all("permissions" not in job for job in workflow["jobs"].values())
    assert calls
    # `gh api` sends a GET unless a method or a body is given, in any
    # spelling: `-X PUT`, `-XPUT`, `--method=PUT`, `--input=file`.
    assert [
        word for run in runs for word in run.split() if word.startswith(WRITE_FLAGS)
    ] == []
    assert not any("git push" in run for run in runs)


@pytest.mark.medium
def test_the_workflow_gives_the_script_the_live_state() -> None:
    runs = [
        step["run"]
        for job in _workflow()["jobs"].values()
        for step in job["steps"]
        if "run" in step
    ]

    live = '"${RUNNER_TEMP}/live.json"'
    (compare,) = (run for run in runs if "scripts/check_protection.py" in run)
    (fetch,) = (run for run in runs if "gh api" in run)
    assert compare.strip() == f"python3 scripts/check_protection.py < {live}"
    # The fetch step's last command writes that file, with both halves.
    assert fetch.rstrip().endswith(f"> {live}")
    assert "{settings: $settings[0], rulesets: $rulesets[0]}" in fetch


@pytest.mark.medium
def test_every_step_of_the_protection_workflow_fails_on_a_failed_pipe() -> None:
    # A step without an explicit shell runs `bash -e`, without pipefail: a
    # failed ruleset fetch inside `for ... | jq -s` would then pass unseen.
    # An explicit `shell: bash` runs `bash -eo pipefail`.
    workflow = _workflow()
    default = workflow.get("defaults", {}).get("run", {}).get("shell")
    shells = [
        step.get("shell", job.get("defaults", {}).get("run", {}).get("shell", default))
        for job in workflow["jobs"].values()
        for step in job["steps"]
        if "run" in step
    ]

    assert shells
    assert set(shells) == {"bash"}
