# AGENTS.md

Shared operating instructions for AI agents working in this repository, including
OpenCode and GitHub Copilot. Read this file before inspecting or changing anything.

## 1. Project purpose

Poker Intelligence Platform is a private-data-safe Python project for turning
cash-game poker session results into a reproducible analytics and intelligence
platform. The long-term goal is a portfolio-quality repository that demonstrates
data engineering, statistical analysis, machine learning, testing, documentation,
and public communication without exposing private player data.

The repository currently contains:

- a canonical data model for one player's net result in one cash-game session;
- an Excel ingestion pipeline that validates a local wide-format workbook;
- storage primitives for immutable Parquet snapshots and a DuckDB metadata
  catalog;
- automated tests, linting, formatting, type checking, and CI.

It contains Phases 1 through 3C, descriptive analytics, and statistical
inference. Machine learning, dashboards, APIs, and a public dataset remain
planned. See `PROJECT_STATUS.md`
for the authoritative current state and `ROADMAP.md` for intended phases.

## 2. Source-of-truth order

When documents or code disagree, use this order and report the conflict:

1. `PROJECT_STATUS.md` — what is actually implemented and the current Git state.
2. `DECISIONS.md` — accepted architectural decisions and their evidence.
3. `ROADMAP.md` — intended phase sequence and scope boundaries.
4. `README.md` and `data/README.md` — user-facing usage and data rules.
5. Source code and tests — the implemented behavior.

Never describe a feature as implemented merely because it appears in the roadmap,
a prompt, an agent profile, or a previous conversation. Verify against code,
tests, and Git history.

## 3. Non-negotiable privacy rules

- **Never access, open, read, copy, move, convert, upload, or inspect the original
  private Excel workbook or any real player data.** Do not ask the user to provide
  it. If a task appears to require it, stop and ask for a synthetic substitute.
- **Never put real player names, real session identifiers, real monetary values,
  formula text from the private workbook, or private file paths into prompts,
  tests, fixtures, examples, logs, screenshots, issues, commits, or pull requests.**
- **All tests, fixtures, examples, notebooks, and public datasets must use
  synthetic data.** Generate workbooks and records inside `tmp_path` or a clearly
  documented synthetic fixtures location.
- **Never commit data files or secrets.** `data/` is Git-ignored by default. Do
  not weaken `.gitignore`. Do not commit `.env`; `.env.example` is the template.
- Keep error messages privacy-safe. Existing errors report row/column/field
  context but deliberately do not echo player names, formula text, or monetary
  values. Do not add messages that leak them.
- Public analytical findings must be based on appropriately sanitized or fully
  synthetic data. See `docs/PORTFOLIO_PLAN.md`.

## 4. Inspect before proposing or changing anything

Before making a recommendation or edit:

1. Read `PROJECT_STATUS.md`, `DECISIONS.md`, `ROADMAP.md`, `README.md`, and the
   relevant parts of `AGENTS.md`.
2. Inspect the relevant source modules, tests, configuration, and Git history.
3. State what already exists, what is missing, and what evidence supports that
   conclusion.
4. Prefer extending existing patterns over introducing parallel abstractions.

Do not guess file contents, APIs, test results, or dependencies. If information
cannot be verified from the repository, say so explicitly.

## 5. Planning and approval gates

A written implementation plan and explicit user approval are required before:

- adding or removing a dependency;
- changing the canonical data model or persisted schema;
- changing storage paths, snapshot semantics, or catalog tables;
- changing the privacy boundary or data-handling rules;
- introducing analytics, statistics, machine learning, APIs, or dashboards;
- changing phase scope or implementing work assigned to a later phase;
- making any other substantial architectural change.

A plan must include: goal, current-state evidence, proposed design, files to
change, test strategy, privacy impact, risks, rollback/alternatives, and explicit
out-of-scope items. Do not begin implementation until the plan is approved.

Small, local fixes that stay within an approved task may proceed without a new
plan, but they must still respect the constraints in this file.

## 6. One coding agent at a time

Only **one coding agent may modify files at a time**. Do not run parallel agents
that both edit the repository. A read-only architecture/review agent may work at
the same time, but it must not write source code.

If another agent or human may be editing the same area, stop and coordinate
before making changes. Preserve existing handoff and work-summary files; do not
delete, rename, or overwrite them.

## 7. Repository layout

```text
AGENTS.md                     Shared agent instructions (this file)
PROJECT_STATUS.md             Current implemented state and Git snapshot
ROADMAP.md                    Phase sequence and scope
DECISIONS.md                  Accepted architectural decisions
README.md                     User-facing overview, setup, data model, ingestion
docs/PORTFOLIO_PLAN.md        Publication and synthetic-data plan
data/                         Local private data location (Git-ignored)
src/poker_intelligence/       Python package (src layout)
  models.py                   Canonical CashGamePlayerResult model
  ingestion/                  Excel reading, normalization, public pipeline
  storage/                    Paths, Parquet snapshots, DuckDB metadata catalog
tests/                        Pytest suite using synthetic data only
.github/workflows/ci.yml      CI quality gate
.github/agents/               GitHub Copilot custom agent profiles
.github/prompts/              Reusable GitHub Copilot prompt files
```

## 8. Engineering conventions

- Python 3.12, `src` layout, `from __future__ import annotations` where present.
- Use type hints on public functions and keep mypy clean.
- Use Pydantic v2 for the canonical model. Keep it minimal and frozen.
- Use `Decimal` for money. Never introduce binary floating-point money values.
  When converting numeric input, follow the existing `Decimal(str(value))`
  pattern rather than `Decimal(float_value)`.
- Dates are date-only. String dates use the exact `YYYY-MM-DD` format; reject
  `datetime` values unless a future decision explicitly changes this.
- Represent non-participation by the absence of a record; represent a break-even
  result with `Decimal("0")`. Do not conflate the two.
- Keep player identifiers exactly as supplied. Do not trim, case-fold, merge, or
  silently deduplicate them.
- Persisted facts belong in immutable Parquet snapshots. DuckDB is a metadata
  catalog, not a second source of truth for facts.
- Parquet writes are atomic and no-clobber. Do not add overwrite fallbacks.
- Raise typed, privacy-safe exceptions instead of generic errors for expected
  failure modes.
- Follow the existing formatting: Ruff, line length 100, double quotes.
- Prefer small, focused modules and tests that describe behavior.

## 9. Testing and quality commands

Always run the relevant checks after changes. The full local gate is:

```bash
uv sync --dev
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest
```

Apply automatic formatting/lint fixes only when appropriate for the task:

```bash
uv run ruff check --fix .
uv run ruff format .
```

Optional pre-commit:

```bash
uv run pre-commit install
uv run pre-commit run --all-files
```

Tests must be deterministic, isolated, offline, and synthetic. Use pytest
`tmp_path` for generated workbooks and storage artifacts. Do not depend on the
original private workbook or any real data export.

## 10. Git workflow

- Work on short-lived branches: `feat/*`, `fix/*`, `chore/*`.
- Do not commit directly to `main`.
- Keep commits small and atomic. Use Conventional Commit-style messages.
- Open pull requests with clear scope, rationale, and passing CI.
- Never commit secrets or private data.
- **Do not stage, commit, or push unless the user explicitly asks you to.** A
  task to write documentation or code does not imply permission to commit.
- Do not rewrite shared history, force-push, or delete branches without explicit
  approval.

## 11. Documentation updates

After a completed task:

- Update `PROJECT_STATUS.md` with the verified state, Git snapshot, quality-check
  results, and next intended phase.
- Update `ROADMAP.md` only when phase scope or status changes.
- Update `DECISIONS.md` only for decisions that were actually made and are
  supported by code or explicit approval. Do not invent rationale.
- Update `README.md` only when user-facing behavior or usage changes.
- Preserve existing handoff and work-summary files.

The reusable prompt `.github/prompts/update-project-status.prompt.md` describes
this handoff procedure.

## 12. AI agent roles in this repository

- **OpenCode coding agent**: may modify files only within an approved task and
  only after inspecting the repository. Follows the planning gates and
  one-coding-agent rule.
- **GitHub Copilot "Poker Project Architect"** (`.github/agents/poker-architect.agent.md`):
  read-only architecture, planning, research, statistical methodology,
  implementation review, and portfolio strategy. It must not modify source code
  and must provide implementation specifications for OpenCode to execute.

The GitHub Copilot custom agent and prompt files have **not yet been tested or
configured end-to-end**. Do not claim that they work until they have been
verified in the intended Copilot surface.

## 13. Definition of done

A task is done only when:

- the change matches the approved scope and does not implement later phases;
- existing behavior and documents are preserved unless intentionally changed;
- tests cover the new behavior with synthetic data;
- `ruff check`, `ruff format --check`, `mypy`, and `pytest` pass;
- privacy rules are respected;
- `PROJECT_STATUS.md` reflects the verified result;
- the final response states files changed, decisions made, anything that could
  not be verified, consistency with the implementation, and review commands.
