---
type: Reference
title: MCP Events in fastmcp-events
description: What the SEP-3415 events extension and fastmcp-events 4.2.6 do that the note-save events rely on — methods, protocol gate, subscription arguments, cursors, retention, push and authorization
subject_version: "SEP-3415 Beta spec at ext-events c77b8439; fastmcp-events 4.2.6; fastmcp 4.2.6; mcp-types 2.3.0"
valid_for: "fastmcp-events 4.2.x and the SEP-3415 Beta spec; re-check on any fastmcp-events release, since the package marks its API experimental"
generated:
  by: process:researching-references
  at: 2026-11-28T18:49:10+00:00
stale_after: 2027-05-28T18:49:10+00:00
status: draft
sources:
  - id: spec
    title: MCP Events extension, Beta specification (SEP-3415, merged 2026-11-19)
    resource: https://github.com/modelcontextprotocol/ext-events/blob/c77b84395eff0ae32f53b0516c2214fe276ed050/specification/beta/events/events.mdx
    accessed: 2026-11-28
  - id: events-ext
    title: fastmcp-events 4.2.6 wheel, fastmcp_events/extension.py and __init__.py
    resource: https://pypi.org/project/fastmcp-events/4.2.6/
    accessed: 2026-11-28
  - id: events-reg
    title: fastmcp-events 4.2.6 wheel, fastmcp_events/registration.py
    resource: https://pypi.org/project/fastmcp-events/4.2.6/
    accessed: 2026-11-28
  - id: events-log
    title: fastmcp-events 4.2.6 wheel, fastmcp_events/log.py
    resource: https://pypi.org/project/fastmcp-events/4.2.6/
    accessed: 2026-11-28
  - id: events-models
    title: fastmcp-events 4.2.6 wheel, fastmcp_events/models.py and _constants.py
    resource: https://pypi.org/project/fastmcp-events/4.2.6/
    accessed: 2026-11-28
  - id: mcp-types
    title: mcp-types 2.3.0 wheel, mcp_types/version.py and mcp_types/_types.py
    resource: https://pypi.org/project/mcp-types/2.3.0/
    accessed: 2026-11-28
  - id: fastmcp-extensions
    title: fastmcp 4.2.6 wheel, fastmcp/server/extensions.py
    resource: https://pypi.org/project/fastmcp/4.2.6/
    accessed: 2026-11-28
  - id: fastmcp-http
    title: fastmcp 4.2.6 wheel, fastmcp/server/http.py
    resource: https://pypi.org/project/fastmcp/4.2.6/
    accessed: 2026-11-28
---

# MCP Events in fastmcp-events

The note events in `_events.py` (design sections "MCP Events: note saves
(#2589)", "MCP Events: note removal and relocation (#2590)" and "MCP Events:
recorded OKF reviews (#2591)") are served by `fastmcp_events.EventsExtension` from the
`fastmcp[events]` extra. This page records only the behaviour that contract
depends on.

## Note event contract

On writable Streamable HTTP servers, successful Markdown `write`, `edit` and
`append` calls publish `vault.note.saved` with the resolved target path and
operation. Successful Markdown `delete` calls, and note-named `rename` calls
with either physical endpoint Markdown, publish `vault.note.deleted` and
`vault.note.renamed` with the physical paths. A
delete's or rename's old stored path is recorded before the entry vanishes.
Other stored spelling is recovered after the tool returns. If a parent cannot
be listed or a name recovered, that component keeps its resolved spelling.
Concurrent changes after the call can affect discovery. Directory filters
match exact case, and a rename matches either folder once. An error after a
change leaves it without an event, since the tool result is the publication
boundary. An `okf_verify` call that writes a `verified` entry to a Markdown
note publishes `vault.note.review_recorded` with the physical path, and no
`vault.note.saved`. `replace_text`, `move_folder`, `fetch`, link rewrites and
the other OKF write tools emit nothing.

## Package and protocol gate

- The package implements `io.modelcontextprotocol/events` (`_constants.py`)
  [source: events-models]. Its docstring marks the API experimental, open to
  change without deprecation, and 4.2.6 pins `fastmcp-slim[mcp]==4.2.6`
  (`__init__.py`, wheel `METADATA`) [source: events-ext].
- The extension is defined for protocol revision `2026-07-28` and later
  [source: spec]. The package binds `events/list`, `events/poll` and
  `events/stream` only for `MODERN_PROTOCOL_VERSIONS`, `("2026-07-28",)` in
  mcp-types 2.3.0 (`_EVENTS_METHOD_VERSIONS`, `version.py`)
  [source: events-ext] [source: mcp-types]. What an older session receives
  was not observed [unverified: a raw JSON-RPC call at an older revision
  would settle it].
- `events/list` returns each type's `name`, `description`, `delivery`,
  `inputSchema` and `payloadSchema` (`_handle_list`) [source: events-ext].
  An unknown name is `-32023` (`NOT_FOUND`) [source: events-models].
  [pins: tests/test_note_events.py::test_http_discovery_poll_and_save_boundaries]

- `ServerExtension.intercept_tool_call` wraps the continuation after middleware
  and before the tool body, receiving its result when awaited
  (`intercept_tool_call`) [source: fastmcp-extensions].
  [pins: tests/test_note_events.py::test_http_discovery_poll_and_save_boundaries]

## Subscription arguments

- A model's `for_subscription` method defines the type's `inputSchema` and
  returns the payload to deliver or `None` to skip
  (`EventRegistration.__init__`) [source: events-reg].
- Arguments are validated on every poll, the null-cursor one included, and
  on stream open. A failure is `INVALID_PARAMS` (`poll`, `_handle_stream`)
  [source: events-reg] [source: events-ext].
  [pins: tests/test_note_events.py::test_invalid_directory]
- The log holds every occurrence of the type, and each subscription's
  arguments select from it at read time, so retention counts occurrences
  across all subscriptions (`poll`) [source: events-reg].
  [pins: tests/test_note_events.py::test_directory_matches_path_components]

## Emit, cursors and retention

- `emit(payload)` fixes the `eventId` and timestamp once, so every poll and
  stream sees the same occurrence (`EventRegistration.emit`)
  [source: events-reg].
- A poll with a `null` or absent cursor returns no events and a fresh cursor
  [source: spec] [source: events-reg].
- The default `InMemoryEventLog` keeps one bounded `deque` per type in the
  server process, sized by `EventsExtension(emit_buffer=N)`
  [source: events-ext] [source: events-log].
- A cursor older than the oldest retained occurrence, from another epoch (a
  restart), or malformed, is answered from the oldest retained occurrence
  with `truncated: true`, the spec's one gap signal (`_start`)
  [source: events-log] [source: spec].
  [pins: tests/test_note_events.py::test_retention_gap]

## Push

- `events/stream` holds the request open and sends each occurrence as
  `notifications/events/event`, after an `active` frame with a cursor
  (`_handle_stream`) [source: events-ext].
  [pins: tests/test_note_events.py::test_push_receives_later_save]

## Authorization

- The extension has no authorization check of its own [source: events-ext].
  With an auth provider, FastMCP wraps the whole Streamable HTTP route in
  `RequireAuthMiddleware`, so the event methods are authenticated like a
  tool call [source: fastmcp-http].
  [pins: tests/test_note_events.py::test_bearer_auth_gates_events]
- Authentication is per HTTP request, so 4.2.6 does not re-verify an open
  stream [source: fastmcp-http]. The spec's "Authorization" section says a
  server SHOULD re-verify periodically [source: spec]. [unverified: expiring
  a token on an open stream would settle it]

## Not covered

- Webhook delivery, `server/discover`, `subscriptions/listen`, shared logs
  (`fastmcp_events.docket_log`) and batch limits (`maxEvents`, `maxAgeMs`).
