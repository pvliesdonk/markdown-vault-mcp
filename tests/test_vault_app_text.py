"""The sources of the vault apps' page: what each part has to say.

No JavaScript runs here. A test looks for a line that decides something in the
source file of the part it belongs to, because in the page that is served the
bundled libraries hold many of the same words. ``test_vault_apps_spa.py`` checks
that the sources are assembled, ``test_server_apps.py`` how the page is served,
and ``test_vault_apps_accessibility.py`` runs it in a browser.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import markdown_vault_mcp
from markdown_vault_mcp._server_apps import _SPA_SHELL_HTML

pytestmark = pytest.mark.small

_SOURCES = Path(markdown_vault_mcp.__file__).parent / "static" / "spa"
_VIEWS = ("context.js", "browser.js", "graph.js", "note.js")


def _source(name: str) -> str:
    """The source file *name*, with each run of whitespace as one space."""
    folder = _SOURCES / "views" if name in _VIEWS else _SOURCES
    return " ".join((folder / name).read_text(encoding="utf-8").split())


def _markup_and_scripts() -> str:
    return " ".join(map(_source, ("shell.html", "core.js", *_VIEWS)))


# --- What the parts of the page share ---


def test_each_element_a_script_looks_up_is_in_the_page() -> None:
    page = _markup_and_scripts()
    made = set(re.findall(r'\bid="([\w-]+)"', page))
    lookup = r"(?:getElementById\('|makeSection\('|querySelector\('#)([\w-]+)'"
    assert set(re.findall(lookup, page)) <= made


def test_each_button_does_something() -> None:
    page = _markup_and_scripts()
    variables = {
        "fullscreenBtn": "fullscreenBtn",
        "browser-search-clear": "searchClear",
        "preview-toc-btn": "tocBtn",
    }
    idle = []
    for button in re.findall(r'<button[^>]*? id="([\w-]+)"', page):
        element = rf"(?:['#]{button}'\)|\b{variables.get(button, button)})"
        if not re.search(rf"{element}\??\.addEventListener\('click'", page):
            idle.append(button)
    # The tab bar listens for its buttons.
    assert idle == ["note-tab-btn"]
    assert "getElementById('tabBar').addEventListener('click'" in page


def test_each_function_a_part_calls_in_another_is_offered() -> None:
    page = _markup_and_scripts()
    offered = set(re.findall(r"window\.(\w+) = ", page))
    of_the_browser = {"addEventListener", "dispatchEvent"}
    assert set(re.findall(r"window\.(\w+)\(", page)) - of_the_browser <= offered


def test_the_stylesheet_and_the_page_name_the_same_classes() -> None:
    page = _markup_and_scripts()
    sheet = re.sub(r"/\*.*?\*/", "", _source("styles.css"))
    styled = set(re.findall(r"\.([a-z][\w-]*)", sheet))
    used = {
        name
        for names in re.findall(r"""class="([^"']*)""", page)
        for name in names.split()
    }
    # A solid line is how a legend line looks without a rule of its own. The
    # level of a heading is put after "toc-l" when the page runs.
    assert used - styled == {"lg-solid", "toc-l"}
    assert styled - set(re.findall(r"[\w-]+", page)) == {"toc-l2", "toc-l3"}


def test_each_variable_the_stylesheet_counts_on_is_set() -> None:
    """One with a fallback may come from the host or from a script."""
    sheet = re.sub(r"/\*.*?\*/", "", _source("styles.css"))
    set_here = set(re.findall(r"[{;] *(--[\w-]+):", sheet))
    assert set(re.findall(r"var\((--[\w-]+)\)", sheet)) <= set_here


def test_the_host_can_reach_each_handler_from_the_start() -> None:
    core = _source("core.js")
    connect = core.index("await app.connect();")
    for event in (
        "toolinput",
        "toolresult",
        "toolcancelled",
        "hostcontextchanged",
        "error",
        "teardown",
    ):
        assert core.index(f"app.on{event} = ") < connect


def test_the_views_can_read_the_result_of_a_tool() -> None:
    """The function is outside the views, and so in reach of each of them."""
    core = _source("core.js")
    assert core.index("function parseToolResult(") < core.index("/*@@FILE:views/")


def test_the_page_brings_its_libraries_along() -> None:
    """An Android webview cannot import a module while the page runs (#302)."""
    for library in ("vis-network", "marked", "dompurify"):
        assert re.search(rf"/\* {library}@[\d.]+ \(vendored\) \*/", _SPA_SHELL_HTML)
    assert '<script type="importmap">' in _SPA_SHELL_HTML
    assert 'from "@modelcontextprotocol/ext-apps";' in _SPA_SHELL_HTML
    assert "await import(" not in _SPA_SHELL_HTML


def test_the_page_is_the_assembled_source_with_the_libraries_filled_in() -> None:
    """``vendor_spa.py --check`` compares the source with a hash, not the page."""
    static = _SOURCES.parent
    source = (static / "app.src.html").read_text(encoding="utf-8").splitlines()
    page = iter((static / "app.html").read_text(encoding="utf-8").splitlines())
    own = [line for line in source if "https://unpkg.com/" not in line]
    assert len(source) - len(own) == 4
    # Each search goes on where the one before it stopped, so the order counts.
    assert [line for line in own if line not in page] == []


# --- What each part does ---


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            ["{ autoResize: true }"],
            id="the host learns the height of the page (#859)",
        ),
        pytest.param(
            [
                "applySizeMode(app.getHostContext() || ctx);",
                "const fixedHeight = !!cd && typeof cd.height === 'number';",
                "dataset.sizeMode = fixedHeight ? 'fixed' : 'flexible';",
            ],
            # From all the host said: a change of theme alone names no size.
            id="the size follows the frame the host gives (#859)",
        ),
        pytest.param(
            [
                "root.setProperty('--safe-top', (s?.top || 0) + 'px');",
                "root.setProperty('--safe-right', (s?.right || 0) + 'px');",
                "root.setProperty('--safe-bottom', (s?.bottom || 0) + 'px');",
                "root.setProperty('--safe-left', (s?.left || 0) + 'px');",
            ],
            id="the page stays clear of a notch (#859)",
        ),
        pytest.param(
            [
                "if (fullscreenAvailable && !isFullscreen"
                " && hostContext?.platform !== 'mobile')"
            ],
            # There is no reliable way back from it on a phone.
            id="the page does not fill the screen of a phone by itself (#859)",
        ),
        pytest.param(
            [
                "const mode = isFullscreen ? 'inline' : 'fullscreen';"
                " await app.requestDisplayMode({ mode });"
            ],
            id="the button switches to the full screen and back",
        ),
        pytest.param(
            [
                "applyDocumentTheme(ctx.theme);"
                " window.dispatchEvent(new CustomEvent('vault-theme-changed'"
            ],
            id="the page and its views follow the theme of the host",
        ),
        pytest.param(
            ["result.content.find(c => c.type === 'text')"],
            id="the result of a tool is read from its text",
        ),
        pytest.param(
            [
                "if (connected) { processToolInput(args); } else {",
                "pendingToolInput = args;",
                "if (pendingToolInput) { processToolInput(pendingToolInput);",
            ],
            id="what the host asks for before the connection is kept",
        ),
        pytest.param(
            [
                "} else { switchTab('browse'); if (typeof window.loadBrowser"
                " === 'function') window.loadBrowser(); }"
            ],
            id="without a request the page opens on Browse",
        ),
        pytest.param(
            ["window.navigateTo = function navigateTo(view, params = {}) { switchTab("],
            id="a view can open another view (#277)",
        ),
        pytest.param(
            [
                "const MAX_LEN = 4000;",
                "if (body.length > MAX_LEN) { body = body.slice(0, MAX_LEN) +",
                "await app.sendMessage({",
                "window.showToast('Sent to Claude');",
            ],
            id="a note that is sent is cut to a length, and the user is told (#277)",
        ),
        pytest.param(
            ["await app.updateModelContext({"],
            id="the model is told what is on the screen (#277)",
        ),
    ],
)
def test_the_core(lines: list[str]) -> None:
    core = _source("core.js")
    assert [line for line in lines if line not in core] == []


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(["name: 'app___vault_context', arguments: { path }"], id="tool"),
        pytest.param(
            [
                "const item = e.target.closest('[data-path]');",
                "loadContext(item.dataset.path);",
                """'<div class="link-item" data-path="' + escapeHtml(bl.source_path)""",
                """'<div class="link-item" data-path="' + escapeHtml(ol.target_path)""",
                """'<div class="link-item" data-path="' + escapeHtml(p)""",
                """'<div class="sim-item" data-path="' + escapeHtml(s.path)""",
            ],
            id="a click on a note opens it",
        ),
        pytest.param(
            ["""missing ? '<span class="li-missing">missing</span>'"""],
            id="a link to a note that is not there is marked",
        ),
        pytest.param(
            ["await navigator.clipboard.writeText(currentContextPath);"],
            id="the path can be copied",
        ),
        pytest.param(
            [
                "window.navigateTo('graph', { path: currentContextPath });",
                "window.navigateTo('browse', { path: currentContextPath });",
            ],
            id="the note opens in the other views (#277)",
        ),
        pytest.param(["window.sendToLLM(d.path, "], id="the note can be sent (#277)"),
        pytest.param(
            ["window.updateContext('context card', path, "],
            id="the model is told of the note (#277)",
        ),
    ],
)
def test_the_context_card(lines: list[str]) -> None:
    view = _source("context.js")
    assert [line for line in lines if line not in view] == []


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            ["name: 'app___vault_list', arguments: { folder: folder || null }"],
            id="tool for the tree",
        ),
        pytest.param(
            ["name: 'app___vault_search', arguments: { query, mode: 'hybrid'"],
            id="tool for a search",
        ),
        pytest.param(
            [
                "noteDiv.addEventListener('click', () => window.loadPreview(n.path));",
                "div.addEventListener('click', () => window.loadPreview(r.path));",
            ],
            id="a click on a note opens it",
        ),
    ],
)
def test_the_browser(lines: list[str]) -> None:
    view = _source("browser.js")
    assert [line for line in lines if line not in view] == []


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            [
                "name: 'app___vault_graph_neighborhood', arguments:"
                " { path, depth: 1, include_semantic: semanticEnabled }",
                "semanticEnabled = !semanticEnabled;",
                "btn.classList.toggle('active', semanticEnabled);",
            ],
            id="the neighbours of a note, with similar ones when asked",
        ),
        pytest.param(
            [
                "name: 'app___vault_graph_hubs', arguments: {}",
                "} else { await loadHubs();",
            ],
            id="without a note the most linked ones",
        ),
        pytest.param(
            ["if (!nodesDS || !edgesDS) return; // vis CDN failed to load"],
            id="a graph library that did not load breaks nothing",
        ),
        pytest.param(
            [
                "network = new vis.Network(container,"
                " { nodes: nodesDS, edges: edgesDS }, options);",
                "title: n.label + (n.folder ? ' (' + n.folder + ')' : '')",
            ],
            id="the notes are drawn, each with a tooltip",
        ),
        pytest.param(
            ["network.on('click', ", "await expandNode(nodeId);"],
            id="a click adds the neighbours",
        ),
        pytest.param(
            [
                "name: 'app___vault_context', arguments: { path: nodeId }",
                "showMiniCard(nodeId);",
                "window.navigateTo('context', { path: nodeId });",
                "window.navigateTo('browse', { path: nodeId });",
            ],
            id="a click shows a card that leads to the other views (#277)",
        ),
        pytest.param(
            ["network.on('doubleClick', ", "loadGraph(nodeId);"],
            id="a double click starts again from the note",
        ),
        pytest.param(
            [
                "probe.style.color = `var(${name}, ${fallback})`;"
                " return getComputedStyle(probe).color;",
                "v('--accent', ",
                "v('--edge', ",
            ],
            # A canvas cannot read a color that is named by another variable:
            # the graph was black in Claude Desktop.
            id="the colors come from the page, worked out by the browser (#856)",
        ),
        pytest.param(
            ["window.addEventListener('vault-theme-changed', refreshColors);"],
            id="the colors follow the theme",
        ),
        pytest.param(
            [
                "d === 0) { u = { id: n.id, shape: 'box'",
                "color: { background: c.accent, border: c.accent }",
            ],
            id="the note in the middle has the accent color",
        ),
        pytest.param(
            [
                "if (_semanticMatch(n.id)) { u = {",
                "borderDashes: [4, 3] }, color:"
                " { background: c.accentSoft, border: c.accent }",
            ],
            id="a note that is only similar has a dashed border",
        ),
        pytest.param(
            [
                "shape: 'dot', value: Math.max(n._backlinks, 1)",
                "n._group === 'orphan' ? { borderDashes: [5, 5] } : {}",
            ],
            id="a note further away is a dot, sized by its backlinks",
        ),
        pytest.param(
            [
                "const bc = n.backlink_count || 0;",
                "_folderColor: n.group === 'orphan' ? '#94a3b8'"
                " : _folderColor(n.folder), _backlinks: bc,",
                "const folder = n._folderColor || _folderColor(n._folder);",
                "background: c.panel, border: folder }",
                "background: folder, border: c.edge }",
            ],
            id="the notes of a folder share a color",
        ),
        pytest.param(
            [
                "return d <= 1 || n._group === 'hub' || _zoomedIn"
                " || n.id === _hoveredId;",
                "label: labelVisible(n) ? n._label : ''",
            ],
            id="which notes show their title",
        ),
        pytest.param(
            [
                "const LABEL_ZOOM_THRESHOLD = 1.35;",
                "params.scale >= LABEL_ZOOM_THRESHOLD;",
                "if (zoomed !== _zoomedIn) { _zoomedIn = zoomed; applyLOD(); }",
                "drawThreshold: 6",
            ],
            id="zooming in shows the other titles",
        ),
        pytest.param(
            [
                "network.on('hoverNode', (params) =>"
                " { _hoveredId = params.node; applyLOD(); });",
                "network.on('blurNode', () => { _hoveredId = null; applyLOD(); });",
            ],
            id="pointing at a note shows its title",
        ),
        pytest.param(
            [
                "if (type === 'semantic') { return { color:"
                " { color: c.accent, opacity: 0.75 }, dashes: [5, 4]"
            ],
            id="a line for similar notes is dashed, in the accent color",
        ),
        pytest.param(
            [
                "const far = depthMax >= 2;",
                "opacity: far ? 0.5 : 1 }",
                "width: far ? 1 : 1.6 }",
            ],
            id="a line further away fades",
        ),
        pytest.param(
            [
                "network.moveTo({ scale: network.getScale() * 1.3 });",
                "network.moveTo({ scale: network.getScale() / 1.3 });",
            ],
            id="the buttons zoom",
        ),
        pytest.param(
            ["_depths = computeDepths();", "applyLOD(); updateCountChip(); }"],
            id="new notes get their look and are counted",
        ),
        pytest.param(
            ["getElementById('graph-legend')?.classList.toggle('open');"],
            id="the legend opens on a narrow page",
        ),
        pytest.param(
            ["window.sendToLLM(center, summary);"], id="the graph can be sent (#277)"
        ),
        pytest.param(
            ["await app.requestDisplayMode({ mode: 'fullscreen' });"],
            id="the graph can fill the screen",
        ),
        pytest.param(
            ["window.updateContext('graph explorer', path, "],
            id="the model is told of the graph (#277)",
        ),
        pytest.param(
            [
                "if (currentPath && currentPath !== graphCenterPath)"
                " { loadGraph(currentPath);"
            ],
            id="the graph starts from the note of the other views",
        ),
    ],
)
def test_the_graph(lines: list[str]) -> None:
    view = _source("graph.js")
    assert [line for line in lines if line not in view] == []


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            [
                "name: 'app___vault_read', arguments: { path }",
                "Note not found",
                "console.error('note preview render failed for %s', path, err);",
            ],
            id="the note, or why it is not there",
        ),
        pytest.param(
            [
                "const body = stripFrontmatter(data.content);",
                "rendered = marked.parse(body);",
                "rendered = DOMPurify.sanitize(rendered);",
            ],
            id="the text, without the frontmatter and made safe",
        ),
        pytest.param(
            [
                "previewEl.querySelector('.preview-content')",
                "contentEl.querySelectorAll('h1, h2, h3')",
                "getElementById('preview-toc-btn').style.display = 'none';",
            ],
            id="the contents come from the headings, and need one",
        ),
        pytest.param(
            [
                # Without the first call, the click also closes what it opens.
                "e.stopPropagation(); tocEl.hidden = !tocEl.hidden;",
                "?.scrollIntoView({",
                "!e.target.closest('.preview-toc-wrap')) toc.hidden = true;",
                "window.addEventListener('vault-tab-changed', () =>"
                " { const toc = document.getElementById('preview-toc');"
                " if (toc) toc.hidden = true; });",
            ],
            id="the contents open, lead to a heading and close",
        ),
        pytest.param(
            [
                "Object.entries(fm).filter(([k]) => k !== 'tags');",
                "i >= PROPS_SHOWN ? ' prop-extra' : ''",
                """<div class="preview-props collapsed" id="preview-props">""",
                "open ? 'Show less' : ('Show ' +",
            ],
            id="the frontmatter without the tags, the first few open",
        ),
        pytest.param(
            [
                "if (Array.isArray(t)) return t.map(String);",
                r"if (typeof t === 'string') return t.split(/[,\s]+/)",
                "i >= TAGS_SHOWN ? ' tag-extra' : ''",
                """<div class="preview-tags collapsed" id="preview-tags">""",
                "open ? 'Show less' : ('+' +",
            ],
            id="the tags from a list or a text, the first few open",
        ),
        pytest.param(
            [
                "copyToClipboard(data.content || '', ",
                "copyToClipboard(data.path || path, ",
                "labelEl.textContent = doneText; setTimeout(() =>"
                " { labelEl.textContent = restoreText; }, 1500);",
                "console.warn('clipboard write failed', err);"
                " window.showToast('Copy failed');",
            ],
            id="the note and its path can be copied, and the user is told",
        ),
        pytest.param(
            [
                "switchTab('browse');",
                "window.navigateTo('context', { path: data.path });",
                "window.navigateTo('graph', { path: data.path });",
            ],
            id="the note opens in the other views (#277)",
        ),
        pytest.param(
            ["window.sendToLLM(data.path, data.content || '');"],
            id="the note can be sent (#277)",
        ),
        pytest.param(
            ["""<button class="edit-btn-disabled" title="Coming soon" disabled>"""],
            id="the note cannot be edited yet",
        ),
        pytest.param(
            ["window.updateContext('browser', path, "],
            id="the model is told of the note (#277)",
        ),
        pytest.param(
            [
                "const switchToNote = e.detail.view !== 'browse';",
                "if (switchToNote) switchTab('note');",
            ],
            id="a request for Browse stays on Browse",
        ),
    ],
)
def test_the_note(lines: list[str]) -> None:
    view = _source("note.js")
    assert [line for line in lines if line not in view] == []


@pytest.mark.parametrize("name", ["core.js", *_VIEWS])
def test_text_from_the_vault_cannot_become_markup(name: str) -> None:
    source = _source(name)
    if name == "core.js":
        assert "d.textContent = s; return d.innerHTML;" in source
    elif name == "graph.js":
        assert "'<h4>' + escHtml(data.title || nodeId) + '</h4>'" in source
    else:
        for raw, escaped in (("&", "&amp;"), ("<", "&lt;"), ('"', "&quot;")):
            assert f".replace(/{raw}/g, '{escaped}')" in source


def test_the_note_hides_the_frontmatter_that_the_server_reads() -> None:
    """A first line of exactly ``---``, up to the next one (OKF 0.3 §4, #2452).

    A byte order mark may go before it. The pattern in the page is a valid
    Python pattern too, so it runs here.
    """
    found = re.search(
        r"function stripFrontmatter\(text\) \{ return String\(text \|\| ''\)"
        r"\.replace\(/(.+?)/, ''\);",
        _source("note.js"),
    )
    assert found is not None
    strip = re.compile(found.group(1))
    assert strip.sub("", "---\ntype: N\n---\n# Body\n", count=1) == "# Body\n"
    assert strip.sub("", "\ufeff---\r\nx: 1\r\n---\r\nB", count=1) == "B"
    for kept in (
        "\n---\nx: 1\n---\nB",
        "--- \nx: 1\n---\nB",
        "---\nx: 1\n--- \nB",
        "----\nx\n----\nB",
    ):
        assert strip.sub("", kept, count=1) == kept


# --- The markup ---


def test_the_page_has_a_tab_for_each_view() -> None:
    shell = _source("shell.html")
    bar = shell[shell.index('id="tabBar"') : shell.index('id="panel-context"')]
    tabs = re.findall(r'<button data-tab="(\w+)"', bar)
    assert tabs == ["context", "graph", "browse", "note"]
    assert re.findall(r'id="panel-\w+" data-tab="(\w+)"', shell) == tabs


def test_the_card_and_the_search_field_have_a_name() -> None:
    """Also before a note is chosen, for a reader that hears the page."""
    shell = _source("shell.html")
    assert '<h2 id="ctx-title">Context</h2>' in shell
    [field] = re.findall(r'<input [^>]*id="browser-search-input"[^>]*>', shell)
    assert 'aria-label="Search vault"' in field


def test_the_legend_says_what_the_graph_draws() -> None:
    legend = _source("shell.html").partition('id="graph-legend">')[2]
    assert re.findall(r'<span class="(lg-[^"]+)"></span>([^<]+)<', legend) == [
        ("lg-line lg-solid", "wikilink"),
        ("lg-line lg-dashed", "semantic"),
        ("lg-pill lg-focus", "focus note"),
        ("lg-pill lg-linked", "linked note"),
        ("lg-dot", "more (hover)"),
    ]


# --- The colors and the layout ---


def _rule(selector: str) -> dict[str, str]:
    """The declarations of the first rule for *selector* in the stylesheet."""
    sheet = re.sub(r"/\*.*?\*/", "", _source("styles.css"))
    found = re.search(rf"(?:^|[{{}}]) *{re.escape(selector)} \{{([^}}]*)\}}", sheet)
    assert found is not None, selector
    pairs = (line.split(":", 1) for line in found.group(1).split(";") if line.strip())
    return {name.strip(): value.strip() for name, value in pairs}


_HOST_COLORS = {
    "--panel": "--color-background-primary",
    "--panel-2": "--color-background-secondary",
    "--ink": "--color-text-primary",
    "--ink-2": "--color-text-secondary",
    "--muted": "--color-text-tertiary",
    "--border": "--color-border-primary",
    "--border-2": "--color-border-secondary",
    "--edge": "--color-border-primary",
    "--warn": "--color-text-danger",
}


@pytest.mark.parametrize(
    ("theme", "fallbacks"),
    [
        pytest.param(
            ":root",
            "#fbf8f1 #f2ecdf #2a2620 #5c5446 #928975 #e4dbc9 #efe8d9 #d3c7ad #b4472c",
            id="light",
        ),
        pytest.param(
            '[data-theme="dark"]',
            "#252118 #2e281d #ece4d4 #bcb29c #8f8571 #39311f #433a26 #4c4230 #e08163",
            id="dark",
        ),
    ],
)
def test_the_colors_follow_the_host(theme: str, fallbacks: str) -> None:
    colors = _rule(theme)
    expected = {
        name: f"var({host}, {fallback})"
        for (name, host), fallback in zip(
            _HOST_COLORS.items(), fallbacks.split(), strict=True
        )
    }
    assert {name: colors[name] for name in _HOST_COLORS} == expected


@pytest.mark.parametrize(
    ("theme", "accents"),
    [
        pytest.param(
            ":root",
            {"": "#b25a35", "-ink": "#ffffff", "-soft": "#f3e4d8"},
            marks=pytest.mark.xfail(
                strict=True, reason="a comment swallows the light accent (#3163)"
            ),
            id="light",
        ),
        pytest.param(
            '[data-theme="dark"]',
            {"": "#d68a5f", "-ink": "#241a12", "-soft": "#39291d"},
            id="dark",
        ),
    ],
)
def test_the_accent_is_the_color_of_the_page_itself(
    theme: str, accents: dict[str, str]
) -> None:
    """It once came from the host, and links and buttons went blue."""
    colors = _rule(theme)
    assert {name: colors.get(f"--accent{name}") for name in accents} == accents


def test_no_color_is_taken_from_the_host_for_its_meaning() -> None:
    page = _source("styles.css") + _markup_and_scripts()
    assert "--color-text-info" not in page
    assert "--color-text-inverse" not in page


@pytest.mark.parametrize(
    ("selector", "declarations"),
    [
        (".action-btn", {"background": "var(--accent)", "color": "var(--accent-ink)"}),
        (".action-btn.active", {"background": "var(--accent-soft)"}),
        (".li-dot", {"background": "var(--accent)"}),
        (".li-dot--warn", {"background": "var(--warn)"}),
        ("body", {"font-family": "var(--font-body)", "height": "100vh"}),
        (".preview-title", {"font-family": "var(--font-head)"}),
        (".preview-path", {"font": "500 11px/1.4 var(--font-mono)"}),
        (".preview-props.collapsed .prop-extra", {"display": "none"}),
        (".preview-tags.collapsed .tag-extra", {"display": "none"}),
        # A frame that grows with the page: a fixed height would stay as small as
        # the frame happens to be (#859).
        ('html[data-size-mode="flexible"] body', {"height": "auto"}),
        ('html[data-size-mode="flexible"] .app-container', {"height": "auto"}),
        (
            ".app-container",
            {
                "padding": "var(--safe-top, 0px) var(--safe-right, 0px)"
                " var(--safe-bottom, 0px) var(--safe-left, 0px)"
            },
        ),
        (
            "#graph-container",
            {"background-image": "radial-gradient(var(--edge) 1px, transparent 1px)"},
        ),
    ],
)
def test_the_look_of_a_part(selector: str, declarations: dict[str, str]) -> None:
    rule = _rule(selector)
    assert {name: rule.get(name) for name in declarations} == declarations
