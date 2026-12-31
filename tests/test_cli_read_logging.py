"""What a read logs: a local one its warnings, a remote one nothing.

How the level is set is tested in ``test_logging_setup.py``.
"""

from __future__ import annotations

import json
import logging
from logging.handlers import BufferingHandler
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest
from fastmcp import FastMCP
from hypothesis import example, given, settings
from hypothesis import strategies as st
from typer.testing import CliRunner

from markdown_vault_core.exceptions import ConfigurationError
from markdown_vault_mcp._cli_client import ClientOptions, ClientSettings
from markdown_vault_mcp._cli_remote import run_read
from markdown_vault_mcp.cli import app
from tests.fixtures.cli_http import answer_in_memory
from tests.fixtures.hypothesis_budget import examples

if TYPE_CHECKING:
    from pathlib import Path


def _logged(*command: str) -> dict[str, set[str]]:
    """Run *command* and return the events it logged, by level."""
    result = CliRunner().invoke(app, command)
    assert result.exit_code == 0, result.output
    logged: dict[str, set[str]] = {}
    for line in result.stderr.splitlines():
        record = json.loads(line)
        logged.setdefault(record["level"], set()).add(record.get("event", ""))
    return logged


@pytest.mark.medium  # A vault builds an index of files.
@pytest.mark.usefixtures("restore_logging_topology")
def test_a_local_read_logs_its_warnings_and_no_routine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "index.md").write_text('---\nokf_version: "999.0"\n---\n# Index\n')
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_LOG_FORMAT", "json")
    quiet = _logged("stats", "--local")
    assert quiet == {"WARNING": {"okf_unknown_version"}}
    # -v asks for everything, and any other command logs its routine unasked.
    for command in (["-v", "stats", "--local"], ["admin", "index"]):
        logged = _logged(*command)
        assert logged["WARNING"] == {"okf_unknown_version"}
        assert logged["INFO"]


@pytest.mark.medium  # Hypothesis runs many examples.
@given(
    st.sampled_from([10, 20, 30, 40, 50]),
    st.integers(min_value=0, max_value=60),
    st.sampled_from([None, ConfigurationError, RuntimeError, KeyboardInterrupt]),
)
@example(20, 0, None)
@settings(max_examples=examples(80), deadline=None)
def test_local_read_restores_logging(level: int, previous: int, fault: Any) -> None:
    """Every callback outcome retains stricter policy and restores the prior state."""
    root = logging.getLogger()
    saved = root.level, root.manager.disable
    observed: list[bool] = []
    error = fault("synthetic callback fault") if fault else None
    emitted = [
        (20, "synthetic_info"),
        (30, "synthetic_warning"),
        (40, "synthetic_error"),
    ]
    capture = BufferingHandler(10)

    def local() -> str:
        observed.extend(root.isEnabledFor(value) for value in [10, 20, 30, 40, 50])
        for value, message in emitted:
            root.log(value, message)
        if error:
            raise error
        return "payload"

    try:
        root.setLevel(level)
        logging.disable(previous)
        root.addHandler(capture)
        if error:
            with pytest.raises(type(error)) as raised:
                run_read("stats", {}, ClientOptions(local=True), local)
            assert raised.value is error
        else:
            assert (
                run_read("stats", {}, ClientOptions(local=True), local).data
                == "payload"
            )
        threshold = previous if level <= logging.DEBUG else max(previous, logging.INFO)
        assert observed == [
            value >= level and value > threshold for value in [10, 20, 30, 40, 50]
        ]
        assert root.manager.disable == previous
        assert root.level == level
        root.info("outside_info")
        assert [record.getMessage() for record in capture.buffer] == [
            message
            for value, message in emitted
            if value >= level and value > threshold
        ] + (
            ["outside_info"]
            if level <= logging.INFO and previous < logging.INFO
            else []
        )
    finally:
        root.removeHandler(capture)
        capture.close()
        root.setLevel(saved[0])
        logging.disable(saved[1])


@pytest.mark.small
def test_a_remote_read_hides_what_its_transport_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    server = FastMCP("synthetic-vault")

    @server.tool
    async def stats() -> str:
        logging.getLogger("httpx").error("a secret of the connection")
        return "remote"

    local = Mock()
    with caplog.at_level(logging.DEBUG), answer_in_memory(server):
        previous = logging.root.manager.disable
        reply = run_read(
            "stats",
            {},
            ClientOptions(),
            local,
            settings=ClientSettings("https://example.invalid/mcp"),
        )
        # caplog restores it too, so look before it does.
        assert logging.root.manager.disable == previous
    assert reply.data == "remote"
    assert not caplog.records
    local.assert_not_called()
