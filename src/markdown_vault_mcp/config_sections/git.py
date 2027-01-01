"""Git write-strategy configuration for a markdown vault."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from markdown_vault_core import ConfigurationError

logger = logging.getLogger(__name__)

#: The values of ``MARKDOWN_VAULT_MCP_VERSION_CONTROL``, default first.
#: They are the library's ``VersionControl``, listed here because looking that
#: up imports its git package.
VERSION_CONTROL_VALUES = ("git", "none")


@dataclass(frozen=True)
class GitConfig:
    """Version control, git auth, identity, and sync cadence.

    ``version_control`` is ``MARKDOWN_VAULT_MCP_VERSION_CONTROL``; the other
    members are the ``MARKDOWN_VAULT_MCP_GIT_*`` settings.
    """

    token: str | None = None
    repo_url: str | None = None
    username: str = "x-access-token"
    push_delay_s: float = 30.0
    commit_name: str = "markdown-vault-mcp"
    commit_email: str = "noreply@markdown-vault-mcp"
    commit_name_claim: str | None = None
    commit_email_claim: str | None = None
    lfs: bool = True
    pull_interval_s: int = 600
    version_control: str = "git"

    @property
    def synchronises(self) -> bool:
        """Whether the vault is exchanged with another copy.

        True in managed mode (a repository URL) and in the deprecated
        token-only mode, which uses the existing checkout's ``origin``; false
        for a vault that only records locally and for one with version
        control off.  Only a synchronising vault runs the pull loop, pushes,
        or acts on a webhook.
        """
        return self.version_control != "none" and (
            self.repo_url is not None or self.token is not None
        )

    def __post_init__(self) -> None:
        """Validate the section on every construction path (#638).

        Raises:
            ConfigurationError: If ``push_delay_s`` or ``pull_interval_s`` is
                negative, ``version_control`` is not one of
                :data:`VERSION_CONTROL_VALUES`, or version control is off
                while a repository URL asks for managed mode.
        """
        if self.version_control not in VERSION_CONTROL_VALUES:
            raise ConfigurationError(
                "MARKDOWN_VAULT_MCP_VERSION_CONTROL must be one of "
                f"{', '.join(VERSION_CONTROL_VALUES)}; got {self.version_control!r}."
            )
        if self.version_control == "none" and self.repo_url is not None:
            raise ConfigurationError(
                "MARKDOWN_VAULT_MCP_VERSION_CONTROL=none cannot be combined with "
                "MARKDOWN_VAULT_MCP_GIT_REPO_URL: a repository URL makes the "
                "server clone that repository and synchronise with it. Unset "
                "GIT_REPO_URL to serve the folder without version control, or "
                "set VERSION_CONTROL=git."
            )
        if self.push_delay_s < 0:
            raise ConfigurationError(
                f"push_delay_s must be >= 0, got {self.push_delay_s}"
            )
        if self.pull_interval_s < 0:
            raise ConfigurationError(
                f"pull_interval_s must be >= 0, got {self.pull_interval_s}"
            )
