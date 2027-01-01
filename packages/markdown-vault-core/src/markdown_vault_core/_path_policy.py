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
and suffix checks downstream still see them; :meth:`PathPolicy.admit_read`
judges a leading ``/`` where its route resolves it (#2696), and
:meth:`PathPolicy.admit_write` where it lands as well as by its spelling
(#2697).

A path the server does not serve is closed to clients (#2602): one whose
canonical spelling, or real location relative to the vault, matches one of
:func:`closed_patterns`, by default every dot path and always ``.git``, so a
plain-named symbolic link into ``.obsidian/`` is closed too.
:meth:`PathPolicy.admit_read` answers such a path as its read route answers
a missing one (#2684) and
:meth:`PathPolicy.admit_write` refuses it. Server upkeep does not pass
through the policy, so the conventions resolver still reads
``.conventions.md`` and git works in ``.git/``: in 027 both are read as
vault metadata by the server itself.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING

from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.utils import glob_matcher
from markdown_vault_core.utils.fs import is_directory, walk_files_strict

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

logger = logging.getLogger(__name__)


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


#: What the server leaves out of what it serves when the operator sets
#: nothing: every dot path, a path with a segment starting with ``.`` (#2602).
#: Under ``fnmatch``, ``*`` crosses ``/``.
DEFAULT_NO_ACCESS: tuple[str, ...] = (".*", "*/.*")
#: Always left out, whatever the operator sets: the repository's own data.
ALWAYS_NO_ACCESS: tuple[str, ...] = (".git", ".git/**", "*/.git", "*/.git/**")


def closed_patterns(no_access: Sequence[str] | None = None) -> tuple[str, ...]:
    """The patterns of paths the server does not serve (#2602).

    Args:
        no_access: The operator's patterns, which replace
            :data:`DEFAULT_NO_ACCESS`; ``None`` keeps the default.

    Returns:
        *no_access* (or the default) followed by :data:`ALWAYS_NO_ACCESS`,
        each rewritten to match in any letter case (:func:`any_case_glob`).
    """
    base = DEFAULT_NO_ACCESS if no_access is None else tuple(no_access)
    return tuple(any_case_glob(p) for p in (*base, *ALWAYS_NO_ACCESS))


def any_case_glob(pattern: str) -> str:
    """Rewrite an ``fnmatch`` pattern to match its text in any letter case.

    A deny list fails closed: on a case-insensitive file system (the macOS
    and Windows default) ``.GIT/config`` reaches the real ``.git``, and
    ``Private/x.md`` the real ``private/``. Closing every case also over-closes
    on a case-sensitive file system, which is the safe error. Each letter
    outside a bracket becomes ``[xX]``; a bracket set gains the other case of
    each letter in it, so ``[a-c]`` becomes ``[a-cABC]``. A plain ``fnmatch``
    of the result, which is how :class:`PathPolicy` matches, then matches in
    any case. How ``fnmatch`` reads a set:
    ``docs/design/reference/python-fnmatch-sets.md``.

    Args:
        pattern: A glob pattern, as ``fnmatch`` reads it.

    Returns:
        The equivalent pattern that ignores letter case.
    """
    out: list[str] = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        end = _set_end(pattern, i) if ch == "[" else -1
        if end != -1:
            out.append(_any_case_set(pattern[i + 1 : end]))
            i = end + 1
            continue
        if ch == "[":
            # No "]" closes it, so it is literal; the sets written after it
            # hold a "]" that would close it.
            out.append("[[]")
        else:
            cases = _letter_cases(ch)
            out.append(f"[{''.join(cases)}]" if cases else ch)
        i += 1
    return "".join(out)


def _set_end(pattern: str, start: int) -> int:
    """The index of the ``]`` that ends the set opened at *start*, or -1.

    As ``fnmatch`` reads it: a ``]`` right after ``[`` or ``[!`` is a member.
    """
    first = start + 2 if pattern.startswith("!", start + 1) else start + 1
    return pattern.find("]", first + 1)


def _any_case_set(content: str) -> str:
    """The bracket set of *content*, with both cases of every letter in it.

    The added letters go behind the members already there, so a leading ``]``
    stays first. A literal ``-`` stays first or moves last: between two
    members it would make a range of them.
    """
    negation = "!" if content.startswith("!") else ""
    members = _set_members(content[len(negation) :])
    added = [
        case
        for member in members
        for code in range(ord(member[0]), ord(member[-1]) + 1)
        for case in _letter_cases(chr(code))
    ]
    kept = "".join(m for m in (*members, *dict.fromkeys(added)) if m != "-")
    if members[0] == "-":
        kept = f"-{kept}"
    elif "-" in members:
        kept = f"{kept}-"
    return f"[{negation}{kept}]"


def _set_members(content: str) -> list[str]:
    """Split a set's content into single characters and ``x-y`` ranges."""
    members: list[str] = []
    i = 0
    while i < len(content):
        width = 3 if content[i + 1 : i + 2] == "-" and i + 2 < len(content) else 1
        members.append(content[i : i + width])
        i += width
    return members


def _letter_cases(char: str) -> tuple[str, ...]:
    """*char* in lower and upper case; empty when it has one case only.

    A case spelled with several characters (``ß`` as ``SS``) counts as none:
    a set matches one character.
    """
    low, up = char.lower(), char.upper()
    return (low, up) if low != up and len(low) == len(up) == 1 else ()


def real_vault_path(source_dir: Path, path: str) -> str | None:
    """*path*'s real location relative to the real vault root, if inside it.

    Args:
        source_dir: The vault root.
        path: A vault-relative path, ``/``-separated.

    Returns:
        The real location, ``""`` for the root itself, or ``None`` when it
        lies outside the vault, or *path* is empty or holds a NUL byte (the
        route's own refusal answers those, #1636).
    """
    if not path or "\0" in path:
        return None
    root = os.path.realpath(source_dir)
    relative = os.path.relpath(os.path.realpath(Path(root) / path), root)
    if relative == os.pardir or relative.startswith(os.pardir + os.sep):
        return None
    return "" if relative == os.curdir else Path(relative).as_posix()


def _closed(argument: str, path: str) -> InvalidRequestError:
    """The refusal a client write gets for a path the server does not serve.

    The operator's patterns stay out of the text: the model can only pick
    another path.
    """
    return InvalidRequestError(
        f"{argument} {path!r} is closed to clients: the server does not serve "
        "it. Pass a different path"
    )


class PathPolicy:
    """The one place a client-supplied vault path is admitted.

    Built once by the vault and handed to the client-facing facets, which call
    it first on every path argument. Server upkeep (the OKF convention
    maintainer, migrations, the conventions resolver) calls the managers
    directly and is not subject to it.

    A path is *closed*, not served, when its canonical spelling or its real
    location relative to the vault matches one of :func:`closed_patterns`:
    by default every dot path, and always ``.git`` (#2602). A folder matches
    when ``<folder>/`` does, so ``private/**`` closes ``private``. The real
    location is only known with a *source_dir*; without one the policy
    judges the spelling alone.
    """

    def __init__(
        self, source_dir: Path | None = None, no_access: Sequence[str] | None = None
    ) -> None:
        """Remember the vault root and what the server does not serve.

        Args:
            source_dir: The vault root, or ``None`` to judge spellings only.
            no_access: The operator's patterns of paths the server does not
                serve, replacing the default of every dot path; ``.git`` is
                always added (:func:`closed_patterns`).
        """
        self._source_dir = source_dir
        self._closed = closed_patterns(no_access)
        self._closed_match = glob_matcher(self._closed)

    def closes(self, path: str) -> bool:
        """Whether *path*, in canonical spelling, is closed to clients.

        Args:
            path: A canonical vault path, as :meth:`admit_read` returns it.

        Returns:
            ``True`` when the spelling or the real location relative to the
            vault matches a closed pattern. A path whose real location is
            outside the vault is left to the containment guard.
        """
        spelled = path.strip("/")
        if self._closes_spelling(spelled):
            return True
        if self._source_dir is None:
            return False
        return self.closes_resolved(spelled, real_vault_path(self._source_dir, spelled))

    def closes_resolved(self, path: str, real: str | None) -> bool:
        """Whether *path* is closed, given where it really lies.

        :meth:`closes` with the real location already known, for a caller
        that resolved it once for several checks, such as a walk.

        Args:
            path: A canonical vault path.
            real: Its real location relative to the vault, as
                :func:`real_vault_path` gives it; ``None`` when it lies
                outside the vault, which leaves the spelling to decide.

        Returns:
            ``True`` when the spelling or the real location matches a closed
            pattern.
        """
        spelled = path.strip("/")
        return self._closes_spelling(spelled) or (
            real is not None and real != spelled and self._closes_spelling(real)
        )

    def _closes_spelling(self, path: str) -> bool:
        """Whether the vault-relative spelling *path* matches a closed pattern."""
        return bool(path) and (
            self._closed_match(path) or self._closed_match(f"{path}/")
        )

    def _admission_closes(self, canonical: str) -> bool:
        """Whether a client path is closed, judged as sent and with ``\\`` as ``/``.

        The OKF folder tools fold a backslash to ``/`` after admission
        (``normalize_folder``), so ``sub\\.hidden`` would reach ``sub/.hidden``;
        the client's path is therefore judged in both spellings. A stored path
        keeps :meth:`closes`, where a backslash is a file-name character.
        """
        return self.closes(canonical) or self.closes(canonical.replace("\\", "/"))

    def vault_spelling(self, canonical: str) -> str:
        """The vault-relative spelling of a path spelled as the vault's absolute path.

        A route that keeps a leading ``/`` joins the spelling onto the vault
        root as an absolute path, so ``<root>/secret/x.md`` lands where
        ``secret/x.md`` does (#2697). The root is matched as configured and
        as resolved; nothing below it is resolved, so the result is the
        spelling a client would send for the same place, and naming it looks
        at no file there.

        Args:
            canonical: A canonical vault path, as :meth:`admit_read` returns it.

        Returns:
            The part of *canonical* below the vault root, keeping a trailing
            ``/``, and ``""`` for the root itself. Any other spelling, and
            every spelling without a vault root, is returned unchanged.
        """
        if not canonical.startswith("/") or self._source_dir is None:
            return canonical
        configured = self._source_dir.absolute().as_posix()
        for root in (configured, os.path.realpath(self._source_dir)):
            prefix = root.rstrip("/") + "/"
            if canonical == root or canonical.startswith(prefix):
                return canonical[len(prefix) :]
        return canonical

    def fold_folder(self, folder: str) -> str:
        """Return a folder argument with the vault's own absolute path folded away.

        The note routes join ``<root>/open/x.md`` onto the vault root, so it
        names ``open/x.md``. A route that takes a folder strips the
        surrounding slashes instead, which would turn ``<root>/open`` into a
        folder tree spelling the vault's location (#2700). Folding first
        makes such a route name ``open``, and admission then judges the
        relative spelling, so a closed folder is refused or answered as
        missing exactly as its relative spelling is.

        Args:
            folder: A folder as the client sent it.

        Returns:
            The vault-relative spelling when *folder* spells the vault's
            absolute path (``""`` for the root itself); otherwise *folder*
            unchanged, for admission to judge.
        """
        if not folder.startswith("/") or ".." in folder.replace("\\", "/").split("/"):
            return folder
        relative = self.vault_spelling(canonical_vault_path(folder))
        return folder if relative.startswith("/") else relative

    def _lands_closed(self, canonical: str) -> bool:
        """Whether a spelling with a leading ``/`` lands in a closed vault path.

        For a route that keeps the slash, which joins the spelling onto the
        vault root as an absolute path. Inside the vault such a spelling is
        judged as the vault-relative spelling it lands as
        (:meth:`vault_spelling`) and by its real location, so
        ``<root>/secret/x.md`` is closed exactly when ``secret/x.md`` is
        (#2697). A spelling that lands outside the vault is left to the
        route's own containment guard.
        """
        if not canonical.startswith("/") or self._source_dir is None:
            return False
        relative = self.vault_spelling(canonical)
        if relative != canonical and self._admission_closes(relative):
            return True
        real = real_vault_path(self._source_dir, canonical)
        return real is not None and self._closes_spelling(real)

    def _read_closes(self, canonical: str, *, folded: bool) -> bool:
        """Whether a read path is closed, judged where the read route resolves it.

        A route that keeps a leading ``/`` joins the spelling onto the vault
        root as an absolute path (#2696), so ``/.obsidian/w.md`` names no
        vault path and the route's containment guard answers it as it answers
        ``/nope/w.md``. Such a spelling is closed only when it lies inside the
        vault, judged by its spelling and by where it lands
        (:meth:`_lands_closed`). A *folded* route strips the slashes after
        admission, so its leading ``/`` names a vault folder and keeps
        :meth:`_admission_closes`.
        """
        if folded or not canonical.startswith("/") or self._source_dir is None:
            return self._admission_closes(canonical)
        if real_vault_path(self._source_dir, canonical) is None:
            # Outside the vault, or a NUL byte that names no file: the
            # route's own guard answers it as for any such path.
            return False
        return self._admission_closes(canonical) or self._lands_closed(canonical)

    def admit_read(
        self,
        path: str,
        *,
        missing: Callable[[str], Exception],
        check: Callable[[str], object] | None = None,
        folded: bool = False,
    ) -> str:
        """Admit *path* for a read and return its canonical spelling.

        A closed path gets the answer the read route gives a missing path of
        the same spelling (#2684), so the route states that answer: *check*
        raises what the route refuses from the spelling alone, before it looks
        for the file, and *missing* builds what it raises when nothing is
        there. Neither looks at the disk, so the answer is the same whether or
        not a file is there.

        A spelling with a leading ``/`` is judged where the route resolves it
        (#2696): outside the vault it is returned, for the route's own
        containment guard to answer as it answers any path outside the vault;
        inside the vault (the vault's own absolute path) its real location
        decides as well as its spelling.

        Args:
            path: Vault path as the client sent it.
            missing: Builds, from the canonical spelling, the error the route
                raises for a path with nothing there.
            check: Raises, for the canonical spelling, what the route refuses
                before it looks for the file; ``None`` when it refuses nothing.
            folded: The route strips the surrounding slashes after admission
                (``normalize_folder``), so a leading ``/`` names a vault
                folder and the stripped spelling is judged.

        Returns:
            The canonical spelling the read route uses from here on.

        Raises:
            InvalidRequestError: If *path* has a ``..`` segment.
            Exception: If *path* is closed to clients: what *check* raises,
                else what *missing* builds.
        """
        canonical = canonical_vault_path(path)
        if self._read_closes(canonical, folded=folded):
            logger.info("client_path_closed path=%s access=%s", canonical, "read")
            if check is not None:
                check(canonical)
            raise missing(canonical)
        return canonical

    def admit_write(self, path: str, *, argument: str = "Path") -> str:
        """Admit *path* for a write, delete or move and return its canonical spelling.

        A path is refused when its spelling is closed, and when a leading
        ``/`` lands it in a closed vault path (#2697): the note routes join
        such a spelling onto the vault root, so the vault's own absolute
        path, ``<root>/secret/x.md``, is refused as ``secret/x.md`` is.
        Every write route is judged both ways, also one that strips the
        slashes after admission: refusing more is the safe error for a write.

        Args:
            path: Vault path as the client sent it.
            argument: The parameter name the refusal names.

        Returns:
            The canonical spelling the write route uses from here on.

        Raises:
            InvalidRequestError: If *path* has a ``..`` segment, or is closed
                to clients.
        """
        canonical = canonical_vault_path(path)
        if self._admission_closes(canonical) or self._lands_closed(canonical):
            logger.info("client_path_closed path=%s access=%s", canonical, "write")
            raise _closed(argument, canonical)
        return canonical

    def admit_folder_move(self, old_dir: str, new_dir: str) -> tuple[str, str]:
        """Admit both ends of a folder move and every place a moved file lands.

        A folder moves as a whole: the files in it that the server does not
        serve (by default its dot files: ``.DS_Store``, ``.gitkeep``, a
        folder's ``.conventions.md``, any dot subfolder) travel with it
        unchanged, since the client neither names nor reads them. The move is
        refused before anything moves when either end is closed, or when a
        moved file would land in a closed path through a link below
        *new_dir*. A folder holding a nested git repository is refused by the
        move's own submodule guard. The refusal does not name the file.

        Args:
            old_dir: Source folder as the client sent it.
            new_dir: Destination folder as the client sent it.

        Returns:
            The canonical spellings of *old_dir* and *new_dir*.

        Raises:
            InvalidRequestError: If either end has a ``..`` segment or is
                closed, or a moved file would land in a closed path through a
                link.
            OSError: If a folder below *old_dir* cannot be listed.
        """
        old = self.admit_write(old_dir, argument="old_dir")
        new = self.admit_write(new_dir, argument="new_dir")
        if self._source_dir is not None:
            self._refuse_closed_landing(self._source_dir, old, new)
        return old, new

    def _refuse_closed_landing(self, source_dir: Path, old: str, new: str) -> None:
        """Refuse a folder move that would land a file in a closed path.

        A moved file's part from its first closed segment on travels with the
        folder, so only its landing path above that segment is judged: that
        is where a link below *new_dir* could lead into a closed folder. A
        source that is missing, not a folder, outside the vault or the vault
        root itself is left to the move's own checks. An end spelled as the
        vault's absolute path is walked where it lands (#2697).
        """
        old_rel = self.vault_spelling(old).strip("/")
        new_rel = self.vault_spelling(new).strip("/")
        if not real_vault_path(source_dir, old_rel):
            return
        old_root = source_dir / old_rel
        if not is_directory(old_root):
            return
        for file in walk_files_strict(old_root):
            within = file.relative_to(old_root).as_posix().split("/")
            plain = self._served_prefix(old_rel, within)
            if plain and self.closes("/".join([new_rel, *plain])):
                logger.info("client_path_closed path=%s access=%s", new, "move")
                raise InvalidRequestError(
                    f"new_dir {new!r} would put a moved file in a path closed "
                    "to clients. Pass a different new_dir"
                )

    def _served_prefix(self, folder: str, segments: list[str]) -> list[str]:
        """The leading *segments* below *folder* the server serves, by spelling."""
        for end in range(len(segments)):
            if self._closes_spelling("/".join([folder, *segments[: end + 1]])):
                return segments[:end]
        return segments
