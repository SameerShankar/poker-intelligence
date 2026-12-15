"""Synthetic-only tests for the public explicit stale-run recovery API."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from poker_intelligence.error_types import IngestionErrorType
from poker_intelligence.ingestion.orchestration import recover_stale_runs
from poker_intelligence.storage.duckdb_catalog import (
    CatalogError,
    get_ingestion_run,
    initialize_catalog,
    insert_started_run,
    mark_run_failed,
    mark_run_succeeded,
)
from poker_intelligence.storage.ingestion_lock import ingestion_lock
from poker_intelligence.storage.paths import StoragePaths
from poker_intelligence.versioning import build_idempotency_identity

_CUTOFF = datetime(2026, 1, 1, 11, 0, tzinfo=UTC)
_DATASET_PATH = "processed/cash_game/runs/run_id=1/cash_game_results.parquet"


def _paths(tmp_path: Path) -> StoragePaths:
    return StoragePaths(data_dir=tmp_path / "data")


def _plant_started(paths: StoragePaths, *, started_at_utc: datetime, seed: str = "one") -> UUID:
    run_id = uuid4()
    insert_started_run(
        paths.catalog_db_path,
        run_id=run_id,
        identity=build_idempotency_identity(hashlib.sha256(seed.encode()).hexdigest()),
        started_at_utc=started_at_utc,
    )
    return run_id


def _initialized(tmp_path: Path) -> StoragePaths:
    paths = _paths(tmp_path)
    paths.ensure_directories()
    initialize_catalog(paths.catalog_db_path)
    return paths


def test_explicit_recovery_marks_only_runs_before_cutoff(tmp_path: Path) -> None:
    paths = _initialized(tmp_path)
    old_id = _plant_started(paths, started_at_utc=_CUTOFF - timedelta(hours=1), seed="old")
    boundary_id = _plant_started(paths, started_at_utc=_CUTOFF, seed="boundary")
    newer_id = _plant_started(paths, started_at_utc=_CUTOFF + timedelta(hours=1), seed="new")
    succeeded_id = _plant_started(paths, started_at_utc=_CUTOFF - timedelta(hours=2), seed="ok")
    mark_run_succeeded(
        paths.catalog_db_path,
        run_id=succeeded_id,
        completed_at_utc=_CUTOFF - timedelta(hours=1),
        record_count=1,
        player_count=1,
        session_count=1,
        dataset_path=_DATASET_PATH,
    )
    failed_id = _plant_started(paths, started_at_utc=_CUTOFF - timedelta(hours=2), seed="bad")
    mark_run_failed(
        paths.catalog_db_path,
        run_id=failed_id,
        completed_at_utc=_CUTOFF - timedelta(hours=1),
        error_type=IngestionErrorType.NORMALIZATION_ERROR,
    )

    recovered = recover_stale_runs(cutoff=_CUTOFF, storage_paths=paths)

    assert recovered == [old_id]
    old = get_ingestion_run(paths.catalog_db_path, old_id)
    assert old is not None
    assert old.status == "failed"
    assert old.error_type == "interrupted_run"
    assert old.completed_at_utc is not None
    assert old.completed_at_utc >= old.started_at_utc
    assert old.dataset_path is None
    assert (old.record_count, old.player_count, old.session_count) == (None, None, None)

    for run_id, expected_status in (
        (boundary_id, "started"),
        (newer_id, "started"),
        (succeeded_id, "succeeded"),
        (failed_id, "failed"),
    ):
        run = get_ingestion_run(paths.catalog_db_path, run_id)
        assert run is not None and run.status == expected_status


def test_recovery_is_idempotent_and_returns_sorted_ids(tmp_path: Path) -> None:
    paths = _initialized(tmp_path)
    ids = [
        _plant_started(paths, started_at_utc=_CUTOFF - timedelta(hours=hours), seed=str(hours))
        for hours in (3, 1, 2)
    ]

    recovered = recover_stale_runs(cutoff=_CUTOFF, storage_paths=paths)

    assert recovered == sorted(ids)
    assert recover_stale_runs(cutoff=_CUTOFF, storage_paths=paths) == []


def test_recovery_on_fresh_paths_returns_empty_and_initializes(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    assert recover_stale_runs(cutoff=_CUTOFF, storage_paths=paths) == []
    assert paths.catalog_db_path.is_file()


@pytest.mark.parametrize(
    "cutoff",
    [
        datetime(2026, 1, 1, 11, 0),
        datetime(2026, 1, 1, 11, 0, tzinfo=timezone(timedelta(hours=5))),
    ],
)
def test_non_utc_cutoff_is_rejected_without_changes(tmp_path: Path, cutoff: datetime) -> None:
    paths = _initialized(tmp_path)
    run_id = _plant_started(paths, started_at_utc=_CUTOFF - timedelta(hours=1))

    with pytest.raises(CatalogError, match="UTC"):
        recover_stale_runs(cutoff=cutoff, storage_paths=paths)

    run = get_ingestion_run(paths.catalog_db_path, run_id)
    assert run is not None and run.status == "started"


def test_recovery_lock_timeout_raises_without_modifying_runs(tmp_path: Path) -> None:
    paths = _initialized(tmp_path)
    run_id = _plant_started(paths, started_at_utc=_CUTOFF - timedelta(hours=1))

    with (
        ingestion_lock(paths, timeout_seconds=5.0),
        pytest.raises(CatalogError, match="could not be acquired"),
    ):
        recover_stale_runs(cutoff=_CUTOFF, storage_paths=paths, lock_timeout_seconds=0.2)

    run = get_ingestion_run(paths.catalog_db_path, run_id)
    assert run is not None
    assert run.status == "started"
    assert run.completed_at_utc is None
    assert run.error_type is None


def test_recovery_with_future_cutoff_fails_closed_on_ordering(tmp_path: Path) -> None:
    paths = _initialized(tmp_path)
    future_started = datetime.now(UTC) + timedelta(hours=1)
    run_id = _plant_started(paths, started_at_utc=future_started, seed="future")

    with pytest.raises(CatalogError, match="must not precede"):
        recover_stale_runs(
            cutoff=datetime.now(UTC) + timedelta(hours=2),
            storage_paths=paths,
        )

    run = get_ingestion_run(paths.catalog_db_path, run_id)
    assert run is not None
    assert run.status == "started"
    assert run.completed_at_utc is None


def test_recovery_catalog_failure_raises_privacy_safe_error(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.ensure_directories()
    # A directory at the DB path causes a DuckDB open failure inside recovery.
    paths.catalog_db_path.mkdir()
    sentinel = str(paths.catalog_db_path)

    with pytest.raises(CatalogError, match="stale-run recovery could not be completed") as exc_info:
        recover_stale_runs(cutoff=_CUTOFF, storage_paths=paths)

    assert str(exc_info.value) == "stale-run recovery could not be completed"
    assert sentinel not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
