"""DuckDB catalog for ingestion metadata.

The catalog stores metadata about ingestion attempts. It is intentionally not a
second source of truth for canonical cash-game facts; canonical facts live in
Parquet datasets.
"""

from __future__ import annotations

from pathlib import Path

import duckdb

CATALOG_SCHEMA_VERSION = "1"
INGESTION_RUNS_TABLE = "ingestion_runs"
INGESTION_RUN_STATUSES: tuple[str, ...] = ("started", "succeeded", "failed")


def connect_catalog(db_path: str | Path) -> duckdb.DuckDBPyConnection:
    """Open a DuckDB connection to the local catalog database.

    The parent directory must already exist. Callers that need the default local
    layout should create directories via ``StoragePaths.ensure_directories()``
    before connecting.
    """

    path = Path(db_path)
    if not path.parent.exists():
        raise FileNotFoundError(f"catalog database parent directory does not exist: {path.parent}")
    return duckdb.connect(str(path))


def initialize_catalog(db_path: str | Path) -> None:
    """Create catalog tables if they do not already exist.

    This operation is idempotent. It creates only metadata structures and never
    reads source workbooks, writes Parquet datasets, or records ingestion runs.
    """

    with connect_catalog(db_path) as connection:
        connection.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {INGESTION_RUNS_TABLE} (
                run_id UUID PRIMARY KEY,
                pipeline_name VARCHAR NOT NULL,
                pipeline_version VARCHAR NOT NULL,
                schema_version VARCHAR NOT NULL,
                source_sha256 VARCHAR NOT NULL,
                started_at_utc TIMESTAMPTZ NOT NULL,
                completed_at_utc TIMESTAMPTZ,
                status VARCHAR NOT NULL,
                record_count INTEGER,
                player_count INTEGER,
                session_count INTEGER,
                dataset_path VARCHAR,
                error_type VARCHAR,
                CHECK (status IN ('started', 'succeeded', 'failed')),
                CHECK (record_count IS NULL OR record_count >= 0),
                CHECK (player_count IS NULL OR player_count >= 0),
                CHECK (session_count IS NULL OR session_count >= 0),
                CHECK (completed_at_utc IS NULL OR completed_at_utc >= started_at_utc)
            )
            """
        )
        connection.execute(
            f"""
            CREATE INDEX IF NOT EXISTS idx_ingestion_runs_lookup
            ON {INGESTION_RUNS_TABLE} (
                pipeline_name,
                source_sha256,
                pipeline_version,
                status,
                started_at_utc
            )
            """
        )
