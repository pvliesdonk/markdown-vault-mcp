"""Admission of client-supplied vault paths: one canonical spelling each (#2605).

Every vault path a client sends passes through :class:`PathPolicy` before any
route uses it, and the spelling the policy returns is the path's identity from
then on: the write result, the index row, the embeddings and the tracker all
carry it.

Canonicalisation only applies rewrites that resolve the same on POSIX whatever
the segments are: ``.`` segments, duplicate slashes and a leading ``./`` are
collapsed. A ``..`` segment is refused instead of collapsed, because the
lexical collapse disagrees with POSIX resolution when the segment before it is
a symbolic link (``link/../z.md`` resolves to the link target's parent).
Only ``/`` separates segments for the rewrite. The ``..`` refusal also treats a
backslash as a separator, because folder routes fold ``\\`` to ``/`` after
admission (``normalize_folder``), so ``sub\\..`` would otherwise come back as
``sub/..``. A leading ``/`` and a trailing ``/`` are kept, so the containment
and suffix checks downstream still see them.
"""

from __future__ import annotations

from markdown_vault_mcp.exceptions import InvalidRequestError


def canonical_vault_path(path: str) -> str:
    """Return the canonical spelling of a client-supplied vault path.

    Args:
        path: A vault path as a client sent it, for a note, an attachment or
            a folder.

    Returns:
        *path* with ``.`` segments and empty segments removed, keeping a
        leading ``/`` and a trailing ``/`` (or trailing ``/.``, folded to
        ``/``). ``"."``, ``"./"`` and ``""`` all become ``""``.

    Raises:
        InvalidRequestError: If *path* has a ``..`` segment, separated by
            ``/`` or by a backslash.
    """
    segments = path.split("/")
    if ".." in path.replace("\\", "/").split("/"):
        raise InvalidRequestError(
            f"Path {path!r} has a '..' segment, which the vault does not "
            "resolve; pass the plain vault-relative path, as search or "
            "list_documents returns it"
        )
    kept = [segment for segment in segments if segment not in ("", ".")]
    if not kept:
        return "/" if path.startswith("/") else ""
    lead = "/" if path.startswith("/") else ""
    trail = "/" if segments[-1] in ("", ".") and len(segments) > 1 else ""
    return lead + "/".join(kept) + trail


def is_canonical_vault_path(path: str) -> bool:
    """Whether a stored vault path is one :class:`PathPolicy` could admit as is.

    For paths the index already holds, which never carry a leading or
    trailing ``/``. Only ``/`` separates segments here: a stored name with a
    backslash is a real file name, found by a scan, so it stays.

    Args:
        path: A vault-relative path as the index stores it.

    Returns:
        ``False`` when *path* has an empty, ``.`` or ``..`` segment: a
        spelling an earlier release stored for a client's write (#2605).
    """
    return not any(segment in ("", ".", "..") for segment in path.split("/"))


class PathPolicy:
    """The one place a client-supplied vault path is admitted.

    Built once by the vault and handed to the client-facing facets, which call
    it first on every path argument. Server upkeep (the OKF convention
    maintainer, migrations) calls the managers directly and is not subject to
    it.
    """

    def admit_read(self, path: str) -> str:
        """Admit *path* for a read and return its canonical spelling.

        Args:
            path: Vault path as the client sent it.

        Returns:
            The canonical spelling the read route uses from here on.

        Raises:
            InvalidRequestError: If *path* has a ``..`` segment.
        """
        return canonical_vault_path(path)

    def admit_write(self, path: str) -> str:
        """Admit *path* for a write, delete or move and return its canonical spelling.

        Args:
            path: Vault path as the client sent it.

        Returns:
            The canonical spelling the write route uses from here on.

        Raises:
            InvalidRequestError: If *path* has a ``..`` segment.
        """
        return canonical_vault_path(path)
