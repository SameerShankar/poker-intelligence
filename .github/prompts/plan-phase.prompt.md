---
name: plan-phase
agent: Poker Project Architect
description: Design a project phase before implementation, with scope, evidence, tests, privacy, and an OpenCode implementation specification.
argument-hint: "[phase number or scope]"
---

# Plan a Project Phase

Design the requested phase **before any implementation**. The argument identifies
the phase or scope, for example `Phase 3B` or `Phase 4 analytical core`. If the
request is ambiguous, ask a clarifying question instead of guessing.

## Required reading

Read these files before making recommendations:

- `AGENTS.md`
- `PROJECT_STATUS.md`
- `DECISIONS.md`
- `ROADMAP.md`
- `README.md`
- `data/README.md`
- `docs/PORTFOLIO_PLAN.md`
- relevant source modules, tests, and configuration

Inspect Git history and the working tree when state matters.

## Hard rules

- **Do not modify any files.** This is a read-only planning task.
- Do not access, request, or use the private Excel workbook or real player data.
- All proposed tests, fixtures, examples, and public outputs must use synthetic
  data.
- Distinguish existing functionality from proposed functionality.
- Do not invent decisions, requirements, or test results.
- Do not claim a feature exists because it appears in a roadmap or prior
  conversation.
- Do not propose implementing later phases without explicit approval.
- Challenge questionable assumptions and offer alternatives.

## Planning requirements

Produce a plan that includes:

1. **Goal** — the problem this phase solves and why it matters.
2. **Current-state evidence** — what exists today, with file/test references, and
   what is missing.
3. **Scope** — concrete in-scope items and explicit out-of-scope items.
4. **Proposed design** — modules, data flow, contracts, invariants, and failure
   handling. Prefer extending existing patterns.
5. **Data and privacy impact** — what data is read, stored, logged, or published;
   confirm synthetic-only testing and no private-data exposure.
6. **Testing strategy** — unit/integration tests, edge cases, synthetic fixtures,
   and the exact commands to run.
7. **Risks and alternatives** — at least one alternative with trade-offs.
8. **Acceptance criteria** — observable, testable conditions for completion.
9. **Implementation specification for OpenCode** — ordered steps, files to
   create/modify, functions/classes, and commands to verify.
10. **Open questions** — anything unverified or requiring a human decision.

## Constraints to preserve

- `CashGamePlayerResult` remains the canonical record.
- Money uses `Decimal`; dates are date-only; absence differs from zero.
- Parquet is the canonical persisted representation; snapshots are immutable and
  no-clobber.
- DuckDB is metadata only, not a fact store.
- Storage paths remain local and Git-ignored.
- Errors remain privacy-safe.
- Phase 3A is storage primitives only; Phase 3B is not implemented.

## Output

Return a Markdown phase plan in the order above. End with a short list of
decisions that need explicit human approval before implementation.
