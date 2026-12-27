"""The AST conformance check over a source tree (#2340).

Ported from fastmcp-pvl-core v10.2.0 ``tests/test_log_conformance.py``. Its
``test_public_export`` pinned pvl-core's exports, and
``test_pvl_core_follows_its_own_grammar`` is what
``tests/test_logging_standard.py`` does for this project's ``src/``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from markdown_vault_mcp._log_conformance import (
    find_nonconforming_log_calls,
    nonconforming_calls_in_source,
)

PREAMBLE = "import logging\n\nlogger = logging.getLogger(__name__)\n\n"

#: Named in the violations, never opened.
MODULE = Path("/nonexistent/mod.py")


def reasons(source: str) -> list[str]:
    return [v.reason for v in nonconforming_calls_in_source(source.encode(), MODULE)]


@pytest.mark.small
class TestSource:
    """What the check says about one module's source."""

    def test_conforming_calls_produce_no_violations(self):
        body = (
            'logger.info("server_started port=%d", 8000)\n'
            'logger.debug("cache_hit key=%s ttl=%d", "k", 60)\n'
            'logger.warning("epo_ops status=configured")\n'
        )
        assert reasons(PREAMBLE + body) == []

    @pytest.mark.parametrize(
        ("body", "reason"),
        [
            ('logger.info(f"started on {8000}")', "f-string"),
            ("logger.info(MESSAGE)", "non-literal-message"),
            ('logger.info("event " + "tail")', "non-literal-message"),
            ("logger.info()", "no-arguments"),
            ('logger.info("event key=%s", *args)', "starred-arguments"),
            ('logger.info("Service started")', "non-conforming-template"),
            ('logger.info("event key=%s")', "argument-count-mismatch"),
            ('logger.info("event key=%s", 1, 2)', "argument-count-mismatch"),
        ],
    )
    def test_each_violation_kind_is_reported(self, body, reason):
        assert reasons(PREAMBLE + body + "\n") == [reason]

    def test_keyword_arguments_are_not_counted_as_values(self):
        body = 'logger.error("event key=%s", "v", exc_info=True)\n'
        assert reasons(PREAMBLE + body) == []

    def test_every_level_method_is_checked(self):
        levels = ("debug", "info", "warning", "error", "exception", "critical")
        body = "\n".join(f'logger.{level}("Prose here")' for level in levels)
        assert reasons(PREAMBLE + body) == ["non-conforming-template"] * 6

    def test_implicit_string_concatenation_is_one_literal(self):
        body = 'logger.info(\n    "event key=%s"\n    " other=%s",\n    1,\n    2,\n)\n'
        assert reasons(PREAMBLE + body) == []

    def test_calls_on_other_receivers_are_ignored(self):
        body = (
            "import click\n"
            'click.echo("Anything at all")\n'
            'typer.secho("Prose is fine here")\n'
            'self.console.info("Prose here too")\n'
        )
        assert reasons(PREAMBLE + body) == []

    def test_any_name_bound_to_getlogger_is_a_receiver(self):
        source = (
            "import logging\n\n_audit = logging.getLogger('audit')\n\n"
            "_audit.info('Prose here')\n"
        )
        assert reasons(source) == ["non-conforming-template"]

    def test_annotated_receiver_is_a_receiver(self):
        """``ast.AnnAssign`` is a different node type from ``ast.Assign``; before
        it was handled, a file using only this form was skipped in full.
        """
        source = (
            "import logging\n\n"
            "logger: logging.Logger = logging.getLogger(__name__)\n\n"
            'logger.info("Prose here")\n'
        )
        assert reasons(source) == ["non-conforming-template"]

    def test_violation_carries_path_line_and_template(self):
        source = PREAMBLE + '\nlogger.info("Service started")\n'
        (violation,) = nonconforming_calls_in_source(source.encode(), MODULE)
        assert violation.path == MODULE
        assert violation.line == 6
        assert violation.template == "Service started"

    def test_violations_are_sorted_by_line(self):
        """``ast.walk`` is breadth-first: it yields the module-level call before
        the one nested in the function above it, so only a sort puts them right.
        """
        source = PREAMBLE + (
            "def helper():\n"
            '    logger.info("prose in function")\n'
            "\n\n"
            'logger.info("prose at module level")\n'
        )
        found = nonconforming_calls_in_source(source.encode(), MODULE)
        assert [v.line for v in found] == [6, 9]

    def test_syntax_error_propagates(self):
        with pytest.raises(SyntaxError):
            reasons("def (:\n")


class TestTree:
    """Which files under a root the check reads, and how."""

    @pytest.mark.medium
    def test_reads_python_files_at_any_depth_in_path_order(self, tmp_path):
        source = PREAMBLE + 'logger.info("Prose here")\n'
        (tmp_path / "a").mkdir()
        for name in ("b.py", "a/deep.py", "notes.txt"):
            (tmp_path / name).write_text(source, encoding="utf-8")
        found = find_nonconforming_log_calls(tmp_path)
        assert [v.path.relative_to(tmp_path).as_posix() for v in found] == [
            "a/deep.py",
            "b.py",
        ]

    @pytest.mark.medium
    def test_source_is_decoded_as_the_interpreter_does(self, tmp_path):
        """A file's own encoding cookie decides, not the locale: read as text,
        these bytes raise ``UnicodeDecodeError`` under UTF-8.
        """
        source = (
            "# -*- coding: latin-1 -*-\n" + PREAMBLE + 'logger.info("café key=%s", 1)\n'
        )
        (tmp_path / "mod.py").write_bytes(source.encode("latin-1"))
        (violation,) = find_nonconforming_log_calls(tmp_path)
        assert violation.template == "café key=%s"

    @pytest.mark.small
    def test_missing_root_raises(self, absent_dir):
        """A build gate calls this expecting ``== []``. A wrong or stale path
        must not silently scan nothing and report clean.
        """
        with pytest.raises(NotADirectoryError):
            find_nonconforming_log_calls(absent_dir)

    @pytest.mark.medium
    def test_root_that_is_a_file_raises(self, tmp_path):
        path = tmp_path / "not_a_dir.py"
        path.write_text('logger.info("Prose here")\n')
        with pytest.raises(NotADirectoryError):
            find_nonconforming_log_calls(path)
