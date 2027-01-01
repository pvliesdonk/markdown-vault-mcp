"""Stable command dispatch seam for local and remote read adapters."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import TYPE_CHECKING, Any

from markdown_vault_mcp._cli_remote import RemoteReply, run_read

if TYPE_CHECKING:
    from markdown_vault_core.vault import Vault
    from markdown_vault_mcp.cli import _BuiltVault
    from markdown_vault_mcp.config import ProjectConfig

__all__ = ["RemoteReply", "run_read"]

_GRAPH_TOOLS = frozenset(
    {
        "get_backlinks",
        "get_outlinks",
        "get_broken_links",
        "get_orphan_notes",
        "get_most_linked",
        "get_connection_path",
    }
)
_QUERY_TOOLS = frozenset({"query_documents", "count_documents", "aggregate_documents"})


def local_read(tool: str, arguments: dict[str, Any], source_dir: str | None) -> Any:
    """Read local facets without rebuilding shared indexes or embedding notes.

    Args:
        tool: Native reader or graph operation selected by a command.
        arguments: Native operation arguments, without the remote drain flag.
        source_dir: Optional local source override.

    Returns:
        JSON-compatible native payload. Shared-index freshness remains unknown.
    """
    from pydantic import TypeAdapter
    from pydantic_core import PydanticSerializationError

    from markdown_vault_mcp._read_payloads import ReadPayloadError
    from markdown_vault_mcp.cli import _require_index_file
    from markdown_vault_mcp.config import ProjectConfig

    config = ProjectConfig.from_env()
    if tool in _GRAPH_TOOLS or tool == "search_paths":
        from dataclasses import replace

        # Graph/path queries need no vector identity or model, even with a sidecar.
        config = replace(config, embedding_provider=None, embeddings_path=None)
        if tool == "search_paths":
            config = replace(
                config,
                summarize_provider=None,
                summarize_openai_api_key=None,
                summarize_openai_base_url=None,
            )
    if tool in _QUERY_TOOLS:
        from dataclasses import replace

        # Exact keyword populations need neither model clients nor stored vectors.
        config = replace(
            config,
            embedding_provider=None,
            embeddings_path=None,
            summarize_provider=None,
            summarize_openai_api_key=None,
            summarize_openai_base_url=None,
        )
    configured = config.indexing.index_path
    in_memory = configured is None or str(configured) == ":memory:"
    if configured is not None and not in_memory:
        _require_index_file(configured)
    built = _build_reader_vault(config, source_dir, in_memory)
    try:
        needs_index = tool != "read" or (
            arguments.get("section") is not None and arguments.get("revision") is None
        )
        if needs_index:
            if in_memory:
                built.vault.index.build_index()
            else:
                built.vault.index.use_existing_index()
        native = {
            key: value
            for key, value in arguments.items()
            if key != "wait_for_pending_writes"
        }
        data = _reader_payload(built.vault, tool, native, config)
        # Match MCP conversion without classifying native backend faults as input.
        try:
            return TypeAdapter(Any).dump_python(data, mode="json")
        except (UnicodeError, PydanticSerializationError):
            raise ReadPayloadError("Read payload is not JSON-compatible.", 1) from None
    finally:
        built.close()


def _build_reader_vault(
    config: ProjectConfig, source_dir: str | None, in_memory: bool
) -> _BuiltVault:
    from dataclasses import replace
    from pathlib import Path

    from markdown_vault_core.exceptions import ConfigurationError
    from markdown_vault_core.vault import Vault
    from markdown_vault_mcp.cli import _BuiltVault, _vectors_kept
    from markdown_vault_mcp.config_sections._assembly import (
        source_dir_problem,
        to_vault_instances,
        to_vault_settings,
    )

    # A read uses the existing checkout: never bootstrap or sync a managed clone.
    config = replace(
        config,
        source_dir=Path(source_dir) if source_dir is not None else config.source_dir,
        git_repo_url=None,
        git_token=None,
    )
    problem = source_dir_problem(config)
    if problem is not None:
        raise ConfigurationError(problem[1])
    # Native reads resolve note paths, so their root must use the same identity.
    config = replace(config, source_dir=config.source_dir.resolve())
    if not _vectors_kept(config, None):
        config = replace(config, embedding_provider=None)
    instances = to_vault_instances(config)
    try:
        settings = to_vault_settings(config, instances=instances)
        settings = replace(
            settings,
            owns_index_files=False,
            state_path=None if in_memory else settings.state_path,
        )
        return _BuiltVault(
            Vault(
                source_dir=config.source_dir,
                settings=settings,
                embedding_provider=instances.embedding_provider,
                summarizer=instances.summarizer,
                git_strategy=instances.git_strategy,
            ),
            instances,
        )
    except BaseException:
        instances.close()
        raise


def _reader_payload(
    vault: Vault, tool: str, arguments: dict[str, Any], config: ProjectConfig
) -> Any:
    if tool == "read":
        return read_payload(
            vault,
            max_attachment_size_mb=config.content.max_attachment_size_mb,
            **arguments,
        )
    if tool in _QUERY_TOOLS:
        return _query_payload(vault, tool, arguments)
    if tool == "search_paths":
        return _path_payload(vault, arguments)
    facet = vault.graph if tool in _GRAPH_TOOLS else vault.reader
    result = getattr(facet, tool)(**arguments)
    return _facet_payload(vault, tool, arguments, result, config)


def _facet_payload(
    vault: Vault,
    tool: str,
    arguments: dict[str, Any],
    result: Any,
    config: ProjectConfig,
) -> Any:
    """Shape a reader or graph facet result as its MCP tool returns it."""
    from markdown_vault_mcp.utils.serialization import toc_payload

    if tool == "get_connection_path":
        return {
            "found": result is not None,
            "path": result if result is not None else [],
            "hops": len(result) - 1 if result is not None else -1,
        }
    if tool == "get_toc":
        return toc_payload(result)
    if isinstance(result, list):
        return [_plain(item) for item in result]
    data = _plain(result)
    if tool == "stats":
        from markdown_vault_mcp._okf_report import stats_payload

        data["okf"] = stats_payload(vault, config)
    if tool == "get_context":
        _context_annotations(vault, data, arguments["path"])
    return data


def _plain(value: Any) -> Any:
    return (
        asdict(value) if is_dataclass(value) and not isinstance(value, type) else value
    )


def _path_payload(vault: Vault, arguments: dict[str, Any]) -> dict[str, Any]:
    from markdown_vault_core.okf import derive_annotation
    from markdown_vault_core.query_types import PathQuery
    from markdown_vault_mcp._read_payloads import ReadPayloadError, annotate_hits

    try:
        request = PathQuery(**arguments)
    except ValueError as exc:
        raise ReadPayloadError(str(exc)) from exc
    data = asdict(vault.reader.search_paths(request))
    annotate_hits(
        data["items"], derive_annotation if vault.okf.state().active else None
    )
    return data


def _context_annotations(vault: Vault, data: dict[str, Any], path: str) -> None:
    from markdown_vault_core.okf import derive_annotation, is_bundle_member_path

    try:
        conventions = [asdict(entry) for entry in vault.conventions.for_path(path)]
    except ValueError:
        # Native convention enrichment is optional; lookup refusals omit it.
        conventions = []
    if conventions:
        data["conventions"] = conventions
    judged = data["frontmatter_error"] is None
    if judged and vault.okf.state().active and is_bundle_member_path(path):
        data["okf"] = derive_annotation(data["frontmatter"], path=path)


def read_payload(
    vault: Vault,
    path: str,
    *,
    max_attachment_size_mb: float,
    section: str | None = None,
    revision: str | None = None,
    include_content: bool = True,
) -> dict[str, Any]:
    """Read through the native note and attachment response policies.

    Args:
        vault: Vault whose reader and note limit apply.
        path: Vault-relative note or allowed attachment path.
        max_attachment_size_mb: The largest attachment to return, in MB;
            ``0`` returns any size.
        section: Optional native section heading.
        revision: Optional historical note revision.
        include_content: ``False`` returns only the whole file's path, size,
            mtime and etag, with no read cap, through
            :meth:`~markdown_vault_core.facets.reader.ReaderFacet.read_etag`.

    Returns:
        Native structured payload, with live whole-note OKF sources when active.

    Raises:
        InvalidRequestError: The native read or attachment policy refuses the
            request, or ``include_content=False`` is combined with *section*
            or *revision*.
        DocumentNotFoundError: No live note exists at the requested path.
    """
    from dataclasses import asdict

    from markdown_vault_core.exceptions import DocumentNotFoundError
    from markdown_vault_core.okf import derive_annotation, is_bundle_member_path
    from markdown_vault_core.utils import is_note

    if not include_content:
        return _etag_payload(vault, path, section=section, revision=revision)
    if revision is not None:
        return asdict(vault.reader.read_revision(path, revision, section=section))
    if not is_note(path):
        return _attachment_payload(vault, path, max_attachment_size_mb)
    note = vault.reader.read(path, section=section)
    if note is None:
        raise DocumentNotFoundError.note(path)
    data = asdict(note)
    # Without its frontmatter a note has nothing to judge, and an annotation
    # would report every record as missing (#3253).
    judged = section is None and note.frontmatter_error is None
    if judged and vault.okf.state().active and is_bundle_member_path(path):
        data["okf"] = derive_annotation(
            note.frontmatter, path=path, include_sources=True
        )
    return data


def _etag_payload(
    vault: Vault, path: str, *, section: str | None, revision: str | None
) -> dict[str, Any]:
    """Return a whole file's etag without its body, refusing a partial read."""
    from dataclasses import asdict

    from markdown_vault_core.exceptions import InvalidRequestError

    if revision is not None:
        raise InvalidRequestError(
            f"read(include_content=False) gives the current file's etag, and "
            f"a read at revision {revision!r} has none. Call read with path "
            f"{path!r} and include_content=False but no revision, or drop "
            "include_content to read that revision's text."
        )
    if section is not None:
        raise InvalidRequestError(
            f"read(include_content=False) gives the whole file's etag, not "
            f"section {section!r}'s. Call read with path {path!r} and "
            "include_content=False but no section, or drop include_content "
            "to read the section."
        )
    return asdict(vault.reader.read_etag(path))


def _attachment_payload(vault: Vault, path: str, cap_mb: float) -> dict[str, Any]:
    from dataclasses import asdict

    from markdown_vault_core.exceptions import InvalidRequestError

    if cap_mb > 0:
        size = vault.reader.attachment_size(path)
        limit = int(cap_mb * 1024 * 1024)
        if size > limit:
            raise InvalidRequestError(
                f"Attachment {path!r} is {size:,} bytes, over the "
                f"{limit:,}-byte limit this server returns in a read. Fetch "
                "it with create_download_link if that tool is available."
            )
    return asdict(vault.reader.read_attachment(path))


def _query_payload(
    vault: Vault, tool: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    from markdown_vault_core.okf import derive_annotation
    from markdown_vault_mcp._read_payloads import annotate_hits, query_request

    query, grouping = query_request(tool, arguments)
    if tool == "count_documents":
        return asdict(vault.reader.count_documents_matching(query))
    if grouping is not None:
        return asdict(vault.reader.aggregate_documents(query, grouping))
    data = asdict(vault.reader.query_documents(query))
    annotate_hits(
        data["items"], derive_annotation if vault.okf.state().active else None
    )
    return data
