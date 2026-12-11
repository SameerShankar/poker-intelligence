# Poker Intelligence Platform

Foundation repository for a professional-grade poker analytics and AI engineering platform.

## Status

This repository is in the **foundation + ingestion** stage. The canonical data model and the first Excel ingestion pipeline are implemented. Storage, analytics, machine learning, APIs, and dashboards are not implemented yet.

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
- `src/poker_intelligence/ingestion/` — Excel reading and wide-to-normalized ingestion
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
- The model itself does not enforce uniqueness on (`player`, `session_date`). The ingestion pipeline enforces the source contract of one row per player, so duplicate player identifiers are rejected before records are returned.

Validation/assumptions:
- Invalid input types or values raise Pydantic `ValidationError`.
- `net_result` accepts `Decimal`, `int`, or a decimal string; `float` and `bool` are rejected to avoid ambiguous/unsafe money values. Non-finite values (`NaN`, `Infinity`, `-Infinity`) are rejected.
- `session_date` is date-only (`datetime` is rejected). Date strings must use the exact `YYYY-MM-DD` format.
- The model is frozen: fields cannot be reassigned after creation.
- The model is intentionally minimal (no analytics or dashboard logic).

## Excel ingestion (Phase 2)

The first ingestion pipeline reads a caller-provided local workbook and produces
validated `CashGamePlayerResult` records.

```python
from poker_intelligence.ingestion import ingest_cash_game_workbook

records = ingest_cash_game_workbook("/path/to/local/workbook.xlsx")
```

### Expected workbook layout

The workbook must contain exactly one worksheet:

- The first column holds player identifiers.
- Each player must appear on exactly one row; player identifiers must be unique.
- Every remaining column header must be an exact `YYYY-MM-DD` session date.
- Each cell is that player's net profit/loss for the session, in CAD.

| Player | 2025-06-20 | 2025-06-21 |
| --- | --- | --- |
| player-a | `<decimal>` | `<blank>` |
| player-b | `0` | `<decimal>` |

Semantics:

- A blank cell means the player did not participate; no record is created.
- A numeric `0` means the player participated and broke even; a record **is** created.
- Positive and negative values are profits and losses respectively.
- Fully blank rows are ignored as formatting artifacts.
- Duplicate player identifiers are rejected across the entire worksheet, including
  when one of the duplicate rows has no session results. Duplicates are never
  silently merged, deduplicated, or overwritten.
- Player identifiers are used exactly as written; names are not trimmed,
  case-folded, or otherwise normalized.
- Formula cells are rejected, including formulas that have no cached result.
  Formulas are never evaluated, and a formula is never treated as a blank cell.

### Architecture

- `src/poker_intelligence/ingestion/excel_reader.py` — opens the workbook read-only
  with formulas preserved, requires exactly one worksheet, rejects formula cells,
  and returns raw header/data rows.
- `src/poker_intelligence/ingestion/normalizer.py` — validates the wide layout,
  parses date headers, rejects duplicate player identifiers, skips blanks, and
  builds canonical records.
- `src/poker_intelligence/ingestion/pipeline.py` — public
  `ingest_cash_game_workbook(path)` entry point.
- `src/poker_intelligence/ingestion/errors.py` — ingestion-specific exceptions.
- `src/poker_intelligence/models.py` — unchanged canonical `CashGamePlayerResult`
  model; the normalizer delegates field validation to it.

### Decimal safety

- Integer and floating-point Excel values are converted with `Decimal(str(value))`,
  never `Decimal(float_value)`.
- Decimal strings and `Decimal` values are passed through to the canonical model.
- Booleans and non-finite values (`NaN`, `Infinity`, `-Infinity`) are rejected.
- Formula cells are rejected before decimal conversion; formula results are never
  read from a cache or evaluated.

### Errors and privacy

- `WorkbookReadError` — the file cannot be opened or read.
- `WorkbookStructureError` — wrong sheet count, missing player column, bad or missing
  date headers, or a malformed row width.
- `DuplicatePlayerError` — a player identifier appears on more than one row.
- `FormulaCellError` — a worksheet cell contains a formula.
- `InvalidCellValueError` — a player/session cell cannot form a valid record.
- Errors report row/column/field context but do not echo player names, formula
  text, or monetary values. Duplicate-identifier errors report both the duplicate
  row and the row of the first occurrence.

Tests build synthetic workbooks in temporary directories. No private workbook or
real data export is required, read, or committed.
