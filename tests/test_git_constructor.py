"""The strategy is built from one settings object (#1569), not claims (#1236)."""

from __future__ import annotations

import inspect
import os
import subprocess
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core.git import GitWriteSettings, GitWriteStrategy
from markdown_vault_core.git._engines import GIT_COMMAND_LINE, NO_VERSION_CONTROL
from tests.fixtures.clock import FakeClock

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.git import GitRepoPair


@pytest.mark.small
@pytest.mark.parametrize("name", ["commit_name_claim", "commit_email_claim"])
@pytest.mark.parametrize("value", [None, "name"])
def test_removed_claim_keyword_is_rejected(name: str, value: str | None) -> None:
    """Even an explicitly disabled former claim argument fails visibly."""
    kwargs: dict[str, Any] = {name: value}
    with pytest.raises(TypeError, match=f"unexpected keyword argument '{name}'"):
        GitWriteStrategy(**kwargs)


_REMOVED_FLAT_KEYWORDS = [
    "token",
    "username",
    "repo_url",
    "managed",
    "enable_pull",
    "enable_push",
    "push_delay_s",
    "commit_name",
    "commit_email",
    "git_lfs",
]


@pytest.mark.small
@pytest.mark.parametrize("name", _REMOVED_FLAT_KEYWORDS)
def test_removed_flat_keyword_is_rejected(name: str) -> None:
    """A setting is a settings field; the constructor has no keyword for it."""
    kwargs: dict[str, Any] = {name: None}
    with pytest.raises(TypeError, match=f"unexpected keyword argument '{name}'"):
        GitWriteStrategy(**kwargs)


@pytest.mark.small
def test_a_second_positional_argument_is_refused(absent_dir: Path) -> None:
    """Only the settings object may be positional."""
    args: list[Any] = [GitWriteSettings(), absent_dir]
    with pytest.raises(TypeError, match="positional"):
        GitWriteStrategy(*args)


@pytest.mark.medium
def test_repo_path_is_keyword_only(tmp_path: Path) -> None:
    """The repository path stays usable by name, beside the settings."""
    signature = inspect.signature(GitWriteStrategy)
    assert signature.parameters["repo_path"].kind is inspect.Parameter.KEYWORD_ONLY
    strategy = GitWriteStrategy(GitWriteSettings(git_lfs=False), repo_path=tmp_path)
    try:
        assert strategy._git_lfs is False
        assert strategy.resolve_force_repo() == tmp_path
    finally:
        strategy.close()


@pytest.mark.small
def test_settings_are_accepted_positionally_and_by_keyword() -> None:
    """Both spellings configure the strategy from the same object."""
    settings = GitWriteSettings(push_delay_s=12, enable_push=False)
    positional = GitWriteStrategy(settings)
    keyword = GitWriteStrategy(settings=settings)
    try:
        for strategy in (positional, keyword):
            assert strategy._push_delay_s == 12
            assert strategy._enable_push is False
    finally:
        positional.close()
        keyword.close()


@pytest.mark.small
def test_no_settings_means_the_default_settings() -> None:
    """A bare construction is configured as ``GitWriteSettings()`` is."""
    from dataclasses import fields

    defaults = GitWriteSettings()
    bare = GitWriteStrategy()
    explicit = GitWriteStrategy(defaults)
    try:
        assert bare._engines is explicit._engines is GIT_COMMAND_LINE
        for field in fields(GitWriteSettings):
            if field.name in {"engines", "version_control"}:
                continue
            attribute = f"_{field.name}"
            assert getattr(bare, attribute) == getattr(explicit, attribute)
        assert bare._token is None
        assert bare._push_delay_s == defaults.push_delay_s
        assert bare._git_lfs is defaults.git_lfs
        assert bare._commit_name == GitWriteStrategy.DEFAULT_COMMIT_NAME
        assert bare._commit_email == GitWriteStrategy.DEFAULT_COMMIT_EMAIL
    finally:
        bare.close()
        explicit.close()


@pytest.mark.small
def test_the_removed_helper_is_not_importable() -> None:
    """``git_write_strategy`` left the package with the flat arguments."""
    import markdown_vault_core.git as git_package

    assert "git_write_strategy" not in git_package.__all__
    assert not hasattr(git_package, "git_write_strategy")
    with pytest.raises(ImportError):
        from markdown_vault_core.git import git_write_strategy  # noqa: F401


@pytest.mark.medium
def test_default_committer_without_checkout_identity_needs_no_warning(
    git_repo_pair: GitRepoPair,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A real commit uses the supplied default even with no Git identity config."""
    git_repo = git_repo_pair.local_path
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    for name in (
        "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL",
        "GIT_COMMITTER_NAME",
        "GIT_COMMITTER_EMAIL",
        "EMAIL",
    ):
        monkeypatch.delenv(name, raising=False)
    for key in ("user.name", "user.email"):
        subprocess.run(
            ["git", "-C", str(git_repo), "config", "--unset-all", key], check=True
        )
    missing_email = subprocess.run(
        ["git", "-C", str(git_repo), "config", "user.email"],
        capture_output=True,
        text=True,
    )
    assert missing_email.returncode == 1
    assert missing_email.stdout == ""
    strategy = GitWriteStrategy(
        GitWriteSettings(enable_pull=False, enable_push=False, git_lfs=False)
    )
    note = git_repo / "note.md"
    note.write_text("# Note\n", encoding="utf-8")
    try:
        strategy(note, "# Note\n", "write")
        identity = subprocess.run(
            ["git", "-C", str(git_repo), "log", "-1", "--format=%an <%ae>%n%cn <%ce>"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()
        assert identity == ["markdown-vault-mcp <noreply@markdown-vault-mcp>"] * 2
        assert not any("no user.email" in record.message for record in caplog.records)
    finally:
        strategy.close()


@pytest.mark.small
def test_settings_reach_the_strategy_and_its_collaborators() -> None:
    """Every setting configures the strategy and the collaborators it builds."""
    settings = GitWriteSettings(
        version_control="none",
        token="secret",
        username="user",
        repo_url="https://example.com/repo",
        managed=True,
        enable_pull=False,
        enable_push=False,
        push_delay_s=12,
        commit_name="name",
        commit_email="email",
        git_lfs=False,
        clock=FakeClock(),
    )
    strategy = GitWriteStrategy(settings=settings)
    try:
        assert strategy._engines is NO_VERSION_CONTROL
        for name in (
            "clock",
            "token",
            "username",
            "repo_url",
            "managed",
            "enable_pull",
            "enable_push",
            "push_delay_s",
            "commit_name",
            "commit_email",
            "git_lfs",
        ):
            assert getattr(strategy, f"_{name}") == getattr(settings, name)
        assert strategy._bootstrap.token == settings.token
        assert strategy._bootstrap.username == settings.username
        assert strategy._bootstrap._repo_url == settings.repo_url
        assert strategy._push_scheduler._enable_push is settings.enable_push
        assert strategy._push_scheduler._push_delay_s == settings.push_delay_s
    finally:
        strategy.close()


@pytest.mark.small
def test_settings_contract() -> None:
    """The constructor takes settings and a path; settings hide the token."""
    from dataclasses import FrozenInstanceError

    signature = inspect.signature(GitWriteStrategy)
    params = list(signature.parameters.values())
    assert [p.name for p in params] == ["settings", "repo_path"]
    assert [p.kind for p in params] == [
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        inspect.Parameter.KEYWORD_ONLY,
    ]
    assert [p.default for p in params] == [None, None]
    settings = GitWriteSettings(token="secret")
    assert "secret" not in repr(settings)
    with pytest.raises(FrozenInstanceError):
        settings.token = "other"  # type: ignore[misc]
