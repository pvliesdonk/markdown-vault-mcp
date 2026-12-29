"""Which server a command reads from, and what of the choice it may show."""

from __future__ import annotations

import math
import os
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from markdown_vault_mcp._cli_client import (
    ClientError,
    ClientOptions,
    ClientSettings,
    resolve_settings,
)

_FLAG = ClientOptions(server="https://flag.example/mcp")


def _write_profile(text: str) -> None:
    """Write the profile that a command finds without being told where it is."""
    folder = Path(os.environ["XDG_CONFIG_HOME"]) / "markdown-vault-mcp"
    folder.mkdir(parents=True)
    (folder / "client.toml").write_text(text)


@pytest.fixture
def config_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Give one test a folder of its own to look for a profile in."""
    home = tmp_path / "config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    return home


@pytest.mark.small
class TestWithoutAProfile:
    """What the flags and the environment decide on their own."""

    def test_a_command_is_local_unless_a_server_is_named(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert resolve_settings(ClientOptions()) == ClientSettings(None, timeout=30)
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SERVER_URL", "https://env.example/mcp")
        assert resolve_settings(ClientOptions()).url == "https://env.example/mcp"
        assert resolve_settings(_FLAG) == ClientSettings("https://flag.example/mcp", 30)

    def test_local_wins_over_the_environment_but_not_over_a_flag(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A url that is refused when it is looked at.
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SERVER_URL", "file:///vault")
        assert resolve_settings(ClientOptions(local=True)).url is None
        both = ClientOptions(server="https://flag.example/mcp", local=True)
        with pytest.raises(ClientError, match=r"--local conflicts with --server"):
            resolve_settings(both)

    def test_the_token_goes_to_a_server_only_and_is_never_shown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert resolve_settings(_FLAG).token is None
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_CLIENT_TOKEN", "secret-value")
        assert resolve_settings(ClientOptions()).token is None
        chosen = resolve_settings(_FLAG)
        assert chosen.token == "secret-value"
        assert "secret-value" not in repr(chosen)

    def test_a_token_that_would_split_the_header_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_CLIENT_TOKEN", "secret\r\nX-Other: 1")
        with pytest.raises(ClientError, match="nonempty bearer token") as error:
            resolve_settings(_FLAG)
        assert "secret" not in str(error.value)

    @pytest.mark.parametrize(
        "url",
        [
            "ftp://host/mcp",
            "https:///missing",
            "https://secret@host/mcp",
            "https://host/mcp?token=secret",
            "https://host/mcp?",
            "https://host/#secret",
            "https://host/#",
            "https://host:bad/mcp",
            "https://host/m cp",
            "https://host/mcp\x01",
            "https://host/mcp\x7f",
        ],
    )
    def test_a_url_that_is_unsafe_is_refused_without_showing_it(self, url: str) -> None:
        options = ClientOptions(server=url)
        with pytest.raises(ClientError, match="Server URL must be") as error:
            resolve_settings(options)
        assert error.value.code == 2
        assert "secret" not in str(error.value)


@pytest.mark.medium  # Hypothesis
@settings(deadline=None)
@given(st.floats())
def test_timeout_accepts_exactly_positive_finite_values(seconds: float) -> None:
    options = ClientOptions(server="https://example.com/mcp", timeout=seconds)
    if seconds > 0 and math.isfinite(seconds):
        assert resolve_settings(options).timeout == seconds
    else:
        with pytest.raises(ClientError):
            resolve_settings(options)


@pytest.mark.medium  # reads a profile from disk
@pytest.mark.usefixtures("config_home")
class TestAProfile:
    """What the client's TOML file adds, below the environment and the flags."""

    def test_flags_and_environment_come_before_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write_profile(
            '[remote]\nurl="https://profile.example/proxy/mcp"\ntimeout_seconds=9\n'
        )
        assert resolve_settings(ClientOptions()) == ClientSettings(
            "https://profile.example/proxy/mcp", 9
        )
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SERVER_URL", "https://env.example/mcp")
        assert resolve_settings(ClientOptions()).url == "https://env.example/mcp"
        flags = ClientOptions(server="https://flag.example/custom", timeout=2)
        assert resolve_settings(flags) == ClientSettings(
            "https://flag.example/custom", 2
        )

    def test_a_local_command_does_not_read_it(self) -> None:
        _write_profile("broken = [")
        assert resolve_settings(ClientOptions(local=True)).url is None

    def test_an_empty_xdg_folder_means_the_home_folder(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.chdir(tmp_path)
        # One in the working folder too, which an empty prefix would find.
        for folder, host in ((tmp_path, "cwd"), (tmp_path / "home/.config", "home")):
            monkeypatch.setenv("XDG_CONFIG_HOME", str(folder))
            _write_profile(f'[remote]\nurl="https://{host}.example/mcp"\n')
        monkeypatch.setenv("XDG_CONFIG_HOME", "")
        assert resolve_settings(ClientOptions()).url == "https://home.example/mcp"

    def test_the_variable_it_names_holds_the_token(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write_profile(
            '[remote]\nurl="https://example.com/mcp"\ntoken_env="TEST_VAULT_ACCESS"\n'
        )
        monkeypatch.delenv("TEST_VAULT_ACCESS", raising=False)
        options = ClientOptions()
        with pytest.raises(ClientError, match="nonempty bearer token"):
            resolve_settings(options)
        monkeypatch.setenv("TEST_VAULT_ACCESS", " named-token ")
        # An empty variable counts as one that is not set.
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_CLIENT_TOKEN", "")
        assert resolve_settings(options).token == "named-token"
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_CLIENT_TOKEN", "override")
        assert resolve_settings(options).token == "override"

    def test_one_that_was_asked_for_must_exist(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chosen = tmp_path / "chosen.toml"
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_CLIENT_CONFIG", str(chosen))
        options = ClientOptions()
        with pytest.raises(ClientError, match="does not exist"):
            resolve_settings(options)
        chosen.write_text('[remote]\nurl="https://chosen.example/mcp"\n')
        assert resolve_settings(options).url == "https://chosen.example/mcp"

    @pytest.mark.parametrize(
        ("contents", "message"),
        [
            ("secret = [", "Cannot read"),
            ("secret = 1", "accepts only"),
            ("remote = []", "accepts only"),
            ('[remote]\ntoken="secret"', "accepts only"),
            ("[remote]\nurl=42", "url must be a nonempty string"),
            ('[remote]\ntoken_env=" "', "token_env must be a nonempty string"),
            ("[remote]\ntimeout_seconds=true", "positive finite number"),
            ('[remote]\ntimeout_seconds="secret"', "positive finite number"),
            # An integer that no float can hold.
            ("[remote]\ntimeout_seconds=1" + "0" * 400, "positive finite number"),
        ],
    )
    def test_one_that_is_wrong_is_refused_without_showing_it(
        self, contents: str, message: str
    ) -> None:
        _write_profile(contents)
        # With a timeout of its own, the command does not need the profile's.
        options = ClientOptions(timeout=2)
        with pytest.raises(ClientError, match=message) as error:
            resolve_settings(options)
        assert error.value.code == 2
        assert "secret" not in str(error.value)
