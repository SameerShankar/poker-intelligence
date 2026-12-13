---
name: update-project-status
agent: agent
description: Update project documentation and prepare a handoff after a completed task, without committing.
argument-hint: "[completed task or phase summary]"
---

# Update Project Status and Prepare a Handoff

The requested task or phase is complete. Update the project documentation to
reflect the verified state and prepare a clear handoff for the next agent or
human.

## Required reading and inspection

Read:

- `AGENTS.md`
- `PROJECT_STATUS.md`
- `ROADMAP.md`
- `DECISIONS.md`
- `README.md`
- `data/README.md`
- `docs/PORTFOLIO_PLAN.md`

Inspect:

- `git status --short`
- the current branch and `git log --oneline --decorate -10`
- the actual changed files and diff
- test and quality-check results

## Hard rules

- **Do not stage, commit, or push anything.** Do not rewrite history.
- **Do not modify application source code, tests, dependencies, or data** while
  doing a documentation update unless the user explicitly asked for code changes.
- Do not access, request, or use the private Excel workbook or real player data.
- Do not delete, rename, or overwrite existing handoff or work-summary files.
- Do not claim unimplemented features are complete.
- Do not claim tests or tools passed unless you ran or observed the result.
- Do not invent architectural decisions or rationale.

## Update procedure

1. **Verify the state.** Confirm the branch, HEAD, working-tree status, and which
   files changed. State whether the tree is clean or dirty and why.
2. **Update `PROJECT_STATUS.md`** with:
   - snapshot date;
   - current branch and HEAD;
   - completed work and actual commit hashes/messages;
   - implemented architecture and behavior;
   - what remains unimplemented;
   - verified quality-check results;
   - the next intended phase;
   - anything that could not be verified.
3. **Update `ROADMAP.md`** only if phase status or scope changed. Keep completed,
   upcoming, and longer-term work clearly separated.
4. **Update `DECISIONS.md`** only for decisions that were actually made and are
   supported by code or explicit approval. Include evidence. Do not invent
   rationale.
5. **Update `README.md`** only if user-facing behavior, setup, or usage changed.
6. **Update `docs/PORTFOLIO_PLAN.md`** only if publication scope or privacy
   requirements changed.
7. **Preserve handoff files.** Leave `opencode_session_handoff.txt`,
   `phase2_ingestion_work_summary.txt`, and similar records untouched unless the
   user explicitly asks to update them.
8. **Run or report the quality gates:**
   ```bash
   uv run ruff check .
   uv run ruff format --check .
   uv run mypy src tests
   uv run pytest
   ```
9. **Consistency check.** Confirm that the docs agree with the code, tests, and
   Git history. Flag any conflict.

## Output

Return a handoff summary with:

1. **Files created or modified.**
2. **Important decisions made.**
3. **Information that could not be verified.**
4. **Whether the documentation is consistent with the current implementation.**
5. **Exact commands to review the changes.**
6. **Recommended next step**, without implementing it.

Keep the summary factual and concise. Do not include private data.
