"""The settings of the vault apps' page: its sandbox domain and what it may load.

How they reach a client is tested in ``test_server_apps.py``.
"""

from __future__ import annotations

import hashlib
import re

import pytest

from markdown_vault_mcp._server_apps import _SPA_SHELL_HTML
from markdown_vault_mcp._vault_apps import vault_app_resource_config

pytestmark = pytest.mark.small


def _set(monkeypatch: pytest.MonkeyPatch, **settings: str) -> None:
    for name, value in settings.items():
        monkeypatch.setenv(f"MARKDOWN_VAULT_MCP_{name}", value)


@pytest.mark.parametrize(
    ("base", "path", "endpoint"),
    [
        ("https://v.example.com", {}, "https://v.example.com/mcp"),
        (" https://v.example.com/ ", {}, "https://v.example.com/mcp"),
        ("https://v.example.com", {"HTTP_PATH": " "}, "https://v.example.com/mcp"),
        ("https://v.example.com", {"HTTP_PATH": "a/b/"}, "https://v.example.com/a/b"),
        ("https://v.example.com", {"HTTP_PATH": "/"}, "https://v.example.com/"),
    ],
    ids=["no path", "untidy", "blank path", "own path", "root"],
)
def test_the_domain_follows_the_address_a_client_connects_to(
    monkeypatch: pytest.MonkeyPatch, base: str, path: dict[str, str], endpoint: str
) -> None:
    """Claude serves the page from a domain named after a hash of that address."""
    _set(monkeypatch, BASE_URL=base, **path)
    digest = hashlib.sha256(endpoint.encode()).hexdigest()[:32]
    assert vault_app_resource_config().domain == f"{digest}.claudemcpcontent.com"


def test_a_domain_that_is_set_goes_before_the_computed_one(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _set(monkeypatch, BASE_URL="https://v.example.com", APP_DOMAIN=" example.com ")
    with caplog.at_level("INFO", logger="markdown_vault_mcp._vault_apps"):
        assert vault_app_resource_config().domain == "example.com"
    assert caplog.messages == ["apps_domain_resolved domain=example.com"]


@pytest.mark.parametrize("settings", [{}, {"BASE_URL": " ", "APP_DOMAIN": " "}])
def test_without_an_address_there_is_no_domain(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, str]
) -> None:
    """As over stdio, where no client connects to an address."""
    _set(monkeypatch, **settings)
    assert vault_app_resource_config().domain is None


def _origins(html: str) -> list[str]:
    """The origins that *html* loads something from.

    Only the attributes and the CSS that load something count. An address in a
    comment of a bundled library is no request.
    """
    loads = r"""<(?:link|script|img)\b[^>]*?\b(?:href|src)\s*=\s*["']|url\(\s*["']?"""
    return sorted(set(re.findall(rf"(?i)(?:{loads})(https?://[^/?#\"')]+)", html)))


def test_the_page_may_load_from_the_origins_it_needs_and_no_others() -> None:
    """A host blocks any other origin, without an error that anyone sees (#1181)."""
    csp = vault_app_resource_config().csp
    assert csp is not None
    needed = ["https://fonts.googleapis.com", "https://fonts.gstatic.com"]
    assert _origins(_SPA_SHELL_HTML) == needed
    assert csp.resource_domains == needed
