"""Graph facet: the link-graph query surface (#604).

A thin view over :class:`~markdown_vault_core.managers.link.LinkManager`
exposing backlinks / outlinks / broken-links / orphans / most-linked /
connection-path queries. Part of the ``vault.py`` facade decomposition
(#576). The bucket-3 methods (:meth:`GraphFacet.get_backlinks`, :meth:`GraphFacet.get_outlinks`,
:meth:`GraphFacet.get_connection_path`) gate on the index-readiness callback before
delegating; the bucket-2 methods operate on a cold index.
"""

from __future__ import annotations

import logging
from collections import deque
from typing import TYPE_CHECKING

from markdown_vault_core._path_policy import PathPolicy, canonical_vault_path
from markdown_vault_core.exceptions import DocumentNotFoundError, StoreOpenError
from markdown_vault_core.types import GraphEdge, GraphNode, GraphView
from markdown_vault_core.utils import check_note_path

if TYPE_CHECKING:
    from collections.abc import Callable

    from markdown_vault_core.managers.link import LinkManager
    from markdown_vault_core.managers.search import SearchManager
    from markdown_vault_core.okf import OkfDetector
    from markdown_vault_core.types import (
        BacklinkInfo,
        BrokenLinkInfo,
        MostLinkedNote,
        NoteInfo,
        OutlinkInfo,
    )

logger = logging.getLogger(__name__)


class GraphFacet:
    """Link-graph queries, backed by :class:`LinkManager`.

    Every path argument is admitted through the vault's ``PathPolicy``
    first (#2605): one with a ``..`` segment raises
    :exc:`InvalidRequestError`, and the canonical spelling the policy returns
    is the path used from then on.
    """

    def __init__(
        self,
        *,
        link_mgr: LinkManager,
        search_mgr: SearchManager,
        require_built: Callable[[], None],
        okf_detector: OkfDetector | None = None,
        path_policy: PathPolicy | None = None,
    ) -> None:
        """Hold the managers and the index-readiness gate.

        Args:
            link_mgr: The shared :class:`LinkManager` owned by the root.
            search_mgr: The shared :class:`SearchManager`; the graph-view
                assembly methods (#880) use it for node labels
                (:meth:`SearchManager.get_metadata`) and semantic edges
                (:meth:`SearchManager.get_similar`).
            require_built: Raises :exc:`IndexUnavailableError` if the index has
                not been built; called by the bucket-3 query methods.
            okf_detector: Optional OKF detection probe; when read semantics
                are active, graph-view nodes carry the note's OKF ``type``
                (#961). ``None`` leaves ``note_type`` unset everywhere.
            path_policy: Admits every client path argument and returns its
                canonical spelling (#2605); ``None`` builds a default policy.
        """
        self._link_mgr = link_mgr
        self._search_mgr = search_mgr
        self._require_built = require_built
        self._okf = okf_detector
        self._paths = path_policy or PathPolicy()

    def _okf_active(self) -> bool:
        """Whether OKF read semantics are active (one disk probe)."""
        return self._okf is not None and self._okf.state().active

    def _admit_note(self, path: str) -> str:
        """Admit a note path as the link routes answer a missing note (#2684)."""
        return self._paths.admit_read(
            path, check=check_note_path, missing=DocumentNotFoundError.note
        )

    def get_backlinks(
        self, path: str, *, limit: int | None = None
    ) -> list[BacklinkInfo]:
        """Return all documents that link to the given document.

        Args:
            path: Relative path of the target document
                (e.g. ``"notes/topic.md"``).
            limit: Maximum number of results to return.  ``None`` (default)
                means unlimited.

        Returns:
            List of :class:`~markdown_vault_core.types.BacklinkInfo` objects
            for each document that contains a link pointing to ``path``.

        Raises:
            IndexUnavailableError: If :meth:`IndexFacet.build_index` has not been called.
            DocumentNotFoundError: If no document exists at the given path.
        """
        path = self._admit_note(path)
        self._require_built()
        return self._link_mgr.get_backlinks(path, limit=limit)

    def get_outlinks(self, path: str, *, limit: int | None = None) -> list[OutlinkInfo]:
        """Return all links from the given document to other documents.

        The ``exists`` field on each :class:`~markdown_vault_core.types.OutlinkInfo`
        indicates whether the target document is currently indexed.

        Args:
            path: Relative path of the source document
                (e.g. ``"notes/topic.md"``).
            limit: Maximum number of results to return.  ``None`` (default)
                means unlimited.

        Returns:
            List of :class:`~markdown_vault_core.types.OutlinkInfo` objects for
            each link originating from ``path``.

        Raises:
            IndexUnavailableError: If :meth:`IndexFacet.build_index` has not been called.
            DocumentNotFoundError: If no document exists at the given path.
        """
        path = self._admit_note(path)
        self._require_built()
        return self._link_mgr.get_outlinks(path, limit=limit)

    def get_broken_links(self, *, folder: str | None = None) -> list[BrokenLinkInfo]:
        """Return all links whose target does not exist in the vault.

        Args:
            folder: If provided, restrict to source documents in this folder
                (exact match or sub-folder prefix).

        Returns:
            List of :class:`~markdown_vault_core.types.BrokenLinkInfo` objects.
        """
        return self._link_mgr.get_broken_links(folder=folder)

    def get_orphan_notes(self) -> list[NoteInfo]:
        """Return all documents with no inbound or outbound links.

        A document is an orphan if it has zero outlinks and is not referenced
        by any other document's links.

        Returns:
            List of :class:`~markdown_vault_core.types.NoteInfo` objects,
            ordered by path.
        """
        return self._link_mgr.get_orphan_notes()

    def get_most_linked(self, *, limit: int = 10) -> list[MostLinkedNote]:
        """Return the documents with the most inbound links.

        Args:
            limit: Maximum number of results to return. Default 10.

        Returns:
            List of :class:`~markdown_vault_core.types.MostLinkedNote` ordered
            by backlink_count descending.
        """
        return self._link_mgr.get_most_linked(limit=limit)

    def get_connection_path(
        self, source: str, target: str, max_depth: int = 10
    ) -> list[str] | None:
        """Return the shortest undirected path between two notes.

        Treats the link graph as undirected — a link in either direction
        counts as a connection.  Uses BFS with a configurable depth cap.

        Args:
            source: Vault-relative path of the starting note.
            target: Vault-relative path of the destination note.
            max_depth: Maximum path length in edges.  Clamped to ``[1, 10]``.
                Defaults to ``10``.

        Returns:
            Ordered list of vault-relative paths from *source* to *target*
            (inclusive), or ``None`` if unreachable within *max_depth* hops.

        Raises:
            IndexUnavailableError: If :meth:`IndexFacet.build_index` has not been called.
            DocumentNotFoundError: If *source* or *target* is not found in the
                index.
        """
        source = self._admit_note(source)
        target = self._admit_note(target)
        self._require_built()
        return self._link_mgr.get_connection_path(source, target, max_depth=max_depth)

    # ------------------------------------------------------------------
    # Graph-view assembly (#880) — moved out of the app-tool closures so the
    # traversal is unit-testable and runs in a single worker thread instead
    # of one asyncio.to_thread hop per node.
    # ------------------------------------------------------------------

    def _node_label(
        self, path: str, *, include_type: bool = False
    ) -> tuple[str, str, str | None]:
        """Return ``(label, folder, note_type)`` from indexed metadata.

        Only indexed metadata (title/folder/frontmatter) is consulted —
        reading the full document would load it into memory and, for a note
        over ``MAX_NOTE_READ_BYTES``, raise and fail the whole graph. Falls
        back to the filename stem for unindexed paths. ``note_type`` is the
        OKF ``type`` frontmatter value and is extracted only when
        *include_type* is set (an active OKF bundle); it costs nothing
        extra — the metadata row is already in hand.
        """
        meta = self._search_mgr.get_metadata(path)
        label = meta.title if meta else _label_from_name(path)
        folder = meta.folder if meta else ""
        note_type: str | None = None
        if include_type and meta is not None:
            raw = meta.frontmatter.get("type")
            if isinstance(raw, str) and raw.strip():
                note_type = raw.strip()
        return label, folder, note_type

    def _expand_node(
        self, current: str, *, okf_active: bool = False
    ) -> tuple[GraphNode, list[GraphEdge], list[str]]:
        """Build *current*'s interior node, its edges, and its link partners.

        Fetches backlinks/outlinks (orphan detection + edges); a
        ``ValueError`` from either query (e.g. an invalid path discovered
        via a link) yields an empty edge set for that direction.

        Returns:
            Tuple ``(node, edges, partners)`` — the node, its inbound and
            existing-outbound edges, and the partner paths for the caller
            to enqueue (in backlink-then-outlink order).
        """
        label, folder, note_type = self._node_label(current, include_type=okf_active)
        try:
            backlinks = self.get_backlinks(current)
        except ValueError:
            backlinks = []
        try:
            outlinks = self.get_outlinks(current)
        except ValueError:
            outlinks = []
        is_orphan = len(backlinks) == 0 and len(outlinks) == 0

        node = GraphNode(
            id=current,
            label=label,
            group="orphan" if is_orphan else "note",
            folder=folder,
            backlink_count=len(backlinks),
            note_type=note_type,
        )

        edges: list[GraphEdge] = []
        partners: list[str] = []
        for bl in backlinks:
            edges.append(
                GraphEdge(source=bl.source_path, target=current, link_type=bl.link_type)
            )
            partners.append(bl.source_path)
        for ol in outlinks:
            if ol.exists:
                edges.append(
                    GraphEdge(
                        source=current, target=ol.target_path, link_type=ol.link_type
                    )
                )
                partners.append(ol.target_path)
        return node, edges, partners

    def _add_semantic_edges(
        self,
        nodes: dict[str, GraphNode],
        edges: list[GraphEdge],
        *,
        max_nodes: int,
        okf_active: bool = False,
    ) -> bool:
        """Append dashed similarity edges for each current node.

        Returns ``True`` when the node cap stopped the expansion. A
        ``ValueError`` from :meth:`SearchManager.get_similar` (embeddings
        not configured) silently skips the node; a store that cannot be
        read or rebuilt here ends the semantic expansion, logged once at
        WARNING; unexpected failures are logged and skipped.
        """
        truncated = False
        sem_seen: set[frozenset[str]] = set()
        for node_path in list(nodes.keys()):
            if len(nodes) >= max_nodes:
                truncated = True
                break
            try:
                similar = self._search_mgr.get_similar(node_path, limit=5)
            except ValueError:
                # Expected when embeddings are not configured for this vault.
                continue
            except StoreOpenError as exc:
                # Optional enrichment: a store this process may not rebuild
                # (#1778), or a streamed store whose read failed (#1377),
                # leaves the graph without semantic edges. Every other node
                # would fail the same way, so it is reported once.
                logger.warning(
                    "graph_similar_store_failed path=%s error=%s", node_path, exc
                )
                break
            except Exception:
                logger.warning("get_similar_failed path=%s", node_path, exc_info=True)
                continue
            seen_sr: set[str] = set()
            for sr in similar:
                if sr.path == node_path or sr.path in seen_sr:
                    continue
                seen_sr.add(sr.path)
                pair: frozenset[str] = frozenset({node_path, sr.path})
                if pair in sem_seen:
                    continue
                sem_seen.add(pair)
                if sr.path not in nodes:
                    if len(nodes) >= max_nodes:
                        truncated = True
                        break
                    label, folder, note_type = self._node_label(
                        sr.path, include_type=okf_active
                    )
                    nodes[sr.path] = GraphNode(
                        id=sr.path,
                        label=label,
                        group="note",
                        folder=folder,
                        backlink_count=0,
                        note_type=note_type,
                    )
                edges.append(
                    GraphEdge(source=node_path, target=sr.path, link_type="semantic")
                )
        return truncated

    def get_neighborhood(
        self,
        path: str,
        *,
        depth: int = 1,
        include_semantic: bool = False,
        max_nodes: int = 200,
    ) -> GraphView:
        """Return the link neighborhood of a note as a node/edge graph.

        Breadth-first traversal from *path*: interior nodes (within *depth*
        hops) contribute their backlink/outlink edges and orphan grouping;
        boundary nodes appear with ``backlink_count=0``. Explicit edges are
        deduplicated per ``(source, target)``.

        Args:
            path: Center note path.
            depth: How many hops to traverse (default 1).
            include_semantic: When ``True``, add ``"semantic"`` similarity
                edges for each node (requires embeddings; silently omitted
                when unavailable).
            max_nodes: Soft cap on returned node count. Traversal and any
                semantic expansion both stop once the cap is hit, setting
                :attr:`GraphView.truncated`. Bounds dense-vault depth=2
                traversals.

        Returns:
            A :class:`~markdown_vault_core.types.GraphView`.

            A closed path (#2602) gets what a path the index does not hold
            gets, without the index being asked about it (#2686).

        Raises:
            IndexUnavailableError: If :meth:`IndexFacet.build_index` has not
                been called.
        """
        try:
            path = self._paths.admit_read(path, missing=DocumentNotFoundError.note)
        except DocumentNotFoundError:
            self._require_built()
            return _neighborhood_of_missing(
                canonical_vault_path(path),
                depth=depth,
                include_semantic=include_semantic,
                max_nodes=max_nodes,
            )
        # Gate up front: with depth=0 the traversal never reaches the gated
        # get_backlinks/get_outlinks calls, and the semantic pass swallows
        # exceptions by design — without this, the documented
        # IndexUnavailableError contract would silently degrade (#891 review).
        self._require_built()
        nodes: dict[str, GraphNode] = {}
        edges: list[GraphEdge] = []
        visited: set[str] = set()
        queue: deque[tuple[str, int]] = deque([(path, 0)])
        truncated = False
        okf_active = self._okf_active()

        while queue:
            if len(nodes) >= max_nodes:
                truncated = True
                break
            current, hop = queue.popleft()
            if current in visited:
                continue
            visited.add(current)

            if hop >= depth:
                # Boundary nodes are reachable by definition — skip DB calls.
                label, folder, note_type = self._node_label(
                    current, include_type=okf_active
                )
                nodes[current] = GraphNode(
                    id=current,
                    label=label,
                    group="note",
                    folder=folder,
                    backlink_count=0,
                    note_type=note_type,
                )
                continue

            node, node_edges, partners = self._expand_node(
                current, okf_active=okf_active
            )
            nodes[current] = node
            edges.extend(node_edges)
            for partner in partners:
                if partner not in visited:
                    queue.append((partner, hop + 1))

        # Deduplicate explicit edges.
        seen_edges: set[tuple[str, str]] = set()
        unique_edges: list[GraphEdge] = []
        for e in edges:
            key = (e.source, e.target)
            if key not in seen_edges:
                seen_edges.add(key)
                unique_edges.append(e)

        if include_semantic:
            truncated = (
                self._add_semantic_edges(
                    nodes, unique_edges, max_nodes=max_nodes, okf_active=okf_active
                )
                or truncated
            )

        return GraphView(
            nodes=list(nodes.values()), edges=unique_edges, truncated=truncated
        )

    def get_hub_graph(self, *, limit: int = 20) -> GraphView:
        """Return the most-linked notes and their inbound links as a graph.

        Hub nodes come from :meth:`get_most_linked`; each hub's backlink
        sources join as ``"note"`` nodes with edges deduplicated per
        ``(source, hub)``.

        Args:
            limit: Maximum number of hub notes to include.

        Returns:
            A :class:`~markdown_vault_core.types.GraphView` (``truncated`` is
            always ``False`` — hub views have no node cap).
        """
        hubs = self.get_most_linked(limit=limit)
        nodes: dict[str, GraphNode] = {}
        edges: list[GraphEdge] = []
        seen_edges: set[tuple[str, str]] = set()
        okf_active = self._okf_active()

        for hub in hubs:
            nodes[hub.path] = GraphNode(
                id=hub.path,
                label=hub.title,
                group="hub",
                folder=hub.folder,
                backlink_count=hub.backlink_count,
            )

        for hub in hubs:
            try:
                backlinks = self.get_backlinks(hub.path)
            except ValueError:
                backlinks = []
            for bl in backlinks:
                if bl.source_path not in nodes:
                    label, folder, note_type = self._node_label(
                        bl.source_path, include_type=okf_active
                    )
                    nodes[bl.source_path] = GraphNode(
                        id=bl.source_path,
                        label=label,
                        group="note",
                        folder=folder,
                        backlink_count=0,
                        note_type=note_type,
                    )
                edge_key = (bl.source_path, hub.path)
                if edge_key not in seen_edges:
                    seen_edges.add(edge_key)
                    edges.append(
                        GraphEdge(
                            source=bl.source_path,
                            target=hub.path,
                            link_type=bl.link_type,
                        )
                    )

        return GraphView(nodes=list(nodes.values()), edges=edges)


def _label_from_name(path: str) -> str:
    """A node's label for a path the index holds no title for: its file name."""
    return path.rsplit("/", 1)[-1].replace(".md", "")


def _neighborhood_of_missing(
    path: str, *, depth: int, include_semantic: bool, max_nodes: int
) -> GraphView:
    """What :meth:`GraphFacet.get_neighborhood` answers for a path the index lacks.

    The traversal finds no metadata, links or similar notes for such a path,
    so it ends with the centre alone: labelled from its file name, an orphan
    when it is expanded (``depth`` of 1 or more), and cut by the node cap as
    the traversal and the semantic pass cut it.

    Args:
        path: The centre, in canonical spelling.
        depth: As :meth:`GraphFacet.get_neighborhood` takes it.
        include_semantic: As :meth:`GraphFacet.get_neighborhood` takes it.
        max_nodes: As :meth:`GraphFacet.get_neighborhood` takes it.

    Returns:
        The one-node view, or an empty truncated one when *max_nodes* allows
        no node.
    """
    if max_nodes <= 0:
        return GraphView(nodes=[], edges=[], truncated=True)
    node = GraphNode(
        id=path,
        label=_label_from_name(path),
        group="orphan" if depth > 0 else "note",
        folder="",
        backlink_count=0,
    )
    return GraphView(
        nodes=[node], edges=[], truncated=include_semantic and max_nodes <= 1
    )
