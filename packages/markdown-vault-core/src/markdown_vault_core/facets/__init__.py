"""Cohesive facets over the Vault composition root (#576 / #604).

Each facet is a thin view holding references to the collaborators it needs
(managers + coordinator), grouping the formerly-flat ``Vault`` surface
into ``reader`` / ``writer`` / ``graph`` / ``index``. The single ``Vault``
root owns one shared core and constructs the facets once, exposing them via
accessors of the same names (see the facet architecture in ``docs/design/design.md``).
"""

from markdown_vault_core.facets.graph import GraphFacet
from markdown_vault_core.facets.index import IndexFacet
from markdown_vault_core.facets.reader import ReaderFacet
from markdown_vault_core.facets.summarize import SummarizeFacet
from markdown_vault_core.facets.writer import WriterFacet

__all__ = ["GraphFacet", "IndexFacet", "ReaderFacet", "SummarizeFacet", "WriterFacet"]
