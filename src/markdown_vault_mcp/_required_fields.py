"""Refuse a write that would leave a note without a required field (#1606).

With ``required_frontmatter`` configured, the index admits only a note that
carries every listed key (:func:`~markdown_vault_mcp.scanner.parse_note_categorized`).
A write that produced any other note would land on disk and silently drop out
of search and listings. The rule is monotone: a write may not create a note
missing a required key, nor remove a required key from a note that has it.
A change to a note that already lacks one goes through, so the note can be
repaired in steps.

The check reads the text that would be stored, after the OKF stamp, and tests
key presence only, as admission does. Two kinds of path are left alone:

- an excluded path, which the index never admits whatever it carries;
- in an active OKF bundle, a reserved ``index.md`` or ``log.md``. They are
  navigation and history, not concepts (OKF north star: "A concept schema
  applies to concepts. Navigation receives navigation validation").
- under ``OKF_MODE=auto``, a vault-root ``index.md`` whose written text
  declares ``okf_version``: that write makes it the bundle root, since "The
  role is read from the written content, by the same rule every consumer
  applies" (OKF north star).

A block that does not parse is a different admission failure, so the check
sees no fields in it: a new one is written as given, and a stored one counts
as lacking every field.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, NoReturn

import yaml

from markdown_vault_mcp.exceptions import MissingRequiredFieldsError
from markdown_vault_mcp.okf import is_bundle_member_path, is_okf_reserved_file
from markdown_vault_mcp.scanner import parse_frontmatter

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from markdown_vault_mcp.okf import OkfState

logger = logging.getLogger(__name__)

_SETTING = "MARKDOWN_VAULT_MCP_REQUIRED_FIELDS"
_ROOT_INDEX = "index.md"


def _metadata(text: str) -> Mapping[str, object] | None:
    """The frontmatter *text* carries, or ``None`` when its block does not parse."""
    try:
        return parse_frontmatter(text).metadata
    except yaml.YAMLError:
        # MalformedFrontmatterError is a yaml.YAMLError too.
        return None


def _declares_okf(metadata: Mapping[str, object]) -> bool:
    """Whether *metadata* holds a usable ``okf_version``, as the detector reads one.

    The same test as ``OkfDetector._probe_declared_version``: a non-blank
    string or a number, so the write this exempts is one that turns OKF on.
    """
    value = metadata.get("okf_version")
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, (int, float))


@dataclass(frozen=True)
class RequiredFieldsGuard:
    """The write-side half of the ``required_frontmatter`` admission rule.

    Attributes:
        required: The configured required frontmatter keys, in order.
        is_excluded: Whether the index leaves a vault-relative path out.
        okf_state: The vault's OKF state now; called only for a reserved
            path that lacks a field, since it probes disk.
    """

    required: tuple[str, ...]
    is_excluded: Callable[[str], bool]
    okf_state: Callable[[], OkfState]

    def check(self, path: str, content: str, *, stored: str | None) -> None:
        """Refuse *content* at *path* when it would drop the note from the index.

        Args:
            path: Vault-relative path of the note.
            content: The full text that would be stored.
            stored: The note's current text, or ``None`` when the write
                creates it. Text that is not UTF-8 is passed as ``""``.

        Raises:
            MissingRequiredFieldsError: If the write creates a note lacking a
                required key, or removes one the stored note has.
        """
        written = _metadata(content)
        if written is None:
            return
        missing = tuple(key for key in self.required if key not in written)
        if not missing or self._exempt(path, written):
            return
        if stored is None:
            self._refuse(MissingRequiredFieldsError.created(path, missing), "create")
        had = _metadata(stored) or {}
        removed = tuple(key for key in missing if key in had)
        if removed:
            self._refuse(MissingRequiredFieldsError.removed(path, removed), "remove")

    def _exempt(self, path: str, written: Mapping[str, object]) -> bool:
        """Whether *path* is outside the rule: excluded, or OKF navigation.

        Args:
            path: Vault-relative path of the note.
            written: The frontmatter the written text carries.
        """
        if self.is_excluded(path):
            return True
        if not (is_okf_reserved_file(path) and is_bundle_member_path(path)):
            return False
        state = self.okf_state()
        if state.active:
            return True
        # A declaration only turns OKF on under auto (OKF_MODE=off ignores it).
        return path == _ROOT_INDEX and state.mode == "auto" and _declares_okf(written)

    @staticmethod
    def _refuse(error: MissingRequiredFieldsError, change: str) -> NoReturn:
        # The operator's setting goes in the log, not the model's text (#1639).
        logger.info(
            "write_refused_required_fields path=%s change=%s missing=%s setting=%s",
            error.path,
            change,
            ",".join(error.missing),
            _SETTING,
        )
        raise error
