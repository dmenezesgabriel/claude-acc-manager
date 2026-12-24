---
name: next-task
description: Orient on the repo docs and execute the next milestone task — strict TDD, per-commit gate
allowed-tools:
  - read
  - grep
  - glob
permissions:
  allow:
    - Exec(git status)
    - Exec(git log)
    - Exec(git diff)
triggers:
  - user
---

# Execution session

You are starting a clean session with no memory of earlier ones. The repo's docs and git history are your memory. Follow these steps in order.

## 1. Orient — grep first, read only what you need

- Run `git log --oneline -15` and `git status --short`. Uncommitted or untracked work means an earlier session stopped partway through — understand it before starting anything new.
- Open `maintainer/backlog.md`. Its "Finding things" table lists the greps. Find the next milestone: `grep -n "open ← next" maintainer/backlog.md`.
- If that milestone has a PRD, it is `maintainer/slices/SL-NNN-*.md` — find its first unchecked task with `grep -n "\[ \]" maintainer/slices/SL-NNN-*.md`. If it has none, you write it first (§3).
- If the milestone is a research or prototype milestone (its row says "research" or "prototype", e.g. M29), it has no PRD: its scope is the open-question rows it names in `maintainer/research/*.md`, and its output goes into that file's findings table and into ADRs. It changes nothing under `src/` or `test/` (`git status --short -- src test` stays empty). Every number carries the command that produced it, every `research_repos/` path is checked with `test -e`, every external claim carries a URL fetched in that session, and every secret is read inside a process and never printed, logged or committed.
- For the multi-provider milestones (M29–M34), read `maintainer/research/multi-provider.md` first: its Policy table, `PV-` facts and `OQ-` questions are the evidence the rows were written from. Grep an id instead of re-deriving it: `grep -n "PV-012" maintainer/research/multi-provider.md`.
- For a decision, grep the ADR id (`grep -rn "ADR-0009" docs/`) and read only that ADR.
- Follow `AGENTS.md`. Do the searches yourself; spawn agents only if I ask.

## 2. Scope — one task per session

- Do **one task** (`T<n>`) of the current milestone, commit it, then stop: the next session takes the next task. If a task is too big, split it in the PRD first, then do the first piece.
- Finish what was started. No new milestone while an earlier one is `open` or `partial`.
- Before writing code, invoke the `engineering-mode` skill and follow it, loading the principle and `find-*` skills it routes to only where their situation fits. Where a skill disagrees with `AGENTS.md` or this file, `AGENTS.md` and this file win: test-first work and the commit gate are never relaxed. Name in the commit body each principle that changed a decision.

## 3. If the milestone has no PRD, write it first

Copy `maintainer/slices/_TEMPLATE.md` to `maintainer/slices/SL-NNN-<slug>.md`. A PRD exists so the executing session never guesses and never assumes. It is not ready without:

- **Who else implements this** — a row per reference repo in the table at the end of this file, including those lacking the feature, plus the vendor whose behaviour we interoperate with (claude-code, the `opencode` CLI, the `agy` CLI). A capability present in none is an invention and must be justified.
- **Implementation inventory** — per repo that has it, the actual files to open grouped by concern (domain, ports, use case, adapter, CLI entry, persistence, edge cases). Paths, not summaries. Where two repos disagree, the disagreement is the decision the milestone must make — name it.
- **Gap analysis** — our code against the references, file against file: absent, unreachable, partial, or complete.

Verify every `research_repos/` path with `test -e` in the session that writes the PRD. Symbol greps find candidates; open the files before counting them. Cite `path` (add a `~N` line hint only if checked today).

## 4. Build — strict TDD, evidence over assumption

- **Before writing code, analyze the source and docs of the reference repos** named in the PRD and take the best of them (`research_repos/`, read-only — never install, import, link, vendor, or commit it).
- Test-driven development strictly: RED → GREEN → REFACTOR. Each unit is one conventional commit (`type(scope): imperative` — scope = component or concern).
- Act on measurement and reading, never on assumption. **No workarounds, no band-aids, no over-engineering, no dead code.** Minimum code that solves the problem; refactor carefully when needed.
- A defect you introduce is yours to fix before you stop, whether or not it was planned — with a regression test.
- You may `curl` and web-search to double-check facts when the references and official docs don't settle one.
- Tests are hermetic (injected paths/clocks/transports/process runners), Triple-A, named fakes in `test/support/`, tree mirrors `src/`. A provider CLI (`claude`, `opencode`, `agy`) is faked by a named fake runner or a fake executable on a scratch `PATH`, never by a live call inside the unit suite.

## 5. Providers — only sanctioned mechanisms

- A provider is talked to only through a mechanism in the Policy table of `maintainer/research/multi-provider.md`. Adding a mechanism means first adding a row there with its evidence (a reference that ships it, or the vendor's own documented command). A route that table forbids is never used, not even in a prototype.
- Secrets (OAuth tokens, API keys) are never printed, logged, committed, or put in a commit body, test fixture or doc. Fixtures use obviously fake values. A live check prints only status codes, field names and percentages.
- A live check that changes the user's real provider state (a switch, an added credential) reads and records the original state first and restores it before the session ends, then reads it back and compares.
- Anything only the user can do — a browser sign-in, a paid subscription, renaming the GitHub repo, PyPI or GitHub settings, pushing — is asked through your question tool with the exact command or click needed. Never do it yourself and never wait for it in a loop.

## 6. Close the step

- The gate is the commit: `uv run pre-commit run --all-files` (actionlint, pyright strict, deptry, bandit, vulture, xenon, import-linter, pytest ≥95% branch, mutmut — see `docs/adr/0011-strict-tdd-per-commit-gate-coverage-and-mutation.md`). No `--no-verify`, ever. A research/prototype commit that touches only `maintainer/` and `docs/adr/` still runs the gate.
- Run the gate the way `AGENTS.md` "Host resources" says (`devjob` when present). Start it in the background and wait for it inside the same turn with one blocking command that checks its result every 60 seconds; never end the turn while it runs, and never commit before reading every hook's result.
- A hook that fails, then passes on a re-run, is a defect in the test or the tool: find its cause and fix it test-first in its own commit before shipping. "Passed on re-run" is not a result.
- Gate and milestone-exit measurements go in the **commit body**, never in a doc: each hook with its result, and the validation commands with their output.
- Update the PRD checkboxes and the backlog row by **editing** — one line per milestone, no dated blocks.
- When a milestone ships: record the exit-gate numbers in the closing commit body, mark the row `shipped`, move `open ← next` to the next row, delete its slice PRD — durable residue goes into an ADR or a code comment first.
- Never push: the maintainer pushes. Stop, and report what shipped, what you measured, and what the next task is.

## Release (M18, M28)

- Versions, `CHANGELOG.md`, `v*` tags, and PyPI uploads are **CI artifacts** — semantic-release derives them from conventional commits. Never bump `version` in `pyproject.toml`, hand-edit `CHANGELOG.md`, create or push a tag, or publish a dist inside a session.
- Commit messages are the release input — keep them conventional (`feat`/`fix`/`docs`/`chore`/`refactor`/`test`/`perf`, `!` or `BREAKING CHANGE` for majors) so the version bump parses correctly. The rename (M30) is a breaking change.
- A session fixes code; the release workflow cuts it. If a release itself misbehaves, that's the defect to fix (in the workflow or tool config), never a manual release.
- CI is supply-chain surface: actions pin by SHA, and every scanner M14 installs (`zizmor`, `gitleaks`, `pip-audit`, CodeQL, Scorecard) must stay green — a new finding is a defect to fix, never suppress or exclude-rule around it.

## Reference repositories — `research_repos/`, read-only and untracked

| Repo | Read it for |
| --- | --- |
| `claude-swap` (Python) | switch transaction + rollback, claude-code mkdir locks, autoswitch loop, poll policy, usage store/backoff, identity oracle |
| `ai-usagebar` (Rust) | `CLAUDE_CONFIG_DIR` account model, `account switch` (dry-run, outgoing capture), flat 429 backoff, usage response parsing; OpenCode Go usage (`src/opencode_go/`); Antigravity via `agy` (`src/antigravity/agy.rs` — its `cloud.rs` path calls a forbidden route, read it only to know what not to do) |
| `t3code` (TypeScript) | how a shipped product talks to each provider: opencode-go usage (`packages/provider-opencode/src/server/usageLimits.ts`), Antigravity usage and per-profile isolation (`apps/server/src/provider/antigravityUsageLimits.ts`, `antigravityAuthSupport.ts`), Claude usage windows (`apps/server/src/provider/claudeUsageLimits.ts`) |
| `opencode` (TypeScript) | the vendor's own source: `auth` commands (`packages/cli/src/commands/commands.ts`, `packages/cli/src/commands/handlers/auth/`), Console/Go provider wiring (`packages/core/src/plugin/provider/opencode.ts`), and Go usage fetching (`packages/core/src/usage-limits.ts`) |
| `toad` (Python) | textual-8.x idioms (`getters`, `@work`/`@on`, `data_bind`, `AUTO_FOCUS`), UX affordances (help panel, throbber, terminal title, breakpoints, key-accelerated menus, schema-driven settings screen), `Visual`/`Strip` renderers, rich CLI output |
| `textual` (Python) | the TUI framework's own source when a widget's behaviour is in doubt |

Refresh a clone with `git -C research_repos/<repo> pull --ff-only` when its HEAD is older than the question you are answering; record the HEAD you read in the PRD or findings row. Structural conventions live in `docs/adr/0010-package-by-component-import-linter-contracts.md` (package-by-component + import-linter) and `AGENTS.md` — no external exemplar.
