---
name: find-doc-drift
description: Audits a repository's MADR architecture decision records, arc42 architecture docs, vertical-slice backlog lifecycle, and active slice PRDs for structural drift, broken links, dangling shipped PRDs, missing reference paths, and ephemeral citations leaking into durable docs. Use before committing doc or slice changes, when auditing documentation health, or before shipping a slice.
compatibility: Requires only python3 (3.11+ stdlib). Optional git check uses git on PATH when --git-staged is passed.
---

# Find doc drift

Run against a repository root (defaults to `.`; use `ekit` when installed via `engineering-kit`, or fall back to `python3 -I scripts/find_doc_drift.py ...` from this skill's root):

```bash
ekit drift <repo-root> [--scope all|backlog|adr|arc42|prd|code] [--min-severity warning|error] [--git-staged] [--rev <git-rev>] [--summary]
```

Output is one JSON object per finding on stdout (`path`, `line`, `severity`, `code`, `message`, `fix`); errors go to stderr. Pass `--rev <git-rev>` to audit a committed snapshot via lock-free `git archive` (avoids working-tree races when called asynchronously after a commit); pass `--summary` to append a trailing `{"summary": true, "errors": N, "warnings": M}` line when findings are emitted. Exit `0` none at or above `--min-severity`, `1` findings reported, `2` bad input or no doc framework found.

A finding is a signal, not rigid bureaucracy. Use `--min-severity error` in pre-commit/CI gates for hard lifetime invariants (duplicate ADR numbers, multiple/shipped `← next` markers, dangling shipped PRDs, broken relative Markdown links across durable docs, missing `research_repo/` paths in active PRDs, and ephemeral paths leaking into durable docs or source comments), and review `warning` findings (missing dates, oversized backlog rows, missing arc42 sections) with judgment.

## Auto-discovery and overrides

No configuration file is required. The scanner discovers:
- Backlog: `docs/backlog.md` or `maintainer/backlog.md`
- MADR ADRs: `docs/adr/` or `maintainer/adr/` (accepts both upstream MADR 4.0 YAML frontmatter and `Status:`/`Date:` header lines)
- Active PRDs: `docs/slices/`, `maintainer/slices/`, `docs/prd/`, or `maintainer/prd/`
- arc42 entry: `docs/architecture.md` or `maintainer/architecture.md` (plus sibling `architecture/*.md`)
- Reference repos: `research_repo/` or `research_repos/`
- Source comments: `src/`, `app/src/`, `lib/` (Python via stdlib `tokenize`, C-family `//` and `/* */` comments only; strings and vendor/build trees skipped; override via `code_dirs`)

To override any path or exempt prefixes from `--git-staged` PRD-history checks, add `.engineering-kit.json` at the repo root:

```json
{
  "docs": {
    "backlog": "maintainer/backlog.md",
    "adr_dir": "docs/adr",
    "prd_dir": "maintainer/slices",
    "architecture": "docs/architecture.md",
    "research_dirs": ["research_repos"],
    "exempt_ship_prefixes": ["R"]
  }
}
```

## Gotchas

- `ADR-0001` is exempt from `adr.ephemeral_reference` because it documents the lifetime-boundary rule itself; placeholders containing `<`, `*`, `…`, or `...` are ignored everywhere.
- `prd.missing_reference_path` only runs when a local `research_repo/` or `research_repos/` directory exists on disk, so clean clones without untracked reference checkouts are not falsely flagged.
- Section 7 (Deployment view) is omitted from `arc42.missing_sections` because local-only tools and libraries legitimately skip it.

Tests: `python3 -I -m unittest discover -s scripts`.
