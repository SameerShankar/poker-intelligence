# Project Status

**Snapshot date:** 2026-12-15
**Current branch:** `feat/data-contracts`
**Current HEAD:** `1d1601f155a25bbe7492b8e33d95316a7f4b48b1` (`Add configurable local data directory`)
**Current phase:** Phases 1-3C are committed. Descriptive analytics Stages 1-3 are implemented and tested locally but **not committed**. No analytics code has been staged, committed, or pushed.

This document records what is actually implemented in the repository. It is not
a plan. For intended work, see `ROADMAP.md`; for architectural decisions, see
`DECISIONS.md`.

## 1. Git and working-tree state

| Item | Observed state |
| --- | --- |
| Branch | `feat/data-contracts` |
| HEAD commit | `2612480da57d8ff8e3b2e3df174ac0772e5789e8` |
| HEAD short hash | `2612480` |
| HEAD subject | `Complete Phase 3B catalog integrity and versioning` |
| HEAD author | Sameer Shankar |
| HEAD date | Sun Dec 13 01:39:12 2026 -0700 |
| Configured remote | None |
| Staged changes | None |
| Modified tracked files | see `git status --short` (documentation updates and Phase 3C public exports in `src/poker_intelligence/ingestion/__init__.py`; Phase 3B code is committed) |
| Untracked files (pre-existing, do not touch) | `opencode_session_handoff.txt`, `phase2_ingestion_work_summary.txt` |
| Untracked files (Phase 3C) | `src/poker_intelligence/ingestion/orchestration.py`, `src/poker_intelligence/storage/ingestion_lock.py`, `tests/test_ingestion_lock.py`, `tests/test_ingestion_orchestration.py`, `tests/test_stale_run_recovery.py` |
| Working tree classification | Dirty because of uncommitted Phase 3C implementation/doc work and two pre-existing untracked handoffs |

Run `git status --short` for the live working tree. The two pre-existing handoff files must remain untouched.

The two pre-existing untracked files are handoff/work-summary records and must be
preserved. Nothing was staged, committed, or pushed. Run `git status --short` for
the live state.

### Commit history at this snapshot

```text
2612480 Complete Phase 3B catalog integrity and versioning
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

## 3. Phase 3B — Metadata, identity, and catalog integrity (committed)

**Status:** committed at `2612480`.

Delivered (selected):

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

**Phase 3B boundary:** Phase 3B delivered metadata/lifecycle primitives but not end-to-end orchestration. Phase 3C (below) adds orchestration on top of these primitives.

## 4. Locally implemented Phase 3C (uncommitted)

**Status:** implemented and tested in the working tree; **not committed**.

Public APIs (exported from `poker_intelligence.ingestion`):
- `ingest_workbook(source_path, *, storage_paths=None, lock_timeout_seconds=60.0) -> IngestionResult` — idempotent ingest. Reads source bytes once, hashes exact bytes (SHA-256), parses those same bytes, reuses a verified successful run only when the full identity matches and the snapshot verifies with matching counts; otherwise registers a new run and writes/verifies/finalizes a new immutable snapshot.
- `reprocess_workbook(source_path, *, storage_paths=None, lock_timeout_seconds=60.0) -> IngestionResult` — explicit bypass of successful-run reuse; always creates a new run.
- `recover_stale_runs(*, cutoff, storage_paths=None, lock_timeout_seconds=60.0) -> list[UUID]` — explicit only. Requires timezone-aware UTC cutoff; marks only `started` runs with `started_at_utc < cutoff` as failed with controlled error `interrupted_run`; lock-protected; short catalog transaction; returns sorted run UUIDs.
- `find_latest_valid_snapshot(*, storage_paths=None, lock_timeout_seconds=60.0) -> LatestValidSnapshot | None` — selects newest verified succeeded snapshot by `completed_at_utc DESC NULLS LAST, started_at_utc DESC, run_id ASC`; skips invalid/unsafe/missing/count-mismatched candidates without mutating history.

Important semantics:
- Global advisory POSIX `fcntl.flock` on `data/local/warehouse/ingestion.lock` (configurable timeout, monotonic deadline, ~50ms poll, no unlink). Lock covers lookup/registration/parse/write/verify/finalization and recovery/latest-snapshot selection.
- No DuckDB transaction is held across parsing, Parquet writing, or snapshot verification.
- `IngestionResult` is frozen/slotted and privacy-safe (`status`, `run_id`, `reused`, `error_type`, aggregate counts only). No raw exception messages, tracebacks, private paths, player names, monetary values, or workbook formulas are exposed/persisted.
- Failures before run registration return `run_id=None` and create no catalog row. Failures after registration are best-effort marked failed with controlled error types.
- Orphan snapshots (e.g. write succeeded but catalog finalization failed) are left untouched; never promoted/deleted/reconciled automatically.
- Stale-run recovery never runs automatically. Latest-snapshot selection never mutates catalog rows or deletes snapshots.
- `ingest_cash_game_workbook()` remains unchanged (parse/normalize only).

Verified quality gate (local, 2026-12-14): `uv run ruff check .` pass; `uv run ruff format --check .` pass; `uv run mypy src tests` pass; `uv run pytest -q` pass (302 passed); `git diff --check` pass.

## 4A. Locally implemented descriptive analytics (uncommitted)

**Status:** Stages 1-3 implemented and tested in the working tree; **not committed**.

- `src/poker_intelligence/analytics/descriptive.py` computes the five
  descriptive-analysis areas from validated canonical records.
- `src/poker_intelligence/analytics/report.py` writes CSV exports, safe JSON
  metadata, and a consolidated Markdown report. It resolves private output
  directories from configured storage paths and refuses repository-local
  destinations.
- `src/poker_intelligence/analytics/visualizations.py` uses Matplotlib to
  generate five static PNG figures from the existing analysis result. It does
  not recompute metrics and does not add a CLI.
- `docs/ANALYTICS.md` documents the APIs, output files, figures, metric
  conventions, privacy boundary, and descriptive limitations.
- Synthetic tests cover metric calculations, report serialization/metadata,
  deterministic figure output, output ordering, private output refusal,
  configured output paths, single-session/unavailable-standard-deviation edge
  cases, monthly outcome count reconciliation, and 28-player scatter layouts.
- Matplotlib is the only added runtime dependency; Pandas, Seaborn, Plotly,
  Streamlit, dashboards, statistical inference, and machine learning remain
  out of scope.

## 5. Implemented architecture

```text
src/poker_intelligence/
  __init__.py                 Package exports and placeholder CLI entry point
  models.py                   Canonical CashGamePlayerResult model
  versioning.py               Pipeline/schema/catalog versions and identity
  hashing.py                  Exact-byte SHA-256 helper
  error_types.py              Controlled ingestion error classifications
  analytics/                  Descriptive metrics, exports, and figures (local, uncommitted)
  ingestion/
    __init__.py               Public ingestion exports
    errors.py                 Typed ingestion exceptions
    excel_reader.py           Path/byte worksheet I/O; formula rejection
    normalizer.py             Wide-to-normalized conversion and validation
    pipeline.py               ingest_cash_game_workbook() parse-only composition
    orchestration.py          Phase 3C ingest/reprocess/recover/latest-snapshot (local, uncommitted)
  storage/
    __init__.py               Public storage exports
    paths.py                  Storage path conventions and directory creation
    parquet_store.py          Immutable Parquet snapshot read/write
    duckdb_catalog.py         Catalog migrations, lifecycle, and lookups
    snapshot_verification.py  Snapshot uniqueness and count verification
    ingestion_lock.py         Phase 3C global POSIX flock (local, uncommitted)
tests/
  ...                         model/ingestion/storage tests (synthetic only)
  test_ingestion_lock.py      Phase 3C lock tests (local, uncommitted)
  test_ingestion_orchestration.py  Phase 3C orchestration tests (local, uncommitted)
  test_stale_run_recovery.py  Phase 3C recovery tests (local, uncommitted)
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

- Automatic stale-run recovery or a recovery schedule (recovery is explicit/manual only).
- Automatic orphan-snapshot reconciliation/deletion or a mutable global "current snapshot" pointer.
- Bankroll analytics beyond the implemented descriptive player/session metrics.
- Statistical analysis, variance/confidence calculations, or risk modeling.
- Machine learning or predictive modeling.
- Dashboards, notebooks, or public reports; private static descriptive figures
  and reports are implemented locally.
- Web APIs/services, dashboards, or a real CLI beyond the placeholder `main()`.
- Public synthetic dataset generation or publication.
- GitHub repository publication, Medium article, or LinkedIn presentation.
- Chart sheet rejection (known open question; only worksheets are counted).
- Formula evaluation (formula cells are intentionally rejected).
- End-to-end testing or configuration of the GitHub Copilot custom agent and
  prompt files. **Copilot has not yet been tested.**

## 6. Quality status (verified locally 2026-12-15)

Commands run from the repository root:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest -q
git diff --check
```

Results:

| Check | Result |
| --- | --- |
| Ruff lint | All checks passed |
| Ruff format | 51 files already formatted |
| Mypy | Success: no issues found in 39 source files |
| Pytest | 343 passed |
| git diff --check | No output (pass) |

Descriptive analytics Stages 1-3 are locally implemented and verified by these
checks, but they are not committed.

## 7. Next intended phase

Review of the local descriptive analytics stages is next. Statistical
inference, machine learning, dashboards, and later phases are **not
implemented**.

## 8. Documentation and agent context

Commit `3a7d396` added the shared agent and project documentation:

- `AGENTS.md` — shared OpenCode/Copilot instructions and privacy rules.
- `PROJECT_STATUS.md` — this file.
- `ROADMAP.md` — phase sequence and portfolio outcomes.
- `DECISIONS.md` — accepted architectural decisions and evidence.
- `docs/PORTFOLIO_PLAN.md` — GitHub, Medium, and LinkedIn publication plan.
- `docs/ANALYTICS.md` — descriptive analytics API, outputs, and limitations
  (local, uncommitted).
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
