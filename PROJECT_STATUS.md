# Project Status

**Snapshot date:** 2026-12-13
**Current branch:** `feat/data-contracts`
**Current HEAD:** `3a7d3961a8ecc2d1de1608347def9eb7cdfe4069`
**Current phase:** Phase 3B implemented and tested locally but not committed;
Phase 3C is next and not implemented.

This document records what is actually implemented in the repository. It is not
a plan. For intended work, see `ROADMAP.md`; for architectural decisions, see
`DECISIONS.md`.

## 1. Git and working-tree state

| Item | Observed state |
| --- | --- |
| Branch | `feat/data-contracts` |
| HEAD commit | `3a7d3961a8ecc2d1de1608347def9eb7cdfe4069` |
| HEAD short hash | `3a7d396` |
| HEAD subject | `Add project documentation and AI agent configuration` |
| HEAD author | Sameer Shankar |
| HEAD date | Sat Dec 12 20:53:50 2026 -0700 |
| Configured remote | None |
| Staged changes | None |
| Modified tracked files | 13 (listed below) |
| Untracked files (pre-existing) | `opencode_session_handoff.txt`, `phase2_ingestion_work_summary.txt` |
| Untracked files (Phase 3B) | 9 new source/test modules (listed below) |
| Working tree classification | Dirty because of the uncommitted Phase 3B implementation and pre-existing untracked handoffs |

Modified tracked files:

```text
DECISIONS.md
PROJECT_STATUS.md
ROADMAP.md
src/poker_intelligence/ingestion/__init__.py
src/poker_intelligence/ingestion/excel_reader.py
src/poker_intelligence/ingestion/normalizer.py
src/poker_intelligence/storage/__init__.py
src/poker_intelligence/storage/duckdb_catalog.py
src/poker_intelligence/storage/parquet_store.py
src/poker_intelligence/storage/paths.py
tests/test_excel_ingestion.py
tests/test_storage_duckdb_catalog.py
tests/test_storage_parquet.py
```

Untracked Phase 3B files:

```text
src/poker_intelligence/error_types.py
src/poker_intelligence/hashing.py
src/poker_intelligence/versioning.py
src/poker_intelligence/storage/snapshot_verification.py
tests/test_hashing.py
tests/test_storage_catalog_lifecycle.py
tests/test_storage_catalog_migrations.py
tests/test_storage_snapshot_verification.py
tests/test_versioning.py
```

The two pre-existing untracked files are handoff/work-summary records and must be
preserved. Nothing was staged, committed, or pushed. Run `git status --short` for
the live state.

### Commit history at this snapshot

```text
3a7d396 Add project documentation and AI agent configuration
857a9cd Add DuckDB and Parquet storage foundation
dd1ff89 Implement Excel ingestion pipeline
412d613 Build project foundation and define cash game data contract
```

## 2. Completed phases

### Phase 1 — Foundation and canonical data contract (complete)

Commit: `412d613` — `Build project foundation and define cash game data contract`

Delivered:

- Python 3.12 `src`-layout package named `poker_intelligence`.
- `uv` project/dependency management with a lockfile.
- Ruff lint/format configuration, mypy configuration, pytest configuration.
- Pre-commit hooks and a GitHub Actions CI quality workflow.
- Private-data-safe `.gitignore`, `.env.example`, and `data/README.md`.
- Canonical `CashGamePlayerResult` Pydantic model with validation tests.
- Smoke tests for the package entry point.

### Phase 2 — Excel ingestion and normalization (complete)

Commit: `dd1ff89` — `Implement Excel ingestion pipeline`

Delivered:

- Read-only Excel reading with `openpyxl` (`read_only=True`, `data_only=False`).
- Exactly one worksheet required.
- Formula cells rejected rather than evaluated or read from cache.
- Wide-format normalization: first column is the player identifier; remaining
  headers must be exact `YYYY-MM-DD` session dates.
- Blank cells skipped; numeric zero retained as a break-even record.
- Fully blank rows ignored as formatting artifacts.
- Duplicate player identifiers rejected across the worksheet, including
  duplicates whose second row has only blank session cells.
- Player identifiers preserved exactly; no trimming, case-folding, merging, or
  silent deduplication.
- Decimal safety: integers/floats converted through `Decimal(str(value))`;
  booleans and non-finite values rejected.
- Privacy-safe error messages that do not echo player names, formula text, or
  monetary values.
- Synthetic workbook tests under pytest `tmp_path`.

Public entry point:

```python
from poker_intelligence.ingestion import ingest_cash_game_workbook

records = ingest_cash_game_workbook("/path/to/local/synthetic-or-private-workbook.xlsx")
```

### Phase 3A — Storage foundation (complete)

Commit: `857a9cd23e2b0c5c7a5c51ce9a77aa4a1837d244` —
`Add DuckDB and Parquet storage foundation`

Delivered:

- `duckdb` dependency added to the project.
- Storage path conventions:
  - default base: `<repo>/data`;
  - catalog: `data/local/warehouse/poker_intelligence.duckdb`;
  - processed runs:
    `data/processed/cash_game/runs/run_id=<uuid>/cash_game_results.parquet`.
- `StoragePaths.ensure_directories()` creates runtime directory structure only.
- Parquet writer for immutable, run-specific snapshots:
  - explicit schema: `player VARCHAR NOT NULL`, `session_date DATE NOT NULL`,
    `net_result DECIMAL(38,18) NOT NULL`, `currency VARCHAR NOT NULL`;
  - currency fixed to `CAD`;
  - atomic promotion by temporary file plus hard link;
  - no-clobber behavior: an existing snapshot is never overwritten;
  - no `os.replace()` fallback.
- Parquet reader:
  - validates exact column names and types;
  - rejects missing/extra columns, wrong types, null required values, unexpected
    currency, non-finite/out-of-range decimals, and invalid records;
  - validates stored rows back into `CashGamePlayerResult`;
  - suppresses Pydantic causes so private values are not echoed.
- DuckDB metadata catalog:
  - `initialize_catalog()` creates `ingestion_runs` idempotently;
  - stores run metadata only, not canonical facts;
  - statuses constrained to `started`, `succeeded`, `failed`;
  - constraints for non-negative counts and chronological completion;
  - lookup index on pipeline/source/pipeline-version/status/started time.
- Unit tests for paths, Parquet read/write, catalog schema, constraints, and
  privacy behavior.

**Important Phase 3A scope limitation:** Phase 3A provides storage primitives
only. It does **not** orchestrate ingestion into storage, write catalog rows
during ingestion, compute source fingerprints or run counts in a pipeline,
select a "current" snapshot, or implement analytics, machine learning, APIs, or
dashboards.

## 3. Locally implemented Phase 3B (uncommitted)

**Status:** implemented and tested in the working tree; not committed. Phase 3B
does not orchestrate ingestion end to end.

Delivered:

- Independent version identities in `versioning.py`:
  - `PIPELINE_NAME = "cash_game_excel"`;
  - `PIPELINE_VERSION = "1"`;
  - `CANONICAL_SCHEMA_VERSION = "1"`;
  - `CATALOG_SCHEMA_VERSION = 2`;
  - frozen `IdempotencyIdentity(pipeline_name, pipeline_version,
    schema_version, source_sha256)` and `build_idempotency_identity()`.
- `hashing.py` with `sha256_hexdigest(payload: bytes)` for exact source bytes.
- Exact-byte reading:
  - `read_worksheet_bytes(payload)` parses an immutable byte payload;
  - `read_worksheet(path)` reads the file once and delegates to it;
  - path-based errors and privacy behavior are preserved.
- Normalization rejects duplicate exact session-date headers, reporting column
  numbers only.
- The Parquet writer rejects duplicate `(player, session_date)` pairs before
  creating a temporary file; error messages report record positions only.
- Explicit additive catalog migrations:
  - migration metadata table `catalog_schema_migrations`;
  - an existing `ingestion_runs` table is verified against columns, the exact
    primary key, and CHECK constraints compared after normalization outside
    string literals (literal case, whitespace, and parentheses are preserved
    verbatim) before any recorded
    migration version is trusted;
  - migration history must be contiguous from version 1 and no newer than the
    supported catalog version;
  - migrations use only `CREATE TABLE IF NOT EXISTS`, `ADD COLUMN IF
    EXISTS`, and `CREATE INDEX IF NOT EXISTS`;
  - the idempotency index uses a versioned name and its actual column
    definition is verified, not merely its presence;
  - each migration version is recorded only after the step succeeds;
  - partial additive migrations resume safely;
  - existing history is never dropped or recreated;
  - no reliance on transactional DDL rollback.
- Catalog lifecycle operations:
  - `insert_started_run()`, `mark_run_succeeded()`, `mark_run_failed()`;
  - transitions apply only to `started` runs;
  - controlled error types from `error_types.py` are required;
  - UTC-aware timestamps, UUIDs, and non-negative counts are validated;
  - reusable-successful-candidate lookup by the full idempotency identity;
  - latest-ordering successful-candidate retrieval for Phase 3C;
  - stale-`started` candidate lookup strictly before a caller-supplied cutoff;
  - a low-level stale-run transition remains in the catalog module for Phase 3C
    but is not exported from `poker_intelligence.storage`; it validates that the
    completion time cannot precede any affected run's start time and converts
    DuckDB errors and expected filesystem failures (such as a missing catalog
    parent directory) to a privacy-safe `CatalogError` within that private
    operation;
  - relative dataset paths reject explicit `.`, `..`, empty, backslash, and
    drive/stream components and are resolved inside the configured data
    directory.
- Snapshot verification in `snapshot_verification.py`:
  - relies on the canonical reader for schema, types, nulls, currency, decimal
    limits, and record validation;
  - independently rejects duplicate `(player, session_date)` pairs;
  - independently calculates record, distinct-player, and distinct-session
    counts.
- Synthetic tests for migrations and preservation, lifecycle, versions, hashing,
  byte parsing, duplicate rejection, and snapshot verification.

**Explicit Phase 3B boundary:** no inter-process lock, no public
`ingest_workbook()`/`reprocess_workbook()` entry points, no public recovery API
or automatic recovery, no verified latest-snapshot selection, and no analytics,
machine learning, APIs, or dashboards.

## 4. Implemented architecture

```text
src/poker_intelligence/
  __init__.py                 Package exports and placeholder CLI entry point
  models.py                   Canonical CashGamePlayerResult model
  versioning.py               Pipeline/schema/catalog versions and identity
  hashing.py                  Exact-byte SHA-256 helper
  error_types.py              Controlled ingestion error classifications
  ingestion/
    __init__.py               Public ingestion exports
    errors.py                 Typed ingestion exceptions
    excel_reader.py           Path/byte worksheet I/O; formula rejection
    normalizer.py             Wide-to-normalized conversion and validation
    pipeline.py               ingest_cash_game_workbook() composition
  storage/
    __init__.py               Public storage exports
    paths.py                  Storage path conventions and directory creation
    parquet_store.py          Immutable Parquet snapshot read/write
    duckdb_catalog.py         Catalog migrations, lifecycle, and lookups
    snapshot_verification.py  Snapshot uniqueness and count verification
tests/
  test_cash_game_player_result.py
  test_excel_ingestion.py
  test_hashing.py
  test_smoke.py
  test_storage_catalog_lifecycle.py
  test_storage_catalog_migrations.py
  test_storage_duckdb_catalog.py
  test_storage_parquet.py
  test_storage_paths.py
  test_storage_snapshot_verification.py
  test_versioning.py
```

### Canonical model

`CashGamePlayerResult` represents one player's net result in one cash-game
session:

- `player: str` — non-empty, non-whitespace identifier;
- `session_date: date` — date-only; exact `YYYY-MM-DD` strings accepted;
- `net_result: Decimal` — positive profit, negative loss, zero break-even.

The model is frozen. Absence of a record means the player did not participate; a
zero result means the player participated and broke even. The model does not
enforce uniqueness on `(player, session_date)`; ingestion enforces the
one-row-per-player worksheet contract, and snapshot verification enforces
collection-level uniqueness.

### Implemented functionality summary

- Validate single cash-game result records.
- Ingest one-sheet wide workbooks from a caller-provided local path.
- Parse the same workbook from immutable bytes.
- Produce normalized, validated records in memory.
- Hash exact source bytes and build an idempotency identity.
- Write records to immutable run-specific Parquet snapshots.
- Read and validate those snapshots back into canonical records.
- Independently verify snapshot uniqueness and counts.
- Initialize, migrate, and query the DuckDB metadata catalog.
- Register and transition ingestion-run metadata with controlled error types.
- Look up reusable candidates, ordered successful candidates, and stale
  `started` runs.
- Run linting, format checks, type checks, and tests locally and in CI.

## 5. Explicitly not implemented

Do not describe any of the following as complete:

- Phase 3C ingestion-to-storage orchestration.
- An inter-process ingestion lock.
- Public `ingest_workbook()` or `reprocess_workbook()` entry points.
- Automatic idempotent reuse of a previously verified snapshot.
- A public stale-run recovery API, automatic stale-run recovery, or a recovery
  schedule.
- Verified latest-successful-snapshot selection for downstream analytics.
- Session-level, player-level, or bankroll analytics.
- Statistical analysis, variance/confidence calculations, or risk modeling.
- Machine learning or predictive modeling.
- Visualizations, dashboards, notebooks, or reports.
- APIs, services, or a real CLI beyond the placeholder `main()`.
- Public synthetic dataset generation or publication.
- GitHub repository publication, Medium article, or LinkedIn presentation.
- Chart sheet rejection (known open question; only worksheets are counted).
- Formula evaluation (formula cells are intentionally rejected).
- End-to-end testing or configuration of the GitHub Copilot custom agent and
  prompt files. **Copilot has not yet been tested.**

## 6. Quality status (verified 2026-12-13)

Commands run from the repository root:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest -q
```

Results:

| Check | Result |
| --- | --- |
| Ruff lint | All checks passed |
| Ruff format | 38 files already formatted |
| Mypy | Success: no issues found in 27 source files |
| Pytest | 247 passed |

The Ruff format count includes documentation and configuration files; the pytest
and mypy counts describe the Python code. Re-run the commands after any future
change.

CI (`.github/workflows/ci.yml`) runs the same four gates on push to `main` and on
pull requests, using Python 3.12 and `uv`.

## 7. Next intended phase: 3C

Phase 3C is the next intended phase and is **not implemented**. Its scope must be
confirmed through the planning process before coding. Based on the implemented
Phase 3B primitives and approved plan, the focus is:

- an inter-process ingestion lock with a bounded, configurable timeout;
- public `ingest_workbook()` and `reprocess_workbook()` entry points;
- idempotent reuse only after snapshot and catalog-count verification;
- registration, snapshot write, verification, and finalization in a defined
  order, with success reported only after finalization;
- controlled failure marking for registered runs, and no catalog row for
  failures before registration;
- a public, lock-protected, caller-supplied, timezone-aware stale-run recovery
  API that never runs automatically during normal ingestion;
- verified latest-successful-snapshot selection for downstream analytics;
- end-to-end tests using synthetic workbooks only.

This is a proposed scope, not a completed feature. It must not be started without
an approved implementation plan.

## 8. Documentation and agent context

Commit `3a7d396` added the shared agent and project documentation:

- `AGENTS.md` — shared OpenCode/Copilot instructions and privacy rules.
- `PROJECT_STATUS.md` — this file.
- `ROADMAP.md` — phase sequence and portfolio outcomes.
- `DECISIONS.md` — accepted architectural decisions and evidence.
- `docs/PORTFOLIO_PLAN.md` — GitHub, Medium, and LinkedIn publication plan.
- `.github/agents/poker-architect.agent.md` — read-only Copilot architecture
  agent.
- `.github/prompts/*.prompt.md` — reusable planning, review, and status-update
  prompts.

The Copilot agent and prompt files are configuration only; they have not been
tested.

## 9. Known open questions

- Should chartsheets be explicitly rejected, or are they acceptable because only
  worksheets are counted?
- Should the Phase 3C ingestion lock support Windows, or is a POSIX `fcntl`
  implementation sufficient for this repository?
- What retention policy, if any, should apply to historical snapshots and
  catalog runs? Phase 3B deliberately leaves orphan snapshots untouched.
- What public license should apply before the repository is published? The
  project currently declares `Proprietary` in `pyproject.toml` and has no
  `LICENSE` file.
- Which Copilot surfaces (cloud agent, VS Code, CLI) will be used, and how will
  the custom agent and prompt files be validated?
