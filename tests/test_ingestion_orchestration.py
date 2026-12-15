"""Synthetic-only end-to-end tests for Phase 3C ingestion orchestration.

Every workbook is created in a pytest temporary directory. No private or
real player/session data is required.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import duckdb
import pytest
from openpyxl import Workbook

from poker_intelligence.error_types import IngestionErrorType
from poker_intelligence.ingestion import orchestration
from poker_intelligence.ingestion.orchestration import (
    IngestionResult,
    find_latest_valid_snapshot,
    ingest_workbook,
    reprocess_workbook,
)
from poker_intelligence.models import CashGamePlayerResult
from poker_intelligence.storage.duckdb_catalog import (
    CatalogError,
    get_ingestion_run,
    initialize_catalog,
    insert_started_run,
)
from poker_intelligence.storage.ingestion_lock import ingestion_lock
from poker_intelligence.storage.parquet_store import (
    ParquetStorageError,
    write_cash_game_results_parquet,
)
from poker_intelligence.storage.paths import StoragePaths
from poker_intelligence.storage.snapshot_verification import SnapshotVerificationError
from poker_intelligence.versioning import build_idempotency_identity

_SECRET = "SYNTHETIC-PRIVATE-SENTINEL"


def _paths(tmp_path: Path) -> StoragePaths:
    return StoragePaths(data_dir=tmp_path / "data")


def _write_workbook(path: Path, worksheets: dict[str, list[list[object]]]) -> Path:
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, rows in worksheets.items():
        worksheet = workbook.create_sheet(title=title)
        for row in rows:
            worksheet.append(row)
    workbook.save(path)
    workbook.close()
    return path


def _write_single_sheet_workbook(path: Path, rows: list[list[object]]) -> Path:
    return _write_workbook(path, {"Sessions": rows})


def _valid_rows() -> list[list[object]]:
    return [
        ["Player", "2025-06-20", "2025-06-21"],
        ["Player One", 125.5, -40],
        ["Player Two", 10, -2.5],
    ]


def _valid_workbook(tmp_path: Path, name: str = "synthetic.xlsx") -> Path:
    return _write_single_sheet_workbook(tmp_path / name, _valid_rows())


def _catalog_run_count(paths: StoragePaths) -> int:
    with duckdb.connect(str(paths.catalog_db_path)) as connection:
        row = connection.execute("SELECT COUNT(*) FROM ingestion_runs").fetchone()
    assert row is not None
    return int(row[0])


def _update_catalog(paths: StoragePaths, sql: str, parameters: list[object]) -> None:
    with duckdb.connect(str(paths.catalog_db_path)) as connection:
        connection.execute(sql, parameters)


def test_ingest_workbook_uses_poker_data_dir_env_and_keeps_source_path_independent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "env-data"
    monkeypatch.setenv("POKER_DATA_DIR", str(data_dir))
    monkeypatch.delenv("POKER_INTELLIGENCE_DATA_DIR", raising=False)

    source_dir = tmp_path / "inputs"
    source_dir.mkdir()
    source = _write_single_sheet_workbook(source_dir / "synthetic.xlsx", _valid_rows())

    result = ingest_workbook(source)

    assert result.status == "succeeded"
    assert result.run_id is not None
    assert result.reused is False

    expected_paths = StoragePaths(data_dir=data_dir)
    run = get_ingestion_run(expected_paths.catalog_db_path, result.run_id)
    assert run is not None
    assert run.status == "succeeded"
    assert run.dataset_path is not None
    assert (expected_paths.data_dir / run.dataset_path).is_file()
    assert expected_paths.warehouse_dir.is_dir()
    assert expected_paths.cash_game_runs_dir.is_dir()

    # Source path is independent from storage directory.
    assert source.parent == source_dir
    assert not (source_dir / "local").exists()
    assert not (source_dir / "processed").exists()
    # The env-configured base was used; the cwd/project-root default under tmp_path was not.
    assert not (tmp_path / "data").exists()


def test_first_ingestion_succeeds_and_persists_run_and_snapshot(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    source = _valid_workbook(tmp_path)

    result = ingest_workbook(source, storage_paths=paths)

    assert result.status == "succeeded"
    assert result.run_id is not None
    assert result.reused is False
    assert result.error_type is None
    assert (result.record_count, result.player_count, result.session_count) == (4, 2, 2)

    run = get_ingestion_run(paths.catalog_db_path, result.run_id)
    assert run is not None
    assert run.status == "succeeded"
    assert (run.record_count, run.player_count, run.session_count) == (4, 2, 2)
    assert run.error_type is None
    assert run.dataset_path is not None
    assert not Path(run.dataset_path).is_absolute()
    assert (paths.data_dir / run.dataset_path).is_file()


def test_repeat_ingestion_reuses_successful_run(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    source = _valid_workbook(tmp_path)

    first = ingest_workbook(source, storage_paths=paths)
    second = ingest_workbook(source, storage_paths=paths)

    assert second.status == "succeeded"
    assert second.reused is True
    assert second.run_id == first.run_id
    assert (second.record_count, second.player_count, second.session_count) == (4, 2, 2)
    assert _catalog_run_count(paths) == 1
    assert len(list(paths.cash_game_runs_dir.glob("run_id=*/cash_game_results.parquet"))) == 1


def test_reprocess_bypasses_reuse_and_creates_new_run(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    source = _valid_workbook(tmp_path)

    first = ingest_workbook(source, storage_paths=paths)
    second = reprocess_workbook(source, storage_paths=paths)

    assert second.status == "succeeded"
    assert second.reused is False
    assert second.run_id is not None
    assert second.run_id != first.run_id
    assert _catalog_run_count(paths) == 2
    assert first.run_id is not None
    first_run = get_ingestion_run(paths.catalog_db_path, first.run_id)
    assert first_run is not None
    assert first_run.status == "succeeded"


def test_modified_source_between_attempts_creates_new_run(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    source = _valid_workbook(tmp_path)
    first = ingest_workbook(source, storage_paths=paths)
    assert first.status == "succeeded"

    _write_single_sheet_workbook(
        source,
        [
            ["Player", "2025-06-20"],
            ["Player One", 999],
        ],
    )
    second = ingest_workbook(source, storage_paths=paths)

    assert second.status == "succeeded"
    assert second.reused is False
    assert second.run_id != first.run_id
    assert (second.record_count, second.player_count, second.session_count) == (1, 1, 1)

    third = ingest_workbook(source, storage_paths=paths)
    assert third.reused is True
    assert third.run_id == second.run_id


def test_missing_source_returns_read_error_without_catalog_row(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    result = ingest_workbook(tmp_path / "does-not-exist.xlsx", storage_paths=paths)

    assert result.status == "failed"
    assert result.error_type == IngestionErrorType.WORKBOOK_READ_ERROR
    assert result.run_id is None
    assert (result.record_count, result.player_count, result.session_count) == (None, None, None)
    assert _catalog_run_count(paths) == 0


def test_corrupt_bytes_return_read_error_and_mark_run_failed(tmp_path: Path) -> None:
    """Corrupt bytes can be read/hashed but fail workbook parsing.

    Because the source bytes were read successfully, the run is registered
    before parsing and then marked failed with a controlled read error.
    """
    paths = _paths(tmp_path)
    source = tmp_path / "corrupt.xlsx"
    source.write_bytes(b"not a workbook at all")

    result = ingest_workbook(source, storage_paths=paths)

    assert result.status == "failed"
    assert result.error_type == IngestionErrorType.WORKBOOK_READ_ERROR
    assert result.run_id is not None
    run = get_ingestion_run(paths.catalog_db_path, result.run_id)
    assert run is not None
    assert run.status == "failed"
    assert run.error_type == "workbook_read_error"
    assert (run.record_count, run.player_count, run.session_count) == (None, None, None)


def test_structurally_invalid_workbook_is_validation_error(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    source = _write_workbook(
        tmp_path / "two-sheets.xlsx",
        {"One": _valid_rows(), "Two": _valid_rows()},
    )

    result = ingest_workbook(source, storage_paths=paths)

    assert result.status == "failed"
    assert result.error_type == IngestionErrorType.WORKBOOK_VALIDATION_ERROR
    assert result.run_id is not None
    run = get_ingestion_run(paths.catalog_db_path, result.run_id)
    assert run is not None
    assert run.status == "failed"
    assert run.error_type == "workbook_validation_error"
    assert (run.record_count, run.player_count, run.session_count) == (None, None, None)


def test_formula_cell_is_validation_error(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    source = _write_single_sheet_workbook(
        tmp_path / "formula.xlsx",
        [
            ["Player", "2025-06-20"],
            ["Player One", "=1+1"],
        ],
    )

    result = ingest_workbook(source, storage_paths=paths)

    assert result.error_type == IngestionErrorType.WORKBOOK_VALIDATION_ERROR
    assert result.run_id is not None


def test_invalid_cell_value_is_normalization_error(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    source = _write_single_sheet_workbook(
        tmp_path / "bad-cell.xlsx",
        [
            ["Player", "2025-06-20"],
            ["Player One", "not-a-number"],
        ],
    )

    result = ingest_workbook(source, storage_paths=paths)

    assert result.status == "failed"
    assert result.error_type == IngestionErrorType.NORMALIZATION_ERROR
    assert result.run_id is not None
    run = get_ingestion_run(paths.catalog_db_path, result.run_id)
    assert run is not None and run.status == "failed"
    assert run.error_type == "normalization_error"


def test_writer_failure_marks_run_failed_with_snapshot_write_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    source = _valid_workbook(tmp_path)

    def failing_write(records: object, target: object) -> Path:
        raise ParquetStorageError(f"synthetic write failure {_SECRET}")

    monkeypatch.setattr(orchestration, "write_cash_game_results_parquet", failing_write)

    result = ingest_workbook(source, storage_paths=paths)

    assert result.status == "failed"
    assert result.error_type == IngestionErrorType.SNAPSHOT_WRITE_ERROR
    assert result.run_id is not None
    assert _SECRET not in repr(result)
    run = get_ingestion_run(paths.catalog_db_path, result.run_id)
    assert run is not None and run.status == "failed"
    assert run.error_type == "snapshot_write_error"


def test_verifier_failure_marks_run_failed_with_snapshot_validation_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    source = _valid_workbook(tmp_path)

    def failing_verify(target: object) -> object:
        raise SnapshotVerificationError(f"synthetic verify failure {_SECRET}")

    monkeypatch.setattr(orchestration, "verify_cash_game_results_snapshot", failing_verify)

    result = ingest_workbook(source, storage_paths=paths)

    assert result.error_type == IngestionErrorType.SNAPSHOT_VALIDATION_ERROR
    assert result.run_id is not None
    assert _SECRET not in repr(result)
    run = get_ingestion_run(paths.catalog_db_path, result.run_id)
    assert run is not None and run.status == "failed"
    assert run.error_type == "snapshot_validation_error"
    # The written snapshot is left untouched (orphaned), not deleted.
    assert paths.cash_game_run_dataset_path(result.run_id).is_file()


def test_verifier_failure_does_not_mutate_historical_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    source = _valid_workbook(tmp_path)
    first = ingest_workbook(source, storage_paths=paths)
    assert first.run_id is not None
    before = get_ingestion_run(paths.catalog_db_path, first.run_id)
    assert before is not None

    def failing_verify(target: object) -> object:
        raise SnapshotVerificationError("synthetic verify failure")

    monkeypatch.setattr(orchestration, "verify_cash_game_results_snapshot", failing_verify)
    second = reprocess_workbook(source, storage_paths=paths)

    assert second.status == "failed"
    assert second.run_id != first.run_id
    after = get_ingestion_run(paths.catalog_db_path, first.run_id)
    assert after == before
    assert after is not None and after.status == "succeeded"


def test_registration_failure_returns_catalog_error_without_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    source = _valid_workbook(tmp_path)

    def failing_insert(db_path: object, **kwargs: object) -> None:
        raise CatalogError(f"synthetic registration failure {_SECRET}")

    monkeypatch.setattr(orchestration, "insert_started_run", failing_insert)

    result = ingest_workbook(source, storage_paths=paths)

    assert result.status == "failed"
    assert result.error_type == IngestionErrorType.CATALOG_ERROR
    assert result.run_id is None
    assert _SECRET not in repr(result)
    assert _catalog_run_count(paths) == 0


def test_finalization_failure_is_not_success_and_leaves_orphan_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    source = _valid_workbook(tmp_path)

    def failing_mark_succeeded(db_path: object, **kwargs: object) -> None:
        raise CatalogError(f"synthetic finalization failure {_SECRET}")

    monkeypatch.setattr(orchestration, "mark_run_succeeded", failing_mark_succeeded)

    result = ingest_workbook(source, storage_paths=paths)

    assert result.status == "failed"
    assert result.error_type == IngestionErrorType.CATALOG_ERROR
    assert result.run_id is not None
    assert (result.record_count, result.player_count, result.session_count) == (None, None, None)
    run = get_ingestion_run(paths.catalog_db_path, result.run_id)
    assert run is not None and run.status == "failed"
    assert run.error_type == "catalog_error"
    # Orphaned snapshot remains on disk, untouched and unpromoted.
    assert paths.cash_game_run_dataset_path(result.run_id).is_file()


def test_best_effort_failure_marking_failure_preserves_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    source = _write_single_sheet_workbook(
        tmp_path / "bad-cell.xlsx",
        [
            ["Player", "2025-06-20"],
            ["Player One", "not-a-number"],
        ],
    )

    def failing_mark_failed(db_path: object, **kwargs: object) -> None:
        raise CatalogError("synthetic failure-marking failure")

    monkeypatch.setattr(orchestration, "mark_run_failed", failing_mark_failed)

    result = ingest_workbook(source, storage_paths=paths)

    assert result.status == "failed"
    assert result.error_type == IngestionErrorType.NORMALIZATION_ERROR
    assert result.run_id is not None
    run = get_ingestion_run(paths.catalog_db_path, result.run_id)
    assert run is not None
    # Best effort failed, so the run remains started for explicit recovery.
    assert run.status == "started"


def test_ingest_lock_timeout_returns_catalog_error_without_row(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    source = _valid_workbook(tmp_path)

    with ingestion_lock(paths, timeout_seconds=5.0):
        result = ingest_workbook(source, storage_paths=paths, lock_timeout_seconds=0.2)

    assert result.status == "failed"
    assert result.error_type == IngestionErrorType.CATALOG_ERROR
    assert result.run_id is None

    initialize_catalog(paths.catalog_db_path)
    assert _catalog_run_count(paths) == 0


def test_ingestion_never_auto_recovers_stale_runs(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.ensure_directories()
    initialize_catalog(paths.catalog_db_path)
    stale_id = uuid4()
    insert_started_run(
        paths.catalog_db_path,
        run_id=stale_id,
        identity=build_idempotency_identity("a" * 64),
        started_at_utc=datetime.now(UTC) - timedelta(hours=2),
    )
    source = _valid_workbook(tmp_path)

    result = ingest_workbook(source, storage_paths=paths)

    assert result.status == "succeeded"
    stale = get_ingestion_run(paths.catalog_db_path, stale_id)
    assert stale is not None and stale.status == "started"


def test_reuse_skips_missing_snapshot_and_ingests_new_run(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    source = _valid_workbook(tmp_path)
    first = ingest_workbook(source, storage_paths=paths)
    assert first.run_id is not None
    paths.cash_game_run_dataset_path(first.run_id).unlink()

    second = ingest_workbook(source, storage_paths=paths)

    assert second.status == "succeeded"
    assert second.reused is False
    assert second.run_id != first.run_id
    first_run = get_ingestion_run(paths.catalog_db_path, first.run_id)
    assert first_run is not None and first_run.status == "succeeded"


def test_reuse_skips_count_mismatched_snapshot(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    source = _valid_workbook(tmp_path)
    first = ingest_workbook(source, storage_paths=paths)
    assert first.run_id is not None
    snapshot = paths.cash_game_run_dataset_path(first.run_id)
    snapshot.unlink()
    write_cash_game_results_parquet(
        [
            CashGamePlayerResult(
                player="Someone Else",
                session_date=date(2025, 6, 20),
                net_result=Decimal("1.00"),
            )
        ],
        snapshot,
    )

    second = ingest_workbook(source, storage_paths=paths)

    assert second.status == "succeeded"
    assert second.reused is False
    assert second.run_id != first.run_id


def test_failure_result_and_catalog_never_expose_private_values(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    source = _write_single_sheet_workbook(
        tmp_path / f"{_SECRET}.xlsx",
        [
            ["Player", "2025-06-20"],
            [_SECRET, "not-a-number-987654"],
        ],
    )

    result = ingest_workbook(source, storage_paths=paths)

    assert result.status == "failed"
    assert _SECRET not in repr(result)
    assert "987654" not in repr(result)
    assert str(tmp_path) not in repr(result)
    assert result.run_id is not None
    run = get_ingestion_run(paths.catalog_db_path, result.run_id)
    assert run is not None
    assert run.error_type == "normalization_error"
    assert _SECRET not in (run.error_type or "")


def test_ingestion_result_invariants_reject_invalid_combinations() -> None:
    run_id = uuid4()
    with pytest.raises(ValueError):
        IngestionResult(
            status="failed",
            run_id=run_id,
            reused=False,
            error_type=IngestionErrorType.NORMALIZATION_ERROR,
            record_count=3,
            player_count=None,
            session_count=None,
        )
    with pytest.raises(ValueError):
        IngestionResult(
            status="succeeded",
            run_id=run_id,
            reused=False,
            error_type=IngestionErrorType.CATALOG_ERROR,
            record_count=0,
            player_count=0,
            session_count=0,
        )
    with pytest.raises(ValueError):
        IngestionResult(
            status="succeeded",
            run_id=None,
            reused=False,
            error_type=None,
            record_count=0,
            player_count=0,
            session_count=0,
        )
    with pytest.raises(ValueError):
        IngestionResult(
            status="failed",
            run_id=run_id,
            reused=True,
            error_type=IngestionErrorType.CATALOG_ERROR,
            record_count=None,
            player_count=None,
            session_count=None,
        )


def _ingest_two_workbooks(tmp_path: Path) -> tuple[StoragePaths, UUID, UUID]:
    paths = _paths(tmp_path)
    first_source = _valid_workbook(tmp_path, "first.xlsx")
    second_source = _write_single_sheet_workbook(
        tmp_path / "second.xlsx",
        [
            ["Player", "2025-07-01"],
            ["Player Three", 7],
        ],
    )
    first = ingest_workbook(first_source, storage_paths=paths)
    second = ingest_workbook(second_source, storage_paths=paths)
    assert first.run_id is not None and second.run_id is not None
    return paths, first.run_id, second.run_id


def test_latest_valid_snapshot_returns_newest_valid(tmp_path: Path) -> None:
    paths, first_id, second_id = _ingest_two_workbooks(tmp_path)

    latest = find_latest_valid_snapshot(storage_paths=paths)

    assert latest is not None
    assert latest.run_id == second_id
    assert latest.run_id != first_id
    assert (latest.record_count, latest.player_count, latest.session_count) == (1, 1, 1)
    assert str(second_id) in latest.dataset_path
    assert not Path(latest.dataset_path).is_absolute()


@pytest.mark.parametrize("damage", ["corrupt", "missing"])
def test_latest_skips_invalid_or_missing_newest_snapshot(tmp_path: Path, damage: str) -> None:
    paths, first_id, second_id = _ingest_two_workbooks(tmp_path)
    newest = paths.cash_game_run_dataset_path(second_id)
    if damage == "corrupt":
        newest.write_bytes(b"garbage")
    else:
        newest.unlink()

    latest = find_latest_valid_snapshot(storage_paths=paths)

    assert latest is not None
    assert latest.run_id == first_id
    assert (latest.record_count, latest.player_count, latest.session_count) == (4, 2, 2)


def test_latest_skips_count_mismatched_snapshot(tmp_path: Path) -> None:
    paths, first_id, second_id = _ingest_two_workbooks(tmp_path)
    snapshot = paths.cash_game_run_dataset_path(second_id)
    snapshot.unlink()
    write_cash_game_results_parquet(
        [
            CashGamePlayerResult(
                player="Player Three",
                session_date=date(2025, 7, 1),
                net_result=Decimal("7.00"),
            ),
            CashGamePlayerResult(
                player="Player Four",
                session_date=date(2025, 7, 1),
                net_result=Decimal("8.00"),
            ),
        ],
        snapshot,
    )

    latest = find_latest_valid_snapshot(storage_paths=paths)

    assert latest is not None
    assert latest.run_id == first_id


@pytest.mark.parametrize(
    "unsafe_path",
    ["../outside.parquet", "/absolute/outside.parquet", "processed\\outside.parquet"],
)
def test_latest_skips_unsafe_dataset_paths(tmp_path: Path, unsafe_path: str) -> None:
    paths, first_id, second_id = _ingest_two_workbooks(tmp_path)
    _update_catalog(
        paths,
        "UPDATE ingestion_runs SET dataset_path = ? WHERE run_id = ?",
        [unsafe_path, second_id],
    )

    latest = find_latest_valid_snapshot(storage_paths=paths)

    assert latest is not None
    assert latest.run_id == first_id


def test_latest_skips_symlink_escape(tmp_path: Path) -> None:
    paths, first_id, second_id = _ingest_two_workbooks(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_snapshot = outside / "snapshot.parquet"
    newest = paths.cash_game_run_dataset_path(second_id)
    outside_snapshot.write_bytes(newest.read_bytes())
    newest.unlink()
    newest.symlink_to(outside_snapshot)

    latest = find_latest_valid_snapshot(storage_paths=paths)

    assert latest is not None
    assert latest.run_id == first_id


def _make_symlink_loop(path: Path) -> None:
    a = path.parent / "loop-a"
    b = path.parent / "loop-b"
    a.symlink_to(b)
    b.symlink_to(a)
    path.symlink_to(a)


def test_latest_skips_symlink_loop_and_continues(tmp_path: Path) -> None:
    paths, first_id, second_id = _ingest_two_workbooks(tmp_path)
    newest = paths.cash_game_run_dataset_path(second_id)
    newest.unlink()
    _make_symlink_loop(newest)

    latest = find_latest_valid_snapshot(storage_paths=paths)

    assert latest is not None
    assert latest.run_id == first_id


def test_ingest_reuse_skips_symlink_loop_and_creates_new_run(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    source = _valid_workbook(tmp_path)
    first = ingest_workbook(source, storage_paths=paths)
    assert first.status == "succeeded"
    assert first.run_id is not None

    snapshot = paths.cash_game_run_dataset_path(first.run_id)
    snapshot.unlink()
    _make_symlink_loop(snapshot)

    second = ingest_workbook(source, storage_paths=paths)

    assert second.status == "succeeded"
    assert second.reused is False
    assert second.run_id is not None
    assert second.run_id != first.run_id
    assert _catalog_run_count(paths) == 2


def test_latest_ordering_uses_completed_at_desc(tmp_path: Path) -> None:
    paths, first_id, second_id = _ingest_two_workbooks(tmp_path)
    first_run = get_ingestion_run(paths.catalog_db_path, first_id)
    second_run = get_ingestion_run(paths.catalog_db_path, second_id)
    assert first_run is not None and first_run.completed_at_utc is not None
    assert second_run is not None and second_run.started_at_utc is not None
    # Make first clearly newest while keeping second's completion valid.
    _update_catalog(
        paths,
        "UPDATE ingestion_runs SET completed_at_utc = ? WHERE run_id = ?",
        [first_run.completed_at_utc + timedelta(hours=1), first_id],
    )
    _update_catalog(
        paths,
        "UPDATE ingestion_runs SET completed_at_utc = ? WHERE run_id = ?",
        [second_run.started_at_utc, second_id],
    )

    latest = find_latest_valid_snapshot(storage_paths=paths)

    assert latest is not None
    assert latest.run_id == first_id


def test_latest_returns_none_without_valid_snapshots(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    assert find_latest_valid_snapshot(storage_paths=paths) is None

    # An orphaned file with no catalog row is ignored, never promoted.
    orphan = paths.cash_game_run_dir(uuid4()) / "cash_game_results.parquet"
    write_cash_game_results_parquet(
        [
            CashGamePlayerResult(
                player="Orphan Player",
                session_date=date(2025, 6, 20),
                net_result=Decimal("1.00"),
            )
        ],
        orphan,
    )
    assert find_latest_valid_snapshot(storage_paths=paths) is None


def test_latest_catalog_failure_raises_privacy_safe_error(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.ensure_directories()
    # A directory at the DB path causes a DuckDB open failure inside lookup.
    paths.catalog_db_path.mkdir()
    sentinel = str(paths.catalog_db_path)

    with pytest.raises(CatalogError, match="latest snapshot lookup failed") as exc_info:
        find_latest_valid_snapshot(storage_paths=paths)

    assert str(exc_info.value) == "latest snapshot lookup failed"
    assert sentinel not in str(exc_info.value)
    assert exc_info.value.__cause__ is None


def test_concurrent_same_source_ingestions_serialize_under_lock(tmp_path: Path) -> None:
    """Two processes ingest the same workbook concurrently.

    The global lock must serialize them so exactly one run is created and the
    other reuses the verified successful result. No duplicate catalog rows.
    """
    import json
    import os
    import subprocess
    import sys

    paths = _paths(tmp_path)
    source = _valid_workbook(tmp_path)
    src_dir = Path(__file__).resolve().parents[1] / "src"
    env = {**os.environ, "PYTHONPATH": str(src_dir)}
    script = r"""
import json, sys
from pathlib import Path
from poker_intelligence.ingestion.orchestration import ingest_workbook
from poker_intelligence.storage.paths import StoragePaths
paths = StoragePaths(data_dir=Path(sys.argv[1]))
result = ingest_workbook(Path(sys.argv[2]), storage_paths=paths, lock_timeout_seconds=30.0)
print(json.dumps({
    "status": result.status,
    "run_id": str(result.run_id),
    "reused": result.reused,
    "record_count": result.record_count,
}))
"""
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", script, str(paths.data_dir), str(source)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(2)
    ]
    outputs = [p.communicate(timeout=60) for p in procs]
    for (_stdout, stderr), proc in zip(outputs, procs, strict=True):
        assert proc.returncode == 0, stderr
    results = [json.loads(out[0].strip()) for out in outputs]
    assert all(r["status"] == "succeeded" for r in results)
    run_ids = {r["run_id"] for r in results}
    assert len(run_ids) == 1
    reused_flags = sorted(r["reused"] for r in results)
    assert reused_flags == [False, True]
    assert _catalog_run_count(paths) == 1
