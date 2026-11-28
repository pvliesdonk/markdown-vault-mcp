"""Note-save event subscription boundaries."""

import os
from pathlib import Path

import pytest

from markdown_vault_mcp._events import NoteSaved, _directory


@pytest.mark.parametrize(
    "directory",
    [
        "",
        ".",
        "/",
        "/Projects",
        "..",
        "../x",
        "Projects/../Other",
        "a//b",
        "a\x00b",
    ],
)
def test_invalid_directory(directory: str) -> None:
    with pytest.raises(ValueError):
        _directory(directory)


def test_directory_matches_path_components() -> None:
    event = NoteSaved(path="Projects/2026/x.md", operation="write")
    assert event.for_subscription() is not None
    assert event.for_subscription(_directory("Projects/")) is not None
    assert event.for_subscription("Projects-old") is None
    assert event.for_subscription("projects") is None


def test_stored_path_retains_missing_target_name(tmp_path: Path) -> None:
    from markdown_vault_mcp.utils.fs import stored_path

    (tmp_path / "Projects").mkdir()
    assert stored_path(tmp_path, "Projects/Note.md") == "Projects/Note.md"


@pytest.fixture
def http_server(tmp_path):
    from markdown_vault_mcp.config import ProjectConfig
    from markdown_vault_mcp.server import make_server

    return make_server(
        transport="http",
        config=ProjectConfig(
            source_dir=tmp_path,
            embedding_provider=None,
            attachment_extensions=["png"],
            write_protect_existing=False,
        ),
        configure_logging=False,
    )


@pytest.mark.asyncio
async def test_removal_events_discovery_and_directory_scopes(http_server, tmp_path):
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, list_events, poll_events_mcp

    from tests.fixtures.cli_http import serve_http

    for folder, name in (("A", "one.md"), ("A", "two.md"), ("A", "delete.md")):
        (tmp_path / folder).mkdir(exist_ok=True)
        (tmp_path / folder / name).write_text("before")
    with serve_http(http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            catalog = {event.name: event for event in await list_events(client)}
            for name, keys in (
                ("deleted", {"path"}),
                ("renamed", {"old_path", "new_path"}),
            ):
                event = catalog[f"vault.note.{name}"]
                assert set(event.delivery) == {"poll", "push"}
                assert "directory" in event.input_schema["properties"]
                assert set(event.payload_schema["properties"]) == keys
            deleted = await poll_events_mcp(client, "vault.note.deleted")
            renamed = await poll_events_mcp(client, "vault.note.renamed")
            await client.call_tool("delete", {"path": "A/delete.md"})
            await client.call_tool(
                "rename", {"old_path": "./A/one.md", "new_path": "B/one.md"}
            )
            await client.call_tool(
                "rename", {"old_path": "A/two.md", "new_path": "A/three.md"}
            )
            for directory, expected in (
                ("A", 2),
                ("B", 1),
                ("C", 0),
                (None, 2),
                ("a", 0),
            ):
                arguments = {"directory": directory} if directory else None
                batch = await poll_events_mcp(
                    client, "vault.note.renamed", arguments, cursor=renamed.cursor
                )
                assert len(batch.events) == expected
                if directory == "B":
                    assert batch.events[0].data == {
                        "old_path": "A/one.md",
                        "new_path": "B/one.md",
                    }
            for directory, expected in (
                ("A", [{"path": "A/delete.md"}]),
                ("A-old", []),
                (None, [{"path": "A/delete.md"}]),
            ):
                arguments = {"directory": directory} if directory else None
                batch = await poll_events_mcp(
                    client, "vault.note.deleted", arguments, cursor=deleted.cursor
                )
                assert [event.data for event in batch.events] == expected


@pytest.mark.asyncio
async def test_http_discovery_poll_and_save_boundaries(http_server, tmp_path):
    from contextlib import aclosing

    from fastmcp import Client
    from fastmcp.exceptions import ToolError
    from fastmcp_events import (
        EventsClientExtension,
        list_events,
        poll_events_mcp,
        subscribe_events,
    )
    from mcp.shared.exceptions import MCPError

    from tests.fixtures.cli_http import serve_http

    (tmp_path / "Projects").mkdir()
    for suffix in ("bin", "txt", "md"):
        target = tmp_path / "Projects" / f"target.{suffix}"
        target.write_text("before")
        (tmp_path / f"alias-{suffix}.md").symlink_to(target)

    with serve_http(http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            catalog = await list_events(client)
            event = next(e for e in catalog if e.name == "vault.note.saved")
            assert set(event.delivery) == {"poll", "push"}
            assert "directory" in event.input_schema["properties"]
            assert set(event.payload_schema["properties"]) == {"path", "operation"}
            initial = await poll_events_mcp(client, event.name)
            assert not initial.events and initial.cursor
            for suffix in ("bin", "txt", "md"):
                result = await client.call_tool(
                    "write", {"path": f"alias-{suffix}.md", "content": "saved"}
                )
                assert not result.is_error
                assert (
                    tmp_path / "Projects" / f"target.{suffix}"
                ).read_text() == "saved"
            result = await client.call_tool("read", {"path": "Projects/target.md"})
            assert "saved" in str(result.content)
            await client.call_tool(
                "write", {"path": "Projects/plan.md", "content": "one"}
            )
            await client.call_tool(
                "edit",
                {"path": "Projects/plan.md", "old_text": "one", "new_text": "two"},
            )
            await client.call_tool(
                "append", {"path": "Projects/plan.md", "content": "three"}
            )
            await client.call_tool(
                "write", {"path": "./Projects/2026/x.md", "content": "same"}
            )
            await client.call_tool(
                "write", {"path": "./Projects/2026/x.md", "content": "same"}
            )
            await client.call_tool(
                "append",
                {
                    "path": "Projects/new.md",
                    "content": "new",
                    "create_if_missing": True,
                },
            )
            await client.call_tool(
                "write", {"path": "Projects-old/plan.md", "content": "other"}
            )
            await client.call_tool(
                "write", {"path": "Projects/a.png", "content_base64": "aGk="}
            )
            with pytest.raises(ToolError):
                await client.call_tool(
                    "edit",
                    {"path": "Projects/plan.md", "old_text": "absent", "new_text": "x"},
                )
            batch = await poll_events_mcp(
                client, event.name, {"directory": "Projects/"}, cursor=initial.cursor
            )
            assert [(e.data["path"], e.data["operation"]) for e in batch.events] == [
                ("Projects/target.md", "write"),
                ("Projects/plan.md", "write"),
                ("Projects/plan.md", "edit"),
                ("Projects/plan.md", "append"),
                ("Projects/2026/x.md", "write"),
                ("Projects/2026/x.md", "write"),
                ("Projects/new.md", "append"),
            ]
            all_events = await poll_events_mcp(
                client, event.name, cursor=initial.cursor
            )
            assert all_events.events[-1].data == {
                "path": "Projects-old/plan.md",
                "operation": "write",
            }
            for cursor in (None, initial.cursor):
                with pytest.raises(MCPError) as exc:
                    await poll_events_mcp(
                        client, event.name, {"directory": "../x"}, cursor=cursor
                    )
                assert exc.value.error.code == -32602
            async with aclosing(
                subscribe_events(
                    client, event.name, {"directory": "../x"}, delivery="push"
                ).__aiter__()
            ) as stream:
                with pytest.raises(MCPError) as exc:
                    await anext(stream)
                assert exc.value.error.code == -32602


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "directory",
    [
        "Projects",
        pytest.param(
            r"team\drafts",
            marks=pytest.mark.skipif(os.name != "posix", reason="POSIX folder name"),
        ),
    ],
)
async def test_push_receives_later_save(http_server, directory):
    import asyncio
    from contextlib import aclosing

    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, subscribe_events

    from tests.fixtures.cli_http import serve_http

    with serve_http(http_server.http_app()) as origin:
        async with (
            Client(f"{origin}/mcp", extensions=[EventsClientExtension()]) as subscriber,
            Client(f"{origin}/mcp") as writer,
        ):
            subscription = subscribe_events(
                subscriber,
                "vault.note.saved",
                {"directory": directory},
                delivery="push",
            )
            async with aclosing(subscription.__aiter__()) as stream:
                pending = asyncio.create_task(anext(stream))
                async with asyncio.timeout(5):
                    while subscription.cursor is None and not pending.done():
                        await asyncio.sleep(0.01)
                    await writer.call_tool(
                        "write", {"path": "other/after.md", "content": "other"}
                    )
                    await writer.call_tool(
                        "write", {"path": f"{directory}/after.md", "content": "after"}
                    )
                    occurrence = await pending
                assert occurrence.data == {
                    "path": f"{directory}/after.md",
                    "operation": "write",
                }


@pytest.fixture
def small_retention_server(tmp_path, monkeypatch):
    from markdown_vault_mcp import _events
    from markdown_vault_mcp.config import ProjectConfig
    from markdown_vault_mcp.server import make_server

    monkeypatch.setattr(_events, "_RETENTION", 2)
    return make_server(
        transport="http",
        config=ProjectConfig(source_dir=tmp_path, embedding_provider=None),
        configure_logging=False,
    )


@pytest.mark.asyncio
async def test_retention_gap(small_retention_server):
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from tests.fixtures.cli_http import serve_http

    with serve_http(small_retention_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            initial = await poll_events_mcp(client, "vault.note.saved")
            for name in ("a.md", "b.md", "c.md"):
                await client.call_tool("write", {"path": name, "content": name})
            gap = await poll_events_mcp(
                client, "vault.note.saved", cursor=initial.cursor
            )
            assert gap.truncated is True
            assert [e.data["path"] for e in gap.events] == ["b.md", "c.md"]


@pytest.mark.parametrize("transport", ["stdio", "sse"])
def test_events_only_registered_for_http(tmp_path, transport):
    from fastmcp_events import EventsExtension

    from markdown_vault_mcp.config import ProjectConfig
    from markdown_vault_mcp.server import make_server

    server = make_server(
        transport=transport,
        config=ProjectConfig(source_dir=tmp_path, embedding_provider=None),
        configure_logging=False,
    )
    assert not any(
        isinstance(ext, EventsExtension) for ext in server._extensions.values()
    )


@pytest.mark.asyncio
async def test_direct_library_mutation_does_not_emit(http_server, tmp_path):
    import asyncio

    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from markdown_vault_mcp.domain import get_vault_singleton
    from tests.fixtures.cli_http import serve_http

    with serve_http(http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            initial = await poll_events_mcp(client, "vault.note.saved")
            deleted = await poll_events_mcp(client, "vault.note.deleted")
            renamed = await poll_events_mcp(client, "vault.note.renamed")
            await asyncio.to_thread(
                get_vault_singleton().writer.write, "direct.md", "direct"
            )
            assert (tmp_path / "direct.md").read_text() == "direct"
            batch = await poll_events_mcp(
                client, "vault.note.saved", cursor=initial.cursor
            )
            assert not batch.events
            await asyncio.to_thread(
                get_vault_singleton().writer.rename, "direct.md", "moved.md"
            )
            await asyncio.to_thread(get_vault_singleton().writer.delete, "moved.md")
            assert not (
                await poll_events_mcp(
                    client, "vault.note.renamed", cursor=renamed.cursor
                )
            ).events
            assert not (
                await poll_events_mcp(
                    client, "vault.note.deleted", cursor=deleted.cursor
                )
            ).events


@pytest.fixture
def authenticated_server(tmp_path):
    from markdown_vault_mcp.config import ProjectConfig
    from markdown_vault_mcp.config_sections.server import ServerConfig
    from markdown_vault_mcp.server import make_server

    return make_server(
        transport="http",
        config=ProjectConfig(
            source_dir=tmp_path,
            embedding_provider=None,
            server=ServerConfig(bearer_token="synthetic-secret"),
        ),
        configure_logging=False,
    )


@pytest.mark.asyncio
async def test_bearer_auth_gates_events(authenticated_server):
    import httpx
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, list_events, poll_events_mcp

    from tests.fixtures.cli_http import serve_http

    with serve_http(authenticated_server.http_app()) as origin:
        async with httpx.AsyncClient(base_url=origin, trust_env=False) as unauthorized:
            response = await unauthorized.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "events/poll", "params": {}},
            )
            assert response.status_code == 401
        async with Client(
            f"{origin}/mcp",
            auth="synthetic-secret",
            extensions=[EventsClientExtension()],
        ) as client:
            assert any(e.name == "vault.note.saved" for e in await list_events(client))
            assert (await poll_events_mcp(client, "vault.note.saved")).cursor


@pytest.mark.asyncio
async def test_saved_path_survives_symlink_retarget(http_server, tmp_path, monkeypatch):
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from markdown_vault_mcp.managers._write_notifier import WriteNotifier
    from tests.fixtures.cli_http import serve_http

    (tmp_path / "first").mkdir()
    (tmp_path / "second").mkdir()
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "first", target_is_directory=True)
    original = WriteNotifier.fire

    def retarget_after_write(self, abs_path, content, operation):
        original(self, abs_path, content, operation)
        link.unlink()
        link.symlink_to(tmp_path / "second", target_is_directory=True)

    monkeypatch.setattr(WriteNotifier, "fire", retarget_after_write)
    with serve_http(http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            initial = await poll_events_mcp(client, "vault.note.saved")
            await client.call_tool(
                "write", {"path": "link/note.md", "content": "saved"}
            )
            batch = await poll_events_mcp(
                client,
                "vault.note.saved",
                {"directory": "first"},
                cursor=initial.cursor,
            )
            assert [event.data for event in batch.events] == [
                {"path": "first/note.md", "operation": "write"}
            ]
    assert (tmp_path / "first/note.md").read_text() == "saved"


@pytest.mark.asyncio
async def test_case_variant_save_reports_stored_path(http_server, tmp_path):
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from tests.fixtures.cli_http import serve_http

    folder = tmp_path / "Projects"
    folder.mkdir()
    (folder / "Plan.md").write_text("before")
    if not (tmp_path / "projects" / "plan.md").exists():
        pytest.skip("requires a case-insensitive filesystem")

    with serve_http(http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            initial = await poll_events_mcp(client, "vault.note.saved")
            await client.call_tool(
                "write", {"path": "projects/plan.md", "content": "saved"}
            )
            for directory, expected in (
                ("Projects", ["Projects/Plan.md"]),
                ("projects", []),
            ):
                batch = await poll_events_mcp(
                    client,
                    "vault.note.saved",
                    {"directory": directory},
                    cursor=initial.cursor,
                )
                assert [event.data["path"] for event in batch.events] == expected
    assert (folder / "Plan.md").read_text() == "saved"


@pytest.mark.asyncio
async def test_distinct_case_names_stay_distinct(http_server, tmp_path):
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from tests.fixtures.cli_http import serve_http

    (tmp_path / "Projects").mkdir()
    if (tmp_path / "projects").exists():
        pytest.skip("requires a case-sensitive filesystem")
    (tmp_path / "projects").mkdir()
    for folder in ("Projects", "projects"):
        (tmp_path / folder / "Plan.md").write_text("before")
    with serve_http(http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            initial = await poll_events_mcp(client, "vault.note.saved")
            for folder in ("Projects", "projects"):
                await client.call_tool(
                    "write", {"path": f"{folder}/Plan.md", "content": folder}
                )
            for folder in ("Projects", "projects"):
                batch = await poll_events_mcp(
                    client,
                    "vault.note.saved",
                    {"directory": folder},
                    cursor=initial.cursor,
                )
                assert [event.data["path"] for event in batch.events] == [
                    f"{folder}/Plan.md"
                ]


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["write", "rename"])
async def test_stored_name_discovery_failure_does_not_fail_mutation(
    http_server, tmp_path, monkeypatch, operation
):
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from markdown_vault_mcp.utils import fs
    from tests.fixtures.cli_http import serve_http

    original_scandir = os.scandir

    def fail_discovery(path):
        if Path(path) == tmp_path.resolve():
            raise PermissionError("synthetic listing failure")
        return original_scandir(path)

    monkeypatch.setattr(fs.os, "scandir", fail_discovery)
    if operation != "write":
        (tmp_path / "note.md").write_text("before")
    event_name = {
        "write": "vault.note.saved",
        "rename": "vault.note.renamed",
    }[operation]
    arguments = {
        "write": {"path": "note.md", "content": "saved"},
        "rename": {"old_path": "note.md", "new_path": "moved.md"},
    }
    expected = {
        "write": {"path": "note.md", "operation": "write"},
        "rename": {"old_path": "note.md", "new_path": "moved.md"},
    }
    with serve_http(http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            initial = await poll_events_mcp(client, event_name)
            result = await client.call_tool(operation, arguments[operation])
            assert not result.is_error
            batch = await poll_events_mcp(client, event_name, cursor=initial.cursor)
            assert [event.data for event in batch.events] == [expected[operation]]
    if operation == "write":
        assert (tmp_path / "note.md").read_text() == "saved"
    else:
        assert (tmp_path / "moved.md").read_text() == "before"


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["delete", "rename"])
async def test_unexpected_stored_name_failure_does_not_fail_removal(
    http_server, tmp_path, monkeypatch, operation
):
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from markdown_vault_mcp.managers import document
    from tests.fixtures.cli_http import serve_http

    def fail_discovery(*_):
        raise RuntimeError("synthetic discovery failure")

    monkeypatch.setattr(document, "stored_path", fail_discovery)
    (tmp_path / "note.md").write_text("before")
    event_name = f"vault.note.{'deleted' if operation == 'delete' else 'renamed'}"
    arguments = (
        {"path": "note.md"}
        if operation == "delete"
        else {"old_path": "note.md", "new_path": "moved.md"}
    )
    with serve_http(http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            initial = await poll_events_mcp(client, event_name)
            assert not (await client.call_tool(operation, arguments)).is_error
            batch = await poll_events_mcp(client, event_name, cursor=initial.cursor)
            assert [event.data for event in batch.events] == [arguments]
    assert not (tmp_path / "note.md").exists()
    assert (tmp_path / "moved.md").exists() == (operation == "rename")


@pytest.fixture
def symlinked_root_server(tmp_path):
    from markdown_vault_mcp.config import ProjectConfig
    from markdown_vault_mcp.server import make_server

    outer = tmp_path / "outer"
    inner = outer / "inner"
    inner.mkdir(parents=True)
    alias = tmp_path / "alias"
    alias.symlink_to(inner, target_is_directory=True)
    server = make_server(
        transport="http",
        config=ProjectConfig(source_dir=alias, embedding_provider=None),
        configure_logging=False,
    )
    return server, alias, outer, inner


@pytest.mark.asyncio
async def test_saved_path_survives_vault_root_retarget(
    symlinked_root_server, monkeypatch
):
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from markdown_vault_mcp.managers._write_notifier import WriteNotifier
    from tests.fixtures.cli_http import serve_http

    server, alias, outer, inner = symlinked_root_server
    original = WriteNotifier.fire

    def retarget_after_write(self, abs_path, content, operation):
        original(self, abs_path, content, operation)
        alias.unlink()
        alias.symlink_to(outer, target_is_directory=True)

    monkeypatch.setattr(WriteNotifier, "fire", retarget_after_write)
    with serve_http(server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            initial = await poll_events_mcp(client, "vault.note.saved")
            result = await client.call_tool(
                "write", {"path": "note.md", "content": "saved"}
            )
            assert not result.is_error
            batch = await poll_events_mcp(
                client, "vault.note.saved", cursor=initial.cursor
            )
            assert [event.data for event in batch.events] == [
                {"path": "note.md", "operation": "write"}
            ]
    assert (inner / "note.md").read_text() == "saved"


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["write", "edit", "append", "delete", "rename"])
async def test_emission_failure_preserves_success(
    http_server, tmp_path, monkeypatch, caplog, operation
):
    from fastmcp import Client
    from fastmcp_events import EventsExtension

    from tests.fixtures.cli_http import serve_http

    (tmp_path / "note.md").write_text("before")

    async def fail_emit(*_args, **_kwargs):
        raise RuntimeError("synthetic emission failure")

    monkeypatch.setattr(EventsExtension, "emit", fail_emit)
    arguments = {
        "write": {"path": "note.md", "content": "written"},
        "edit": {"path": "note.md", "old_text": "before", "new_text": "edited"},
        "append": {"path": "note.md", "content": " appended"},
        "delete": {"path": "note.md"},
        "rename": {"old_path": "note.md", "new_path": "moved.md"},
    }
    expected = {"write": "written", "edit": "edited", "append": "before\n appended"}
    with serve_http(http_server.http_app()) as origin:
        async with Client(f"{origin}/mcp") as client:
            result = await client.call_tool(operation, arguments[operation])
            assert not result.is_error
    if operation == "delete":
        assert not (tmp_path / "note.md").exists()
    elif operation == "rename":
        assert (tmp_path / "moved.md").read_text() == "before"
    else:
        assert (tmp_path / "note.md").read_text() == expected[operation]
    assert any(
        record.msg == "note_event_emit_failed operation=%s"
        and record.levelname == "WARNING"
        for record in caplog.records
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["parent", "sibling"])
async def test_root_retarget_before_validation_reports_written_path(
    symlinked_root_server, tmp_path, monkeypatch, target
):
    import asyncio

    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from markdown_vault_mcp.managers.document import DocumentManager
    from tests.fixtures.cli_http import serve_http

    server, alias, outer, _inner = symlinked_root_server
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    destination = outer if target == "parent" else sibling
    original = DocumentManager._validate_write_path
    retargeted = False

    def retarget_before_validation(self, path):
        nonlocal retargeted
        if not retargeted:
            retargeted = True
            alias.unlink()
            alias.symlink_to(destination, target_is_directory=True)
        return original(self, path)

    monkeypatch.setattr(
        DocumentManager, "_validate_write_path", retarget_before_validation
    )
    with serve_http(server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            initial = await poll_events_mcp(client, "vault.note.saved")
            await client.call_tool(
                "write", {"path": "inner/note.md", "content": "saved"}
            )
            batch = await poll_events_mcp(
                client,
                "vault.note.saved",
                {"directory": "inner"},
                cursor=initial.cursor,
            )
            assert [event.data for event in batch.events] == [
                {"path": "inner/note.md", "operation": "write"}
            ]
    assert (destination / "inner/note.md").read_text() == "saved"
    from markdown_vault_mcp.config import ProjectConfig
    from markdown_vault_mcp.server import make_server

    reader = await asyncio.to_thread(
        make_server,
        transport="http",
        config=ProjectConfig(source_dir=destination, embedding_provider=None),
        configure_logging=False,
    )
    with serve_http(reader.http_app()) as origin:
        async with Client(f"{origin}/mcp") as client:
            result = await client.call_tool("read", {"path": "inner/note.md"})
            assert "saved" in str(result.data)


@pytest.mark.asyncio
async def test_unlistable_writable_directory_poll_and_push(
    http_server, tmp_path, caplog
):
    import asyncio
    from contextlib import aclosing

    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp, subscribe_events

    from tests.fixtures.cli_http import serve_http

    folder = tmp_path / "private"
    folder.mkdir()
    folder.chmod(0o300)
    try:
        try:
            with os.scandir(folder):
                pass
        except PermissionError:
            pass
        else:
            pytest.skip("filesystem or user can list the restricted directory")
        with serve_http(http_server.http_app()) as origin:
            async with (
                Client(
                    f"{origin}/mcp", extensions=[EventsClientExtension()]
                ) as subscriber,
                Client(f"{origin}/mcp") as writer,
            ):
                initial = await poll_events_mcp(subscriber, "vault.note.saved")
                subscription = subscribe_events(
                    subscriber, "vault.note.saved", delivery="push"
                )
                async with aclosing(subscription.__aiter__()) as stream:
                    pending = asyncio.create_task(anext(stream))
                    async with asyncio.timeout(5):
                        while subscription.cursor is None and not pending.done():
                            await asyncio.sleep(0.01)
                        result = await writer.call_tool(
                            "write", {"path": "private/note.md", "content": "saved"}
                        )
                        assert not result.is_error
                        occurrence = await pending
                assert occurrence.data == {
                    "path": "private/note.md",
                    "operation": "write",
                }
                batch = await poll_events_mcp(
                    subscriber, "vault.note.saved", cursor=initial.cursor
                )
                assert not batch.truncated
                assert [event.data for event in batch.events] == [occurrence.data]
                assert not any(
                    record.msg.startswith("note_event_emit_failed")
                    for record in caplog.records
                )
    finally:
        folder.chmod(0o700)


@pytest.fixture
def read_only_http_server(tmp_path):
    from markdown_vault_mcp.config import ProjectConfig
    from markdown_vault_mcp.server import make_server

    return make_server(
        transport="http",
        config=ProjectConfig(
            source_dir=tmp_path, embedding_provider=None, read_only=True
        ),
        configure_logging=False,
    )


@pytest.mark.asyncio
async def test_read_only_http_does_not_advertise_events(read_only_http_server):
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension

    from tests.fixtures.cli_http import serve_http

    with serve_http(read_only_http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            assert "io.modelcontextprotocol/events" not in (
                client.server_capabilities.extensions or {}
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["delete", "rename"])
async def test_removal_aliases_and_non_notes(http_server, tmp_path, operation):
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from tests.fixtures.cli_http import serve_http

    (tmp_path / "Projects").mkdir()
    for suffix in ("md", "bin"):
        target = tmp_path / "Projects" / f"target.{suffix}"
        target.write_text("before")
        (tmp_path / f"alias-{suffix}.md").symlink_to(target)
    (tmp_path / "attachment.png").write_bytes(b"image")
    event_name = f"vault.note.{'deleted' if operation == 'delete' else 'renamed'}"
    with serve_http(http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            initial = await poll_events_mcp(client, event_name)
            for path in ("attachment.png", "alias-bin.md", "alias-md.md"):
                args = (
                    {"path": path}
                    if operation == "delete"
                    else {"old_path": path, "new_path": f"moved-{path}"}
                )
                result = await client.call_tool(operation, args)
                assert not result.is_error
            batch = await poll_events_mcp(client, event_name, cursor=initial.cursor)
            expected = (
                [{"path": "Projects/target.md"}]
                if operation == "delete"
                else [
                    {
                        "old_path": "Projects/target.bin",
                        "new_path": "moved-alias-bin.md",
                    },
                    {"old_path": "Projects/target.md", "new_path": "moved-alias-md.md"},
                ]
            )
            assert [event.data for event in batch.events] == expected


@pytest.mark.asyncio
async def test_rename_push_and_link_rewrite_does_not_emit_save(http_server, tmp_path):
    import asyncio
    from contextlib import aclosing

    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp, subscribe_events

    from tests.fixtures.cli_http import serve_http

    (tmp_path / "A").mkdir()
    (tmp_path / "A/note.md").write_text("note")
    (tmp_path / "ref.md").write_text("[[A/note]]")
    with serve_http(http_server.http_app()) as origin:
        async with (
            Client(f"{origin}/mcp", extensions=[EventsClientExtension()]) as subscriber,
            Client(f"{origin}/mcp") as writer,
        ):
            saved = await poll_events_mcp(subscriber, "vault.note.saved")
            subscription = subscribe_events(
                subscriber, "vault.note.renamed", {"directory": "B"}, delivery="push"
            )
            async with aclosing(subscription.__aiter__()) as stream:
                pending = asyncio.create_task(anext(stream))
                async with asyncio.timeout(5):
                    while subscription.cursor is None and not pending.done():
                        await asyncio.sleep(0.01)
                    await writer.call_tool(
                        "rename",
                        {
                            "old_path": "A/note.md",
                            "new_path": "B/note.md",
                            "update_links": True,
                        },
                    )
                    occurrence = await pending
            assert occurrence.data == {"old_path": "A/note.md", "new_path": "B/note.md"}
            assert not (
                await poll_events_mcp(
                    subscriber, "vault.note.saved", cursor=saved.cursor
                )
            ).events


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["parent", "sibling"])
async def test_delete_path_survives_vault_root_retarget(
    symlinked_root_server, tmp_path, monkeypatch, target
):
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from markdown_vault_mcp.managers._write_notifier import WriteNotifier
    from tests.fixtures.cli_http import serve_http

    server, alias, outer, inner = symlinked_root_server
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    root = outer if target == "parent" else sibling
    (inner / "Projects").mkdir()
    (inner / "Projects/source.md").write_text("before")
    fire = WriteNotifier.fire

    def retarget_after_delete(self, abs_path, content, operation):
        fire(self, abs_path, content, operation)
        alias.unlink()
        alias.symlink_to(root, target_is_directory=True)

    monkeypatch.setattr(WriteNotifier, "fire", retarget_after_delete)
    with serve_http(server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            initial = await poll_events_mcp(client, "vault.note.deleted")
            assert not (
                await client.call_tool("delete", {"path": "Projects/source.md"})
            ).is_error
            batch = await poll_events_mcp(
                client, "vault.note.deleted", cursor=initial.cursor
            )
            assert [event.data for event in batch.events] == [
                {"path": "Projects/source.md"}
            ]
    assert not (inner / "Projects/source.md").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["delete", "rename"])
async def test_case_variant_removal_reports_stored_spelling(
    http_server, tmp_path, operation
):
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from tests.fixtures.cli_http import serve_http

    (tmp_path / "Projects").mkdir()
    (tmp_path / "Projects/Plan.md").write_text("before")
    if not (tmp_path / "projects/plan.md").exists():
        pytest.skip("requires a case-insensitive filesystem")
    name = f"vault.note.{'deleted' if operation == 'delete' else 'renamed'}"
    with serve_http(http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            initial = await poll_events_mcp(client, name)
            args = (
                {"path": "projects/plan.md"}
                if operation == "delete"
                else {"old_path": "projects/plan.md", "new_path": "projects/New.md"}
            )
            await client.call_tool(operation, args)
            batch = await poll_events_mcp(
                client, name, {"directory": "Projects"}, cursor=initial.cursor
            )
            expected = (
                {"path": "Projects/Plan.md"}
                if operation == "delete"
                else {"old_path": "Projects/Plan.md", "new_path": "Projects/New.md"}
            )
            assert [event.data for event in batch.events] == [expected]
            assert not (
                await poll_events_mcp(
                    client, name, {"directory": "projects"}, cursor=initial.cursor
                )
            ).events


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("old_physical", "new_physical", "emits"),
    [
        ("A/source.md", "B/destination.bin", True),
        ("A/source.bin", "B/destination.md", True),
        ("A/source.bin", "B/destination.bin", False),
    ],
)
async def test_rename_with_mixed_physical_suffixes(
    http_server, tmp_path, old_physical, new_physical, emits
):
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from tests.fixtures.cli_http import serve_http

    (tmp_path / "A").mkdir()
    (tmp_path / "B").mkdir()
    (tmp_path / old_physical).write_text("before")
    if old_physical.endswith(".bin"):
        (tmp_path / "A/source.md").symlink_to(tmp_path / old_physical)
    if new_physical.endswith(".bin"):
        (tmp_path / "B/destination.md").symlink_to(tmp_path / new_physical)
    with serve_http(http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            initial = await poll_events_mcp(client, "vault.note.renamed")
            assert not (
                await client.call_tool(
                    "rename",
                    {"old_path": "A/source.md", "new_path": "B/destination.md"},
                )
            ).is_error
            for directory in (None, "A", "B"):
                arguments = {"directory": directory} if directory else None
                batch = await poll_events_mcp(
                    client,
                    "vault.note.renamed",
                    arguments,
                    cursor=initial.cursor,
                )
                expected = {"old_path": old_physical, "new_path": new_physical}
                assert [event.data for event in batch.events] == (
                    [expected] if emits else []
                )
    assert (tmp_path / new_physical).read_text() == "before"


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["delete", "rename"])
async def test_error_after_mutation_does_not_emit(
    http_server, tmp_path, monkeypatch, operation
):
    from fastmcp import Client
    from fastmcp.exceptions import ToolError
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from markdown_vault_mcp.managers._write_notifier import WriteNotifier
    from tests.fixtures.cli_http import serve_http

    (tmp_path / "note.md").write_text("before")

    def fail(*_args, **_kwargs):
        raise RuntimeError("synthetic post-mutation failure")

    monkeypatch.setattr(
        WriteNotifier, "fire" if operation == "delete" else "fire_rename", fail
    )
    name = f"vault.note.{'deleted' if operation == 'delete' else 'renamed'}"
    with serve_http(http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            initial = await poll_events_mcp(client, name)
            args = (
                {"path": "note.md"}
                if operation == "delete"
                else {"old_path": "note.md", "new_path": "moved.md"}
            )
            with pytest.raises(ToolError):
                await client.call_tool(operation, args)
            assert not (
                await poll_events_mcp(client, name, cursor=initial.cursor)
            ).events
    assert not (tmp_path / "note.md").exists()
    if operation == "rename":
        assert (tmp_path / "moved.md").read_text() == "before"


@pytest.fixture
def okf_http_server(tmp_path):
    from markdown_vault_mcp.config import ProjectConfig
    from markdown_vault_mcp.server import make_server

    return make_server(
        transport="http",
        config=ProjectConfig(
            source_dir=tmp_path,
            embedding_provider=None,
            okf_write=True,
            write_protect_existing=False,
        ),
        configure_logging=False,
    )


@pytest.mark.asyncio
async def test_review_recorded_discovery_scopes_and_boundaries(
    okf_http_server, tmp_path
):
    import asyncio
    from contextlib import aclosing

    import frontmatter
    from fastmcp import Client
    from fastmcp.client.elicitation import ElicitResult
    from fastmcp.exceptions import ToolError
    from fastmcp_events import (
        EventsClientExtension,
        list_events,
        poll_events_mcp,
        subscribe_events,
    )

    from tests.fixtures.cli_http import serve_http

    (tmp_path / "Projects").mkdir()
    note = tmp_path / "Projects/plan.md"
    note.write_text("---\ntype: concept\n---\n# Plan\n")
    name = "vault.note.review_recorded"
    response = [True]
    with serve_http(okf_http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as observer:
            catalog = {event.name: event for event in await list_events(observer)}
            event = catalog[name]
            assert set(event.payload_schema["properties"]) == {"path"}
            assert "directory" in event.input_schema["properties"]
            assert set(event.delivery) == {"poll", "push"}
            initial = await poll_events_mcp(observer, name)
            saved = await poll_events_mcp(observer, "vault.note.saved")

            async def respond(_message, _response_type, _params, _context):
                # The first tool call has returned its input request, before continuation.
                assert not (
                    await poll_events_mcp(observer, name, cursor=initial.cursor)
                ).events
                return response[0]

            async with Client(f"{origin}/mcp", elicitation_handler=respond) as reviewer:
                for answer in (ElicitResult(action="decline"), False):
                    response[0] = answer
                    with pytest.raises(ToolError, match="not confirmed"):
                        await reviewer.call_tool(
                            "okf_verify", {"path": "Projects/plan.md"}
                        )
                assert not frontmatter.loads(note.read_text()).metadata.get("verified")
                response[0] = True
                subscription = subscribe_events(
                    observer, name, {"directory": "Projects"}, delivery="push"
                )
                async with aclosing(subscription.__aiter__()) as stream:
                    pending = asyncio.create_task(anext(stream))
                    async with asyncio.timeout(5):
                        while subscription.cursor is None and not pending.done():
                            await asyncio.sleep(0.01)
                        result = await reviewer.call_tool(
                            "okf_verify", {"path": "Projects/plan.md"}
                        )
                        occurrence = await pending
                assert occurrence.data == {"path": "Projects/plan.md"}
                assert result.data == {
                    "path": "Projects/plan.md",
                    "verifier": "human:local",
                    "verified_count": 1,
                }
                assert (
                    len(frontmatter.loads(note.read_text()).metadata["verified"]) == 1
                )
                for directory, expected in (
                    (None, 1),
                    ("Projects", 1),
                    ("Projects-old", 0),
                ):
                    arguments = {"directory": directory} if directory else None
                    batch = await poll_events_mcp(
                        observer, name, arguments, cursor=initial.cursor
                    )
                    assert [e.data for e in batch.events] == (
                        [occurrence.data] if expected else []
                    )
                assert not (
                    await poll_events_mcp(
                        observer, "vault.note.saved", cursor=saved.cursor
                    )
                ).events
                await reviewer.call_tool(
                    "write",
                    {
                        "path": "ordinary.md",
                        "content": "---\nverified: []\n---\n# Note\n",
                    },
                )
                assert (
                    len(
                        (
                            await poll_events_mcp(
                                observer, "vault.note.saved", cursor=saved.cursor
                            )
                        ).events
                    )
                    == 1
                )
                assert (
                    len(
                        (
                            await poll_events_mcp(observer, name, cursor=initial.cursor)
                        ).events
                    )
                    == 1
                )


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["md", "txt", "case"])
async def test_review_recorded_reports_physical_note(okf_http_server, tmp_path, target):
    from fastmcp import Client
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from tests.fixtures.cli_http import serve_http

    (tmp_path / "Projects").mkdir()
    physical = f"Projects/Plan.{'txt' if target == 'txt' else 'md'}"
    (tmp_path / physical).write_text("---\ntype: concept\n---\n# Plan\n")
    path = "projects/plan.md" if target == "case" else "alias.md"
    if target == "case":
        if not (tmp_path / path).exists():
            pytest.skip("requires a case-insensitive filesystem")
    else:
        (tmp_path / path).symlink_to(tmp_path / physical)

    async def accept(*_args):
        return True

    name = "vault.note.review_recorded"
    with serve_http(okf_http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp",
            extensions=[EventsClientExtension()],
            elicitation_handler=accept,
        ) as client:
            initial = await poll_events_mcp(client, name)
            result = await client.call_tool("okf_verify", {"path": path})
            assert result.data["path"] == path
            batch = await poll_events_mcp(client, name, cursor=initial.cursor)
            assert [e.data for e in batch.events] == (
                [] if target == "txt" else [{"path": physical}]
            )


@pytest.mark.asyncio
async def test_review_race_and_refusals_do_not_emit(
    okf_http_server, tmp_path, monkeypatch
):
    from fastmcp import Client
    from fastmcp.exceptions import ToolError
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    import markdown_vault_mcp._tools.writer as writer_mod
    from tests.fixtures.cli_http import serve_http

    note = tmp_path / "note.md"
    note.write_text("---\ntype: concept\n---\n# Before\n")
    real_append = writer_mod.append_okf_verification

    def racing_append(text, *, subject, now):
        note.write_text("---\ntype: concept\n---\n# Raced\n")
        return real_append(text, subject=subject, now=now)

    async def accept(*_args):
        return True

    monkeypatch.setattr(writer_mod, "append_okf_verification", racing_append)
    name = "vault.note.review_recorded"
    with serve_http(okf_http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp",
            extensions=[EventsClientExtension()],
            elicitation_handler=accept,
        ) as client:
            initial = await poll_events_mcp(client, name)
            for path, message in (
                ("missing.md", "Document not found"),
                ("note.md", "changed while it was being verified"),
            ):
                with pytest.raises(ToolError, match=message):
                    await client.call_tool("okf_verify", {"path": path})
            assert not (
                await poll_events_mcp(client, name, cursor=initial.cursor)
            ).events


@pytest.fixture
def trust_auth_http_server(tmp_path):
    from markdown_vault_mcp.config import ProjectConfig
    from markdown_vault_mcp.server import make_server

    return make_server(
        transport="http",
        config=ProjectConfig(
            source_dir=tmp_path,
            embedding_provider=None,
            okf_write=True,
            okf_verify="trust-auth",
        ),
        configure_logging=False,
    )


@pytest.mark.asyncio
async def test_review_trust_auth_refusal_does_not_emit(trust_auth_http_server):
    from fastmcp import Client
    from fastmcp.exceptions import ToolError
    from fastmcp_events import EventsClientExtension, poll_events_mcp

    from tests.fixtures.cli_http import serve_http

    name = "vault.note.review_recorded"
    with serve_http(trust_auth_http_server.http_app()) as origin:
        async with Client(
            f"{origin}/mcp", extensions=[EventsClientExtension()]
        ) as client:
            initial = await poll_events_mcp(client, name)
            with pytest.raises(ToolError, match="no human identity"):
                await client.call_tool("okf_verify", {"path": "note.md"})
            assert not (
                await poll_events_mcp(client, name, cursor=initial.cursor)
            ).events
