# Poker Intelligence Platform

Foundation repository for a professional-grade poker analytics and AI engineering platform.

## Status

This repository is in **bootstrap/foundation** stage. The analytics platform is not implemented yet.

## Principles

- **Private data is never committed.** The original Excel workbook and any derived real exports must remain local.
- **Reproducible tooling.** Dependencies and checks are managed with `uv`.
- **Small, tested changes.** Linting, formatting, type checks, and tests run locally and in CI.

## Requirements

- Python 3.12
- [uv](https://docs.astral.sh/uv/)

## Setup

```bash
uv sync --dev
```

## Quality checks

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest
```

Run formatting/lint fixes locally when appropriate:

```bash
uv run ruff check --fix .
uv run ruff format .
```

## Pre-commit (optional but recommended)

```bash
uv run pre-commit install
uv run pre-commit run --all-files
```

## Data handling

- Do not add the original private workbook to this repository.
- Do not commit real player/session data in any format.
- See `data/README.md` for local data rules.
- Use `.env.example` as a template for local-only configuration; never commit `.env`.

## Project layout

- `src/poker_intelligence/` — Python package (src-layout)
- `tests/` — automated tests
- `data/` — local data location (ignored by default; see `data/README.md`)
- `.github/workflows/ci.yml` — CI quality checks

## Development workflow (recommended)

- Work on short-lived branches (`feat/*`, `fix/*`, `chore/*`); do not commit directly to `main`.
- Keep commits small and atomic (Conventional Commits).
- Open PRs with a clear scope, rationale, and passing CI.
- Never commit secrets or private data.

## Canonical data model (cash-game player results)

The first application-level model is `CashGamePlayerResult` (`src/poker_intelligence/models.py`).
It represents **one player's net result in one cash-game session**.

Fields:
- `player` (`str`): player identifier/name. Must not be empty or whitespace-only.
- `session_date` (`datetime.date`): calendar date of the cash-game session (ISO `YYYY-MM-DD` strings are accepted).
- `net_result` (`decimal.Decimal`): net profit/loss for that player in that session. Positive = profit, negative = loss, zero = break-even.

Important semantics:
- **Absent record = did not participate** in that session.
- **Zero `net_result` = participated and broke even** (this is different from absence).
- No `game_type` field is included because the source data is cash games only.
- No uniqueness constraint is enforced on (`player`, `session_date`) because the source does not provide evidence that it is required.

Validation/assumptions:
- Invalid input types or values raise Pydantic `ValidationError`.
- `net_result` accepts `Decimal`, `int`, or a decimal string; `float` and `bool` are rejected to avoid ambiguous/unsafe money values. Non-finite values (`NaN`, `Infinity`, `-Infinity`) are rejected.
- `session_date` is date-only (`datetime` is rejected). Date strings must use the exact `YYYY-MM-DD` format.
- The model is frozen: fields cannot be reassigned after creation.
- The model is intentionally minimal (no ingestion, analytics, or dashboard logic).
