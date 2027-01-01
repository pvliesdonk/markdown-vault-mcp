---
name: working-under-a-north-star
description: Use before planning, changing or reviewing a subsystem listed in docs/design/north-stars.md, to judge whether the change moves the subsystem toward its intended end state or steers away from it, and what to do when it steers away.
---

# Working under a north star

A north star describes the intended end state of a subsystem: a few big
ideas that take many milestones to come true. Judge a change by its
direction, not by how far the code still is from the end state.

1. Find the subsystem in `docs/design/north-stars.md` and read its north
   star in full before planning.
2. Ask: if the next ten changes did the same, would we be closer to the end
   state, or further from it?

   | The change | Do |
   |---|---|
   | Moves closer, or makes no difference | Continue. |
   | Moves away: it contradicts a big idea, extends something the end state has no place for, or makes a later step harder | Stop. |
   | Shows that a big idea may itself be wrong | Stop. |

   Fixing something that is due to disappear makes no difference; extending
   it moves away.
3. Name the big idea in the pull request, and say in one line how the change
   relates to it.

When you stop, write on the issue which idea is at stake and why. The
account holder chooses: change the plan, accept a detour and record what
will undo it, or reopen the north star (the `writing-a-north-star` skill).

A north star does not settle details. Take those from the issue,
`docs/decisions/` and `docs/design/design.md`, or decide them yourself.
