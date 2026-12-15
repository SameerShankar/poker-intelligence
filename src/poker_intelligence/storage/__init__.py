"""Storage primitives for persisted poker intelligence data.

This package provides local storage conventions, a DuckDB metadata catalog, and
Parquet read/write helpers for canonical cash-game records. It does not contain
ingestion orchestration.
"""

from poker_intelligence.storage.duckdb_catalog import (
    INGESTION_RUN_STATUSES,
    INGESTION_RUNS_TABLE,
    CatalogError,
    CatalogMigrationError,
    IngestionRun,
    find_reusable_successful_run,
    find_reusable_successful_runs,
    find_stale_started_runs,
    find_successful_run_candidates,
    get_ingestion_run,
    initialize_catalog,
    insert_started_run,
    mark_run_failed,
    mark_run_succeeded,
    resolve_catalog_dataset_path,
)
from poker_intelligence.storage.parquet_store import (
    CASH_GAME_RESULTS_SCHEMA,
    CASH_GAME_RESULTS_STORAGE_DECIMAL_PRECISION,
    CASH_GAME_RESULTS_STORAGE_DECIMAL_SCALE,
    read_cash_game_results_parquet,
    write_cash_game_results_parquet,
)
from poker_intelligence.storage.paths import (
    DATA_DIR_ENV_VAR,
    LEGACY_DATA_DIR_ENV_VAR,
    StoragePaths,
    default_storage_paths,
    resolve_data_dir,
)
from poker_intelligence.storage.snapshot_verification import (
    SnapshotVerification,
    SnapshotVerificationError,
    verify_cash_game_results_snapshot,
)

__all__ = [
    "CASH_GAME_RESULTS_SCHEMA",
    "CASH_GAME_RESULTS_STORAGE_DECIMAL_PRECISION",
    "CASH_GAME_RESULTS_STORAGE_DECIMAL_SCALE",
    "DATA_DIR_ENV_VAR",
    "INGESTION_RUNS_TABLE",
    "INGESTION_RUN_STATUSES",
    "LEGACY_DATA_DIR_ENV_VAR",
    "CatalogError",
    "CatalogMigrationError",
    "IngestionRun",
    "SnapshotVerification",
    "SnapshotVerificationError",
    "StoragePaths",
    "default_storage_paths",
    "find_reusable_successful_run",
    "find_reusable_successful_runs",
    "find_stale_started_runs",
    "find_successful_run_candidates",
    "get_ingestion_run",
    "initialize_catalog",
    "insert_started_run",
    "mark_run_failed",
    "mark_run_succeeded",
    "read_cash_game_results_parquet",
    "resolve_catalog_dataset_path",
    "resolve_data_dir",
    "verify_cash_game_results_snapshot",
    "write_cash_game_results_parquet",
]
