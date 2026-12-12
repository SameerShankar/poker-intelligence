"""Storage primitives for persisted poker intelligence data.

This package provides local storage conventions, a DuckDB metadata catalog, and
Parquet read/write helpers for canonical cash-game records. It does not contain
ingestion orchestration.
"""

from poker_intelligence.storage.duckdb_catalog import (
    INGESTION_RUN_STATUSES,
    INGESTION_RUNS_TABLE,
    initialize_catalog,
)
from poker_intelligence.storage.parquet_store import (
    CASH_GAME_RESULTS_SCHEMA,
    CASH_GAME_RESULTS_STORAGE_DECIMAL_PRECISION,
    CASH_GAME_RESULTS_STORAGE_DECIMAL_SCALE,
    read_cash_game_results_parquet,
    write_cash_game_results_parquet,
)
from poker_intelligence.storage.paths import StoragePaths, default_storage_paths

__all__ = [
    "CASH_GAME_RESULTS_SCHEMA",
    "CASH_GAME_RESULTS_STORAGE_DECIMAL_PRECISION",
    "CASH_GAME_RESULTS_STORAGE_DECIMAL_SCALE",
    "INGESTION_RUNS_TABLE",
    "INGESTION_RUN_STATUSES",
    "StoragePaths",
    "default_storage_paths",
    "initialize_catalog",
    "read_cash_game_results_parquet",
    "write_cash_game_results_parquet",
]
