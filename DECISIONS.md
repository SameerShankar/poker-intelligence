# Architectural Decisions

This file records architectural decisions that are established in the repository.
Each decision is supported by source code, tests, configuration, or existing
documentation. Do not add speculative decisions or invent rationale. A new
decision should be added only after it is implemented or explicitly approved.

**Last reviewed:** 2026-12-12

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
A blank cell means non-participation and produces no record; a numeric zero
produces a break-even record. Fully blank rows are ignored. Duplicate player
identifiers are rejected worksheet-wide and are never silently merged,
deduplicated, or overwritten. Player identifiers are preserved exactly as
written.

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
`initialize_catalog()` is idempotent and creates the table and a lookup index
only; it does not read workbooks, write Parquet, or record runs.

Catalog details established in code:

- `CATALOG_SCHEMA_VERSION = "1"`;
- statuses are `started`, `succeeded`, `failed`;
- counts are non-negative when present;
- `completed_at_utc` cannot precede `started_at_utc`;
- run IDs are UUID primary keys;
- a lookup index covers pipeline name, source SHA-256, pipeline version, status,
  and start time.

**Rationale / evidence:** `duckdb_catalog.py` and
`tests/test_storage_duckdb_catalog.py`. The module docstring explicitly says the
catalog is not a second source of truth for facts.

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
