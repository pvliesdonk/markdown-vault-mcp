"""The text rules of an ``edit``: what is replaced, and when it is refused.

Pure functions over a note's text. Finding the note, checking its etag and
storing the result stay with ``DocumentManager.edit``.
"""

from __future__ import annotations

from markdown_vault_core.exceptions import EditConflictError, InvalidRequestError
from markdown_vault_core.utils.text import (
    build_position_map,
    find_closest_match,
    normalize_text,
)

#: What a refusal over several matches tells the caller to do (#1639).
_DISAMBIGUATE = (
    "Include more surrounding text in old_text, or pass line_start and line_end."
)


def check_edit_target(
    old_text: str | None, line_start: int | None, line_end: int | None
) -> tuple[int, int] | None:
    """Refuse an edit whose arguments name no text to replace.

    Needs no note, so a caller can run it before looking for one.

    Args:
        old_text: The text to replace, or ``None``.
        line_start: First line of the range (1-based, inclusive), or ``None``.
        line_end: Last line of the range (1-based, inclusive), or ``None``.

    Returns:
        The line range, or ``None`` for an edit of the whole text.

    Raises:
        InvalidRequestError: If *old_text* is empty, neither it nor a line
            range is given, the range has one end only, starts below 1, or
            starts after its end.
    """
    if old_text is not None and not old_text:
        raise InvalidRequestError("old_text must not be empty")
    if line_start is None and line_end is None:
        if old_text is None:
            raise InvalidRequestError(
                "Must provide old_text, line_start/line_end, or both"
            )
        return None
    if line_start is None or line_end is None:
        raise InvalidRequestError(
            "Must provide both line_start and line_end, not just one"
        )
    if line_start < 1:
        raise InvalidRequestError("line_start must be >= 1 (lines are 1-based)")
    if line_start > line_end:
        raise InvalidRequestError(
            f"line_start ({line_start}) must be <= line_end ({line_end})"
        )
    return line_start, line_end


def edit_text(
    text: str,
    old_text: str | None,
    new_text: str,
    *,
    lines: tuple[int, int] | None,
    path: str,
) -> tuple[str, str]:
    """Apply one edit to a note's text.

    Args:
        text: The note's whole text.
        old_text: The text to replace, which must match once; ``None``
            replaces the whole line range.
        new_text: The replacement. Without *old_text*, an empty string removes
            the lines rather than blanking them (#1607).
        lines: The range that :func:`check_edit_target` gave for these
            arguments; ``None`` looks for *old_text* in the whole text.
        path: The note's vault-relative path, for the error messages.

    Returns:
        The note's new text, and how *old_text* matched: ``"exact"`` or
        ``"normalized"``.

    Raises:
        InvalidRequestError: If the range ends after the last line.
        EditConflictError: If *old_text* is not found or matches more than once.
    """
    if lines is None:
        # check_edit_target gives no range only when there is an old_text.
        return _match_and_replace(text, old_text or "", new_text, path)

    start, end = lines
    all_lines = text.split("\n")
    total = len(all_lines) - 1 if all_lines[-1] == "" else len(all_lines)
    if end > total:
        raise InvalidRequestError(
            f"line_end ({end}) out of range (file has {total} lines)"
        )
    if old_text is None:
        match_type = "exact"
        replacement = new_text.rstrip("\n").split("\n") if new_text else []
    else:
        scope = "\n".join(all_lines[start - 1 : end])
        edited, match_type = _match_and_replace(
            scope, old_text, new_text, f"lines {start}-{end} of {path}"
        )
        replacement = edited.split("\n")
    all_lines[start - 1 : end] = replacement
    return "\n".join(all_lines), match_type


def _match_and_replace(
    text: str, old_text: str, new_text: str, location: str
) -> tuple[str, str]:
    """Replace the one match of *old_text*: an exact one, else a normalized one.

    Args:
        text: The text to search, a whole note or a range of its lines.
        old_text: The text to find.
        new_text: The replacement.
        location: What *text* is, for the error messages.

    Returns:
        The new text, and ``"exact"`` or ``"normalized"``.

    Raises:
        EditConflictError: If neither way finds exactly one match. When
            nothing matches, it carries the closest line as a diagnostic.
    """
    count = text.count(old_text)
    if count == 1:
        return text.replace(old_text, new_text, 1), "exact"
    if count > 1:
        raise EditConflictError(
            f"old_text appears {count} times in {location}; "
            f"must appear exactly once. {_DISAMBIGUATE}"
        )

    normalized = normalize_text(text)
    normalized_old = normalize_text(old_text)
    count = normalized.count(normalized_old)
    if count == 0:
        raise EditConflictError(
            f"old_text not found in {location}", **find_closest_match(old_text, text)
        )
    if count > 1:
        raise EditConflictError(
            f"old_text appears {count} times in {location} after "
            f"normalization; must appear exactly once. {_DISAMBIGUATE}"
        )
    positions = build_position_map(text, normalized)
    start = normalized.index(normalized_old)
    end = positions[start + len(normalized_old)]
    return text[: positions[start]] + new_text + text[end:], "normalized"
