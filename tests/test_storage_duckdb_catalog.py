from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import duckdb
import pytest

from poker_intelligence.storage.duckdb_catalog import (
    INGESTION_RUN_STATUSES,
    INGESTION_RUNS_TABLE,
    initialize_catalog,
)

_ROW_SCHEMA_VERSION = "1"


def _column_map(connection: duckdb.DuckDBPyConnection, table: str) -> dict[str, tuple[str, bool]]:
    rows = connection.execute(f"PRAGMA table_info('{table}')").fetchall()
    return {row[1]: (str(row[2]).upper(), bool(row[3])) for row in rows}


def test_initialize_catalog_creates_ingestion_runs_table(tmp_path: Path) -> None:
    db_path = tmp_path / "warehouse" / "poker_intelligence.duckdb"
    db_path.parent.mkdir(parents=True)

    initialize_catalog(db_path)

    with duckdb.connect(str(db_path)) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
            ).fetchall()
        }
        assert INGESTION_RUNS_TABLE in tables

        columns = _column_map(connection, INGESTION_RUNS_TABLE)

    assert columns == {
        "run_id": ("UUID", True),
        "pipeline_name": ("VARCHAR", True),
        "pipeline_version": ("VARCHAR", True),
        "schema_version": ("VARCHAR", True),
        "source_sha256": ("VARCHAR", True),
        "started_at_utc": ("TIMESTAMP WITH TIME ZONE", True),
        "completed_at_utc": ("TIMESTAMP WITH TIME ZONE", False),
        "status": ("VARCHAR", True),
        "record_count": ("INTEGER", False),
        "player_count": ("INTEGER", False),
        "session_count": ("INTEGER", False),
        "dataset_path": ("VARCHAR", False),
        "error_type": ("VARCHAR", False),
    }


def test_initialize_catalog_is_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"

    initialize_catalog(db_path)
    initialize_catalog(db_path)

    with duckdb.connect(str(db_path)) as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = ?",
            [INGESTION_RUNS_TABLE],
        ).fetchone()
        indexes = connection.execute(
            "SELECT index_name FROM duckdb_indexes() WHERE table_name = ?",
            [INGESTION_RUNS_TABLE],
        ).fetchall()

    assert count == (1,)
    assert ("idx_ingestion_runs_lookup_v2",) in indexes
    assert ("idx_ingestion_runs_idempotency_v2",) in indexes


def test_ingestion_runs_constraints_allow_minimal_started_row(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"
    initialize_catalog(db_path)

    run_id = uuid4()
    started_at = datetime.now(UTC)
    with duckdb.connect(str(db_path)) as connection:
        connection.execute(
            f"""
            INSERT INTO {INGESTION_RUNS_TABLE} (
                run_id, pipeline_name, pipeline_version, schema_version,
                source_sha256, started_at_utc, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                run_id,
                "cash_game_excel",
                "1",
                _ROW_SCHEMA_VERSION,
                "a" * 64,
                started_at,
                "started",
            ],
        )
        row = connection.execute(
            f"SELECT status, completed_at_utc, record_count FROM {INGESTION_RUNS_TABLE} WHERE run_id = ?",
            [run_id],
        ).fetchone()

    assert row == ("started", None, None)
    assert INGESTION_RUN_STATUSES == ("started", "succeeded", "failed")


def test_ingestion_runs_reject_invalid_status(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"
    initialize_catalog(db_path)

    with duckdb.connect(str(db_path)) as connection, pytest.raises(duckdb.ConstraintException):
        connection.execute(
            f"""
            INSERT INTO {INGESTION_RUNS_TABLE} (
                run_id, pipeline_name, pipeline_version, schema_version,
                source_sha256, started_at_utc, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                uuid4(),
                "cash_game_excel",
                "1",
                _ROW_SCHEMA_VERSION,
                "b" * 64,
                datetime.now(UTC),
                "running",
            ],
        )


@pytest.mark.parametrize("column", ["record_count", "player_count", "session_count"])
def test_ingestion_runs_reject_negative_counts(tmp_path: Path, column: str) -> None:
    db_path = tmp_path / "catalog.duckdb"
    initialize_catalog(db_path)

    columns = [
        "run_id",
        "pipeline_name",
        "pipeline_version",
        "schema_version",
        "source_sha256",
        "started_at_utc",
        "status",
        column,
    ]
    values = [
        uuid4(),
        "cash_game_excel",
        "1",
        _ROW_SCHEMA_VERSION,
        "c" * 64,
        datetime.now(UTC),
        "failed",
        -1,
    ]
    placeholders = ", ".join(["?"] * len(columns))

    with duckdb.connect(str(db_path)) as connection, pytest.raises(duckdb.ConstraintException):
        connection.execute(
            f"INSERT INTO {INGESTION_RUNS_TABLE} ({', '.join(columns)}) VALUES ({placeholders})",
            values,
        )


def test_ingestion_runs_reject_completed_before_started(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"
    initialize_catalog(db_path)
    started_at = datetime(2026, 1, 2, tzinfo=UTC)
    completed_at = datetime(2026, 1, 1, tzinfo=UTC)

    with duckdb.connect(str(db_path)) as connection, pytest.raises(duckdb.ConstraintException):
        connection.execute(
            f"""
            INSERT INTO {INGESTION_RUNS_TABLE} (
                run_id, pipeline_name, pipeline_version, schema_version,
                source_sha256, started_at_utc, completed_at_utc, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                uuid4(),
                "cash_game_excel",
                "1",
                _ROW_SCHEMA_VERSION,
                "d" * 64,
                started_at,
                completed_at,
                "failed",
            ],
        )
