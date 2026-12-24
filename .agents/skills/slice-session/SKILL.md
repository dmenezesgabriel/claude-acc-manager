---
name: slice-session
description: Clean-session execution protocol for vertical-slice delivery backed by MADR ADRs, arc42 architecture docs, a milestone backlog, and ephemeral slice PRDs. Use when starting a fresh coding session to pick up the next slice or task from a repo backlog, when writing a slice PRD, or when closing and shipping a completed slice.
compatibility: Requires only python3 (3.11+ stdlib). Optional git snapshot uses git on PATH when inside a git repository.
---

# Slice execution session

You start each session with no memory of earlier ones. The repository's durable docs (MADR ADRs + arc42 architecture), backlog ledger, active slice PRD, and git history are your memory. Follow these steps in order.

## 1. Orient in one call

Run against the target repository (use `ekit` when installed via `engineering-kit`, or fall back to `python3 -I scripts/slice_orient.py <repo-root>` from this skill's root):

```bash
ekit orient <repo-root>
```

This returns one JSON object with the discovered layout (`docs/` or `maintainer/`), `git` status + recent commits, the `← next` backlog item, its PRD path, first unchecked task `T<n>`, referenced `ADR-NNNN` / `GAP-NNN` IDs, and warnings — without reading the entire backlog.

- If `git.dirty` is true, inspect uncommitted work from the interrupted session before starting anything new.
- Need to scan architectural decisions across many ADRs? Run `ekit adr-index <repo-root> --format markdown [--query <term>]` (or `python3 -I scripts/slice_orient.py <repo-root> --adr-index --format markdown`) and open only the matching ADR(s).
- Read repo-specific build gates, host-resource limits, and test commands from `layout.architecture` (§2 Constraints / §10 Quality requirements) and `layout.backlog`. If the repo also has an `AGENTS.md` or `CLAUDE.md`, treat it as optional extra context — never require it.

## 2. Scope — one task per session

- Execute **one task** (`T<n>`) of the active slice, then stop cleanly. If a task is still too large, split it in the PRD first and execute the first piece.
- Keep slices vertical: one user-visible capability crossing every needed layer, closed by a cold-start demo. Narrow the capability instead of cutting horizontally.
- Finish what was started: do not open a new slice while the active one is still `open` or `partial`.

## 3. Write and verify the slice PRD if missing

If `next_item.prd_path` is `null` (and the row is not a docs-only research item), write the PRD from the repo's `_TEMPLATE.md` or [references/slice-prd-template.md](references/slice-prd-template.md).

- Keep PRDs ephemeral: they hold dense build evidence (`research_repo/` paths, file-level gap analyses, trade-off comparisons) and are deleted on ship.
- Before starting `T1`, run [find-doc-drift](../find-doc-drift/SKILL.md) with `--scope prd` to verify deterministically that required sections are filled, no template placeholders remain, and every cited reference path exists on disk.

## 4. Build

- Read the reference implementations cited in the PRD before writing code; act on measured facts, not assumptions.
- Drive implementation with [engineering-mode](../engineering-mode/SKILL.md) and [tdd](../tdd/SKILL.md).
- Fix any defect you introduce before stopping. Never leave dead code, band-aids, or references to ephemeral slice IDs / `research_repo/` in durable code comments.

## 5. Converge and validate like a human

- Before marking the final task complete, compare the PRD's **Outcome**, **Demo**, and **Gap analysis** against the real codebase. If any requirement is unmet, append a new task to the PRD instead of shipping partial work.
- Run the slice's real-app Demo or Exit gate from a cold start and measure concrete numbers (latency, layout metrics, test counts, exit codes) — see [principle-prove-it-works](../principle-prove-it-works/SKILL.md).

## 6. Close the step (and separate `built` from `shipped`)

- Run the repository's full quality gate plus [find-doc-drift](../find-doc-drift/SKILL.md) (`--min-severity error --git-staged` when shipping). Put gate measurements in the **commit body**, never in backlog prose.
- Commit with a Conventional Commit and tick the completed `- [x] T<n>` checkbox in the PRD.
- **Built vs. shipped**: when all tasks, gates, and automated demo checks pass, report the slice as `built` (or `shipped` when the repo's policy allows agent-run acceptance).
- **On ship**: promote any lasting decision into a durable MADR ADR ([references/madr-template.md](references/madr-template.md)) or arc42 section ([references/arc42-outline.md](references/arc42-outline.md)), delete the ephemeral PRD file, edit the backlog row in place to `shipped`, and move `← next` to the next open row in the same commit.
- Stop and report: what shipped or reached `built`, what you measured, and what the next task is.

Tests: `python3 -I -m unittest discover -s scripts`.
