---
# Canonical MADR 4.0 template (https://github.com/adr/madr)
# Omit decision-makers/consulted/informed for solo repos; add them when a team needs them.
status: proposed | accepted | deprecated | rejected | superseded by ADR-NNNN
date: YYYY-MM-DD
---

# ADR-0000 — Title in the imperative

## Context and Problem Statement

State the forces at play in terms of **this system** — what made a decision necessary, what constraints bind it, and what was measured.

Durable rule: cite only real sources of truth (a file in `src/`, a published spec, an upstream issue/commit, or another ADR). Never cite ephemeral slice PRDs, local `evidence/<run>/` folders, or gitignored `research_repo/` checkouts — this ADR must stay true if every reference repo vanished.

## Decision Drivers

- Most important driver first.
- Second driver.

## Considered Options

- Option A
- Option B

## Decision Outcome

Chosen option: "Option A", because `<one-sentence reasoning grounded in the drivers>`.

### Consequences

- Good, because `<what becomes easy>`.
- Bad, because `<accepted cost or limitation>`.
- Name what a future reader will be tempted to "fix" and why it is shaped this way.

### Confirmation

Optional — name the deterministic check, contract test, or lint rule that enforces this decision. Delete this heading if none exists.

## Pros and Cons of the Options

### Option A

- Good, because …
- Bad, because …

### Option B

- Good, because …

## More Information

Optional — links to related ADRs, specs, or triggers that would revisit this decision.
