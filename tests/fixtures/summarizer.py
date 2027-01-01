"""A summarization backend that answers without a model."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import create_autospec

from markdown_vault_core.summarizer import Summarizer

if TYPE_CHECKING:
    from unittest.mock import Mock


def stub_summarizer(text: str = "SUMMARY") -> Mock:
    """Return a backend whose every summary is *text*.

    Args:
        text: The answer to each request.

    Returns:
        A stub of :class:`Summarizer`. ``summarize.call_args_list`` holds the
        ``(system, user)`` prompts it was sent.
    """
    backend: Mock = create_autospec(Summarizer, instance=True)
    backend.summarize.return_value = text
    return backend
