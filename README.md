# Poker Intelligence Platform

Foundation repository for a professional-grade poker analytics and AI engineering platform.

## Status

This repository is in the **foundation + ingestion + storage/orchestration + analytics** stage.
Phases 1-3C, descriptive analytics, and statistical inference are committed. Machine learning, forecasting, APIs, and dashboards are not yet implemented.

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
- Use `.env.example` as a template for local-only configuration; never commit `.env`. `.env.example` is not loaded automatically (no dotenv dependency) — export variables in your shell or supply them via the execution environment.
- By default, local storage (DuckDB catalog + processed Parquet snapshots) uses `data/` in the repo with the same internal layout. To use a different local/private base directory, export `POKER_DATA_DIR` to an absolute path (preferred). `POKER_INTELLIGENCE_DATA_DIR` is accepted as a legacy fallback; if both are set, `POKER_DATA_DIR` wins. If neither is set, default behavior is unchanged. The ingestion `source_path` workbook argument remains independent of the storage directory.

## Project layout

- `src/poker_intelligence/` — Python package (src-layout)
- `src/poker_intelligence/ingestion/` — Excel reading and wide-to-normalized ingestion
- `tests/` — automated tests
- `data/` — local data location (ignored by default; see `data/README.md`)
- `.github/workflows/ci.yml` — CI quality checks

## Descriptive analytics and private reports

The descriptive analytics workflow recalculates data quality, overall
attendance/outcomes, player performance distributions, monthly activity, and
player comparisons from validated Parquet snapshot records. It writes CSV
exports, safe JSON metadata, a consolidated Markdown report, and five static
PNG figures.

See `docs/ANALYTICS.md` for the public APIs, figure filenames, metric
conventions, sample-size interpretation, and the private output-directory
rules. Real-data reports and figures are written only under the configured
`POKER_DATA_DIR`, outside the Git repository.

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

The parse-only ingestion pipeline reads a caller-provided local workbook and produces
validated `CashGamePlayerResult` records. It does not write snapshots or catalog rows.

```python
from poker_intelligence.ingestion import ingest_cash_game_workbook

records = ingest_cash_game_workbook("/path/to/local/workbook.xlsx")
```

## Orchestrated ingestion (Phase 3C, committed)

Phase 3C adds storage-aware orchestration over the same parsing/normalization rules.
Use synthetic fixtures for tests/examples; never use the private workbook.

```python
from poker_intelligence.ingestion import (
    find_latest_valid_snapshot,
    ingest_workbook,
    recover_stale_runs,
    reprocess_workbook,
)

result = ingest_workbook("/path/to/local/workbook.xlsx")
# result is privacy-safe: status/run_id/reused/error_type/counts only

reprocessed = reprocess_workbook("/path/to/local/workbook.xlsx")  # explicit new run
latest = find_latest_valid_snapshot()  # verified snapshot only, or None
# recover_stale_runs(cutoff=...) is explicit/manual only (UTC cutoff required)
```

Semantics (important):
- `ingest_workbook()` hashes the exact source bytes and parses those same bytes.
- Idempotent reuse requires full identity match (`pipeline_name`, `pipeline_version`, canonical schema version, source SHA-256) **and** independent snapshot/count verification.
- `reprocess_workbook()` bypasses reuse and creates a new run.
- A global advisory POSIX lock (`data/local/warehouse/ingestion.lock`) protects ingest/recovery/selection; lock timeout is configurable (default 60s).
- Failures before run registration return `run_id=None` with no catalog row. Post-registration failures are best-effort marked failed with controlled error types.
- Orphan snapshots are left untouched; no automatic stale-run recovery; no automatic snapshot reconciliation/deletion.
- Public results/errors are privacy-safe (no raw exception text, private paths, player names, monetary values, or formulas).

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

## Synthetic sample data

A fully synthetic, fictional cash-game sample is included for demonstration and
testing. It is generated entirely from fictional data and contains no real player records or results.

- `data/sample/synthetic_cash_game_data.xlsx` — 25 fictional players
  (`Player 000` … `Player 024`), 26 weekly sessions (`2025-01-08` to
  `2025-07-02`), fixed random seed `42`.
- `data/sample/README.md` — documents synthetic nature, structure, blank vs
  zero semantics, zero-sum accounting, and regeneration instructions.
- `scripts/generate_synthetic_sample.py` — deterministic generator that writes
  the workbook, ingests it via `ingest_cash_game_workbook`, runs descriptive
  analytics, and writes five descriptive PNG figures to `figures/descriptive/`.
- `figures/descriptive/` — five reproducible PNG figures generated from the
  synthetic sample.

The workbook and figures are committed via narrow `.gitignore` exceptions. All
player identifiers, dates, and monetary values are fictional. The workbook and
figures are reproducible at the logical data level; raw XLSX bytes may differ
between runs due to openpyxl metadata timestamps.

Regenerate the sample from the repository root:

```bash
python scripts/generate_synthetic_sample.py
```

The script never accesses the original private workbook and never writes to any
actual-data warehouse.
