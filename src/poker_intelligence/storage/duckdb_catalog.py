"""DuckDB catalog for ingestion metadata.

The catalog stores metadata about ingestion attempts. It is intentionally not a
second source of truth for canonical cash-game facts; canonical facts live in
Parquet datasets.

Catalog schema changes are applied through explicit, additive migrations. DuckDB
2.0.1 does not roll back DDL inside a transaction, so every migration step must
be idempotent and safe to resume after a partial failure. Existing ingestion
history is never dropped or recreated.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING
from uuid import UUID

import duckdb

from poker_intelligence.error_types import CONTROLLED_ERROR_TYPES, IngestionErrorType
from poker_intelligence.versioning import CATALOG_SCHEMA_VERSION, IdempotencyIdentity

if TYPE_CHECKING:
    from poker_intelligence.storage.paths import StoragePaths

INGESTION_RUNS_TABLE = "ingestion_runs"
CATALOG_SCHEMA_MIGRATIONS_TABLE = "catalog_schema_migrations"
INGESTION_RUN_STATUSES: tuple[str, ...] = ("started", "succeeded", "failed")

_PHASE_3A_COLUMNS: tuple[tuple[str, str, bool], ...] = (
    ("run_id", "UUID", True),
    ("pipeline_name", "VARCHAR", True),
    ("pipeline_version", "VARCHAR", True),
    ("schema_version", "VARCHAR", True),
    ("source_sha256", "VARCHAR", True),
    ("started_at_utc", "TIMESTAMP WITH TIME ZONE", True),
    ("completed_at_utc", "TIMESTAMP WITH TIME ZONE", False),
    ("status", "VARCHAR", True),
    ("record_count", "INTEGER", False),
    ("player_count", "INTEGER", False),
    ("session_count", "INTEGER", False),
    ("dataset_path", "VARCHAR", False),
    ("error_type", "VARCHAR", False),
)

_MIGRATION_TABLE_COLUMNS: tuple[tuple[str, str, bool], ...] = (
    ("version", "INTEGER", True),
    ("applied_at_utc", "TIMESTAMP WITH TIME ZONE", True),
)

_PHASE_3A_CHECK_EXPRESSIONS: tuple[str, ...] = (
    "status IN ('started', 'succeeded', 'failed')",
    "record_count IS NULL OR record_count >= 0",
    "player_count IS NULL OR player_count >= 0",
    "session_count IS NULL OR session_count >= 0",
    "completed_at_utc IS NULL OR completed_at_utc >= started_at_utc",
)

_LOOKUP_INDEX = "idx_ingestion_runs_lookup_v2"
_IDEMPOTENCY_INDEX = "idx_ingestion_runs_idempotency_v2"

# ``duckdb_indexes().expressions`` is a rendered string, not a structured
# column array. DuckDB 2.0.1 therefore requires a small parser for the known
# migration definitions. The parser handles ordinary quoting but is not a
# general SQL parser.
_IDENTIFIER_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")

_EXPECTED_INDEXES: tuple[tuple[str, tuple[str, ...], bool], ...] = (
    (
        _LOOKUP_INDEX,
        (
            "pipeline_name",
            "source_sha256",
            "pipeline_version",
            "status",
            "started_at_utc",
        ),
        False,
    ),
    (
        _IDEMPOTENCY_INDEX,
        (
            "pipeline_name",
            "schema_version",
            "source_sha256",
            "pipeline_version",
            "status",
            "completed_at_utc",
            "started_at_utc",
            "run_id",
        ),
        False,
    ),
)


class CatalogError(RuntimeError):
    """Raised when a catalog operation cannot be completed safely."""


class CatalogMigrationError(CatalogError):
    """Raised when the catalog schema cannot be migrated safely."""


@dataclass(frozen=True, slots=True)
class CatalogMigration:
    """One explicit, additive catalog migration."""

    version: int
    description: str
    apply: Callable[[duckdb.DuckDBPyConnection], None]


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
    """Create or migrate catalog structures.

    Existing Phase 3A catalogs are upgraded only after their actual table
    structure has been verified. The operation is additive and idempotent: it
    creates metadata structures and indexes but never reads source workbooks,
    writes Parquet datasets, records ingestion runs, or recovers stale runs.

    DuckDB 2.0.1 does not roll back DDL inside a transaction. Migrations are
    therefore written as idempotent statements and are safe to resume after a
    partial failure.
    """

    with connect_catalog(db_path) as connection:
        _run_catalog_migrations(connection)


def _run_catalog_migrations(connection: duckdb.DuckDBPyConnection) -> None:
    ingestion_table_exists = _table_exists(connection, INGESTION_RUNS_TABLE)

    # Always verify an existing table before trusting any recorded migration.
    # A recorded version does not prove that the table was not later damaged.
    if ingestion_table_exists:
        _verify_phase_3a_baseline(connection)

    _ensure_migration_table(connection)
    current_version = _current_catalog_version(connection)

    if not ingestion_table_exists and current_version >= 1:
        raise CatalogMigrationError(
            "catalog migration state is inconsistent: ingestion_runs is missing"
        )

    if ingestion_table_exists and current_version == 0:
        _record_migration(connection, 1)
        current_version = 1

    for migration in _MIGRATIONS:
        if migration.version <= current_version:
            continue
        try:
            migration.apply(connection)
            _verify_migration_result(connection, migration)
        except CatalogMigrationError:
            raise
        except Exception:
            raise CatalogMigrationError(f"catalog migration {migration.version} failed") from None
        _record_migration(connection, migration.version)
        current_version = migration.version

    _verify_catalog_schema(connection)
    if _current_catalog_version(connection) != CATALOG_SCHEMA_VERSION:
        raise CatalogMigrationError("catalog migration did not reach the expected version")


def _verify_migration_result(
    connection: duckdb.DuckDBPyConnection, migration: CatalogMigration
) -> None:
    """Verify a migration's result before recording its version.

    Recording first and verifying later would leave a catalog that claims a
    schema version it does not actually have. Verifying first keeps a failed
    migration resumable at the previous recorded version.
    """

    _verify_phase_3a_baseline(connection)
    if migration.version == 1:
        _verify_index_definitions(connection, index_names=(_LOOKUP_INDEX,))
    else:
        _verify_index_definitions(connection)


def _table_exists(connection: duckdb.DuckDBPyConnection, table: str) -> bool:
    row = connection.execute(
        """
        SELECT COUNT(*)
        FROM information_schema.tables
        WHERE table_schema = 'main' AND table_name = ?
        """,
        [table],
    ).fetchone()
    return bool(row and row[0])


def _table_columns(
    connection: duckdb.DuckDBPyConnection, table: str
) -> list[tuple[str, str, bool]]:
    rows = connection.execute(f"PRAGMA table_info('main.{table}')").fetchall()
    return [(str(row[1]), str(row[2]).upper(), bool(row[3])) for row in rows]


def _verify_migration_table(connection: duckdb.DuckDBPyConnection) -> None:
    if _table_columns(connection, CATALOG_SCHEMA_MIGRATIONS_TABLE) != list(
        _MIGRATION_TABLE_COLUMNS
    ):
        raise CatalogMigrationError("catalog migration metadata table has an unexpected schema")


def _ensure_migration_table(connection: duckdb.DuckDBPyConnection) -> None:
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {CATALOG_SCHEMA_MIGRATIONS_TABLE} (
            version INTEGER PRIMARY KEY,
            applied_at_utc TIMESTAMPTZ NOT NULL
        )
        """
    )
    _verify_migration_table(connection)


def _migration_versions(connection: duckdb.DuckDBPyConnection) -> list[int]:
    rows = connection.execute(
        f"SELECT version FROM {CATALOG_SCHEMA_MIGRATIONS_TABLE} ORDER BY version"
    ).fetchall()
    return [int(row[0]) for row in rows]


def _current_catalog_version(connection: duckdb.DuckDBPyConnection) -> int:
    versions = _migration_versions(connection)
    if versions != list(range(1, len(versions) + 1)):
        raise CatalogMigrationError("catalog migration history is not contiguous")
    if versions and versions[-1] > CATALOG_SCHEMA_VERSION:
        raise CatalogMigrationError(
            "catalog schema version is newer than this application supports"
        )
    return versions[-1] if versions else 0


def _record_migration(connection: duckdb.DuckDBPyConnection, version: int) -> None:
    try:
        connection.execute(
            f"""
            INSERT INTO {CATALOG_SCHEMA_MIGRATIONS_TABLE} (version, applied_at_utc)
            VALUES (?, ?)
            ON CONFLICT DO NOTHING
            """,
            [version, datetime.now(UTC)],
        )
    except Exception:
        raise CatalogMigrationError(f"failed to record catalog migration {version}") from None


def _normalize_expression(text: str) -> str:
    """Normalize a known DuckDB CHECK expression for comparison.

    Outside single-quoted string literals, case, whitespace, and
    parentheses are insignificant for the expressions this catalog
    creates, so they are normalized away. Inside string literals they
    are significant (``'STARTED'`` and ``'start ed'`` are different
    checks from ``'started'``), so literal contents are preserved
    verbatim, including doubled-quote escapes. This is a focused
    scanner for the known generated expressions, not a general SQL
    parser.
    """

    normalized: list[str] = []
    in_literal = False
    index = 0
    while index < len(text):
        character = text[index]
        if in_literal:
            normalized.append(character)
            if character == "'":
                if index + 1 < len(text) and text[index + 1] == "'":
                    normalized.append("'")
                    index += 1
                else:
                    in_literal = False
        elif character == "'":
            in_literal = True
            normalized.append(character)
        elif not character.isspace() and character not in "()":
            normalized.append(character.lower())
        index += 1
    return "".join(normalized)


def _normalized_check_constraints(connection: duckdb.DuckDBPyConnection) -> set[str]:
    rows = connection.execute(
        """
        SELECT expression, constraint_text
        FROM duckdb_constraints()
        WHERE schema_name = 'main' AND table_name = ? AND constraint_type = 'CHECK'
        """,
        [INGESTION_RUNS_TABLE],
    ).fetchall()
    normalized: set[str] = set()
    for row in rows:
        text = str(row[0] if row[0] is not None else row[1])
        if text[:5].lower() == "check":
            text = text[5:]
        normalized.add(_normalize_expression(text))
    return normalized


def _verify_phase_3a_baseline(connection: duckdb.DuckDBPyConnection) -> None:
    if _table_columns(connection, INGESTION_RUNS_TABLE) != list(_PHASE_3A_COLUMNS):
        raise CatalogMigrationError(
            "existing ingestion_runs table does not match the Phase 3A schema"
        )

    constraints = connection.execute(
        """
        SELECT constraint_type, constraint_column_names
        FROM duckdb_constraints()
        WHERE schema_name = 'main' AND table_name = ?
        """,
        [INGESTION_RUNS_TABLE],
    ).fetchall()
    primary_keys = [
        [str(column) for column in (row[1] or [])]
        for row in constraints
        if str(row[0]).upper() == "PRIMARY KEY"
    ]
    if primary_keys != [["run_id"]]:
        raise CatalogMigrationError(
            "existing ingestion_runs table does not have the expected primary key"
        )

    expected_checks = {
        _normalize_expression(expression) for expression in _PHASE_3A_CHECK_EXPRESSIONS
    }
    if not expected_checks.issubset(_normalized_check_constraints(connection)):
        raise CatalogMigrationError(
            "existing ingestion_runs table does not have the expected constraints"
        )


def _index_definitions(
    connection: duckdb.DuckDBPyConnection,
) -> dict[str, tuple[bool, bool, list[str]]]:
    rows = connection.execute(
        """
        SELECT index_name, is_unique, is_primary, expressions
        FROM duckdb_indexes()
        WHERE schema_name = 'main' AND table_name = ?
        """,
        [INGESTION_RUNS_TABLE],
    ).fetchall()
    return {
        str(row[0]): (
            bool(row[1]),
            bool(row[2]),
            _parse_index_expressions(row[3]),
        )
        for row in rows
    }


def _parse_index_expressions(value: object) -> list[str]:
    """Parse DuckDB's rendered ``expressions`` metadata value.

    DuckDB 2.0.1 does not expose a structured per-index column list. The value
    is a display string such as ``[a, b]`` or ``['((a || b))']``. This parser
    handles ordinary quoted identifiers and commas inside quotes; it is not a
    general SQL parser.
    """

    text = str(value).strip()
    if not (text.startswith("[") and text.endswith("]")):
        return []
    content = text[1:-1]
    if not content.strip():
        return []
    return [_normalize_index_expression(part) for part in _split_index_expressions(content)]


def _split_index_expressions(text: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    quote: str | None = None
    index = 0
    while index < len(text):
        character = text[index]
        if quote is None:
            if character in ("'", '"'):
                quote = character
                current.append(character)
            elif character == ",":
                parts.append("".join(current).strip())
                current = []
            else:
                current.append(character)
        else:
            current.append(character)
            if character == "\\" and quote == "'" and index + 1 < len(text):
                index += 1
                current.append(text[index])
            elif character == quote:
                if index + 1 < len(text) and text[index + 1] == quote:
                    index += 1
                    current.append(text[index])
                else:
                    quote = None
        index += 1
    parts.append("".join(current).strip())
    return [part for part in parts if part]


def _normalize_index_expression(expression: str) -> str:
    text = expression.strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        text = text[1:-1].replace('""', '"')
    elif len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        # A single-quoted entry is an expression index, not a simple column.
        return text
    if _IDENTIFIER_PATTERN.fullmatch(text):
        # DuckDB resolves unquoted identifiers case-insensitively.
        return text.lower()
    return text


def _verify_index_definitions(
    connection: duckdb.DuckDBPyConnection,
    *,
    index_names: tuple[str, ...] | None = None,
) -> None:
    actual = _index_definitions(connection)
    expected_indexes = _EXPECTED_INDEXES
    if index_names is not None:
        expected_indexes = tuple(
            expected for expected in _EXPECTED_INDEXES if expected[0] in index_names
        )
    for index_name, expected_columns, expected_unique in expected_indexes:
        if index_name not in actual:
            raise CatalogMigrationError(f"catalog index {index_name} is missing")
        is_unique, is_primary, columns = actual[index_name]
        if is_primary or is_unique != expected_unique:
            raise CatalogMigrationError(f"catalog index {index_name} has an unexpected definition")
        if columns != list(expected_columns):
            raise CatalogMigrationError(f"catalog index {index_name} has an unexpected definition")


def _verify_catalog_schema(connection: duckdb.DuckDBPyConnection) -> None:
    _verify_migration_table(connection)
    _verify_phase_3a_baseline(connection)
    _verify_index_definitions(connection)


def _migration_1_phase_3a_baseline(connection: duckdb.DuckDBPyConnection) -> None:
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
        CREATE INDEX IF NOT EXISTS {_LOOKUP_INDEX}
        ON {INGESTION_RUNS_TABLE} (
            pipeline_name,
            source_sha256,
            pipeline_version,
            status,
            started_at_utc
        )
        """
    )


def _migration_2_idempotency_index(connection: duckdb.DuckDBPyConnection) -> None:
    connection.execute(
        f"ALTER TABLE {INGESTION_RUNS_TABLE} ADD COLUMN IF NOT EXISTS schema_version VARCHAR"
    )
    connection.execute(
        f"ALTER TABLE {INGESTION_RUNS_TABLE} ADD COLUMN IF NOT EXISTS error_type VARCHAR"
    )
    connection.execute(
        f"""
        CREATE INDEX IF NOT EXISTS {_LOOKUP_INDEX}
        ON {INGESTION_RUNS_TABLE} (
            pipeline_name,
            source_sha256,
            pipeline_version,
            status,
            started_at_utc
        )
        """
    )
    connection.execute(
        f"""
        CREATE INDEX IF NOT EXISTS {_IDEMPOTENCY_INDEX}
        ON {INGESTION_RUNS_TABLE} (
            pipeline_name,
            schema_version,
            source_sha256,
            pipeline_version,
            status,
            completed_at_utc,
            started_at_utc,
            run_id
        )
        """
    )


_MIGRATIONS: tuple[CatalogMigration, ...] = (
    CatalogMigration(
        version=1,
        description="Create the Phase 3A ingestion_runs baseline",
        apply=_migration_1_phase_3a_baseline,
    ),
    CatalogMigration(
        version=2,
        description="Add the complete idempotency lookup index",
        apply=_migration_2_idempotency_index,
    ),
)

if tuple(migration.version for migration in _MIGRATIONS) != tuple(
    range(1, CATALOG_SCHEMA_VERSION + 1)
):
    raise RuntimeError("catalog migrations must be contiguous and match CATALOG_SCHEMA_VERSION")


_RUN_COLUMNS = (
    "run_id, pipeline_name, pipeline_version, schema_version, source_sha256, "
    "started_at_utc, completed_at_utc, status, record_count, player_count, "
    "session_count, dataset_path, error_type"
)
_MAX_RECORD_COUNT = 2_147_483_647


@dataclass(frozen=True, slots=True)
class IngestionRun:
    """One persisted ingestion-run row.

    The row contains no source workbook path, exception message, player
    identifier, or monetary value.
    """

    run_id: UUID
    pipeline_name: str
    pipeline_version: str
    schema_version: str
    source_sha256: str
    started_at_utc: datetime
    completed_at_utc: datetime | None
    status: str
    record_count: int | None
    player_count: int | None
    session_count: int | None
    dataset_path: str | None
    error_type: str | None


@contextmanager
def catalog_transaction(
    connection: duckdb.DuckDBPyConnection,
) -> Iterator[duckdb.DuckDBPyConnection]:
    """Run DML in an explicit transaction.

    Only DML is transactionally safe here: DuckDB 2.0.1 does not roll back DDL,
    which is why catalog migrations are additive and idempotent instead.
    """

    connection.execute("BEGIN TRANSACTION")
    try:
        yield connection
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    else:
        connection.execute("COMMIT")


def insert_started_run(
    db_path: str | Path,
    *,
    run_id: UUID,
    identity: IdempotencyIdentity,
    started_at_utc: datetime,
) -> None:
    """Register a new ingestion attempt in the ``started`` state."""

    validated_run_id = _validate_run_id(run_id)
    validated_identity = _validate_identity(identity)
    started = _validate_utc_datetime(started_at_utc, field="started_at_utc")

    with connect_catalog(db_path) as connection:
        try:
            connection.execute(
                f"""
                INSERT INTO {INGESTION_RUNS_TABLE} (
                    run_id, pipeline_name, pipeline_version, schema_version,
                    source_sha256, started_at_utc, completed_at_utc, status,
                    record_count, player_count, session_count, dataset_path, error_type
                ) VALUES (?, ?, ?, ?, ?, ?, NULL, 'started', NULL, NULL, NULL, NULL, NULL)
                """,
                [
                    validated_run_id,
                    validated_identity.pipeline_name,
                    validated_identity.pipeline_version,
                    validated_identity.schema_version,
                    validated_identity.source_sha256,
                    started,
                ],
            )
        except duckdb.ConstraintException:
            raise CatalogError("ingestion run could not be registered") from None
        except duckdb.Error:
            raise CatalogError("catalog write failed while registering an ingestion run") from None


def mark_run_succeeded(
    db_path: str | Path,
    *,
    run_id: UUID,
    completed_at_utc: datetime,
    record_count: int,
    player_count: int,
    session_count: int,
    dataset_path: str,
) -> None:
    """Transition a ``started`` run to ``succeeded`` after full verification."""

    validated_run_id = _validate_run_id(run_id)
    completed = _validate_utc_datetime(completed_at_utc, field="completed_at_utc")
    validated_record_count = _validate_count(record_count, field="record_count")
    validated_player_count = _validate_count(player_count, field="player_count")
    validated_session_count = _validate_count(session_count, field="session_count")
    validated_dataset_path = _validate_dataset_path(dataset_path)

    with connect_catalog(db_path) as connection:
        run = _get_run_or_raise(connection, validated_run_id)
        if run.status != "started":
            raise CatalogError("only a started ingestion run can be marked succeeded")
        if completed < run.started_at_utc:
            raise CatalogError("completed_at_utc must not precede started_at_utc")
        try:
            connection.execute(
                f"""
                UPDATE {INGESTION_RUNS_TABLE}
                SET status = 'succeeded',
                    completed_at_utc = ?,
                    record_count = ?,
                    player_count = ?,
                    session_count = ?,
                    dataset_path = ?,
                    error_type = NULL
                WHERE run_id = ? AND status = 'started'
                """,
                [
                    completed,
                    validated_record_count,
                    validated_player_count,
                    validated_session_count,
                    validated_dataset_path,
                    validated_run_id,
                ],
            )
        except duckdb.Error:
            raise CatalogError("catalog write failed while completing an ingestion run") from None
        if _get_run_or_raise(connection, validated_run_id).status != "succeeded":
            raise CatalogError("ingestion run could not be marked succeeded")


def mark_run_failed(
    db_path: str | Path,
    *,
    run_id: UUID,
    completed_at_utc: datetime,
    error_type: IngestionErrorType | str,
) -> None:
    """Transition a ``started`` run to ``failed`` with a controlled error type."""

    validated_run_id = _validate_run_id(run_id)
    completed = _validate_utc_datetime(completed_at_utc, field="completed_at_utc")
    validated_error_type = _validate_error_type(error_type)

    with connect_catalog(db_path) as connection:
        run = _get_run_or_raise(connection, validated_run_id)
        if run.status != "started":
            raise CatalogError("only a started ingestion run can be marked failed")
        if completed < run.started_at_utc:
            raise CatalogError("completed_at_utc must not precede started_at_utc")
        try:
            connection.execute(
                f"""
                UPDATE {INGESTION_RUNS_TABLE}
                SET status = 'failed',
                    completed_at_utc = ?,
                    record_count = NULL,
                    player_count = NULL,
                    session_count = NULL,
                    dataset_path = NULL,
                    error_type = ?
                WHERE run_id = ? AND status = 'started'
                """,
                [completed, validated_error_type, validated_run_id],
            )
        except duckdb.Error:
            raise CatalogError("catalog write failed while failing an ingestion run") from None
        if _get_run_or_raise(connection, validated_run_id).status != "failed":
            raise CatalogError("ingestion run could not be marked failed")


def get_ingestion_run(db_path: str | Path, run_id: UUID) -> IngestionRun | None:
    """Return one ingestion run or ``None`` when it does not exist."""

    validated_run_id = _validate_run_id(run_id)
    with connect_catalog(db_path) as connection:
        row = connection.execute(
            f"SELECT {_RUN_COLUMNS} FROM {INGESTION_RUNS_TABLE} WHERE run_id = ?",
            [validated_run_id],
        ).fetchone()
    return None if row is None else _row_to_run(row)


def find_reusable_successful_runs(
    db_path: str | Path, *, identity: IdempotencyIdentity
) -> list[IngestionRun]:
    """Return verified-candidate succeeded runs for an idempotency identity.

    Candidates are ordered newest first. Callers must independently verify the
    snapshot and counts before treating any candidate as reusable.
    """

    validated_identity = _validate_identity(identity)
    with connect_catalog(db_path) as connection:
        rows = connection.execute(
            f"""
            SELECT {_RUN_COLUMNS}
            FROM {INGESTION_RUNS_TABLE}
            WHERE pipeline_name = ?
              AND pipeline_version = ?
              AND schema_version = ?
              AND source_sha256 = ?
              AND status = 'succeeded'
              AND dataset_path IS NOT NULL
              AND record_count IS NOT NULL
              AND player_count IS NOT NULL
              AND session_count IS NOT NULL
            ORDER BY completed_at_utc DESC NULLS LAST, started_at_utc DESC, run_id ASC
            """,
            [
                validated_identity.pipeline_name,
                validated_identity.pipeline_version,
                validated_identity.schema_version,
                validated_identity.source_sha256,
            ],
        ).fetchall()
    return [_row_to_run(row) for row in rows]


def find_reusable_successful_run(
    db_path: str | Path, *, identity: IdempotencyIdentity
) -> IngestionRun | None:
    """Return the newest reusable candidate, if any."""

    candidates = find_reusable_successful_runs(db_path, identity=identity)
    return candidates[0] if candidates else None


def find_successful_run_candidates(db_path: str | Path) -> list[IngestionRun]:
    """Return all succeeded candidates in the latest-snapshot ordering.

    Final verified selection belongs to orchestration: this function only
    retrieves candidates and never asserts that any snapshot is valid.
    """

    with connect_catalog(db_path) as connection:
        rows = connection.execute(
            f"""
            SELECT {_RUN_COLUMNS}
            FROM {INGESTION_RUNS_TABLE}
            WHERE status = 'succeeded'
              AND dataset_path IS NOT NULL
              AND record_count IS NOT NULL
              AND player_count IS NOT NULL
              AND session_count IS NOT NULL
            ORDER BY completed_at_utc DESC NULLS LAST, started_at_utc DESC, run_id ASC
            """
        ).fetchall()
    return [_row_to_run(row) for row in rows]


def find_stale_started_runs(db_path: str | Path, *, cutoff: datetime) -> list[IngestionRun]:
    """Return runs still ``started`` strictly before the caller-supplied cutoff."""

    validated_cutoff = _validate_utc_datetime(cutoff, field="cutoff")
    with connect_catalog(db_path) as connection:
        rows = connection.execute(
            f"""
            SELECT {_RUN_COLUMNS}
            FROM {INGESTION_RUNS_TABLE}
            WHERE status = 'started' AND started_at_utc < ?
            ORDER BY started_at_utc ASC, run_id ASC
            """,
            [validated_cutoff],
        ).fetchall()
    return [_row_to_run(row) for row in rows]


def _recover_stale_started_runs(
    db_path: str | Path,
    *,
    cutoff: datetime,
    completed_at_utc: datetime,
) -> list[UUID]:
    """Mark only stale ``started`` runs as failed and return their IDs.

    This is a private Phase 3B implementation detail. It is intentionally not
    exported from ``poker_intelligence.storage`` and is not part of the package
    public API. The public, lock-protected recovery API belongs to Phase 3C.

    The completion-ordering validation is preserved, and every DuckDB failure
    from connection setup through transaction rollback is converted to a
    privacy-safe ``CatalogError``. Expected filesystem failures are converted
    here as well: ``connect_catalog`` raises ``FileNotFoundError`` (an
    ``OSError`` whose message embeds the catalog parent path) before DuckDB is
    involved when the parent directory is missing. Containing that conversion
    in this private operation leaves ``connect_catalog`` behavior for other
    callers unchanged. The original error text is suppressed because it may
    contain SQL details or paths.
    """

    validated_cutoff = _validate_utc_datetime(cutoff, field="cutoff")
    completed = _validate_utc_datetime(completed_at_utc, field="completed_at_utc")
    interrupted = IngestionErrorType.INTERRUPTED_RUN.value

    try:
        with connect_catalog(db_path) as connection, catalog_transaction(connection):
            latest_started = connection.execute(
                f"""
                SELECT MAX(started_at_utc)
                FROM {INGESTION_RUNS_TABLE}
                WHERE status = 'started' AND started_at_utc < ?
                """,
                [validated_cutoff],
            ).fetchone()
            if (
                latest_started is not None
                and latest_started[0] is not None
                and completed < latest_started[0]
            ):
                raise CatalogError(
                    "completed_at_utc must not precede the start time of any recovered run"
                )
            rows = connection.execute(
                f"""
                UPDATE {INGESTION_RUNS_TABLE}
                SET status = 'failed',
                    completed_at_utc = ?,
                    record_count = NULL,
                    player_count = NULL,
                    session_count = NULL,
                    dataset_path = NULL,
                    error_type = ?
                WHERE status = 'started' AND started_at_utc < ?
                RETURNING run_id
                """,
                [completed, interrupted, validated_cutoff],
            ).fetchall()
    except (duckdb.Error, OSError):
        raise CatalogError("stale-run recovery could not be completed") from None
    recovered = sorted(row[0] for row in rows)
    return [UUID(str(run_id)) for run_id in recovered]


def resolve_catalog_dataset_path(paths: StoragePaths, dataset_path: str) -> Path:
    """Resolve a catalog dataset path safely inside the configured data dir.

    Catalog paths must be relative, use forward slashes, and contain no path
    traversal. The resolved path is checked against the data directory before
    callers access the file.
    """

    validated = _validate_dataset_path(dataset_path)
    data_dir = paths.data_dir.resolve()
    resolved = (data_dir / validated).resolve()
    if not resolved.is_relative_to(data_dir):
        raise CatalogError("catalog dataset path resolves outside the data directory")
    return resolved


def _row_to_run(row: tuple[object, ...]) -> IngestionRun:
    return IngestionRun(
        run_id=UUID(str(row[0])),
        pipeline_name=str(row[1]),
        pipeline_version=str(row[2]),
        schema_version=str(row[3]),
        source_sha256=str(row[4]),
        started_at_utc=row[5],  # type: ignore[arg-type]
        completed_at_utc=row[6],  # type: ignore[arg-type]
        status=str(row[7]),
        record_count=row[8],  # type: ignore[arg-type]
        player_count=row[9],  # type: ignore[arg-type]
        session_count=row[10],  # type: ignore[arg-type]
        dataset_path=row[11],  # type: ignore[arg-type]
        error_type=row[12],  # type: ignore[arg-type]
    )


def _get_run_or_raise(connection: duckdb.DuckDBPyConnection, run_id: UUID) -> IngestionRun:
    row = connection.execute(
        f"SELECT {_RUN_COLUMNS} FROM {INGESTION_RUNS_TABLE} WHERE run_id = ?",
        [run_id],
    ).fetchone()
    if row is None:
        raise CatalogError("ingestion run does not exist")
    return _row_to_run(row)


def _validate_run_id(run_id: UUID) -> UUID:
    if not isinstance(run_id, UUID):
        raise CatalogError("run_id must be a UUID")
    return run_id


def _validate_identity(identity: IdempotencyIdentity) -> IdempotencyIdentity:
    if not isinstance(identity, IdempotencyIdentity):
        raise CatalogError("identity must be an IdempotencyIdentity")
    if not identity.pipeline_name or not identity.pipeline_name.strip():
        raise CatalogError("pipeline_name must not be empty")
    if not identity.pipeline_version or not identity.pipeline_version.strip():
        raise CatalogError("pipeline_version must not be empty")
    if not identity.schema_version or not identity.schema_version.strip():
        raise CatalogError("schema_version must not be empty")
    digest = identity.source_sha256
    if (
        not isinstance(digest, str)
        or len(digest) != 64
        or any(character not in "0123456789abcdef" for character in digest)
    ):
        raise CatalogError("source_sha256 must be a lowercase hexadecimal SHA-256 digest")
    return identity


def _validate_utc_datetime(value: datetime, *, field: str) -> datetime:
    if not isinstance(value, datetime):
        raise CatalogError(f"{field} must be a timezone-aware UTC datetime")
    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise CatalogError(f"{field} must be a timezone-aware UTC datetime")
    return value.astimezone(UTC)


def _validate_count(value: int, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CatalogError(f"{field} must be a non-negative integer")
    if value < 0 or value > _MAX_RECORD_COUNT:
        raise CatalogError(f"{field} must be a non-negative integer")
    return value


def _validate_error_type(error_type: IngestionErrorType | str) -> str:
    value = str(error_type)
    if value not in CONTROLLED_ERROR_TYPES:
        raise CatalogError("error_type must be a controlled ingestion error type")
    return value


def _validate_dataset_path(dataset_path: str) -> str:
    if not isinstance(dataset_path, str) or not dataset_path.strip():
        raise CatalogError("dataset_path must be a non-empty relative path")
    if "\x00" in dataset_path or "\\" in dataset_path:
        raise CatalogError("dataset_path must be a relative POSIX path")

    # Inspect raw components before ``PurePosixPath`` normalizes them away.
    # ``PurePosixPath("./x")`` drops ".", and ``PurePosixPath("a//b")`` drops
    # the empty component, so validating only ``path.parts`` would miss them.
    raw_parts = dataset_path.split("/")
    if any(part in ("", ".", "..") for part in raw_parts):
        raise CatalogError("dataset_path must not contain path traversal")

    path = PurePosixPath(dataset_path)
    if path.is_absolute():
        raise CatalogError("dataset_path must be relative to the data directory")
    if any(":" in part for part in path.parts):
        raise CatalogError("dataset_path must not contain a drive or stream separator")
    return path.as_posix()
