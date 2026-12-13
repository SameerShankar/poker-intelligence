from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import duckdb
import pytest

import poker_intelligence.storage as storage_package
from poker_intelligence.error_types import IngestionErrorType
from poker_intelligence.storage import __all__ as storage_exports
from poker_intelligence.storage import duckdb_catalog
from poker_intelligence.storage.duckdb_catalog import (
    INGESTION_RUNS_TABLE,
    CatalogError,
    _recover_stale_started_runs,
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
from poker_intelligence.storage.paths import StoragePaths
from poker_intelligence.versioning import IdempotencyIdentity, build_idempotency_identity

_STARTED = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
_COMPLETED = _STARTED + timedelta(minutes=5)
_DATASET_PATH = (
    "processed/cash_game/runs/run_id=00000000-0000-0000-0000-000000000001/cash_game_results.parquet"
)


def _catalog(tmp_path: Path) -> Path:
    path = tmp_path / "catalog.duckdb"
    initialize_catalog(path)
    return path


def _identity(seed: str = "one") -> IdempotencyIdentity:
    return build_idempotency_identity(hashlib.sha256(seed.encode()).hexdigest())


def _started_run(
    db_path: Path,
    *,
    identity: IdempotencyIdentity | None = None,
    started_at_utc: datetime = _STARTED,
    run_id: UUID | None = None,
) -> UUID:
    run_id = run_id or uuid4()
    insert_started_run(
        db_path,
        run_id=run_id,
        identity=identity or _identity(),
        started_at_utc=started_at_utc,
    )
    return run_id


def test_started_run_transitions_to_succeeded(tmp_path: Path) -> None:
    db_path = _catalog(tmp_path)
    run_id = _started_run(db_path)

    mark_run_succeeded(
        db_path,
        run_id=run_id,
        completed_at_utc=_COMPLETED,
        record_count=3,
        player_count=2,
        session_count=2,
        dataset_path=_DATASET_PATH,
    )

    run = get_ingestion_run(db_path, run_id)
    assert run is not None
    assert run.status == "succeeded"
    assert run.completed_at_utc == _COMPLETED
    assert (run.record_count, run.player_count, run.session_count) == (3, 2, 2)
    assert run.dataset_path == _DATASET_PATH
    assert run.error_type is None


def test_started_run_transitions_to_failed_with_controlled_error_type(tmp_path: Path) -> None:
    db_path = _catalog(tmp_path)
    run_id = _started_run(db_path)

    mark_run_failed(
        db_path,
        run_id=run_id,
        completed_at_utc=_COMPLETED,
        error_type=IngestionErrorType.NORMALIZATION_ERROR,
    )

    run = get_ingestion_run(db_path, run_id)
    assert run is not None
    assert run.status == "failed"
    assert run.error_type == "normalization_error"
    assert run.completed_at_utc == _COMPLETED
    assert run.dataset_path is None
    assert (run.record_count, run.player_count, run.session_count) == (None, None, None)


def test_succeeded_run_cannot_be_mutated_again(tmp_path: Path) -> None:
    db_path = _catalog(tmp_path)
    run_id = _started_run(db_path)
    mark_run_succeeded(
        db_path,
        run_id=run_id,
        completed_at_utc=_COMPLETED,
        record_count=1,
        player_count=1,
        session_count=1,
        dataset_path=_DATASET_PATH,
    )

    with pytest.raises(CatalogError, match="only a started"):
        mark_run_succeeded(
            db_path,
            run_id=run_id,
            completed_at_utc=_COMPLETED + timedelta(minutes=1),
            record_count=2,
            player_count=1,
            session_count=1,
            dataset_path=_DATASET_PATH,
        )
    with pytest.raises(CatalogError, match="only a started"):
        mark_run_failed(
            db_path,
            run_id=run_id,
            completed_at_utc=_COMPLETED,
            error_type=IngestionErrorType.UNEXPECTED_ERROR,
        )

    run = get_ingestion_run(db_path, run_id)
    assert run is not None
    assert run.status == "succeeded"
    assert run.record_count == 1


def test_failed_run_cannot_be_completed(tmp_path: Path) -> None:
    db_path = _catalog(tmp_path)
    run_id = _started_run(db_path)
    mark_run_failed(
        db_path,
        run_id=run_id,
        completed_at_utc=_COMPLETED,
        error_type=IngestionErrorType.CATALOG_ERROR,
    )

    with pytest.raises(CatalogError, match="only a started"):
        mark_run_succeeded(
            db_path,
            run_id=run_id,
            completed_at_utc=_COMPLETED,
            record_count=1,
            player_count=1,
            session_count=1,
            dataset_path=_DATASET_PATH,
        )


def test_missing_run_is_rejected_and_missing_lookup_returns_none(tmp_path: Path) -> None:
    db_path = _catalog(tmp_path)
    missing = uuid4()

    assert get_ingestion_run(db_path, missing) is None
    with pytest.raises(CatalogError, match="does not exist"):
        mark_run_failed(
            db_path,
            run_id=missing,
            completed_at_utc=_COMPLETED,
            error_type=IngestionErrorType.CATALOG_ERROR,
        )


def test_duplicate_run_id_is_rejected(tmp_path: Path) -> None:
    db_path = _catalog(tmp_path)
    run_id = _started_run(db_path)

    with pytest.raises(CatalogError, match="could not be registered"):
        insert_started_run(
            db_path,
            run_id=run_id,
            identity=_identity("other"),
            started_at_utc=_STARTED,
        )


@pytest.mark.parametrize(
    "counts",
    [
        (-1, 1, 1),
        (1, -1, 1),
        (1, 1, -1),
        (True, 1, 1),
        (1.0, 1, 1),
        (1, "1", 1),
    ],
)
def test_invalid_counts_are_rejected(tmp_path: Path, counts: tuple[object, ...]) -> None:
    db_path = _catalog(tmp_path)
    run_id = _started_run(db_path)
    record_count, player_count, session_count = counts

    with pytest.raises(CatalogError, match="non-negative integer"):
        mark_run_succeeded(
            db_path,
            run_id=run_id,
            completed_at_utc=_COMPLETED,
            record_count=record_count,  # type: ignore[arg-type]
            player_count=player_count,  # type: ignore[arg-type]
            session_count=session_count,  # type: ignore[arg-type]
            dataset_path=_DATASET_PATH,
        )

    run = get_ingestion_run(db_path, run_id)
    assert run is not None
    assert run.status == "started"


@pytest.mark.parametrize(
    "timestamp",
    [
        datetime(2026, 1, 1, 10, 0),
        datetime(2026, 1, 1, 10, 0, tzinfo=timezone(timedelta(hours=5))),
    ],
)
def test_non_utc_timestamps_are_rejected(tmp_path: Path, timestamp: datetime) -> None:
    db_path = _catalog(tmp_path)

    with pytest.raises(CatalogError, match="UTC"):
        _started_run(db_path, started_at_utc=timestamp)


def test_naive_completed_timestamp_is_rejected(tmp_path: Path) -> None:
    db_path = _catalog(tmp_path)
    run_id = _started_run(db_path)

    with pytest.raises(CatalogError, match="UTC"):
        mark_run_succeeded(
            db_path,
            run_id=run_id,
            completed_at_utc=datetime(2026, 1, 1, 10, 1),
            record_count=1,
            player_count=1,
            session_count=1,
            dataset_path=_DATASET_PATH,
        )


def test_completed_time_before_started_time_is_rejected(tmp_path: Path) -> None:
    db_path = _catalog(tmp_path)
    run_id = _started_run(db_path)

    with pytest.raises(CatalogError, match="must not precede"):
        mark_run_succeeded(
            db_path,
            run_id=run_id,
            completed_at_utc=_STARTED - timedelta(seconds=1),
            record_count=1,
            player_count=1,
            session_count=1,
            dataset_path=_DATASET_PATH,
        )


@pytest.mark.parametrize("error_type", ["", "raw traceback", "normalization", "NormalizationError"])
def test_unknown_error_types_are_rejected(tmp_path: Path, error_type: str) -> None:
    db_path = _catalog(tmp_path)
    run_id = _started_run(db_path)

    with pytest.raises(CatalogError, match="controlled"):
        mark_run_failed(
            db_path,
            run_id=run_id,
            completed_at_utc=_COMPLETED,
            error_type=error_type,
        )

    run = get_ingestion_run(db_path, run_id)
    assert run is not None
    assert run.status == "started"
    assert run.error_type is None


def test_invalid_identity_is_rejected(tmp_path: Path) -> None:
    db_path = _catalog(tmp_path)
    invalid = IdempotencyIdentity(
        pipeline_name="cash_game_excel",
        pipeline_version="1",
        schema_version="1",
        source_sha256="z" * 64,
    )

    with pytest.raises(CatalogError, match="SHA-256"):
        _started_run(db_path, identity=invalid)


def test_reusable_candidates_require_the_full_idempotency_identity(tmp_path: Path) -> None:
    db_path = _catalog(tmp_path)
    identity = _identity("same-source")
    older_id = _started_run(db_path, identity=identity, started_at_utc=_STARTED)
    newer_id = _started_run(
        db_path, identity=identity, started_at_utc=_STARTED + timedelta(hours=1)
    )
    for index, run_id in enumerate((older_id, newer_id)):
        mark_run_succeeded(
            db_path,
            run_id=run_id,
            completed_at_utc=_COMPLETED + timedelta(hours=index),
            record_count=1,
            player_count=1,
            session_count=1,
            dataset_path=_DATASET_PATH,
        )
    failed_id = _started_run(db_path, identity=identity, started_at_utc=_STARTED)
    mark_run_failed(
        db_path,
        run_id=failed_id,
        completed_at_utc=_COMPLETED,
        error_type=IngestionErrorType.NORMALIZATION_ERROR,
    )
    _started_run(db_path, identity=identity, started_at_utc=_STARTED)

    reusable = find_reusable_successful_runs(db_path, identity=identity)

    assert [run.run_id for run in reusable] == [newer_id, older_id]
    assert find_reusable_successful_run(db_path, identity=identity) is not None
    assert find_reusable_successful_run(db_path, identity=identity).run_id == newer_id  # type: ignore[union-attr]

    other_identity = IdempotencyIdentity(
        pipeline_name=identity.pipeline_name,
        pipeline_version=identity.pipeline_version,
        schema_version="2",
        source_sha256=identity.source_sha256,
    )
    assert find_reusable_successful_runs(db_path, identity=other_identity) == []


def test_successful_candidates_use_required_latest_ordering(tmp_path: Path) -> None:
    db_path = _catalog(tmp_path)
    with duckdb.connect(str(db_path)) as connection:
        connection.executemany(
            f"""
            INSERT INTO {INGESTION_RUNS_TABLE} (
                run_id, pipeline_name, pipeline_version, schema_version,
                source_sha256, started_at_utc, completed_at_utc, status,
                record_count, player_count, session_count, dataset_path, error_type
            ) VALUES (?, 'cash_game_excel', '1', '1', ?, ?, ?, 'succeeded', 1, 1, 1, ?, NULL)
            """,
            [
                (uuid4(), "a" * 64, _STARTED, None, _DATASET_PATH),
                (uuid4(), "b" * 64, _STARTED, _COMPLETED, _DATASET_PATH),
                (uuid4(), "c" * 64, _STARTED, _COMPLETED + timedelta(hours=1), _DATASET_PATH),
            ],
        )

    candidates = find_successful_run_candidates(db_path)

    assert [run.source_sha256 for run in candidates] == ["c" * 64, "b" * 64, "a" * 64]


def test_stale_started_runs_respect_cutoff_and_recovery_is_idempotent(tmp_path: Path) -> None:
    db_path = _catalog(tmp_path)
    cutoff = datetime(2026, 1, 1, 11, 0, tzinfo=UTC)
    old_id = _started_run(db_path, started_at_utc=cutoff - timedelta(hours=1))
    boundary_id = _started_run(db_path, started_at_utc=cutoff)
    new_id = _started_run(db_path, started_at_utc=cutoff + timedelta(hours=1))
    succeeded_id = _started_run(db_path, started_at_utc=cutoff - timedelta(hours=2))
    mark_run_succeeded(
        db_path,
        run_id=succeeded_id,
        completed_at_utc=cutoff - timedelta(hours=1),
        record_count=1,
        player_count=1,
        session_count=1,
        dataset_path=_DATASET_PATH,
    )
    failed_id = _started_run(db_path, started_at_utc=cutoff - timedelta(hours=2))
    mark_run_failed(
        db_path,
        run_id=failed_id,
        completed_at_utc=cutoff - timedelta(hours=1),
        error_type=IngestionErrorType.NORMALIZATION_ERROR,
    )

    assert [run.run_id for run in find_stale_started_runs(db_path, cutoff=cutoff)] == [old_id]

    recovered = _recover_stale_started_runs(
        db_path,
        cutoff=cutoff,
        completed_at_utc=cutoff + timedelta(hours=3),
    )
    assert recovered == [old_id]

    old = get_ingestion_run(db_path, old_id)
    assert old is not None
    assert old.status == "failed"
    assert old.error_type == "interrupted_run"
    assert old.completed_at_utc == cutoff + timedelta(hours=3)
    assert old.dataset_path is None

    boundary = get_ingestion_run(db_path, boundary_id)
    newest = get_ingestion_run(db_path, new_id)
    assert boundary is not None and boundary.status == "started"
    assert newest is not None and newest.status == "started"

    succeeded = get_ingestion_run(db_path, succeeded_id)
    assert succeeded is not None
    assert succeeded.status == "succeeded"
    assert succeeded.error_type is None

    failed = get_ingestion_run(db_path, failed_id)
    assert failed is not None
    assert failed.error_type == "normalization_error"

    assert (
        _recover_stale_started_runs(
            db_path,
            cutoff=cutoff,
            completed_at_utc=cutoff + timedelta(hours=4),
        )
        == []
    )


def test_naive_recovery_cutoff_is_rejected_without_changes(tmp_path: Path) -> None:
    db_path = _catalog(tmp_path)
    run_id = _started_run(db_path)

    with pytest.raises(CatalogError, match="UTC"):
        _recover_stale_started_runs(
            db_path,
            cutoff=datetime(2026, 1, 1, 11, 0),
            completed_at_utc=_COMPLETED,
        )

    run = get_ingestion_run(db_path, run_id)
    assert run is not None
    assert run.status == "started"


def test_recovery_completion_before_selected_run_start_is_rejected(tmp_path: Path) -> None:
    db_path = _catalog(tmp_path)
    cutoff = datetime(2026, 1, 1, 11, 0, tzinfo=UTC)
    earlier_id = _started_run(db_path, started_at_utc=cutoff - timedelta(hours=2))
    later_id = _started_run(db_path, started_at_utc=cutoff - timedelta(minutes=30))

    with pytest.raises(CatalogError, match="must not precede"):
        _recover_stale_started_runs(
            db_path,
            cutoff=cutoff,
            completed_at_utc=cutoff - timedelta(hours=1),
        )

    for run_id in (earlier_id, later_id):
        run = get_ingestion_run(db_path, run_id)
        assert run is not None
        assert run.status == "started"
        assert run.completed_at_utc is None


_RECOVERY_FAILURE_SECRET = "synthetic DuckDB failure at /private/path/catalog.duckdb (SQL details)"


class _FailingResult:
    """Proxy result that delegates row fetching to the real result."""

    def __init__(self, result: duckdb.DuckDBPyConnection) -> None:
        self._result = result

    def fetchone(self) -> tuple[object, ...] | None:
        row = self._result.fetchone()
        return None if row is None else tuple(row)

    def fetchall(self) -> list[tuple[object, ...]]:
        return [tuple(row) for row in self._result.fetchall()]


class _FailingConnection:
    """Proxy connection raising a synthetic DuckDB error on a chosen statement.

    A genuine DuckDB BEGIN/COMMIT/ROLLBACK failure cannot be triggered
    reliably without corrupting connection internals, so transaction-stage
    failures are simulated at the ``execute`` boundary instead. The proxy
    otherwise delegates to a real connection, so statements that are not
    intercepted (including ROLLBACK and close) still execute against the
    real catalog and the state assertions remain meaningful.
    """

    def __init__(self, connection: duckdb.DuckDBPyConnection, *, fail_on: str) -> None:
        self._connection = connection
        self._fail_on = fail_on

    def __enter__(self) -> _FailingConnection:
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        self._connection.close()

    def execute(self, sql: str, parameters: list[object] | None = None) -> _FailingResult:
        if self._fail_on in sql:
            raise duckdb.Error(_RECOVERY_FAILURE_SECRET)
        if parameters is None:
            result = self._connection.execute(sql)
        else:
            result = self._connection.execute(sql, parameters)
        return _FailingResult(result)


def _failing_connect_catalog(fail_on: str) -> Callable[[str | Path], _FailingConnection]:
    def connect(db_path: str | Path) -> _FailingConnection:
        return _FailingConnection(duckdb.connect(str(db_path)), fail_on=fail_on)

    return connect


def test_recovery_missing_catalog_parent_is_converted_to_catalog_error(tmp_path: Path) -> None:
    db_path = tmp_path / "missing" / "catalog.duckdb"

    with pytest.raises(CatalogError) as exc_info:
        _recover_stale_started_runs(
            db_path,
            cutoff=datetime(2026, 1, 1, 11, 0, tzinfo=UTC),
            completed_at_utc=_COMPLETED,
        )

    assert str(exc_info.value) == "stale-run recovery could not be completed"
    assert str(db_path.parent) not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__suppress_context__


@pytest.mark.parametrize(
    "fail_on",
    ["BEGIN TRANSACTION", "MAX(started_at_utc)", "UPDATE", "COMMIT"],
)
def test_recovery_duckdb_failure_is_contained_and_state_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_on: str
) -> None:
    db_path = _catalog(tmp_path)
    cutoff = datetime(2026, 1, 1, 11, 0, tzinfo=UTC)
    run_id = _started_run(db_path, started_at_utc=cutoff - timedelta(hours=1))
    monkeypatch.setattr(duckdb_catalog, "connect_catalog", _failing_connect_catalog(fail_on))

    with pytest.raises(CatalogError) as exc_info:
        _recover_stale_started_runs(
            db_path,
            cutoff=cutoff,
            completed_at_utc=cutoff + timedelta(hours=3),
        )

    assert str(exc_info.value) == "stale-run recovery could not be completed"
    assert _RECOVERY_FAILURE_SECRET not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__suppress_context__

    run = get_ingestion_run(db_path, run_id)
    assert run is not None
    assert run.status == "started"
    assert run.completed_at_utc is None
    assert run.error_type is None


def test_recovery_rollback_duckdb_failure_is_contained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The completion-ordering CatalogError raised in the transaction body
    # triggers ROLLBACK; the simulated DuckDB rollback failure replaces it
    # and must still surface only as the generic privacy-safe CatalogError.
    db_path = _catalog(tmp_path)
    cutoff = datetime(2026, 1, 1, 11, 0, tzinfo=UTC)
    earlier_id = _started_run(db_path, started_at_utc=cutoff - timedelta(hours=2))
    later_id = _started_run(db_path, started_at_utc=cutoff - timedelta(minutes=30))
    monkeypatch.setattr(duckdb_catalog, "connect_catalog", _failing_connect_catalog("ROLLBACK"))

    with pytest.raises(CatalogError) as exc_info:
        _recover_stale_started_runs(
            db_path,
            cutoff=cutoff,
            completed_at_utc=cutoff - timedelta(hours=1),
        )

    assert str(exc_info.value) == "stale-run recovery could not be completed"
    assert _RECOVERY_FAILURE_SECRET not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__suppress_context__

    for run_id in (earlier_id, later_id):
        run = get_ingestion_run(db_path, run_id)
        assert run is not None
        assert run.status == "started"
        assert run.completed_at_utc is None


def test_recovery_transition_is_not_exported_from_storage_package() -> None:
    assert "find_stale_started_runs" in storage_exports
    assert "recover_stale_started_runs" not in storage_exports
    assert "_recover_stale_started_runs" not in storage_exports
    assert not hasattr(storage_package, "recover_stale_started_runs")
    assert not hasattr(storage_package, "_recover_stale_started_runs")


@pytest.mark.parametrize(
    "dataset_path",
    [
        "/absolute/path.parquet",
        "../outside.parquet",
        "processed/../../outside.parquet",
        "./x.parquet",
        "processed/./x.parquet",
        "processed//x.parquet",
        "processed/x.parquet/",
        "processed\\cash_game.parquet",
        "C:/outside.parquet",
        "",
        "   ",
    ],
)
def test_unsafe_catalog_dataset_paths_are_rejected(tmp_path: Path, dataset_path: str) -> None:
    paths = StoragePaths(data_dir=tmp_path / "data")

    with pytest.raises(CatalogError):
        resolve_catalog_dataset_path(paths, dataset_path)


def test_catalog_dataset_path_resolves_inside_data_directory(tmp_path: Path) -> None:
    paths = StoragePaths(data_dir=tmp_path / "data")

    resolved = resolve_catalog_dataset_path(paths, _DATASET_PATH)

    assert resolved == (paths.data_dir / _DATASET_PATH).resolve()
    assert resolved.is_relative_to(paths.data_dir.resolve())


def test_catalog_dataset_path_symlink_escape_is_rejected(tmp_path: Path) -> None:
    paths = StoragePaths(data_dir=tmp_path / "data")
    outside = tmp_path / "outside"
    outside.mkdir()
    paths.data_dir.mkdir()
    (paths.data_dir / "link").symlink_to(outside, target_is_directory=True)

    with pytest.raises(CatalogError, match="outside the data directory"):
        resolve_catalog_dataset_path(paths, "link/snapshot.parquet")
