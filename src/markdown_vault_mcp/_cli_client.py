"""Nonsecret client profiles, resolved before any local vault construction."""

from __future__ import annotations

import math
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from markdown_vault_mcp._env import env

_PREFIX = "MARKDOWN_VAULT_MCP"
_LOCAL_KEYS = frozenset(
    {
        "source_dir",
        "index_path",
        "index_exclude",
        "embedding_provider",
        "fastembed_model",
        "ollama_model",
        "voyage_model",
        "openai_embedding_model",
    }
)
_LOCAL_PATHS = frozenset({"source_dir", "index_path"})
_LOCAL_ALTERNATE_ENV = {
    "index_exclude": ("MARKDOWN_VAULT_MCP_EXCLUDE",),
    "openai_embedding_model": ("OPENAI_EMBEDDING_MODEL",),
}
_TIMEOUT_MESSAGE = "Timeout must be a positive finite number of seconds."


class ClientError(ValueError):
    """A safe, actionable client diagnostic with a CLI exit status."""

    def __init__(self, message: str, code: int = 2) -> None:
        """Store the public diagnostic and exit status."""
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ClientOptions:
    """Explicit per-command connection choices."""

    server: str | None = None
    local: bool = False
    timeout: float | None = None


@dataclass(frozen=True)
class ClientSettings:
    """Resolved connection; credentials never appear in representations."""

    url: str | None
    timeout: float = 30
    token: str | None = field(default=None, repr=False)


def _load_profile() -> dict[str, object]:
    selected = env(_PREFIX, "CLIENT_CONFIG")
    path = (
        Path(selected)
        if selected is not None
        else Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        / "markdown-vault-mcp/client.toml"
    )
    try:
        with path.open("rb") as stream:
            data = tomllib.load(stream)
    except FileNotFoundError:
        if selected is None:
            return {}
        raise ClientError("Selected client configuration does not exist.") from None
    except (OSError, ValueError):
        raise ClientError("Cannot read client TOML configuration.") from None
    if set(data) - {"remote", "local"}:
        raise ClientError("Client TOML accepts only [remote] and [local] tables.")
    return data


def _profile() -> dict[str, object]:
    remote = _load_profile().get("remote", {})
    if not isinstance(remote, dict) or set(remote) - {
        "url",
        "token_env",
        "timeout_seconds",
    }:
        raise ClientError(
            "Client TOML accepts [remote] url, token_env, timeout_seconds and a [local] table."
        )
    for key in ("url", "token_env"):
        if key in remote and (
            not isinstance(remote[key], str) or not remote[key].strip()
        ):
            raise ClientError(f"Client TOML {key} must be a nonempty string.")
    if "timeout_seconds" in remote:
        _timeout(remote["timeout_seconds"])
    return remote


def _local_path(key: str, value: str) -> Path:
    try:
        return Path(value).expanduser()
    except RuntimeError:
        raise ClientError(f"Local setting {key} must be an absolute path.") from None


def _validated_local_values(local: object) -> dict[str, str]:
    if not isinstance(local, dict):
        raise ClientError("Client TOML [local] must be a table.")
    values: dict[str, str] = {}
    for key, value in local.items():
        if key not in _LOCAL_KEYS:
            raise ClientError(
                f"Unknown local setting {key}; other settings and secrets stay in the environment."
            )
        if not isinstance(value, str):
            raise ClientError(
                f"Local setting {key} must be a string written as the environment variable would be."
            )
        if key in _LOCAL_PATHS:
            path = _local_path(key, value)
            if not path.is_absolute():
                raise ClientError(f"Local setting {key} must be an absolute path.")
            value = str(path)
        values[key] = value
    if "source_dir" not in values:
        raise ClientError("Client TOML [local] requires source_dir.")
    return values


def _local_vault_selected(source_dir: str | None, profile_source: str) -> bool:
    selected = source_dir if source_dir is not None else env(_PREFIX, "SOURCE_DIR")
    return (
        selected is None or Path(selected).resolve() == Path(profile_source).resolve()
    )


def apply_local_profile(source_dir: str | None = None) -> None:
    """Fill unset environment settings from the profile for the selected vault.

    Args:
        source_dir: Optional command-line vault override.

    Raises:
        ClientError: The local profile is invalid.
    """
    local = _load_profile().get("local")
    if local is None:
        return
    values = _validated_local_values(local)
    if not _local_vault_selected(source_dir, values["source_dir"]):
        return
    for key, value in values.items():
        suffix = key.upper()
        if any(
            os.environ.get(name, "").strip()
            for name in _LOCAL_ALTERNATE_ENV.get(key, ())
        ):
            continue
        if env(_PREFIX, suffix) is None:
            os.environ[f"{_PREFIX}_{suffix}"] = value


def _timeout(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise ClientError(_TIMEOUT_MESSAGE)
    try:
        result = float(value)
    except OverflowError:
        raise ClientError(_TIMEOUT_MESSAGE) from None
    if not math.isfinite(result) or result <= 0:
        raise ClientError(_TIMEOUT_MESSAGE)
    return result


def _url(value: str) -> str:
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme in {"http", "https"}
            and parsed.hostname
            and parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
            and "?" not in value
            and "#" not in value
            and not any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value)
        )
        _ = parsed.port
    except ValueError:
        valid = False
    if not valid:
        raise ClientError(
            "Server URL must be HTTP(S) with a host and no credentials, query or fragment."
        )
    return value


def resolve_settings(options: ClientOptions) -> ClientSettings:
    """Select local or remote settings without reading server configuration.

    Args:
        options: Explicit command choices, overriding environment and profile.

    Returns:
        Connection settings, with no credential lookup for local operation.

    Raises:
        ClientError: Invalid profile, selection, URL, timeout or selected token.
    """
    if options.local and options.server is not None:
        raise ClientError("--local conflicts with --server.")
    if options.local:
        return ClientSettings(
            None, _timeout(options.timeout if options.timeout is not None else 30)
        )
    profile = _profile()
    url = (
        options.server
        if options.server is not None
        else env(_PREFIX, "SERVER_URL") or profile.get("url")
    )
    timeout = _timeout(
        options.timeout
        if options.timeout is not None
        else profile.get("timeout_seconds", 30)
    )
    if url is None:
        return ClientSettings(None, timeout)
    url = _url(str(url))
    token = env(_PREFIX, "CLIENT_TOKEN")
    if token is None and "token_env" in profile:
        token = os.environ.get(str(profile["token_env"]), "")
    if token is not None and (not token.strip() or any(c in token for c in "\r\n")):
        raise ClientError(
            "Selected client token environment variable must contain a nonempty bearer token."
        )
    return ClientSettings(url, timeout, token.strip() if token is not None else None)
