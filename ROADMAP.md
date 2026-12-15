# Roadmap

This roadmap describes the intended phase sequence for Poker Intelligence
Platform. It is a planning document, not a statement of completed work.

**Status legend**

- **Complete** — implemented, tested, and recorded in Git history.
- **Implemented locally** — implemented and tested in the working tree but not
  yet committed; not yet Complete by this legend.
- **Next** — the intended immediate phase; not implemented.
- **Planned** — intended future work; scope is refined during phase planning.
- **Longer-term** — direction for later, after the analytical and public
  portfolio phases are stable.

## Phase plan provenance

Phases 1, 2, and 3A are evidenced by committed Git history (see
`PROJECT_STATUS.md`). Phase 3B is committed. Phase 3C is implemented locally (uncommitted); Phase 4 planning is next after review/commit. The phase sequence through Phase
10 below is the project's working long-term plan; detailed scope for Phases 4–10
has not been committed to the repository and must be confirmed in a written plan
before implementation. Nothing is complete unless it is marked **Complete**.

## Completed work

### Phase 1 — Foundation and canonical data contract — Complete

Commit `412d613` (`Build project foundation and define cash game data contract`).

- Python 3.12 `src`-layout package managed with `uv`.
- Ruff, mypy, pytest, pre-commit, and GitHub Actions CI.
- Private-data-safe repository configuration (`data/` ignored, `.env.example`,
  no secrets or real data).
- Canonical `CashGamePlayerResult` Pydantic model for one player's net result in
  one cash-game session.
- Validation and smoke tests.

### Phase 2 — Excel ingestion and normalization — Complete

Commit `dd1ff89` (`Implement Excel ingestion pipeline`).

- Read-only single-sheet Excel ingestion.
- Formula cells rejected rather than evaluated.
- Wide-format normalization with exact `YYYY-MM-DD` date headers.
- Blank vs zero semantics preserved.
- Worksheet-wide duplicate player rejection.
- Decimal-safe conversion and privacy-safe errors.
- Synthetic workbook test coverage under pytest `tmp_path`.

### Phase 3A — Storage foundation — Complete

Commit `857a9cd` (`Add DuckDB and Parquet storage foundation`).

- Storage path conventions under the local, Git-ignored `data/` directory.
- Immutable, run-specific Parquet snapshots with an explicit schema and fixed
  `CAD` currency.
- Atomic, no-clobber snapshot writes using a temporary file and hard link.
- Parquet read validation back into the canonical model.
- DuckDB `ingestion_runs` metadata catalog with status and count constraints.
- Storage path, Parquet, and catalog tests.

**Scope boundary:** Phase 3A did not connect ingestion to storage, write catalog
rows from a pipeline, compute source fingerprints or run counts, select a current
snapshot, or add analytics, machine learning, APIs, or dashboards.

## Locally implemented work (uncommitted)

### Phase 3B — Metadata, identity, and catalog integrity — Complete

**Status:** committed (`2612480`).

Delivered:

- Independent version identities (pipeline name/version, canonical schema version, catalog schema version) and frozen idempotency identity from exact source bytes.
- Exact-byte workbook parsing (`read_worksheet_bytes`) and SHA-256 identity support.
- Duplicate exact session-date header rejection and duplicate `(player, session_date)` snapshot rejection.
- Additive/resumable catalog migrations with schema/index verification; no history drop/recreate.
- Catalog lifecycle primitives (started/succeeded/failed, controlled error types, candidate lookups, safe dataset-path resolution) and snapshot verification (schema/records/uniqueness/counts).
- Synthetic tests for migrations, lifecycle, identity/hashing/byte parsing, duplicate rejection, and verification.

**Boundary:** Phase 3B did not provide end-to-end orchestration, locking, or public ingest/reprocess/recovery/latest-snapshot APIs.

### Phase 3C — Ingestion orchestration and run lifecycle — Implemented locally

**Status:** implemented and tested in the working tree; not yet committed.

Delivered:

- Global advisory POSIX `fcntl` ingestion lock with bounded configurable timeout (default 60s), monotonic deadline, ~50ms polling, no lock-file unlink; lock held across the ingestion lifecycle.
- Public `ingest_workbook()` and `reprocess_workbook()` entry points.
- Exact-byte source read/hash/parse identity; idempotent reuse only after full identity match and independent snapshot/count verification.
- Run registration, parse/normalize, atomic Parquet write, verification, and catalog finalization in order; success reported only after finalization.
- Controlled failure classification/marking; failures before registration return no run ID/no catalog row; orphan snapshots left untouched.
- Public `recover_stale_runs(*, cutoff)` (explicit, UTC cutoff, lock-protected, short transaction, no auto-run) and `find_latest_valid_snapshot()` (verified, safe-path, no mutation/deletion).
- Synthetic end-to-end/concurrency/recovery/selection tests.

**Boundary:** No analytics/statistics/ML, no APIs/dashboards/UI, no public dataset/publication, no automatic stale-run recovery, no orphan reconciliation.

### Phase 4 — Analytical core — Planned

Intended focus:

- Session-level and player-level descriptive metrics.
- Profit/loss aggregation, participation counts, win rates, and bankroll curves.
- Clear metric definitions and reproducible calculations over stored snapshots.
- Tests with synthetic datasets covering edge cases (zero results, gaps,
  duplicates already rejected upstream, currency assumptions).

### Phase 5 — Statistical analysis and validation — Planned

Intended focus:

- Variance and dispersion measures appropriate for poker results.
- Confidence intervals and uncertainty reporting.
- Downswing, drawdown, and risk-of-ruin style analysis.
- Explicit statistical assumptions and limitations.
- Reproducible analysis outputs based on sanitized or synthetic data.

### Phase 6 — Machine learning and predictive intelligence — Planned

Intended focus:

- Feature engineering from canonical session results.
- Baseline and candidate predictive models with honest evaluation.
- Avoid overfitting to small or private samples; use synthetic or sanitized data
  for public demonstrations.
- Model documentation, limitations, and reproducibility.

## Longer-term objectives

### Phase 7 — AI analytics assistant — Planned

Intended focus:

- A grounded natural-language assistant for exploring analytical results.
- Answers derived from computed metrics and documented data, not from private
  raw inputs.
- Guardrails against exposing private data, inventing findings, or overstating
  statistical confidence.
- Tests and evaluation with synthetic datasets.

### Phase 8 — API and application architecture — Planned

Intended focus:

- A read-only API and application structure over stored analytics outputs and
  metadata.
- Clear separation between public analytical surfaces and private local data.
- API documentation, contract tests, and privacy boundaries.

### Phase 9 — Testing, Docker, and CI/CD — Planned

Intended focus:

- Containerized local and deployment environments.
- Expanded integration and end-to-end test coverage.
- CI/CD pipelines for reproducible builds, checks, and releases.
- Documented environment and dependency pinning.

### Phase 10 — Documentation and deployment — Planned

Intended focus:

- Deployment documentation and a reproducible public demonstration environment.
- Public GitHub repository polish: README, architecture, roadmap, decisions,
  setup, tests, CI, and sample outputs.
- Medium article and LinkedIn presentation summarizing the project and portfolio
  value.
- Privacy review of every published artifact before release.
- Licensing decision before public distribution.

### Supporting portfolio deliverables

These deliverables support several phases rather than forming separate phases:

- A deterministic synthetic cash-game dataset generator and versioned sample
  data that is safe to publish.
- Analytical charts, summary reports, and notebooks generated from synthetic or
  sanitized data.
- Reproducible notebooks and scripts with pinned dependencies and seeds.

## Portfolio outcomes

The intended portfolio outcomes are:

1. **Public GitHub repository** that a new engineer or AI assistant can
   understand from the documentation alone.
2. **Credible data-engineering demonstration**: canonical contracts, ingestion,
   immutable storage, metadata catalog, tests, and CI.
3. **Analytical demonstration**: reproducible metrics, statistical reasoning, and
   visualizations based on synthetic or sanitized data.
4. **Machine-learning demonstration**: honest modeling, evaluation, and
   documented limitations.
5. **Communication artifacts**: a Medium article and a LinkedIn presentation that
   explain the project clearly without exposing private data.
6. **Reproducibility**: pinned environment, deterministic tests, and synthetic
   sample data so reviewers can run the project themselves.
7. **Privacy by design**: no original workbook, real player data, or identifying
   monetary detail in any public artifact.

## Current status summary

- Complete: Phase 1, Phase 2, Phase 3A.
- Implemented locally, uncommitted: Phase 3B.
- Next: Phase 3C.
- Planned: Phases 4–10.
- Not complete: everything under Upcoming work and Longer-term objectives.

See `PROJECT_STATUS.md` for the verified Git and quality-check snapshot, and
`docs/PORTFOLIO_PLAN.md` for publication-specific requirements.
