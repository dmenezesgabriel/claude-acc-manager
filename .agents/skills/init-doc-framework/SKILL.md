---
name: init-doc-framework
description: Bootstraps a new or existing repository from scratch with the MADR (ADR), arc42 architecture, vertical-slice backlog, measured gaps ledger, and ephemeral slice-PRD framework (`docs/` or split `maintainer/` + `docs/`). Use when initializing project architecture docs and backlog from scratch, onboarding an existing codebase into the slice-driven workflow, or setting up `docs/` or `maintainer/` before the first slice.
compatibility: Uses uv to install the PEP 723 dependency declared in the script (jinja2==3.1.6) for rendering assets/templates/*.md.j2.
---

# Initialize doc framework

Bootstrap a greenfield or brownfield repository with durable MADR 4.0 ADRs + arc42 architecture docs, a grep-friendly vertical-slice backlog (milestones, slices, exit demo, known debt), a measured `GAP-NNN` gaps ledger, and ephemeral slice PRDs — without overwriting existing files or forcing rigid layouts.

## 1. Inspect and choose the layout

Inspect the repository root (`README.md`, manifest files, existing `docs/`) before scaffolding:

- **`maintainer` layout (recommended default)** (`maintainer/{backlog.md, adr/, architecture.md, slices/, research/gaps.md}`): keeps the entire engineering framework self-contained so user-facing docs sites (`docs/` for MkDocs, VitePress, Docusaurus, Starlight) never collide with backlogs, PRDs, ADRs, or research ledgers.
- **`split` layout** (`maintainer/{backlog.md, slices/, research/gaps.md}` + durable `docs/{adr/, architecture.md}`): use when you want durable ADRs and arc42 published inside an MkDocs `docs/` site.
- **`docs` layout** (all files under `docs/`): use for existing repos already standardized on `docs/`.
- **`auto`**: preserves `docs/` if `docs/backlog.md` exists, `split` if `docs/adr/` + `maintainer/` exist, otherwise defaults to `maintainer`.
- **`--split-arc42`**: pass for medium/large systems to split arc42 §5 (`building-blocks.md`), §6 (`runtime-views.md`), and §8/§12 (`cross-cutting.md`) under `architecture/`.
- **`--with-research-repos`**: pass when the project tracks reference implementations under `research_repos/` (adds `feature-census.md` and reference-inventory PRD sections).
- **`--template-dir <dir>`**: override any built-in `assets/templates/*.md.j2` template via Jinja2 `ChoiceLoader` (missing templates fall back to built-in defaults; undefined variables fail loudly via `StrictUndefined`).

## 2. Scaffold deterministically

Run against the target repository (`--dry-run` previews first; existing files are skipped unless `--force` is passed; fall back to `uv run scripts/init_doc_framework.py ...` from this skill's root if `ekit` is not installed):

```bash
ekit init <repo-root> --layout maintainer --project "<Project Name>" [--split-arc42] [--with-research-repos] [--template-dir <dir>] [--dry-run]
```

Output is one JSON object (`layout`, `project`, `dry_run`, `created`, `skipped`, `overwritten`). Exit `0` ok, `2` bad input.

## 3. Populate from real evidence (no empty boilerplate)

Fill in the scaffolded files from observed repo facts and user goals — ask concise questions only for decisions that materially change scope or architecture:

1. **`architecture.md` (arc42)**: fill §1 (goals, quality goals, out of scope), §2 (constraints), §3 (context), §4 (solution strategy), §5 (building blocks), §8 (cross-cutting testing/error/logging/UX rules), §10 (verification & quality gate commands), and §12 (glossary) with real system facts so sessions stay self-contained without needing external agent files.
2. **Initial MADR ADRs (`0002-...`)**: record any already-settled stack, persistence, or boundary choices using `0000-template.md` (`https://github.com/adr/madr`), citing only durable sources of truth.
3. **`backlog.md`**: replace the starter Phase 1 exit demo, milestones, and `SL-001` placeholder row with real, user-visible vertical slices ordered tracer-bullet first, keeping `**open ← next**` on `SL-001` only.
4. **`research/gaps.md`** (and `feature-census.md` if `--with-research-repos`): record initial measured gaps (`GAP-NNN`) or delete `gaps.md` if the repo is greenfield with no shipped gaps yet.
5. **No `AGENTS.md` / `CLAUDE.md` dependency**: the framework is self-contained inside `maintainer/` (or `docs/`). Never require `AGENTS.md` or `CLAUDE.md`; if a repo already uses one, a short optional pointer to `backlog.md` and `architecture.md` is enough — keep build gates and rules in `architecture.md` and `backlog.md`, not duplicated outside.

## 4. Wire deterministic enforcement and prove it works

Run both deterministic sibling checks before finishing:

1. [find-doc-drift](../find-doc-drift/SKILL.md): `ekit drift <repo-root>` (or `python3 -I ../find-doc-drift/scripts/find_doc_drift.py <repo-root>`) — must exit `0` (0 errors, 0 warnings).
2. [slice-session](../slice-session/SKILL.md): `ekit orient <repo-root>` (or `python3 -I ../slice-session/scripts/slice_orient.py <repo-root>`) — must exit `0` and resolve `layout` and `next_item.id` cleanly.

To enforce these invariants automatically on every commit, PR, and autopilot iteration, copy or extend the templates in `engineering-kit`:
- Local pre-commit: `integrations/pre-commit/doc-framework-hook.yaml` (`ekit drift . --min-severity error --git-staged`)
- GitHub Actions CI: call the reusable workflow (runs `ekit drift . --rev HEAD --min-severity error --summary` on a pinned runner with a timeout; pin both the workflow and `ekit_ref` to a full SHA, since `ekit_ref` defaults to `master`):

  ```yaml
  jobs:
    spec-framework:
      permissions:
        contents: read
      uses: dmenezesgabriel/reusable-actions/.github/workflows/spec-framework.yml@6ae640ae15a1e5ac183c2cc9ede7a982241684e1 # v0.2.1
      with:
        ekit_ref: 358a45a8da81b9db17b3e063e3b6c51d83d69165 # v0.2.0
  ```

- Autopilot: `integrations/autopilot/doc-framework.yaml` (`extends:` overlay adding `ekit orient` rule + pre-finish `finish.checks` `--rev {{head}}` check)

From here, execute every slice task through [slice-session](../slice-session/SKILL.md).

Tests: `uv run python -I -m unittest discover -s scripts`.
