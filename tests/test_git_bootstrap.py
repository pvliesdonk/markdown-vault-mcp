"""How a store finds, clones and checks the repository it starts on.

The rules are :class:`RepoBootstrap`'s, tested over a stubbed builder: what
git itself answers is in ``test_git_engine_housekeeping.py``.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import create_autospec

import pytest

from markdown_vault_core.exceptions import ConfigurationError
from markdown_vault_core.git import GitWriteSettings, GitWriteStrategy
from markdown_vault_core.git._cli_engine import GitCliEngine
from markdown_vault_core.git._engine import EngineCommandError
from markdown_vault_core.git._engines import GitCommandLine
from markdown_vault_core.git.bootstrap import RepoBootstrap

if TYPE_CHECKING:
    from unittest.mock import NonCallableMagicMock

    from tests.fixtures.git import GitRepoPair

_URL = "https://example.invalid/vault.git"


@pytest.fixture
def engines() -> NonCallableMagicMock:
    """Return a stub builder that finds a repository whose origin is ``_URL``."""
    stub: NonCallableMagicMock = create_autospec(GitCommandLine, instance=True)
    stub.history_root.side_effect = lambda directory: directory
    stub.engine.side_effect = GitCliEngine
    stub.origin_address.return_value = _URL
    return stub


def _bootstrap(
    engines: NonCallableMagicMock, *, token: str | None = None, repo_url: str = _URL
) -> RepoBootstrap:
    return RepoBootstrap(
        lock=threading.Lock(),
        token=token,
        username="oauth2",
        repo_url=repo_url,
        engines=engines,
    )


class TestManagedMode:
    """With a repository URL, the served folder is that repository's checkout."""

    @pytest.mark.medium
    def test_an_empty_folder_becomes_a_clone(
        self, tmp_path: Path, git_repo_pair: GitRepoPair
    ) -> None:
        """The whole path once, on real git, from the store's constructor."""
        vault = tmp_path / "vault"
        vault.mkdir()
        settings = GitWriteSettings(
            repo_url=str(git_repo_pair.remote_path), managed=True, git_lfs=False
        )
        store = GitWriteStrategy(settings, repo_path=vault)
        try:
            assert (vault / "README.md").read_text() == "# Test\n"
            assert store._git_root == vault
        finally:
            store.close()

    @pytest.mark.medium
    @pytest.mark.parametrize(
        "origin",
        [_URL, "https://example.invalid/vault", "https://example.invalid/vault/"],
    )
    def test_a_checkout_of_the_same_address_is_used_as_it_is(
        self, tmp_path: Path, engines: NonCallableMagicMock, origin: str
    ) -> None:
        (tmp_path / "note.md").touch()
        engines.origin_address.return_value = origin
        bootstrap = _bootstrap(engines)
        bootstrap.ensure_managed_repo(tmp_path)
        engines.clone.assert_not_called()
        assert bootstrap.git_root == tmp_path

    @pytest.mark.medium
    def test_a_checkout_of_another_address_is_refused(
        self, tmp_path: Path, engines: NonCallableMagicMock
    ) -> None:
        (tmp_path / "note.md").touch()
        other = "https://example.invalid/other.git"
        engines.origin_address.return_value = other
        bootstrap = _bootstrap(engines)
        with pytest.raises(ConfigurationError) as raised:
            bootstrap.ensure_managed_repo(tmp_path)
        assert str(raised.value) == (
            "Managed mode remote mismatch: existing origin is "
            f"{other!r}, expected {_URL!r}."
        )
        assert bootstrap.git_root is None

    @pytest.mark.medium
    @pytest.mark.parametrize(
        "answer", [None, "", FileNotFoundError("git")], ids=["none", "empty", "no-git"]
    )
    def test_a_checkout_without_an_origin_is_refused(
        self, tmp_path: Path, engines: NonCallableMagicMock, answer: object
    ) -> None:
        (tmp_path / "note.md").touch()
        engines.origin_address.side_effect = [answer]
        with pytest.raises(ConfigurationError) as raised:
            _bootstrap(engines).ensure_managed_repo(tmp_path)
        assert str(raised.value) == (
            f"Managed mode requires an 'origin' remote in repository {tmp_path}."
        )

    @pytest.mark.small
    def test_a_file_is_no_folder_to_serve(self, engines: NonCallableMagicMock) -> None:
        this_file = Path(__file__)
        with pytest.raises(ConfigurationError) as raised:
            _bootstrap(engines).ensure_managed_repo(this_file)
        assert str(raised.value) == (
            f"Managed mode requires SOURCE_DIR to be a directory: {this_file}"
        )
        engines.clone.assert_not_called()

    @pytest.mark.small
    def test_a_token_is_refused_for_an_ssh_address(
        self, absent_dir: Path, engines: NonCallableMagicMock
    ) -> None:
        address = "git@example.invalid:owner/repo.git"
        with pytest.raises(ConfigurationError) as raised:
            _bootstrap(engines, token="t0k", repo_url=address).ensure_managed_repo(
                absent_dir
            )
        assert str(raised.value) == (
            f"Managed mode repo URL {address!r} uses SSH transport, but "
            "GIT_TOKEN auth requires HTTPS."
        )
        engines.clone.assert_not_called()

    @pytest.mark.medium
    def test_a_clone_without_git_says_git_is_missing(
        self, tmp_path: Path, engines: NonCallableMagicMock
    ) -> None:
        engines.clone.side_effect = FileNotFoundError("git")
        with pytest.raises(ConfigurationError) as raised:
            _bootstrap(engines).ensure_managed_repo(tmp_path)
        assert str(raised.value) == "git is not installed or not on PATH."

    @pytest.mark.medium
    def test_a_clone_has_the_credentials_only_while_it_runs(
        self, tmp_path: Path, engines: NonCallableMagicMock
    ) -> None:
        """They are taken away after a clone that fails, too."""
        during: dict[str, str] = {}
        helper_existed: list[bool] = []

        def fail(_source: str, _path: Path, env: dict[str, str]) -> None:
            during.update(env)
            helper_existed.append(Path(env["GIT_ASKPASS"]).exists())
            raise EngineCommandError(["git", "clone"], 128, stderr="refused\n")

        engines.clone.side_effect = fail
        with pytest.raises(ConfigurationError, match=r": refused$"):
            _bootstrap(engines, token="t0k").ensure_managed_repo(tmp_path)
        assert during["MVMCP_GIT_USERNAME"] == "oauth2"
        assert during["MVMCP_GIT_TOKEN"] == "t0k"
        assert helper_existed == [True]
        assert not Path(during["GIT_ASKPASS"]).exists()


@pytest.mark.small
class TestATokenNeedsHttps:
    """A token cannot be used over SSH, so startup says how to change the address."""

    @pytest.mark.parametrize(
        "origin",
        [
            "git@example.invalid:owner/repo.git",
            "ssh://git@example.invalid/owner/repo.git",
            "ssh://example.invalid/owner/repo.git",
        ],
    )
    def test_an_ssh_origin_is_refused_with_the_https_address(
        self, absent_dir: Path, engines: NonCallableMagicMock, origin: str
    ) -> None:
        engines.origin_address.return_value = origin
        https = "https://example.invalid/owner/repo.git"
        with pytest.raises(ConfigurationError) as raised:
            _bootstrap(engines, token="t0k").check_remote_protocol(absent_dir)
        assert str(raised.value) == (
            f"Remote URL {origin!r} uses SSH transport, but GIT_TOKEN requires "
            f"HTTPS.\nRun: git -C {absent_dir} remote set-url origin {https}"
        )

    @pytest.mark.parametrize(
        "answer",
        [_URL, None, FileNotFoundError("git")],
        ids=["https", "no-origin", "no-git"],
    )
    def test_any_other_answer_passes(
        self, absent_dir: Path, engines: NonCallableMagicMock, answer: object
    ) -> None:
        engines.origin_address.side_effect = [answer]
        _bootstrap(engines, token="t0k").check_remote_protocol(absent_dir)
        engines.origin_address.assert_called_once_with(absent_dir)

    def test_an_ssh_origin_is_fine_without_a_token(
        self, absent_dir: Path, engines: NonCallableMagicMock
    ) -> None:
        engines.origin_address.return_value = "git@example.invalid:owner/repo.git"
        _bootstrap(engines).check_remote_protocol(absent_dir)

    def test_the_store_checks_it_when_it_is_built(
        self, absent_dir: Path, engines: NonCallableMagicMock
    ) -> None:
        engines.origin_address.return_value = "git@example.invalid:owner/repo.git"
        settings = GitWriteSettings(token="t0k", engines=engines)
        with pytest.raises(ConfigurationError, match="uses SSH transport"):
            GitWriteStrategy(settings, repo_path=absent_dir)
