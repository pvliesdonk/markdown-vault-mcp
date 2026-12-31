"""First-party log calls follow the family log-call grammar (template-owned).

The ``logging-standard`` skill writes every first-party message as
``event_name key=%s``: a snake_case event name, then ``name=value`` fields,
so a log consumer recovers typed fields from ``record.msg`` and
``record.args`` instead of an opaque sentence.  ``_log_grammar`` holds
that grammar and ``_log_conformance`` ships the check; this test runs it over
the source of every distribution, so a non-conforming call fails the build
rather than reaching a release (template #611).

The check reads source with ``ast`` and imports nothing.  It judges level
calls (``debug`` .. ``critical``) on a module-level name bound by
``logging.getLogger(...)``, which is the only form the skill allows.  A
logger reached as ``self.logger`` or imported from another module, and
``logger.log(level, ...)``, are outside what it can see. That is a limit of
the check, not permission to write those forms.

The folders come from ``tests/fixtures/source_roots.py``, which raises
``NotADirectoryError`` for a missing one, so a wrong path fails loudly instead
of passing having scanned nothing.
"""

from __future__ import annotations

import pytest

from markdown_vault_mcp._log_conformance import find_nonconforming_log_calls
from tests.fixtures.source_roots import REPO_ROOT, package_roots


@pytest.mark.medium
def test_first_party_log_calls_follow_the_grammar() -> None:
    violations = [
        violation
        for root in package_roots()
        for violation in find_nonconforming_log_calls(root)
    ]
    report = "\n".join(
        f"  {v.path.relative_to(REPO_ROOT)}:{v.line}: {v.reason}"
        + (f" template={v.template!r}" if v.template is not None else "")
        for v in violations
    )
    assert not violations, (
        f"{len(violations)} log call(s) do not follow the logging standard "
        "(event_name key=%s, one field per placeholder, no prose):\n"
        f"{report}\n"
        "See the logging-standard skill's Message Format section for the "
        "grammar and how to rewrite each case."
    )
