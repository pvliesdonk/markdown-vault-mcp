"""The markdown vault as a library, without a server."""

from importlib.metadata import PackageNotFoundError as _PackageNotFoundError
from importlib.metadata import version as _distribution_version

# The installed distribution's version, which the release flow stamps into
# pyproject.toml. The fallback covers an import from a source checkout that is
# not installed.
try:
    __version__ = _distribution_version("markdown-vault-core")
except _PackageNotFoundError:  # pragma: no cover - not installed
    __version__ = "0.0.0+unknown"
