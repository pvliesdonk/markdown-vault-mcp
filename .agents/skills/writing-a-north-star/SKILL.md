---
name: writing-a-north-star
description: Use when writing a north star for a subsystem, when rewriting or shortening an adopted one, or when reopening one because a change showed that one of its big ideas may be wrong.
---

# Writing a north star

A north star describes the intended end state of a subsystem: the few big
ideas that take many milestones to come true, and why they matter. It exists
so that small changes add up to that picture instead of drifting from it. It
is not a plan, a specification or a record of decisions.

## 1. Talk first

Interview the account holder with the `grilling` skill. Settle these first:

- What is true when this subsystem is finished, and for whom?
- Why does that matter?
- Which sensible-looking changes would be wrong, and why?

Use research to inform the conversation, not as an outline. Play the big
ideas back as a short list. Draft only when the account holder agrees with
the list.

## 2. Write

Work from that list. Do not use another north star as a template.

- Open with the end state in one or two sentences.
- Define things as they are in the end state, never as a difference from today
  or from where the project began. Code that breaks an idea today is a fault to
  remove, not an example to explain the idea with.
- For each idea, write what is true, why it matters, and what would steer
  away from it.
- Name what is deliberately left open.
- Mention the route only where the route is part of the idea.

Keep it under two pages, about 1,000 words. If it is longer, details have
crept in.

## 3. Test every sentence

Without this sentence, could a sensible change steer away from the end
state? If not, it goes elsewhere:

| Content | Home |
|---|---|
| Status, adoption | The registry, `docs/design/north-stars.md` |
| Order of work, transition steps | `docs/design/roadmap.md` |
| What is built today | `docs/design/design.md` |
| Detailed decisions, and who said what | The issue, or `docs/decisions/` when costly to reverse |
| What an external spec says | `docs/design/reference/` |

## 4. Read it back

- Give a fresh agent only the document. Ask it for the big ideas, and to
  judge one change that fits and one that steers away, without telling it
  which is which. If it gets any of these wrong, rewrite.
- Ask the account holder: is this what you meant, and what is missing?

Propose it in a draft pull request. The account holder adopts it by merging.
Once the pull request has a number, add it to the registry in the same pull
request, as "adopted by merging #N": its merge date is the adoption date.

## Changing an adopted north star

- **Removing detail:** give each passage its new home first. Search the
  repository, tests and docstrings included, for text that quotes or cites
  it, and point that at the new home. List in the pull request what moved
  where, and any meaning that changed. Skip the audit.
- **Changing an idea:** open a research issue, and audit which code and
  planned work rest on that idea. Then start again at step 1.
