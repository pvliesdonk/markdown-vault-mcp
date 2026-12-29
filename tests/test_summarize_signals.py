"""Summarize tells a caller's mistake from a fault (#1608)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp.exceptions import (
    DocumentUnreadableError,
    InvalidRequestError,
)
from tests.test_summarize import FakeSummarizer, make_vault  # noqa: F401

if TYPE_CHECKING:
    from tests.test_summarize import VaultFactory


@pytest.mark.parametrize(
    ("paths", "kwargs"),
    [
        (["alpha.md"], {"mode": "nope"}),
        ([], {}),
        (["alpha.md"], {"max_notes": 0}),
        (["no-such-folder"], {}),
        (["missing.md"], {}),
    ],
    ids=["mode", "no paths", "max_notes", "no notes found", "all missing"],
)
def test_summarize_caller_mistakes(
    make_vault: VaultFactory,  # noqa: F811
    paths: list[str],
    kwargs: dict[str, object],
) -> None:
    vault = make_vault(summarizer=FakeSummarizer())
    with pytest.raises(InvalidRequestError):
        vault.summarizer.summarize(paths, **kwargs)  # type: ignore[arg-type]


def test_summarize_all_unreadable_is_a_fault(
    make_vault: VaultFactory,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = make_vault(summarizer=FakeSummarizer(), notes={"a.md": "# A\n\nx"})

    def unreadable(path: str, **_: object) -> None:
        raise DocumentUnreadableError(path, "boom")

    monkeypatch.setattr(vault._doc_mgr, "read", unreadable)
    with pytest.raises(ValueError, match="server cannot read them") as exc:
        vault.summarizer.summarize(["a.md"])
    assert not isinstance(exc.value, InvalidRequestError)


def test_summarize_does_not_skip_a_fault_as_a_bad_note(
    make_vault: VaultFactory,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = make_vault(summarizer=FakeSummarizer(), notes={"a.md": "# A\n\nx"})

    def broken(_path: str, **_: object) -> None:
        raise ValueError("internal failure")

    monkeypatch.setattr(vault._doc_mgr, "read", broken)
    with pytest.raises(ValueError, match="internal failure"):
        vault.summarizer.summarize(["a.md"])


def test_summarize_skips_a_path_with_a_nul_byte(
    make_vault: VaultFactory,  # noqa: F811
) -> None:
    """One malformed path is skipped, not a fault that drops the good note (#1636)."""
    vault = make_vault(summarizer=FakeSummarizer(), notes={"a.md": "# A\n\nx"})
    result = vault.summarizer.summarize(["a.md", "b\x00.md"])
    assert [s.path for s in result.sources] == ["a.md"]
