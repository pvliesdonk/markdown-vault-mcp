"""OKF bundle export (#963): package the bundle the server presents as a zip.

Phase 4 of ``docs/design/okf.md`` §7, and the export half of the migration
story that :mod:`markdown_vault_core.managers.okf_migrate` began. The build
**never mutates the vault**. Its members are what the content store serves
in scope with OKF's own rules applied (#1442), never what search admits:

- every served note and attachment is a member unless a path component
  starts with ``.`` (OKF 0.3 §3.2 rule 4), so a note the exclude patterns
  keep out of search, one missing a required field, and one whose
  frontmatter is malformed or whose bytes are not UTF-8 are all exported;
- vault metadata (the conventions files, the templates folder) is not
  content, so the store does not list it and the export never sees it;
- a note the keyword index holds has its resolvable wikilinks rewritten to
  OKF's recommended root-absolute markdown links (reusing
  :func:`~markdown_vault_core.okf.convert_wikilinks_to_markdown` and the
  resolved outlink graph, so links are preserved edge-for-edge); every other
  member is written byte for byte as stored.

The result is a faithful package, not a certified publication: nothing is
fixed or invented to make it conform, and conformance gaps are reported by
``okf_validate`` over the same listing, not inside the archive. A walk that
could not read every folder in scope, or a member that cannot be read,
refuses the export rather than leaving files out.

The server serves it through ``create_download_link``, as an ``okf-bundle``
download ref rather than a tool of its own.
"""

from __future__ import annotations

import io
import logging
import zipfile
from dataclasses import dataclass
from typing import TYPE_CHECKING

from markdown_vault_core.exceptions import DocumentNotFoundError, VaultUnavailableError
from markdown_vault_core.okf import convert_wikilinks_to_markdown, is_bundle_member_path

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_vault_core.vault import Vault

logger = logging.getLogger(__name__)

# A fixed zip entry timestamp so re-exporting an unchanged vault yields identical
# bytes (the DOS epoch zipfile clamps to). Export fidelity, not wall-clock.
_ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)


@dataclass(frozen=True)
class OkfBundleResult:
    """Outcome of a bundle build: the zip bytes plus what went into it.

    Attributes:
        data: The zip archive bytes.
        notes: Number of notes written into the bundle.
        attachments: Number of attachments written into the bundle.
        excluded: Number of served files in scope that are not part of the
            bundle: a path with a component starting with ``.``, which the
            store lists only where the operator serves dot paths.
    """

    data: bytes
    notes: int
    attachments: int
    excluded: int


def _safe_abs(source_dir: Path, path: str) -> Path:
    """Resolve a vault-relative path under *source_dir*, rejecting any escape.

    The content store already yields safe relative paths; this is defence in
    depth before a raw filesystem read.
    """
    resolved = (source_dir / path).resolve()
    if not resolved.is_relative_to(source_dir.resolve()):
        raise ValueError(f"Path escapes the vault: {path}")
    return resolved


def _read_member(source_dir: Path, path: str) -> bytes | None:
    """Read a listed member's bytes as stored.

    Returns:
        The bytes, or ``None`` when the file is gone since the walk listed
        it: absent now, so not part of the bundle.

    Raises:
        VaultUnavailableError: If the file is there but cannot be read: the
            member is unavailable, and leaving it out would export less than
            the bundle holds.
    """
    try:
        return _safe_abs(source_dir, path).read_bytes()
    except FileNotFoundError:
        logger.debug("okf_bundle_member_gone path=%s", path)
        return None
    except OSError as exc:
        logger.warning("okf_bundle_member_unreadable path=%s error=%s", path, exc)
        raise VaultUnavailableError(
            f"The bundle member {path!r} could not be read, so the bundle cannot "
            "be exported in full. The request was fine; retry later, and tell "
            "the user if it keeps failing."
        ) from exc


def _note_bytes(vault: Vault, path: str, raw: bytes) -> bytes:
    """The bytes a note is exported as: links rewritten where the index resolved them.

    Only a note the keyword index holds has a resolved outlink graph; any
    other note (excluded, not admitted, malformed or not UTF-8) is exported
    as stored. Every byte outside a rewritten wikilink is kept, a byte order
    mark and line endings included.
    """
    try:
        outlinks = vault.graph.get_outlinks(path)
    except DocumentNotFoundError:
        return raw
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw
    converted, _, _ = convert_wikilinks_to_markdown(text, outlinks)
    return converted.encode("utf-8")


def build_okf_bundle(vault: Vault, *, folder: str = "") -> OkfBundleResult:
    """Build an OKF bundle zip of *folder* (or the whole vault) from live state.

    Args:
        vault: The live vault: its content store enumerates the members, its
            graph supplies the resolved outlinks for wikilink rewriting, and
            the files are read from its folder.
        folder: Vault-relative folder to scope the bundle to; ``""`` is the whole
            vault.

    Returns:
        An :class:`OkfBundleResult` with the zip bytes and per-kind counts.

    Raises:
        InvalidRequestError: If *folder* leaves the vault.
        DocumentNotFoundError: If no folder is at *folder*, or the vault does
            not serve it. A folder with nothing to export gives an empty
            archive.
        VaultUnavailableError: If the store could not read every folder in
            scope, or a member could not be read: part of the bundle is
            unavailable, and an archive without it would claim less exists.

    Notes:
        Members are read raw from disk rather than through the note-read cap,
        so a large note exports in full. The build never writes to the vault.
    """
    folder = vault.reader.check_folder(folder)
    entries = vault.reader.list_served_content(folder=folder or None)
    if entries is None:
        where = f"folder {folder!r}" if folder else "the whole vault"
        logger.warning("okf_bundle_refused folder=%s reason=store_unavailable", folder)
        raise VaultUnavailableError(
            f"Part of {where} could not be read, so the bundle cannot be "
            "exported without leaving files out. The request was fine; retry "
            "later, and tell the user if it keeps failing."
        )

    buf = io.BytesIO()
    notes = attachments = excluded = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for entry in entries:
            if not is_bundle_member_path(entry.path):
                excluded += 1
                continue
            raw = _read_member(vault.source_dir, entry.path)
            if raw is None:
                continue
            if entry.kind == "note":
                _write(zf, entry.path, _note_bytes(vault, entry.path, raw))
                notes += 1
            else:
                _write(zf, entry.path, raw)
                attachments += 1

    logger.info(
        "okf_bundle_built folder=%s notes=%d attachments=%d excluded=%d",
        folder or "(root)",
        notes,
        attachments,
        excluded,
    )
    return OkfBundleResult(buf.getvalue(), notes, attachments, excluded)


def _write(zf: zipfile.ZipFile, path: str, data: bytes) -> None:
    """Write one archive entry with a fixed timestamp for reproducible bytes."""
    info = zipfile.ZipInfo(path, date_time=_ZIP_EPOCH)
    info.compress_type = zipfile.ZIP_DEFLATED
    zf.writestr(info, data)
