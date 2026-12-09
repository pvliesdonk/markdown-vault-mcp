"""Read the project's declared installation extras."""

import tomllib
from pathlib import Path


def extras() -> dict[str, list[str]]:
    """Return the optional dependencies from the project metadata."""
    path = Path(__file__).resolve().parents[2] / "pyproject.toml"
    with path.open("rb") as fh:
        result: dict[str, list[str]] = tomllib.load(fh)["project"][
            "optional-dependencies"
        ]
    return result
