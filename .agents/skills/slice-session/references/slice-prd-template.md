# SL-0NN — <capability in the user's words>

Milestone: <name> · State: open · Depends on: — · Closes: —

> Ephemeral build-evidence document. Delete when the slice ships; promote durable decisions to a MADR ADR or code comment first.
> Write to be grepped: no hard-wrapped paragraphs, one fact per table row, full file paths verified on disk (`test -e`).

## Outcome

One sentence: what a user can do afterwards that they cannot do now.

## Demo

A numbered cold-start script run against the real app (or the exact executable exit gate for a non-UI/CLI slice).

1. Cold start: …
2. Exercise the capability end-to-end: …
3. Verify persistence, error handling, and before/after measurements: …

## Who else implements this

*(Include when the repository maintains reference repos under `research_repo/` or `research_repos/`; omit otherwise.)*

| Repo | Has it | Entry points | Approach in one line |
| --- | --- | --- | --- |
| `<repo>` | FULL / PARTIAL / ABSENT | `<verified paths>` | `<one-line summary>` |

## Implementation inventory

*(Include when reference repos implement the capability: exact disk-verified file paths grouped by concern, not prose summaries.)*

| Concern | Files |
| --- | --- |
| Data model / schema | |
| API / ports | |
| Client / state | |
| UI / CLI entry point | |
| Error / empty / edge cases | |

## Trade-offs and what we adopt

| Axis | Options seen | Trade-off | Our choice, and why |
| --- | --- | --- | --- |

## Gap analysis

Compare our current code against the target behavior or references, file against file. State plainly: absent · unreachable · partial · complete.

| Concern | Ours today (file) | Target / reference (file) | Gap |
| --- | --- | --- | --- |

## Deviations

What we deliberately do not adopt and why. Lasting deviations become ADRs.

## Open decisions

Unresolved questions requiring evidence before implementation.

## Surface

| Layer | Files |
| --- | --- |
| domain | |
| api / ports | |
| adapter / client | |
| ui / cli | |
| tests | |

## Tasks

One TDD unit and one Conventional Commit per task. Every task ends with `After this task:` naming what a person or agent can observe or run.

- [ ] T1 — … After this task: …
- [ ] T2 — … After this task: …

## Out of scope

What this slice deliberately leaves out and which later slice owns it.
