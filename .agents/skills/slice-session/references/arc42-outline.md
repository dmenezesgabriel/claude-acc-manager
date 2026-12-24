# Architecture outline (arc42)

Reference: <https://arc42.org/documentation/>.

Keep everything in one `architecture.md` while small; split sections 5, 6, and 8 into `architecture/building-blocks.md`, `architecture/runtime-views.md`, and `architecture/cross-cutting.md` once `architecture.md` grows past ~300 lines, and link them from a routing table at the top of `architecture.md`.

Durable rule: cite only real sources of truth (`src/`, ADRs, published specs). Never cite `research_repo/` or ephemeral slice PRDs.

| § | Section | Put here |
| --- | --- | --- |
| 1 | Introduction and goals | Requirements overview, top 3–5 quality goals, stakeholders, explicit out-of-scope list |
| 2 | Constraints | Technical, organizational, and convention constraints (link each to its ADR) |
| 3 | Context and scope | Business context (actors/external systems) and technical interfaces/protocols |
| 4 | Solution strategy | Fundamental architectural choices mapping quality goals to mechanisms |
| 5 | Building block view | Level 1 containers/components, Level 2 key internals, enforced dependency rules |
| 6 | Runtime view | Key end-to-end scenarios (startup, critical write path, failure/recovery flows) |
| 7 | Deployment view | Infrastructure/runtime environments (optional for pure local libraries) |
| 8 | Cross-cutting concepts | Domain model, error handling, observability, testing strategy, UX/a11y rules |
| 9 | Architecture decisions | Index or pointer to `adr/` (MADR) — avoid duplicating ADR prose here |
| 10 | Quality requirements | Measurable quality scenarios and performance/size budgets |
| 11 | Risks and technical debt | Known risks, deliberate deferrals, and tracked debt |
| 12 | Glossary | Ubiquitous domain terms — one canonical name per concept |
