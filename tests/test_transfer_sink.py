"""Tests for VaultTransferSink — the domain hook behind the transfer routes (#979).

The sink is the vault-specific piece; the capability-link route, token store,
and generic tools live in ``_transfer_routes``, ``_transfer_store`` and
``_transfer_links``. These tests exercise ``validate`` / ``read`` / ``write``
directly, covering the note/attachment split, path validation, and the failure
paths the old in-memory subsystem's tests covered.

The sink hands the vault's own work to ``asyncio.to_thread``, so a test that
gets that far is medium and uses a real writable vault. What the sink decides
before that is tested small, with ``pathless``.
"""

from __future__ import annotations

import contextlib
import logging
import os
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from fastmcp.exceptions import ToolError

from markdown_vault_mcp._path_policy import PathPolicy
from markdown_vault_mcp._transfer_contract import (
    TransferResourceGoneError,
    TransferSinkError,
    TransferUnavailableError,
)
from markdown_vault_mcp._transfer_sink import VaultTransferSink
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.vault_settings import VaultSettings
from markdown_vault_mcp.exceptions import InvalidRequestError
from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy
from markdown_vault_mcp.vault import Vault
from tests.conftest import wait_for_writer_drain
from tests.fixtures.git import make_superproject

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_PNG = b"\x89PNG\r\n\x1a\nDATA"


@pytest.fixture
def source_dir(tmp_path: Path) -> Path:
    src = tmp_path / "vault"
    src.mkdir()
    (src / "note.md").write_text("# Hello\n\nbody text\n", encoding="utf-8")
    (src / "pic.png").write_bytes(_PNG)
    return src


def _config(source_dir: Path, **fields: Any) -> ProjectConfig:
    return ProjectConfig(
        source_dir=source_dir,
        read_only=False,
        attachment_extensions=("png",),
        **fields,
    )


@pytest.fixture
def config(source_dir: Path) -> ProjectConfig:
    return _config(source_dir)


@pytest.fixture
def vault(config: ProjectConfig) -> Iterator[Vault]:
    col = Vault(
        source_dir=config.source_dir,
        settings=VaultSettings.from_project_config(config),
    )
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


@pytest.fixture
def sink(config: ProjectConfig, vault: Vault) -> VaultTransferSink:
    return VaultTransferSink(config, vault_provider=lambda: vault)


def _pathless_sink(config: ProjectConfig) -> VaultTransferSink:
    """A sink over a vault that only admits paths.

    Enough for every outcome the sink decides before it hands the vault work
    on a thread, which is where a test stops being small.
    """
    vault = SimpleNamespace(path_policy=PathPolicy(config.source_dir))
    return VaultTransferSink(config, vault_provider=lambda: cast("Vault", vault))


@pytest.fixture
def pathless(absent_dir: Path) -> VaultTransferSink:
    return _pathless_sink(_config(absent_dir))


# --- validate -------------------------------------------------------------


@contextlib.contextmanager
def _rejected(match: str) -> Iterator[None]:
    """Expect a rejection the model acts on: a ToolError logged at INFO (#1623)."""
    with pytest.raises(ToolError, match=match) as exc:
        yield
    assert exc.value.log_level == logging.INFO


@pytest.mark.medium
async def test_validate_download_note(sink: VaultTransferSink) -> None:
    assert await sink.validate("note.md", "download") == "note.md"


@pytest.mark.medium
async def test_validate_download_attachment(sink: VaultTransferSink) -> None:
    assert await sink.validate("pic.png", "download") == "pic.png"


@pytest.mark.small
async def test_validate_download_missing_note_raises(
    pathless: VaultTransferSink,
) -> None:
    with _rejected("not found.*search or list_documents"):
        await pathless.validate("ghost.md", "download")


@pytest.mark.small
async def test_validate_download_traversal_raises(pathless: VaultTransferSink) -> None:
    with _rejected(r"traversal.*relative to the vault root"):
        await pathless.validate("/secret.png", "download")


@pytest.mark.small
async def test_validate_download_missing_attachment_raises(
    pathless: VaultTransferSink,
) -> None:
    # A non-.md path that does not exist is rejected as not found, not for its
    # extension, and the text names the listing that includes attachments.
    with _rejected(r"not found.*include_attachments"):
        await pathless.validate("evil.exe", "download")


@pytest.mark.medium
async def test_validate_download_existing_bad_extension_raises(
    sink: VaultTransferSink, source_dir: Path
) -> None:
    # An existing non-.md file whose extension is not allowed is rejected on the
    # extension check (a path distinct from the missing-file rejection).
    (source_dir / "data.bin").write_bytes(b"x")
    with _rejected(r"extension"):
        await sink.validate("data.bin", "download")


@pytest.mark.medium
async def test_validate_upload_note(sink: VaultTransferSink) -> None:
    assert await sink.validate("new/dest.md", "upload") == "new/dest.md"


@pytest.mark.medium
async def test_validate_upload_attachment(sink: VaultTransferSink) -> None:
    assert await sink.validate("img/new.png", "upload") == "img/new.png"


@pytest.mark.medium
@pytest.mark.parametrize("path", ["note.md", "pic.png"])
async def test_validate_upload_existing_rejected(
    sink: VaultTransferSink, source_dir: Path, path: str
) -> None:
    original = (source_dir / path).read_bytes()
    with _rejected("upload links require a new path"):
        await sink.validate(path, "upload")
    assert (source_dir / path).read_bytes() == original


@pytest.mark.medium
@pytest.mark.parametrize("path", ["new.md", "new.png"])
async def test_upload_preserves_file_created_after_validation(
    sink: VaultTransferSink, source_dir: Path, path: str
) -> None:
    handle = await sink.validate(path, "upload")
    (source_dir / path).write_bytes(b"created by another writer")
    with pytest.raises(TransferSinkError) as exc:
        await sink.write(handle, b"uploaded replacement")
    assert exc.value.status_code == 409
    assert (source_dir / path).read_bytes() == b"created by another writer"


@pytest.mark.medium
@pytest.mark.parametrize("path", ["note.md", "pic.png"])
async def test_upload_overwrites_with_operator_opt_out(
    config: ProjectConfig, path: str
) -> None:
    config = replace(config, write_protect_existing=False)
    vault = Vault(
        source_dir=config.source_dir,
        settings=VaultSettings.from_project_config(config),
    )
    try:
        sink = VaultTransferSink(config, vault_provider=lambda: vault)
        handle = await sink.validate(path, "upload")
        await sink.write(handle, b"uploaded replacement")
        assert (config.source_dir / path).read_bytes() == b"uploaded replacement"
    finally:
        vault.close()


@pytest.mark.small
async def test_validate_upload_traversal_raises(pathless: VaultTransferSink) -> None:
    with _rejected(r"traversal.*relative to the vault root"):
        await pathless.validate("/evil.png", "upload")


@pytest.mark.small
async def test_validate_upload_bad_extension_raises(
    pathless: VaultTransferSink, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO), _rejected("extension"):
        await pathless.validate("report.pdf", "upload")
    # The operator's setting goes in the log, not the model's text (#1639).
    assert "MARKDOWN_VAULT_MCP_ATTACHMENT_EXTENSIONS" in caplog.text


@pytest.mark.medium
async def test_validate_upload_refuses_a_submodule(tmp_path: Path) -> None:
    """The vault's submodule guard decides an upload, not a download (#1564)."""
    config = _config(make_superproject(tmp_path))
    strategy = GitWriteStrategy(
        GitWriteSettings(enable_pull=False, enable_push=False, git_lfs=False),
        repo_path=config.source_dir,
    )
    vault = Vault(
        source_dir=config.source_dir,
        settings=VaultSettings.from_project_config(config),
        git_strategy=strategy,
    )
    try:
        sink = VaultTransferSink(config, vault_provider=lambda: vault)
        with _rejected("ref 'sub/new.md' is inside .*'sub'.*Pass a ref outside 'sub/'"):
            await sink.validate("sub/new.md", "upload")
        assert await sink.validate("subway/new.md", "upload") == "subway/new.md"
        assert await sink.validate("sub/note.md", "download") == "sub/note.md"
    finally:
        vault.close()
        strategy.close()


@pytest.mark.medium
async def test_validate_guard_failure_is_a_server_fault(
    sink: VaultTransferSink, vault: Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed guard check remains a fault rather than a ref rejection."""

    def fail(_folder: str, _argument: str) -> None:
        raise OSError("guard unavailable")

    monkeypatch.setattr(vault._doc_mgr, "refuse_folder_in_submodule", fail)
    with pytest.raises(OSError, match="guard unavailable"):
        await sink.validate("new.md", "upload")


# --- read -----------------------------------------------------------------


@pytest.mark.medium
async def test_read_note_serves_raw_content(sink: VaultTransferSink) -> None:
    result = await sink.read("note.md")
    assert result.body == b"# Hello\n\nbody text\n"
    assert "text/markdown" in result.media_type
    assert result.filename == "note.md"


@pytest.mark.medium
async def test_read_attachment_serves_bytes(
    sink: VaultTransferSink, vault: Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_path: str) -> None:
        raise AssertionError("encoded read used")

    monkeypatch.setattr(vault.reader, "read_attachment", fail)
    result = await sink.read("pic.png")
    assert result.body == _PNG
    assert result.media_type == "image/png"
    assert result.filename == "pic.png"


@pytest.mark.medium
async def test_read_missing_note_raises_gone(sink: VaultTransferSink) -> None:
    # validate checks existence at mint time; a note removed before download
    # surfaces as TransferResourceGoneError → 410 (not a generic 500).
    with pytest.raises(TransferResourceGoneError) as exc:
        await sink.read("ghost.md")
    assert exc.value.status_code == 410


@pytest.mark.medium
async def test_read_missing_attachment_raises_gone(sink: VaultTransferSink) -> None:
    with pytest.raises(TransferResourceGoneError) as exc:
        await sink.read("ghost.png")
    assert exc.value.status_code == 410


@pytest.mark.medium
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root ignores permission bits",
)
async def test_read_unreadable_attachment_is_not_gone(
    sink: VaultTransferSink, source_dir: Path
) -> None:
    """A refused read is the server's failure, never a 410 Gone (#1608)."""
    (source_dir / "pic.png").chmod(0)
    try:
        with pytest.raises(ValueError, match="cannot be read"):
            await sink.read("pic.png")
    finally:
        (source_dir / "pic.png").chmod(0o644)


@pytest.mark.small
async def test_read_vault_unavailable_raises_503(absent_dir: Path) -> None:
    # The vault is torn down (ref-counted lifespan) while the route stays
    # mounted: a link followed then gets a retryable 503, not a 500.
    def _torn_down() -> Vault:
        raise RuntimeError("Vault not initialised — Service.start was never called.")

    sink = VaultTransferSink(_config(absent_dir), vault_provider=_torn_down)
    with pytest.raises(TransferUnavailableError) as exc:
        await sink.read("note.md")
    assert exc.value.status_code == 503


# --- write ----------------------------------------------------------------


@pytest.mark.medium
async def test_write_note_commits(sink: VaultTransferSink, vault: Vault) -> None:
    payload = await sink.write("uploaded.md", b"# Uploaded\n\ntext\n")
    wait_for_writer_drain(vault)
    assert payload == {"path": "uploaded.md", "bytes": len(b"# Uploaded\n\ntext\n")}
    note = vault.reader.read("uploaded.md")
    assert note is not None
    assert "# Uploaded" in note.content


@pytest.mark.medium
async def test_write_attachment_commits(sink: VaultTransferSink, vault: Vault) -> None:
    payload = await sink.write("shot.png", _PNG)
    wait_for_writer_drain(vault)
    assert payload["path"] == "shot.png"
    assert payload["bytes"] == len(_PNG)
    assert vault.reader.read_attachment("shot.png").size_bytes == len(_PNG)


@pytest.mark.medium
async def test_write_note_strips_bom(sink: VaultTransferSink, vault: Vault) -> None:
    await sink.write("bom.md", b"\xef\xbb\xbf# BOM\n")
    wait_for_writer_drain(vault)
    note = vault.reader.read("bom.md")
    assert note is not None
    assert note.content.startswith("# BOM")


@pytest.mark.medium
async def test_write_note_invalid_utf8_is_415(
    sink: VaultTransferSink, source_dir: Path
) -> None:
    with pytest.raises(TransferSinkError) as exc:
        await sink.write("bad.md", b"\xff\xfe\x00garbage")
    assert exc.value.status_code == 415
    assert not (source_dir / "bad.md").exists()


@pytest.mark.medium
async def test_write_note_refused_by_vault_is_422(
    sink: VaultTransferSink,
    vault: Vault,
    source_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A body the vault refuses as the uploader's own fault is 422, not 500
    # (#1696). Which refusal does not matter here, so the vault's is stubbed.
    def _refuse(path: str, _content: str) -> None:
        raise InvalidRequestError(f"refused {path}")

    monkeypatch.setattr(vault.writer, "write", _refuse)
    with pytest.raises(TransferSinkError) as exc:
        await sink.write("broken.md", b"# x\n")
    assert exc.value.status_code == 422
    assert "refused broken.md" in str(exc.value)
    assert not (source_dir / "broken.md").exists()


@pytest.mark.small
async def test_write_vault_unavailable_raises_503(absent_dir: Path) -> None:
    def _torn_down() -> Vault:
        raise RuntimeError("Vault not initialised — Service.start was never called.")

    sink = VaultTransferSink(_config(absent_dir), vault_provider=_torn_down)
    with pytest.raises(TransferUnavailableError) as exc:
        await sink.write("uploaded.md", b"# x\n")
    assert exc.value.status_code == 503


# --- OKF bundle download ref (#963) ---------------------------------------


@pytest.mark.small
async def test_validate_bundle_ref_whole_vault(pathless: VaultTransferSink) -> None:
    assert await pathless.validate("okf-bundle", "download") == "okf-bundle"


@pytest.mark.medium
async def test_validate_bundle_ref_folder(
    sink: VaultTransferSink, source_dir: Path
) -> None:
    (source_dir / "guides").mkdir()
    assert await sink.validate("okf-bundle:guides", "download") == "okf-bundle:guides"


@pytest.mark.small
async def test_validate_bundle_missing_folder_raises(
    pathless: VaultTransferSink,
) -> None:
    with _rejected(r"not found"):
        await pathless.validate("okf-bundle:nope", "download")


@pytest.mark.small
async def test_validate_bundle_traversal_raises(pathless: VaultTransferSink) -> None:
    with _rejected(r"'\.\.' segment.*list_folders"):
        await pathless.validate("okf-bundle:../secret", "download")


@pytest.mark.small
async def test_validate_bundle_rejected_when_okf_off(
    absent_dir: Path,
) -> None:
    sink = _pathless_sink(_config(absent_dir, okf_mode="off"))
    with pytest.raises(ToolError, match="not enabled") as exc:
        await sink.validate("okf-bundle", "download")
    assert exc.value.log_level == logging.INFO
    # The model cannot change OKF_MODE; the setting is logged instead (#1639).
    assert "OKF_MODE" not in str(exc.value)


@pytest.mark.medium
async def test_read_bundle_serves_zip(sink: VaultTransferSink) -> None:
    import io
    import zipfile

    result = await sink.read("okf-bundle")
    assert result.media_type == "application/zip"
    assert result.filename == "okf-bundle.zip"
    names = zipfile.ZipFile(io.BytesIO(result.body)).namelist()
    assert "note.md" in names


@pytest.mark.small
async def test_read_bundle_missing_folder_raises_gone(
    pathless: VaultTransferSink,
) -> None:
    # A folder scope valid at mint time but deleted before the one-time download
    # yields 410 (matching the single-file path), not an empty zip.
    with pytest.raises(TransferResourceGoneError) as exc:
        await pathless.read("okf-bundle:vanished")
    assert exc.value.status_code == 410


@pytest.mark.medium
async def test_read_bundle_folder_scope(sink: VaultTransferSink, vault: Vault) -> None:
    import io
    import zipfile

    vault.writer.write("guides/g.md", "# G\n")
    wait_for_writer_drain(vault)
    result = await sink.read("okf-bundle:guides")
    assert result.filename == "guides.zip"
    names = zipfile.ZipFile(io.BytesIO(result.body)).namelist()
    assert names == ["guides/g.md"]


@pytest.mark.small
@pytest.mark.parametrize("kind", ["download", "upload"])
async def test_validate_refuses_to_mint_without_a_vault(
    absent_dir: Path, kind: str
) -> None:
    """No vault, no link: the failure surfaces at mint time, not when followed."""
    from markdown_vault_mcp.exceptions import ConfigurationError

    def unavailable() -> Vault:
        raise ConfigurationError("vault directory /absent does not exist")

    sink = VaultTransferSink(_config(absent_dir), vault_provider=unavailable)
    with pytest.raises(ConfigurationError, match="does not exist"):
        await sink.validate("notes/a.md", kind)  # type: ignore[arg-type]


needs_permissions = pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="needs POSIX permissions enforced for the current user",
)


@contextlib.contextmanager
def _unreadable(folder: Path) -> Iterator[None]:
    """Make *folder* unsearchable, so a stat of anything inside it fails."""
    folder.chmod(0)
    try:
        yield
    finally:
        folder.chmod(0o700)


@pytest.mark.medium
@needs_permissions
@pytest.mark.parametrize(
    ("ref", "kind"),
    [
        ("locked/n.md", "download"),
        ("locked/n.md", "upload"),
        ("okf-bundle:locked/sub", "download"),
    ],
)
async def test_validate_stat_failure_is_a_server_fault(
    sink: VaultTransferSink, source_dir: Path, ref: str, kind: str
) -> None:
    """A failed stat is the server's problem, not a rejection of the ref (#1623).

    Python 3.14's ``Path.is_file()`` returns ``False`` for an unreadable path
    instead of raising, which would report it as "not found".
    """
    locked = source_dir / "locked"
    (locked / "sub").mkdir(parents=True)
    (locked / "n.md").write_text("x", encoding="utf-8")
    with _unreadable(locked), pytest.raises(PermissionError):
        await sink.validate(ref, kind)  # type: ignore[arg-type]


@pytest.mark.medium
async def test_upload_of_a_note_without_a_required_field_reports_it(
    config: ProjectConfig, source_dir: Path
) -> None:
    """A note upload missing a required field lands and names it (#1606)."""
    config = replace(config, required_fields=("title",))
    vault = Vault(
        source_dir=config.source_dir,
        settings=VaultSettings.from_project_config(config),
    )
    try:
        sink = VaultTransferSink(config, vault_provider=lambda: vault)
        handle = await sink.validate("inbox/new.md", "upload")
        payload = await sink.write(handle, b"No title.\n")
        assert payload["missing_required_fields"] == ["title"]
        assert (source_dir / "inbox" / "new.md").exists()
        handle = await sink.validate("inbox/titled.md", "upload")
        payload = await sink.write(handle, b"---\ntitle: New\n---\nBody.\n")
        assert "missing_required_fields" not in payload
    finally:
        vault.close()
