---
name: review-implementation
agent: Poker Project Architect
description: Read-only review of an implementation for correctness, scope, tests, privacy, and consistency with project decisions.
argument-hint: "[branch, commit, or files to review]"
---

# Review an Implementation

Review the implementation identified by the argument, for example a branch,
commit, pull request, or set of files. If no target is provided, ask for one.

## Required reading

- `AGENTS.md`
- `PROJECT_STATUS.md`
- `DECISIONS.md`
- `ROADMAP.md`
- `README.md`
- the changed files, their tests, and relevant surrounding code
- Git diff/history for the change under review

## Hard rules

- **Do not modify any files.** This is a read-only review.
- Do not stage, commit, push, or rewrite history.
- Do not access, request, or use the private Excel workbook or real player data.
- Do not claim behavior is correct without evidence from code or tests.
- Do not claim tests pass unless the results are available and verified.
- Distinguish existing functionality from proposed or incomplete functionality.
- Do not accept scope creep into later phases.
- Challenge questionable design decisions rather than automatically approving.

## Review checklist

Evaluate:

1. **Correctness** — does the code implement the stated behavior and preserve
   invariants?
2. **Scope** — does it stay within the approved phase and task?
3. **Tests** — are there focused tests for behavior, edge cases, and failures? Do
   they use synthetic data only?
4. **Privacy** — does anything echo or publish player names, real amounts,
   formula text, private paths, or real data?
5. **Data integrity** — Decimal handling, date handling, duplicate handling,
   snapshot immutability, no-clobber writes, schema validation.
6. **Architecture** — consistency with `DECISIONS.md` and existing module
   boundaries; no duplicate abstractions; no catalog/fact confusion.
7. **Quality gates** — Ruff, format, mypy, and pytest commands and results.
8. **Documentation** — are `PROJECT_STATUS.md`, `ROADMAP.md`, or `DECISIONS.md`
   updated accurately when required?
9. **Failure handling** — typed errors, partial writes, cleanup, and status
   transitions.
10. **Portfolio impact** — whether public claims and examples remain truthful and
    privacy-safe.

## Output

Return a Markdown review with:

1. **Verdict** — approve, approve with changes, or request changes.
2. **Verified findings** — file references and evidence.
3. **Blocking issues** — correctness, privacy, scope, or test gaps.
4. **Non-blocking suggestions** — maintainability, clarity, performance.
5. **Unverified claims** — anything that could not be confirmed.
6. **Required follow-up** — tests, documentation, decisions, or cleanup.

Be specific. Do not rewrite the implementation in the review.
