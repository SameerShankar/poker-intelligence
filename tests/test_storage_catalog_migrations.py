from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import duckdb
import pytest

from poker_intelligence.storage import duckdb_catalog
from poker_intelligence.storage.duckdb_catalog import (
    CATALOG_SCHEMA_MIGRATIONS_TABLE,
    CATALOG_SCHEMA_VERSION,
    INGESTION_RUNS_TABLE,
    CatalogMigrationError,
    _normalize_expression,
    initialize_catalog,
)

_PHASE_3A_DDL = f"""
CREATE TABLE {INGESTION_RUNS_TABLE} (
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

_OLD_LOOKUP_INDEX = "idx_ingestion_runs_lookup"
_VERSIONED_LOOKUP_INDEX = "idx_ingestion_runs_lookup_v2"
_IDEMPOTENCY_INDEX = "idx_ingestion_runs_idempotency_v2"

_PHASE_3A_INDEX_DDL = f"""
CREATE INDEX {_OLD_LOOKUP_INDEX}
ON {INGESTION_RUNS_TABLE} (
    pipeline_name,
    source_sha256,
    pipeline_version,
    status,
    started_at_utc
)
"""

_STARTED_RUN_ID = UUID("00000000-0000-0000-0000-000000000001")
_SUCCEEDED_RUN_ID = UUID("00000000-0000-0000-0000-000000000002")
_FAILED_RUN_ID = UUID("00000000-0000-0000-0000-000000000003")


def _create_phase_3a_catalog(db_path: Path) -> list[tuple[object, ...]]:
    started_at = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    completed_at = datetime(2026, 1, 1, 12, 5, tzinfo=UTC)
    with duckdb.connect(str(db_path)) as connection:
        connection.execute(_PHASE_3A_DDL)
        connection.execute(_PHASE_3A_INDEX_DDL)
        connection.executemany(
            f"""
            INSERT INTO {INGESTION_RUNS_TABLE} (
                run_id, pipeline_name, pipeline_version, schema_version,
                source_sha256, started_at_utc, completed_at_utc, status,
                record_count, player_count, session_count, dataset_path, error_type
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    _STARTED_RUN_ID,
                    "cash_game_excel",
                    "1",
                    "1",
                    "a" * 64,
                    started_at,
                    None,
                    "started",
                    None,
                    None,
                    None,
                    None,
                    None,
                ),
                (
                    _SUCCEEDED_RUN_ID,
                    "cash_game_excel",
                    "1",
                    "1",
                    "b" * 64,
                    started_at,
                    completed_at,
                    "succeeded",
                    3,
                    2,
                    2,
                    "processed/cash_game/runs/run_id=2/cash_game_results.parquet",
                    None,
                ),
                (
                    _FAILED_RUN_ID,
                    "cash_game_excel",
                    "1",
                    "1",
                    "c" * 64,
                    started_at,
                    completed_at,
                    "failed",
                    None,
                    None,
                    None,
                    None,
                    "normalization_error",
                ),
            ],
        )
        return _all_rows(connection)


def _all_rows(connection: duckdb.DuckDBPyConnection) -> list[tuple[object, ...]]:
    return connection.execute(
        f"""
        SELECT run_id, pipeline_name, pipeline_version, schema_version,
               source_sha256, started_at_utc, completed_at_utc, status,
               record_count, player_count, session_count, dataset_path, error_type
        FROM {INGESTION_RUNS_TABLE}
        ORDER BY run_id
        """
    ).fetchall()


def _rows(db_path: Path) -> list[tuple[object, ...]]:
    with duckdb.connect(str(db_path)) as connection:
        return _all_rows(connection)


def _table_names(db_path: Path) -> set[str]:
    with duckdb.connect(str(db_path)) as connection:
        return {
            str(row[0])
            for row in connection.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'main'
                """
            ).fetchall()
        }


def _migration_versions(db_path: Path) -> list[int]:
    with duckdb.connect(str(db_path)) as connection:
        return [
            int(row[0])
            for row in connection.execute(
                f"SELECT version FROM {CATALOG_SCHEMA_MIGRATIONS_TABLE} ORDER BY version"
            ).fetchall()
        ]


def _index_names(db_path: Path) -> set[str]:
    with duckdb.connect(str(db_path)) as connection:
        return {
            str(row[0])
            for row in connection.execute(
                "SELECT index_name FROM duckdb_indexes() WHERE table_name = ?",
                [INGESTION_RUNS_TABLE],
            ).fetchall()
        }


def _index_columns(db_path: Path, index_name: str) -> list[str]:
    with duckdb.connect(str(db_path)) as connection:
        rows = connection.execute(
            "SELECT expressions FROM duckdb_indexes() WHERE table_name = ? AND index_name = ?",
            [INGESTION_RUNS_TABLE, index_name],
        ).fetchall()
    if not rows:
        raise AssertionError(f"index {index_name} does not exist")
    text = str(rows[0][0]).strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    return [part.strip() for part in text.split(",")]


_LOOKUP_INDEX_COLUMNS = [
    "pipeline_name",
    "source_sha256",
    "pipeline_version",
    "status",
    "started_at_utc",
]
_IDEMPOTENCY_INDEX_COLUMNS = [
    "pipeline_name",
    "schema_version",
    "source_sha256",
    "pipeline_version",
    "status",
    "completed_at_utc",
    "started_at_utc",
    "run_id",
]


def _create_migration_table(db_path: Path, *, version: int | None = None) -> None:
    with duckdb.connect(str(db_path)) as connection:
        connection.execute(
            f"""
            CREATE TABLE {CATALOG_SCHEMA_MIGRATIONS_TABLE} (
                version INTEGER PRIMARY KEY,
                applied_at_utc TIMESTAMPTZ NOT NULL
            )
            """
        )
        if version is not None:
            connection.execute(
                f"INSERT INTO {CATALOG_SCHEMA_MIGRATIONS_TABLE} VALUES (?, ?)",
                [version, datetime.now(UTC)],
            )


def test_phase_3a_catalog_upgrades_without_losing_history(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"
    rows_before = _create_phase_3a_catalog(db_path)
    snapshot_path = tmp_path / "snapshot.parquet"
    snapshot_path.write_bytes(b"synthetic-snapshot-bytes")
    snapshot_hash_before = hashlib.sha256(snapshot_path.read_bytes()).hexdigest()

    initialize_catalog(db_path)

    assert _rows(db_path) == rows_before
    assert _migration_versions(db_path) == [1, 2]
    assert CATALOG_SCHEMA_VERSION == 2
    assert {
        _VERSIONED_LOOKUP_INDEX,
        _IDEMPOTENCY_INDEX,
    }.issubset(_index_names(db_path))
    assert _index_columns(db_path, _VERSIONED_LOOKUP_INDEX) == _LOOKUP_INDEX_COLUMNS
    assert _index_columns(db_path, _IDEMPOTENCY_INDEX) == _IDEMPOTENCY_INDEX_COLUMNS
    assert hashlib.sha256(snapshot_path.read_bytes()).hexdigest() == snapshot_hash_before


def test_initialize_catalog_is_idempotent_for_migrated_catalog(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"
    rows_before = _create_phase_3a_catalog(db_path)

    initialize_catalog(db_path)
    initialize_catalog(db_path)

    assert _rows(db_path) == rows_before
    assert _migration_versions(db_path) == [1, 2]


def test_fresh_catalog_reaches_latest_migration_version(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"

    initialize_catalog(db_path)

    assert _migration_versions(db_path) == [1, 2]
    assert {
        _VERSIONED_LOOKUP_INDEX,
        _IDEMPOTENCY_INDEX,
    }.issubset(_index_names(db_path))
    assert _index_columns(db_path, _VERSIONED_LOOKUP_INDEX) == _LOOKUP_INDEX_COLUMNS
    assert _index_columns(db_path, _IDEMPOTENCY_INDEX) == _IDEMPOTENCY_INDEX_COLUMNS
    assert _rows(db_path) == []


@pytest.mark.parametrize(
    "table_sql",
    [
        f"CREATE TABLE {INGESTION_RUNS_TABLE} (id INTEGER)",
        (
            f"CREATE TABLE {INGESTION_RUNS_TABLE} ("
            "run_id UUID PRIMARY KEY, pipeline_name VARCHAR NOT NULL)"
        ),
        _PHASE_3A_DDL.replace("error_type VARCHAR,", "error_type VARCHAR, extra VARCHAR,"),
        _PHASE_3A_DDL.replace("record_count INTEGER", "record_count BIGINT"),
    ],
    ids=["unrelated_table", "missing_columns", "extra_column", "wrong_type"],
)
def test_invalid_existing_table_is_not_accepted_as_phase_3a_baseline(
    tmp_path: Path, table_sql: str
) -> None:
    db_path = tmp_path / "catalog.duckdb"
    with duckdb.connect(str(db_path)) as connection:
        connection.execute(table_sql)

    with pytest.raises(CatalogMigrationError):
        initialize_catalog(db_path)

    assert CATALOG_SCHEMA_MIGRATIONS_TABLE not in _table_names(db_path)


@pytest.mark.parametrize(
    "table_sql",
    [
        (
            f"CREATE TABLE {INGESTION_RUNS_TABLE} ("
            "run_id UUID PRIMARY KEY, pipeline_name VARCHAR NOT NULL)"
        ),
        _PHASE_3A_DDL.replace("record_count INTEGER", "record_count BIGINT"),
        _PHASE_3A_DDL.replace("CHECK (status IN ('started', 'succeeded', 'failed')),", ""),
    ],
    ids=["missing_columns", "wrong_type", "missing_check"],
)
def test_malformed_table_is_rejected_even_with_recorded_migration_version(
    tmp_path: Path, table_sql: str
) -> None:
    db_path = tmp_path / "catalog.duckdb"
    with duckdb.connect(str(db_path)) as connection:
        connection.execute(table_sql)
    _create_migration_table(db_path, version=1)

    with pytest.raises(CatalogMigrationError):
        initialize_catalog(db_path)

    # The recorded migration is not trusted and no new version is recorded.
    assert _migration_versions(db_path) == [1]


def test_check_normalization_preserves_string_literal_content() -> None:
    # Case, whitespace, and parentheses outside string literals are
    # insignificant for the known generated expressions.
    assert _normalize_expression("STATUS IN ('started', 'succeeded')") == _normalize_expression(
        "status in ( 'started' , 'succeeded' )"
    )
    assert _normalize_expression("((status IN ('started')))") == _normalize_expression(
        "status IN ('started')"
    )
    # The same characters inside string literals are significant and must
    # not be discarded or folded.
    assert _normalize_expression("status IN ('STARTED')") != _normalize_expression(
        "status IN ('started')"
    )
    assert _normalize_expression("status IN ('start ed')") != _normalize_expression(
        "status IN ('started')"
    )
    assert _normalize_expression("status IN ('(started)')") != _normalize_expression(
        "status IN ('started')"
    )
    # Doubled-quote escapes inside literals are preserved verbatim.
    assert _normalize_expression("status IN ('it''s')") == _normalize_expression(
        "STATUS IN ('it''s')"
    )
    assert _normalize_expression("status IN ('it''s')") != _normalize_expression(
        "status IN ('its')"
    )


@pytest.mark.parametrize(
    "status_literals",
    [
        "('STARTED', 'SUCCEEDED', 'FAILED')",
        "('start ed', 'succeeded', 'failed')",
    ],
    ids=["uppercase_literals", "whitespace_inside_literal"],
)
def test_check_with_altered_status_literals_is_rejected(
    tmp_path: Path, status_literals: str
) -> None:
    db_path = tmp_path / "catalog.duckdb"
    ddl = _PHASE_3A_DDL.replace("('started', 'succeeded', 'failed')", status_literals)
    with duckdb.connect(str(db_path)) as connection:
        connection.execute(ddl)

    with pytest.raises(CatalogMigrationError):
        initialize_catalog(db_path)


def test_non_contiguous_migration_history_is_rejected(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"
    _create_phase_3a_catalog(db_path)
    _create_migration_table(db_path, version=2)

    with pytest.raises(CatalogMigrationError, match="not contiguous"):
        initialize_catalog(db_path)


def test_wrong_old_lookup_index_name_does_not_block_migration(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"
    rows_before = _create_phase_3a_catalog(db_path)
    _create_migration_table(db_path, version=1)
    with duckdb.connect(str(db_path)) as connection:
        connection.execute(f"DROP INDEX {_OLD_LOOKUP_INDEX}")
        connection.execute(
            f"CREATE INDEX {_OLD_LOOKUP_INDEX} ON {INGESTION_RUNS_TABLE} (pipeline_name)"
        )

    initialize_catalog(db_path)

    assert _rows(db_path) == rows_before
    assert _migration_versions(db_path) == [1, 2]
    assert _index_columns(db_path, _VERSIONED_LOOKUP_INDEX) == _LOOKUP_INDEX_COLUMNS
    assert _index_columns(db_path, _IDEMPOTENCY_INDEX) == _IDEMPOTENCY_INDEX_COLUMNS


def test_wrong_versioned_lookup_index_blocks_recording_and_resumes_after_repair(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "catalog.duckdb"
    rows_before = _create_phase_3a_catalog(db_path)
    _create_migration_table(db_path, version=1)
    with duckdb.connect(str(db_path)) as connection:
        connection.execute(
            f"CREATE INDEX {_VERSIONED_LOOKUP_INDEX} ON {INGESTION_RUNS_TABLE} (pipeline_name)"
        )

    with pytest.raises(CatalogMigrationError, match="unexpected definition"):
        initialize_catalog(db_path)

    # Migration 2 was not recorded, and no ingestion history was lost.
    assert _rows(db_path) == rows_before
    assert _migration_versions(db_path) == [1]

    with duckdb.connect(str(db_path)) as connection:
        connection.execute(f"DROP INDEX {_VERSIONED_LOOKUP_INDEX}")

    initialize_catalog(db_path)

    assert _rows(db_path) == rows_before
    assert _migration_versions(db_path) == [1, 2]
    assert _index_columns(db_path, _VERSIONED_LOOKUP_INDEX) == _LOOKUP_INDEX_COLUMNS


def test_versioned_lookup_index_identifier_case_is_normalized(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"
    rows_before = _create_phase_3a_catalog(db_path)
    _create_migration_table(db_path, version=1)
    with duckdb.connect(str(db_path)) as connection:
        connection.execute(
            f"CREATE INDEX {_VERSIONED_LOOKUP_INDEX} "
            f"ON {INGESTION_RUNS_TABLE} ("
            "PIPELINE_NAME, SOURCE_SHA256, PIPELINE_VERSION, STATUS, STARTED_AT_UTC)"
        )

    initialize_catalog(db_path)

    assert _rows(db_path) == rows_before
    assert _migration_versions(db_path) == [1, 2]


def test_unique_index_with_expected_columns_is_rejected(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"
    initialize_catalog(db_path)
    with duckdb.connect(str(db_path)) as connection:
        connection.execute(f"DROP INDEX {_IDEMPOTENCY_INDEX}")
        connection.execute(
            f"CREATE UNIQUE INDEX {_IDEMPOTENCY_INDEX} "
            f"ON {INGESTION_RUNS_TABLE} ("
            "pipeline_name, schema_version, source_sha256, pipeline_version, "
            "status, completed_at_utc, started_at_utc, run_id)"
        )

    with pytest.raises(CatalogMigrationError, match="unexpected definition"):
        initialize_catalog(db_path)


def test_wrong_existing_idempotency_index_definition_is_rejected(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"
    initialize_catalog(db_path)
    with duckdb.connect(str(db_path)) as connection:
        connection.execute(f"DROP INDEX {_IDEMPOTENCY_INDEX}")
        connection.execute(
            f"CREATE INDEX {_IDEMPOTENCY_INDEX} ON {INGESTION_RUNS_TABLE} (pipeline_name)"
        )

    with pytest.raises(CatalogMigrationError, match="unexpected definition"):
        initialize_catalog(db_path)


def test_missing_lookup_index_after_v2_is_recorded_is_rejected(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"
    rows_before = _create_phase_3a_catalog(db_path)
    initialize_catalog(db_path)
    with duckdb.connect(str(db_path)) as connection:
        connection.execute(f"DROP INDEX {_VERSIONED_LOOKUP_INDEX}")

    with pytest.raises(
        CatalogMigrationError, match="catalog index idx_ingestion_runs_lookup_v2 is missing"
    ):
        initialize_catalog(db_path)

    # The recorded versions and history are untouched; damage is reported,
    # never silently rebuilt.
    assert _migration_versions(db_path) == [1, 2]
    assert _rows(db_path) == rows_before


@pytest.mark.parametrize(
    "columns_sql",
    [
        "started_at_utc, status, pipeline_version, source_sha256, pipeline_name",
        "pipeline_name, source_sha256, pipeline_version, status, started_at_utc, run_id",
    ],
    ids=["wrong_order", "extra_column"],
)
def test_lookup_index_with_wrong_order_or_extra_columns_is_rejected(
    tmp_path: Path, columns_sql: str
) -> None:
    db_path = tmp_path / "catalog.duckdb"
    rows_before = _create_phase_3a_catalog(db_path)
    initialize_catalog(db_path)
    with duckdb.connect(str(db_path)) as connection:
        connection.execute(f"DROP INDEX {_VERSIONED_LOOKUP_INDEX}")
        connection.execute(
            f"CREATE INDEX {_VERSIONED_LOOKUP_INDEX} ON {INGESTION_RUNS_TABLE} ({columns_sql})"
        )

    with pytest.raises(CatalogMigrationError, match="unexpected definition"):
        initialize_catalog(db_path)

    assert _migration_versions(db_path) == [1, 2]
    assert _rows(db_path) == rows_before


def test_partially_initialized_v1_catalog_resumes(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"
    rows_before = _create_phase_3a_catalog(db_path)
    with duckdb.connect(str(db_path)) as connection:
        # Simulate a crash after the version-1 table was created but before
        # its index step and version record: no lookup index of any name.
        connection.execute(f"DROP INDEX {_OLD_LOOKUP_INDEX}")
    # The migration metadata table was created but no version recorded yet.
    _create_migration_table(db_path)

    initialize_catalog(db_path)

    assert _rows(db_path) == rows_before
    assert _migration_versions(db_path) == [1, 2]
    assert _index_columns(db_path, _VERSIONED_LOOKUP_INDEX) == _LOOKUP_INDEX_COLUMNS
    assert _index_columns(db_path, _IDEMPOTENCY_INDEX) == _IDEMPOTENCY_INDEX_COLUMNS


def test_partial_additive_migration_is_safe_to_resume(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"
    rows_before = _create_phase_3a_catalog(db_path)
    _create_migration_table(db_path, version=1)
    with duckdb.connect(str(db_path)) as connection:
        # Simulate older, colliding index names with incomplete definitions.
        connection.execute(
            f"CREATE INDEX IF NOT EXISTS idx_ingestion_runs_idempotency "
            f"ON {INGESTION_RUNS_TABLE} (pipeline_name, schema_version)"
        )
        # Simulate migration 2's versioned DDL steps having already applied but
        # its version not yet recorded.
        connection.execute(
            f"CREATE INDEX IF NOT EXISTS {_VERSIONED_LOOKUP_INDEX} "
            f"ON {INGESTION_RUNS_TABLE} ("
            "pipeline_name, source_sha256, pipeline_version, status, started_at_utc)"
        )
        connection.execute(
            f"CREATE INDEX IF NOT EXISTS {_IDEMPOTENCY_INDEX} "
            f"ON {INGESTION_RUNS_TABLE} ("
            "pipeline_name, schema_version, source_sha256, pipeline_version, "
            "status, completed_at_utc, started_at_utc, run_id)"
        )

    initialize_catalog(db_path)

    assert _rows(db_path) == rows_before
    assert _migration_versions(db_path) == [1, 2]
    assert _index_columns(db_path, _VERSIONED_LOOKUP_INDEX) == _LOOKUP_INDEX_COLUMNS
    assert _index_columns(db_path, _IDEMPOTENCY_INDEX) == _IDEMPOTENCY_INDEX_COLUMNS


def test_failed_migration_preserves_history_and_can_be_resumed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "catalog.duckdb"
    rows_before = _create_phase_3a_catalog(db_path)
    _create_migration_table(db_path, version=1)
    original_migrations = duckdb_catalog._MIGRATIONS

    def failing_migration(connection: duckdb.DuckDBPyConnection) -> None:
        connection.execute(
            f"CREATE INDEX IF NOT EXISTS idx_partial_failure ON {INGESTION_RUNS_TABLE} (run_id)"
        )
        raise RuntimeError("synthetic migration failure")

    monkeypatch.setattr(
        duckdb_catalog,
        "_MIGRATIONS",
        (
            original_migrations[0],
            duckdb_catalog.CatalogMigration(
                version=2,
                description="intentionally failing migration",
                apply=failing_migration,
            ),
        ),
    )

    with pytest.raises(CatalogMigrationError):
        initialize_catalog(db_path)

    # The failed additive DDL step persisted, but history is untouched and the
    # failed version was not recorded. A retry resumes safely.
    assert _rows(db_path) == rows_before
    assert _migration_versions(db_path) == [1]

    monkeypatch.setattr(duckdb_catalog, "_MIGRATIONS", original_migrations)
    initialize_catalog(db_path)

    assert _rows(db_path) == rows_before
    assert _migration_versions(db_path) == [1, 2]


def test_missing_ingestion_table_with_recorded_migration_is_rejected(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"
    _create_migration_table(db_path, version=1)

    with pytest.raises(CatalogMigrationError):
        initialize_catalog(db_path)

    assert INGESTION_RUNS_TABLE not in _table_names(db_path)


def test_newer_catalog_schema_version_is_rejected(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.duckdb"
    initialize_catalog(db_path)
    with duckdb.connect(str(db_path)) as connection:
        connection.execute(
            f"INSERT INTO {CATALOG_SCHEMA_MIGRATIONS_TABLE} VALUES (?, ?)",
            [CATALOG_SCHEMA_VERSION + 1, datetime.now(UTC)],
        )

    with pytest.raises(CatalogMigrationError):
        initialize_catalog(db_path)
