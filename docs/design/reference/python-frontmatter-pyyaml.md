---
type: Reference
title: Python frontmatter serialization and mapping order
description: Pinned serializer keyword forwarding, recursive mapping order, formatting boundaries and property names.
kind: reference
subject_version: "python-frontmatter 1.3.0; PyYAML 6.0.5"
valid_for: "These pinned versions; re-research when either dependency changes"
generated:
  by: process:researching-references
  at: 2026-12-31T06:48:29+00:00
verified:
  - by: process:researching-references-refute
    at: 2026-12-31T06:48:29+00:00
stale_after: 2027-06-30T00:00:00+00:00
status: stable
sources:
  - id: frontmatter
    title: python-frontmatter 1.3.0 source distribution
    resource: https://files.pythonhosted.org/packages/9d/e8/79cbe69864d44f3b48e70ebee0a872a7d5a4e7150c9f8577ed7a5beefff0/python_frontmatter-1.3.0.tar.gz
    accessed: 2026-12-30
  - id: pyyaml
    title: PyYAML 6.0.5 source distribution
    resource: https://files.pythonhosted.org/packages/e8/84/61687654a726c5a28b92f74c70745ee9bf769167e0222135399fe183abbe/pyyaml-6.0.5.tar.gz
    accessed: 2026-12-30
---

# Python frontmatter serialization and mapping order

The document writer, the two OKF write transforms and the git conflict-file
writes depend on these serializer behaviors. This page covers YAML mappings
and formatting; it does not cover alternate frontmatter handlers.

## Claims

- `frontmatter.dumps` forwards keyword arguments through `BaseHandler.format`
  and `YAMLHandler.export` to `yaml.dump`. The YAML handler supplies safe
  dumping, block style and Unicode defaults, but no sorting override
  (`frontmatter/__init__.py`, `default_handlers.py`). [source: frontmatter]
  [pins: tests/test_managers_document_write.py::TestWrite::test_frontmatter_keeps_its_order_and_its_values]
- PyYAML's `dump_all` defaults to `sort_keys=True`. Its mapping representer
  starts with `mapping.items()` and sorts only when this flag is true;
  nested mappings and mappings inside sequences use the same representer
  setting (`lib/yaml/__init__.py`, `representer.py`). Both `SafeDumper` and
  `CSafeDumper` pass that flag to the representer (`dumper.py`, `cyaml.py`).
  [source: pyyaml]
  [pins: tests/test_managers_document_write.py::TestWrite::test_frontmatter_keeps_its_order_and_its_values]
- The YAML constructor inserts mapping entries in node order
  (`lib/yaml/constructor.py`, `BaseConstructor.construct_mapping`), so a
  parsed ordinary mapping exposes the serialized field order. [source: pyyaml]
  [pins: tests/test_managers_document_write.py::TestWrite::test_frontmatter_keeps_its_order_and_its_values]
- Formatting is reconstructed: the YAML handler dumps metadata afresh and
  `BaseHandler.format` strips the assembled document. Mapping-order
  preservation does not promise comments, quoting, whitespace or exact-byte
  fidelity. [source: frontmatter]
- `Post.__init__(content, handler=None, **metadata)` takes the properties as
  named arguments, and `frontmatter.loads` builds its result with
  `Post(content, handler, **metadata)`. A property named `content` or
  `handler`, or one whose name is not a string (`2025: 400`), therefore
  raises `TypeError` there. `Post(content, **metadata)` raises for `content`
  too, but takes `handler` for the post's own handler and drops the property.
  `frontmatter.parse` returns the metadata and the body apart and has no such
  limit (`frontmatter/__init__.py`). [source: frontmatter]
  [pins: tests/test_scanner.py::TestParseFrontmatter::test_any_property_name_is_read, tests/test_managers_document_write.py::TestWrite::test_any_property_name_is_written]
- `frontmatter.parse` keeps the loaded block only when it is a `dict`. For a
  list, a string or a number it returns the default metadata and the text
  after the block, without the block and without an error
  (`frontmatter/__init__.py`). [source: frontmatter]
  [pins: tests/test_scanner.py::test_text_between_two_rules_is_in_the_body]

## Project decision and refutation

The [frontmatter contract](../design.md#frontmatter-handling) disables sorting
at every frontmatter serializer: the document writer, the two OKF transforms
and the two git conflict-file writes. The OKF transforms
retain surviving field positions while changing their owned trust fields.
`scanner.py` sets a post's metadata as a dictionary, never as named arguments
(#2951), and `parse_frontmatter` puts a dropped block back into the body
(#3071).
[pins: tests/test_okf_write_stamp.py::TestApplyOkfWriteStamp::test_preserves_sources_and_other_fields, tests/test_okf_write_stamp.py::TestAppendOkfVerification::test_preserves_body_and_other_fields, tests/test_git_conflict_policy.py::test_a_note_is_marked_as_the_earlier_resolver_marked_it]

The source distributions' SHA-256 values match `uv.lock`: python-frontmatter
`acc73e477a568dc2a25c9e130c6c68ae8daa8c204c8f7e813db47d6a7280dcf2`;
PyYAML `0a4ff1cc504d5eb9d6b29df2b701379809d9a98a6d30c09a0ae135feb9b3b5f4`.
The refute pass rechecked the forwarding chain, both safe dumper paths, the
recursive representation calls and loader insertion. It found no handler
override that would prevent `sort_keys=False` reaching PyYAML. These claims
are scoped to the pinned sources, not an assertion about every YAML emitter.
