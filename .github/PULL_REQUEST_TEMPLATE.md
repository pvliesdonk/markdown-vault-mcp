## Closes / Refs

Closes #N  (or `Refs #N` if not closing)

> **No orphan PRs.** Create the issue first if none exists. Pure typo fixes
> and Renovate dependency bumps excepted.

## What & why

One or two sentences, in observation terms: what changed, and why.

## Governing north star

Name the big idea this change touches, from the north star in
`docs/design/north-stars.md` that governs it, and say in one line whether the
change moves toward it, makes no difference, or is a detour the account
holder accepted on the issue. When it touches none of the big ideas, name the
north star and say so. Write "none" when the change touches no governed
subsystem. What to do with a change that moves away: the
`working-under-a-north-star` skill.

## Choices

List each choice the account holder might reasonably have made differently,
with the reason: "I chose Y over Z because W." Leave out choices that only
show inside the code. Write "none" when there are none.

## What this PR deliberately does NOT do

List each deferral with its tracking issue number. A change that says what
it deliberately did not do is easier to trust than one that appears to have
found nothing.

- (deferral): #N

## Design

<!-- For a feature, include the spec agreed in session or offline here.
     Fold longer text in <details><summary>Approved design</summary> ...
     </details>, with blank lines around the Markdown body.
     Small bugs and enhancements may leave this section empty.
     If the complete PR body would exceed 65,536 characters, attach the
     spec .md in GitHub's UI and link it here, keeping a decision summary.
     Attachment is a human step; do not use undocumented upload APIs.
     Specs and plans under docs/superpowers/ stay local and gitignored. -->

## Local review

- [ ] Ran the `self-reviewing` skill on the cumulative diff before opening
      this PR and before each later push, and fixed or justified every
      finding.
- [ ] Any commit carrying `!` breaks an operator or library surface that
      existed at the **last stable release** (see the breaking-change policy
      in `AGENTS.md`) — MCP-surface changes (tools, resources, prompts) alone
      do not earn a `!`. The `!` in the title is the only marker: no line of
      this body opens with `BREAKING CHANGE:`.

## Docs impact

- [ ] `README.md`
- [ ] `docs/` site pages
- [ ] `docs/design/`
- [ ] Inline docstrings
- [ ] Ported enduring decisions the spec explains but the code and
      `docs/design/` do not now show, or explained why none needed porting.

**Rule: code without matching docs is incomplete.**
