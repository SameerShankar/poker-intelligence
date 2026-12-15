# Architectural Decisions

This file records architectural decisions that are established in the repository.
Each decision is supported by source code, tests, configuration, or existing
documentation. Do not add speculative decisions or invent rationale. A new
decision should be added only after it is implemented or explicitly approved.

**Last reviewed:** 2026-12-15

## D-001 — One canonical application record: `CashGamePlayerResult`

**Status:** Accepted

**Decision:** The canonical application-level record for cash-game results is
`CashGamePlayerResult` in `src/poker_intelligence/models.py`, with:

- `player: str` — non-empty, non-whitespace player identifier;
- `session_date: date` — date-only session date;
- `net_result: Decimal` — net profit/loss in the session.

The model is a frozen Pydantic v2 `BaseModel`. Absence of a record means the
player did not participate; `Decimal("0")` means the player participated and
broke even. The model does not include a `game_type` field because the source
data is cash games only. The model does not enforce uniqueness on
`(player, session_date)`; ingestion enforces the one-row-per-player worksheet
contract.

**Rationale / evidence:** The model docstring and validators define these
semantics; `README.md` documents them, including the absent-vs-zero distinction
and the reason for omitting `game_type`. Ingestion delegates field validation to
the model and enforces duplicate detection itself.

## D-002 — Money is represented with `Decimal`, not binary floating point

**Status:** Accepted

**Decision:** Monetary values use `decimal.Decimal`. The canonical model accepts
`Decimal`, `int`, or decimal strings, and rejects `float`, `bool`, and non-finite
values. Ingestion converts Excel integer and floating-point values through
`Decimal(str(value))`, never `Decimal(float_value)`.

**Rationale / evidence:** The model validator explicitly rejects `float` to avoid
binary floating-point money representation and rejects `bool` because `bool` is a
subclass of `int`. The ingestion normalizer and handoff notes record the
`Decimal(str(value))` conversion strategy. Tests cover float artifacts, booleans,
and non-finite values.

## D-003 — Dates are date-only and use exact `YYYY-MM-DD` strings

**Status:** Accepted

**Decision:** `session_date` is a `datetime.date`, not a `datetime`. String dates
must match the exact `YYYY-MM-DD` format. Excel ingestion requires every session
column header to be an exact `YYYY-MM-DD` string and a real calendar date; Excel
date/datetime-typed headers are rejected.

**Rationale / evidence:** The model validator rejects `datetime` and non-exact
strings. The normalizer validates headers with an exact pattern and
`date.fromisoformat`. README and handoff notes document the consistent contract.

## D-004 — Excel workbooks must follow a single-sheet wide layout

**Status:** Accepted

**Decision:** Ingestion accepts a caller-provided local workbook that contains
exactly one worksheet. The first column holds player identifiers; every remaining
column header is an exact session date; each cell is that player's net result.
Each exact session date may appear at most once as a column header. A blank cell
means non-participation and produces no record; a numeric zero produces a
break-even record. Fully blank rows are ignored. Duplicate player identifiers are
rejected worksheet-wide and are never silently merged, deduplicated, or
overwritten. Player identifiers are preserved exactly as written.

**Rationale / evidence:** `excel_reader.py`, `normalizer.py`, and
`README.md` define and test this layout and its blank/zero/duplicate semantics.

## D-005 — Formula cells are rejected, not evaluated

**Status:** Accepted

**Decision:** Any worksheet formula cell is rejected with `FormulaCellError`,
including formulas without cached results. Workbooks are opened with
`data_only=False` so formulas remain identifiable. Formulas are never evaluated
and never treated as blank cells.

**Rationale / evidence:** `excel_reader.py` rejects `cell.data_type == "f"` and
documents that opening with `data_only=True` would replace formulas with cached
results. README and Phase 2 handoff notes state that formula evaluation is out of
scope. Tests cover formulas with and without cached results.

## D-006 — Ingestion and storage errors must be privacy-safe

**Status:** Accepted

**Decision:** Expected failures raise typed exceptions with row/column/field
context but do not echo player names, formula text, or monetary values. When
Pydantic validation fails for a cell or stored row, the Pydantic cause is
suppressed so the original input cannot leak through the exception chain.

**Rationale / evidence:** `ingestion/errors.py`, `normalizer.py`, and
`parquet_store.py` implement this behavior. Tests assert that private player
names, formula text, amounts, and Pydantic causes are not exposed.

## D-007 — Parquet is the canonical persisted representation of facts

**Status:** Accepted

**Decision:** Normalized cash-game facts are persisted as Parquet datasets.
Each ingestion run is represented by an immutable, run-specific snapshot. Parquet
is the source of truth for canonical facts; the DuckDB catalog is metadata only.

**Rationale / evidence:** `parquet_store.py` states that Parquet is the canonical
persisted representation and that it writes run-specific immutable snapshots.
`duckdb_catalog.py` states the catalog is intentionally not a second source of
truth for canonical facts.

## D-008 — Parquet uses an explicit schema with `DECIMAL(38,18)` and `CAD`

**Status:** Accepted

**Decision:** The persisted cash-game result schema is:

| Column | Type | Nullable |
| --- | --- | --- |
| `player` | `VARCHAR` | No |
| `session_date` | `DATE` | No |
| `net_result` | `DECIMAL(38,18)` | No |
| `currency` | `VARCHAR` | No |

Currency is fixed to `CAD`. Writes re-cast columns to the explicit schema so the
Parquet schema is stable. Reads validate exact column names and types. Because
DuckDB does not preserve `NOT NULL` metadata when describing Parquet files,
nullability is enforced by data validation on read.

**Rationale / evidence:** `CASH_GAME_RESULTS_SCHEMA`,
`CASH_GAME_RESULTS_STORAGE_DECIMAL_PRECISION = 38`,
`CASH_GAME_RESULTS_STORAGE_DECIMAL_SCALE = 18`, `DEFAULT_CURRENCY = "CAD"` in
`storage/paths.py`, and the schema/read-validation tests in
`tests/test_storage_parquet.py`.

## D-009 — Decimal storage precision and scale are validated at the boundary

**Status:** Accepted

**Decision:** Before writing or accepting a stored value, `net_result` must be a
finite `Decimal` whose scale does not exceed 18 and whose precision fits the
storage type, including the integer-width limit implied by `DECIMAL(38,18)`.
Values outside those limits raise `ParquetStorageError`.

**Rationale / evidence:** `_validate_decimal_storage` in `parquet_store.py` and
the precision/scale and non-finite tests in `tests/test_storage_parquet.py`.

## D-010 — Snapshot writes are atomic and no-clobber

**Status:** Accepted

**Decision:** A Parquet snapshot is written to a temporary file in the target
directory and promoted by atomically hard-linking it to the final path. If the
target already exists, the write fails rather than overwriting it. There is
deliberately no fallback to `os.replace()`. The temporary file is removed after
success or failure.

**Rationale / evidence:** `write_cash_game_results_parquet` and its docstring;
tests for immutable snapshots, successful temporary-file cleanup, and the absence
of a replace fallback in `tests/test_storage_parquet.py`.

## D-011 — DuckDB is a metadata catalog, not a fact store

**Status:** Accepted

**Decision:** The local DuckDB database stores ingestion-run metadata in the
`ingestion_runs` table. It does not store the canonical cash-game facts.
`initialize_catalog()` is idempotent; it creates or upgrades metadata structures
only and does not read workbooks, write Parquet, record ingestion runs, or
recover stale runs.

Catalog details established in code:

- `CATALOG_SCHEMA_VERSION = 2` is the catalog migration version; run rows store
  `CANONICAL_SCHEMA_VERSION` in their `schema_version` column.
- Migration state is recorded in `catalog_schema_migrations`.
- Statuses are `started`, `succeeded`, `failed`.
- Counts are non-negative when present.
- `completed_at_utc` cannot precede `started_at_utc`.
- Run IDs are UUID primary keys.
- Lookup indexes cover pipeline name, source SHA-256, pipeline version, status,
  and start time, plus the full idempotency lookup used by reuse checks.
- Lifecycle operations transition only runs in the `started` state.
- Candidate retrieval is read-only; final verified latest-snapshot selection
  belongs to orchestration.
- Dataset paths stored in the catalog are relative to the configured data
  directory.

**Rationale / evidence:** `duckdb_catalog.py`, `versioning.py`, and
`tests/test_storage_duckdb_catalog.py`; migration and lifecycle behavior is
covered by `tests/test_storage_catalog_migrations.py` and
`tests/test_storage_catalog_lifecycle.py`. The module docstring explicitly says
the catalog is not a second source of truth for facts.

## D-012 — Storage paths are local, Git-ignored, and run-specific

**Status:** Accepted

**Decision:** Default storage paths are rooted at `<repo>/data`:

- catalog: `data/local/warehouse/poker_intelligence.duckdb`;
- processed cash-game runs: `data/processed/cash_game/runs/`;
- one run: `.../run_id=<uuid>/`;
- canonical dataset: `.../run_id=<uuid>/cash_game_results.parquet`.

`StoragePaths.ensure_directories()` creates only the runtime directory structure
and never creates or reads data. The base directory can be overridden by passing
a project root to `default_storage_paths()`.

**Rationale / evidence:** `storage/paths.py` and `tests/test_storage_paths.py`.
The repository's `.gitignore` ignores `data/**` except documentation/placeholders,
keeping local data private.

## D-013 — Phase 3A is limited to storage primitives

**Status:** Accepted

**Decision:** Phase 3A delivers storage paths, Parquet snapshot read/write, and
the DuckDB metadata catalog schema. It does not include ingestion orchestration,
pipeline-driven catalog writes, source fingerprint/count calculation,
current-snapshot selection, analytics, machine learning, APIs, or dashboards. It
does not access, copy, or persist real player data.

**Rationale / evidence:** Commit `857a9cd` adds only `storage/` modules and their
tests; `parquet_store.py` and `storage/__init__.py` state that ingestion
orchestration and catalog metadata management are not part of the module.
`PROJECT_STATUS.md` records this boundary explicitly.

## D-014 — Python tooling and quality gates are fixed for reproducibility

**Status:** Accepted

**Decision:** The project uses Python 3.12, `uv` for dependency management and
locking, Ruff for linting and formatting (line length 100, double quotes), mypy
for type checking, pytest for tests, pre-commit hooks, and GitHub Actions CI.
CI runs lint, format check, type check, and tests on push to `main` and on pull
requests.

**Rationale / evidence:** `pyproject.toml`, `.python-version`,
`.pre-commit-config.yaml`, `.github/workflows/ci.yml`, and `README.md`. README
states the project values reproducible tooling and small tested changes.

## D-015 — Git workflow uses short-lived branches and atomic commits

**Status:** Accepted

**Decision:** Development uses short-lived `feat/*`, `fix/*`, or `chore/*`
branches. Direct commits to `main` are avoided. Commits are small and atomic with
Conventional Commit-style messages. Pull requests state scope and rationale and
must pass CI. Secrets and private data are never committed.

**Rationale / evidence:** `README.md` documents this workflow, and `.gitignore`,
`.env.example`, and `data/README.md` enforce the privacy boundary.

## D-016 — Private data never enters the repository or public artifacts

**Status:** Accepted

**Decision:** The original Excel workbook and any real player/session data are
kept local and are never committed, uploaded, converted into committed artifacts,
or used in tests, examples, screenshots, or public analyses. Only synthetic or
explicitly sanitized data may be published. `.gitignore` ignores data formats
under `data/` and elsewhere by default, with narrow documentation/example
exceptions.

**Rationale / evidence:** `README.md`, `data/README.md`, `.gitignore`,
`.env.example`, and the synthetic-fixture approach in the test suite. See also
`docs/PORTFOLIO_PLAN.md`.

## D-017 — Tests use synthetic data generated in temporary directories

**Status:** Accepted

**Decision:** Tests must not depend on the private workbook or real data. Excel
workbooks and storage artifacts are generated synthetically under pytest
`tmp_path`; tests are deterministic and offline.

**Rationale / evidence:** `tests/test_excel_ingestion.py` builds workbooks in
`tmp_path`, and storage tests create local temporary Parquet/DuckDB artifacts.
README and handoff notes state the synthetic-test policy.

## D-018 — Version identities are independent and idempotency uses exact source bytes

**Status:** Accepted

**Decision:** Four identities are kept separate:

- `PIPELINE_NAME` identifies the ingestion contract;
- `PIPELINE_VERSION` changes when ingestion behavior changes;
- `CANONICAL_SCHEMA_VERSION` changes when the canonical model or persisted
  Parquet representation changes;
- `CATALOG_SCHEMA_VERSION` changes when the DuckDB metadata schema changes.

Ingestion idempotency is the frozen tuple
`(pipeline_name, pipeline_version, canonical_schema_version, source_sha256)`.
Package metadata and the installed application version are not part of that
identity. The source SHA-256 is calculated over the exact immutable bytes that
are parsed; `read_worksheet()` reads the file once and delegates to
`read_worksheet_bytes()`.

**Rationale / evidence:** `versioning.py`, `hashing.py`, and
`excel_reader.py`; tests in `tests/test_versioning.py`, `tests/test_hashing.py`,
and the byte-parsing tests in `tests/test_excel_ingestion.py`.

## D-019 — Catalog migrations are explicit, additive, and resumable

**Status:** Accepted

**Decision:** Catalog schema changes are applied by ordered, explicit migrations
recorded in `catalog_schema_migrations`. Migrations use only idempotent additive
statements (`CREATE TABLE IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`,
`CREATE INDEX IF NOT EXISTS`). Existing catalogs are verified against their
actual columns, exact primary-key definition, and CHECK constraints compared
after normalization outside string literals (case, whitespace, and parentheses
inside literals are preserved verbatim, so `'STARTED'` does not pass for
`'started'`) before any recorded migration version is trusted. Migration history
must be contiguous from version 1 and no newer than the supported catalog
version. Index presence is not sufficient: the actual index columns are
verified, and the idempotency index uses a versioned name so an older colliding
name cannot mask a missing or incomplete definition. A migration version is
recorded only after its step succeeds, and existing ingestion history is never
dropped, recreated, or silently replaced.

DuckDB 2.0.1 does not roll back DDL inside a transaction and cannot add CHECK or
foreign-key constraints with `ALTER TABLE`. Migrations therefore do not claim
transactional DDL rollback; new invariants are enforced by catalog CRUD
validation and tests instead.

**Rationale / evidence:** `duckdb_catalog.py` migration runner and
`tests/test_storage_catalog_migrations.py`, including baseline- and
index-definition verification, malformed-table-with-recorded-version,
CHECK string-literal preservation, missing-index-at-version-2 rejection,
non-contiguous-history, partial-migration resume, failure-preservation, and
idempotency tests.

## D-020 — Failed runs store only controlled error types

**Status:** Accepted

**Decision:** `ingestion_runs.error_type` accepts only the fixed classifications
in `error_types.py`: `workbook_read_error`, `workbook_validation_error`,
`normalization_error`, `snapshot_write_error`, `snapshot_validation_error`,
`catalog_error`, `unexpected_error`, and `interrupted_run`. Raw exception
messages, tracebacks, player identifiers, monetary values, and private file
paths are never persisted. Only `started` runs may transition to `succeeded` or
`failed`, and successful runs are never mutated.

**Rationale / evidence:** `error_types.py` and the lifecycle validation in
`duckdb_catalog.py`; tests in `tests/test_storage_catalog_lifecycle.py`.

## D-021 — Snapshot verification adds uniqueness and independent counts

**Status:** Accepted

**Decision:** A persisted snapshot is trusted only after independent
verification. Verification relies on the canonical Parquet reader for exact
schema, column types, nulls, fixed currency, decimal limits, and canonical record
validation, then additionally:

- rejects duplicate `(player, session_date)` pairs;
- calculates record count, distinct-player count, and distinct-session count
  from the verified records.

The Parquet writer also rejects duplicate `(player, session_date)` pairs before
creating a temporary file. Reader-level uniqueness remains a verification
concern rather than a reader concern.

**Rationale / evidence:** `snapshot_verification.py` and the duplicate-pair
handling in `parquet_store.py`; tests in
`tests/test_storage_snapshot_verification.py` and
`tests/test_storage_parquet.py`.

## D-022 — Catalog dataset paths are relative and confined to the data directory

**Status:** Accepted

**Decision:** `ingestion_runs.dataset_path` stores a relative POSIX path such as
`processed/cash_game/runs/run_id=<uuid>/cash_game_results.parquet`. Absolute
paths, backslash paths, drive/stream separators, empty path components, and
explicit `.`/`..` traversal components are rejected from the raw string before
`PurePosixPath` can normalize them away. Before a snapshot is accessed, the path
is resolved against the configured `data_dir` and must remain inside it; symlink
escapes are rejected.

**Rationale / evidence:** path validation and
`resolve_catalog_dataset_path()` in `duckdb_catalog.py`; traversal and symlink
escape tests in `tests/test_storage_catalog_lifecycle.py`.

## D-023 — Stale-run recovery transition is deferred to Phase 3C

**Status:** Accepted (Phase 3B scope); public API implemented locally in Phase 3C (uncommitted, see D-024)

**Decision:** Phase 3B keeps read-only stale-`started` candidate retrieval
(`find_stale_started_runs`) but does not expose a public recovery transition from
`poker_intelligence.storage`. A low-level transition remains in
`duckdb_catalog.py` (`_recover_stale_started_runs`) for Phase 3C to reuse; it is
not part of the package's public API. It validates that the completion time does
not precede the start of any affected run and converts DuckDB errors and expected
filesystem failures (such as a missing catalog parent directory, contained inside
the private operation only) to a generic, privacy-safe `CatalogError` with the
original error suppressed.

Phase 3C implements the public, lock-protected recovery API on top of this helper
(`recover_stale_runs()` in `poker_intelligence.ingestion.orchestration`, exported
from `poker_intelligence.ingestion`). Phase 3B did not implement locking,
scheduling, or automatic recovery; Phase 3C keeps recovery explicit/manual.

**Rationale / evidence:** `storage/__init__.py` exports;
`find_stale_started_runs` and `_recover_stale_started_runs` in `duckdb_catalog.py`;
Phase 3C `recover_stale_runs()` in `ingestion/orchestration.py`; recovery and
lifecycle tests in `tests/test_storage_catalog_lifecycle.py` and
`tests/test_stale_run_recovery.py`.

## D-024 — Phase 3C orchestration is lock-protected, idempotent, and privacy-safe

**Status:** Implemented locally (uncommitted)

**Decision:** Phase 3C adds end-to-end ingestion orchestration without changing
the Phase 2 parse-only contract (`ingest_cash_game_workbook()` remains unchanged).

- **Locking:** a global advisory POSIX `fcntl.flock` protects ingestion/recovery
  operations via `data/local/warehouse/ingestion.lock` (configurable timeout,
  default 60s; monotonic deadline; ~50ms poll; warehouse dir created as needed;
  no unlink). Cleanup suppresses unlock/close errors without masking body
  exceptions; closing the descriptor releases the OS lock. Scope is cooperating
  processes only (POSIX).
- **Exact-byte identity:** source workbook bytes are read once; SHA-256 is
  computed over those exact bytes; parsing uses the same bytes via
  `read_worksheet_bytes(payload)`. Idempotency identity is
  `(pipeline_name, pipeline_version, canonical_schema_version, source_sha256)`.
- **Public API:** `ingest_workbook()` (idempotent), `reprocess_workbook()`
  (explicit new run), `recover_stale_runs()` (explicit, UTC cutoff, lock-protected,
  no auto-run), and `find_latest_valid_snapshot()` (verified selection only).
- **Lifecycle:** lock -> init/catalog lookup -> (reuse check) -> register started
  run -> parse/normalize -> atomic Parquet write -> verify snapshot + counts ->
  mark succeeded. No DuckDB transaction is held across parse/write/verify.
- **Reuse/selection:** successful reuse and latest-snapshot selection require
  independent snapshot verification and catalog-count equality; unsafe
  paths/symlink escapes/invalid candidates are skipped without mutating history.
- **Failure/orphans:** pre-registration failures return `run_id=None` and no
  catalog row. Post-registration failures are best-effort marked failed with
  controlled error types. If a snapshot was written but catalog finalization
  fails, the operation is reported as failed and the orphan snapshot is left
  untouched (never promoted/deleted/reconciled automatically).
- **Privacy:** public results/catalog metadata expose only controlled fields
  (UUID/status/reused/error type/counts). No raw exception messages, tracebacks,
  private paths, player names, monetary values, or workbook formulas are exposed.

**Rationale / evidence:** `storage/ingestion_lock.py`,
`ingestion/orchestration.py`, `ingestion/__init__.py`,
`tests/test_ingestion_lock.py`, `tests/test_ingestion_orchestration.py`,
`tests/test_stale_run_recovery.py`; verified by local quality gates (ruff,
format check, mypy, pytest, git diff --check).

## D-025 — Group estimands are session-level, equal-weighted, and exclude group mean profit

**Status:** Implemented locally (uncommitted, Stage 4B.2a)

**Decision:** Group-level analysis reports three session-level estimands
(`SESSION_GROUP_ESTIMANDS` in `bootstrap.py`), each weighting every observed
session equally regardless of attendance:

- `mean_session_win_share` — mean of per-session winning-player shares
  (break-even players count in denominators, never as wins);
- `median_session_median_net_result` — median of per-session median net
  results (even-sized medians average the two middle values);
- `mean_session_mean_abs_net_result` — mean of per-session mean absolute net
  results, describing outcome magnitude only.

No pooled player-session aggregate is reported, and no group mean net profit
estimand is included: session totals are approximately zero-sum by accounting
construction, so a group mean would sit near zero regardless of play.

Equal session weighting is deliberate. The estimands describe the typical
session as the group unit; pooled weighting would let high-attendance
sessions dominate and would answer a different question (the typical
player-session). The three estimands are complementary rather than
redundant: win share captures participation outcomes, the median-of-medians
captures the typical session's central result, and mean absolute result
captures outcome magnitude.

**Rationale / evidence:** `_session_functionals` and
`_group_estimand_values` in `bootstrap.py` compute the per-session values and
equal-weighted combinations; `GROUP_BOOTSTRAP_ASSUMPTIONS`
(`session_equal_weighting`, `zero_sum_no_group_mean`,
`magnitude_not_risk_or_skill`) records the weighting choice, the omitted
group mean, and the magnitude interpretation. Covered by
`tests/test_statistics_group_bootstrap.py`. See `PROJECT_STATUS.md` §4B for
implementation detail.

## D-026 — Group uncertainty resamples complete sessions, not player-session records

**Status:** Implemented locally (uncommitted, Stages 4B.2a/4B.2b)

**Decision:** Group uncertainty uses the session-cluster percentile bootstrap
(`bootstrap_session_group_estimates`): each replicate resamples complete
sessions with replacement — exactly as many draws as observed sessions,
repeated draws counted with multiplicity — preserving within-session
dependence among players. Individual player-session records are never
resampled independently, which would break session structure and understate
dependence-driven uncertainty.

Intervals require at least two observed sessions and at least two configured
replicates; otherwise `insufficient_data` is true, interval fields are empty,
and observed values are still reported (with one session every replicate
would be identical, so an interval would be fabricated precision).

Interpretation: estimates are descriptive summaries of historical sessions
with resampling uncertainty. Equal-session weighting differs from pooled
player-session weighting; sessions are clusters, so temporal dependence
between sessions is not resolved; and the estimates establish no pure skill,
causal effect, risk-adjusted performance, or future profitability. Median
estimates may be unstable with small attendance.

`write_session_group_report` (`group_reporting.py`) publishes these results
without recalculation and validates inputs before writing: the outcome grid
must match per-session attendance summaries and `record_count`, and
`group_result.assumptions` must exactly equal `GROUP_BOOTSTRAP_ASSUMPTIONS`.

**Rationale / evidence:** `bootstrap_session_group_estimates` and
`_generate_session_draws` in `bootstrap.py`; the insufficient-data contract
and input validation in `group_reporting.py`; tests in
`tests/test_statistics_group_bootstrap.py` and
`tests/test_statistics_group_reporting.py`.
