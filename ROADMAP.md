# Roadmap

This roadmap describes the intended phase sequence for Poker Intelligence
Platform. It is a planning document, not a statement of completed work.

**Status legend**

- **Complete** — implemented, tested, and recorded in Git history.
- **Next** — the intended immediate phase; not implemented.
- **Planned** — intended future work; scope is refined during phase planning.
- **Longer-term** — direction for later, after the analytical and public
  portfolio phases are stable.

## Phase plan provenance

Phases 1, 2, and 3A are evidenced by committed Git history (see
`PROJECT_STATUS.md`). Phase 3B is the next intended phase. The phase sequence
through Phase 10 below is the project's working long-term plan; detailed scope
for Phases 4–10 has not been committed to the repository and must be confirmed
in a written plan before implementation. Nothing is complete unless it is marked
**Complete**.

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

## Upcoming work

### Phase 3B — Ingestion-to-storage orchestration — Next

**Status: not implemented.** Intended focus, subject to an approved plan:

- Orchestrate the existing ingestion pipeline and storage primitives.
- Generate a run identifier and write one immutable Parquet snapshot per
  successful ingestion.
- Record `ingestion_runs` lifecycle metadata: `started`, then `succeeded` or
  `failed`, with pipeline/schema versions, source SHA-256, timestamps, counts,
  dataset path, and error type where applicable.
- Ensure failed runs do not leave partial snapshots and are recorded accurately.
- Add end-to-end tests using synthetic workbooks only.
- Keep canonical facts in Parquet; keep DuckDB as a metadata catalog.

Explicitly out of scope for Phase 3B unless separately approved: analytics,
statistics, machine learning, dashboards, APIs, public datasets, and publication.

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

## Longer-term objectives

### Phase 6 — Machine learning and predictive intelligence — Planned

Intended focus:

- Feature engineering from canonical session results.
- Baseline and candidate predictive models with honest evaluation.
- Avoid overfitting to small or private samples; use synthetic or sanitized data
  for public demonstrations.
- Model documentation, limitations, and reproducibility.

### Phase 7 — Visualizations and reporting — Planned

Intended focus:

- Analytical charts and summary reports generated from synthetic or sanitized
  data.
- Reusable plotting/reporting utilities with tests where practical.
- Static figures and notebooks suitable for a public portfolio.

### Phase 8 — Query and service layer — Planned

Intended focus:

- A local query/CLI or API surface over the stored snapshots and metadata
  catalog.
- Read-only analytical queries with clear performance and privacy boundaries.
- API documentation and tests; no private data in examples.

### Phase 9 — Public synthetic dataset and reproducibility package — Planned

Intended focus:

- A deterministic, documented synthetic cash-game dataset generator.
- Versioned sample data that is safe to publish.
- Reproducible notebooks and scripts with pinned dependencies and seeds.
- Clear statements that public findings use synthetic or appropriately sanitized
  data, not real player data.

### Phase 10 — Portfolio release and publication — Planned

Intended focus:

- Public GitHub repository polish: README, architecture, roadmap, decisions,
  setup, tests, CI, and sample outputs.
- Medium article describing the problem, architecture, methodology, and results.
- LinkedIn presentation summarizing the project and portfolio value.
- Privacy review of every published artifact before release.
- Licensing decision before public distribution.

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
- Next: Phase 3B.
- Planned: Phases 4–9.
- Planned publication: Phase 10.
- Not complete: everything under Upcoming work and Longer-term objectives.

See `PROJECT_STATUS.md` for the verified Git and quality-check snapshot, and
`docs/PORTFOLIO_PLAN.md` for publication-specific requirements.
