"""End-to-end orchestrated ingestion of cash-game Excel workbooks.

The public functions coordinate the existing primitives under the global
ingestion lock: catalog initialization, exact-byte source reading and
hashing, verified idempotent reuse, run registration, byte-oriented parsing,
immutable snapshot writing and verification, and catalog finalization. No
DuckDB transaction is held across parsing, writing, or verification; each
catalog operation uses its own short-lived connection.

Public results are privacy-safe: they carry only the run UUID, reuse flag,
controlled error type, and aggregate counts. Raw exception messages,
tracebacks, player names, monetary values, and private paths never surface.
Stale-run recovery is explicit only; ordinary ingestion never recovers runs.
"""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

import duckdb
from pydantic import ValidationError

from poker_intelligence.error_types import IngestionErrorType
from poker_intelligence.hashing import sha256_hexdigest
from poker_intelligence.ingestion.errors import (
    DuplicatePlayerError,
    FormulaCellError,
    InvalidCellValueError,
    WorkbookReadError,
    WorkbookStructureError,
)
from poker_intelligence.ingestion.excel_reader import read_worksheet_bytes
from poker_intelligence.ingestion.normalizer import normalize_worksheet
from poker_intelligence.models import CashGamePlayerResult
from poker_intelligence.storage.duckdb_catalog import (
    CatalogError,
    IngestionRun,
    _recover_stale_started_runs,
    _validate_utc_datetime,
    find_reusable_successful_runs,
    find_successful_run_candidates,
    initialize_catalog,
    insert_started_run,
    mark_run_failed,
    mark_run_succeeded,
    resolve_catalog_dataset_path,
)
from poker_intelligence.storage.ingestion_lock import ingestion_lock
from poker_intelligence.storage.parquet_store import (
    ParquetStorageError,
    write_cash_game_results_parquet,
)
from poker_intelligence.storage.paths import StoragePaths, default_storage_paths
from poker_intelligence.storage.snapshot_verification import (
    SnapshotVerification,
    SnapshotVerificationError,
    verify_cash_game_results_snapshot,
)
from poker_intelligence.versioning import build_idempotency_identity

IngestionStatus = Literal["succeeded", "failed"]


@dataclass(frozen=True, slots=True)
class IngestionResult:
    """Privacy-safe outcome of one orchestrated ingestion attempt."""

    status: IngestionStatus
    run_id: UUID | None
    reused: bool
    error_type: IngestionErrorType | None
    record_count: int | None
    player_count: int | None
    session_count: int | None

    def __post_init__(self) -> None:
        if self.status not in ("succeeded", "failed"):
            raise ValueError("status must be succeeded or failed")
        counts = (self.record_count, self.player_count, self.session_count)
        if self.status == "succeeded":
            if self.run_id is None:
                raise ValueError("successful result requires a run_id")
            if self.error_type is not None:
                raise ValueError("successful result must not carry an error_type")
            for count in counts:
                if type(count) is not int or count < 0:
                    raise ValueError("successful result requires non-negative counts")
        else:
            if self.error_type is None:
                raise ValueError("failed result requires an error_type")
            if any(count is not None for count in counts):
                raise ValueError("failed result must not carry counts")
            if self.reused:
                raise ValueError("failed result cannot be a reuse")


@dataclass(frozen=True, slots=True)
class LatestValidSnapshot:
    """The newest catalog snapshot that passes independent verification."""

    run_id: UUID
    dataset_path: str
    record_count: int
    player_count: int
    session_count: int
    started_at_utc: datetime
    completed_at_utc: datetime | None


def ingest_workbook(
    source_path: str | Path,
    *,
    storage_paths: StoragePaths | None = None,
    lock_timeout_seconds: float = 60.0,
) -> IngestionResult:
    """Ingest a workbook idempotently, reusing a verified successful run.

    Reuse requires the full idempotency identity plus a snapshot that exists,
    passes verification, and matches the stored catalog counts. Failures
    before registration return ``run_id=None`` and create no catalog row.
    """

    return _ingest(
        source_path,
        storage_paths=storage_paths,
        lock_timeout_seconds=lock_timeout_seconds,
        reuse=True,
    )


def reprocess_workbook(
    source_path: str | Path,
    *,
    storage_paths: StoragePaths | None = None,
    lock_timeout_seconds: float = 60.0,
) -> IngestionResult:
    """Ingest a workbook as a new run, bypassing successful-run reuse."""

    return _ingest(
        source_path,
        storage_paths=storage_paths,
        lock_timeout_seconds=lock_timeout_seconds,
        reuse=False,
    )


def recover_stale_runs(
    *,
    cutoff: datetime,
    storage_paths: StoragePaths | None = None,
    lock_timeout_seconds: float = 60.0,
) -> list[UUID]:
    """Explicitly mark runs started strictly before ``cutoff`` as interrupted.

    Acquires the global ingestion lock; on lock timeout raises ``CatalogError``
    without modifying any run. Recovery never runs automatically during
    ingestion. Returns recovered run IDs in ascending order.
    """

    paths = storage_paths if storage_paths is not None else default_storage_paths()
    validated_cutoff = _validate_utc_datetime(cutoff, field="cutoff")
    with ingestion_lock(paths, timeout_seconds=lock_timeout_seconds):
        try:
            paths.ensure_directories()
            initialize_catalog(paths.catalog_db_path)
        except (CatalogError, duckdb.Error, OSError):
            raise CatalogError("stale-run recovery could not be completed") from None
        return _recover_stale_started_runs(
            paths.catalog_db_path,
            cutoff=validated_cutoff,
            completed_at_utc=datetime.now(UTC),
        )


def find_latest_valid_snapshot(
    *,
    storage_paths: StoragePaths | None = None,
    lock_timeout_seconds: float = 60.0,
) -> LatestValidSnapshot | None:
    """Return the newest verified snapshot, or ``None`` if none qualifies.

    Candidates are considered in the catalog ordering (completion descending,
    start descending, run ID ascending). Invalid, missing, count-mismatched,
    or unsafely-pathed candidates are skipped without modifying them.
    """

    paths = storage_paths if storage_paths is not None else default_storage_paths()
    with ingestion_lock(paths, timeout_seconds=lock_timeout_seconds):
        try:
            paths.ensure_directories()
            initialize_catalog(paths.catalog_db_path)
            candidates = find_successful_run_candidates(paths.catalog_db_path)
        except (CatalogError, duckdb.Error, OSError):
            raise CatalogError("latest snapshot lookup failed") from None

        for run in candidates:
            dataset_path = run.dataset_path
            if dataset_path is None:
                continue
            verified = _verified_counts_for_run(paths, run)
            if verified is None:
                continue
            return LatestValidSnapshot(
                run_id=run.run_id,
                dataset_path=dataset_path,
                record_count=verified.record_count,
                player_count=verified.player_count,
                session_count=verified.session_count,
                started_at_utc=run.started_at_utc,
                completed_at_utc=run.completed_at_utc,
            )
        return None


def _ingest(
    source_path: str | Path,
    *,
    storage_paths: StoragePaths | None,
    lock_timeout_seconds: float,
    reuse: bool,
) -> IngestionResult:
    paths = storage_paths if storage_paths is not None else default_storage_paths()
    try:
        with ingestion_lock(paths, timeout_seconds=lock_timeout_seconds):
            return _ingest_locked(source_path, paths=paths, reuse=reuse)
    except CatalogError:
        return _failed(IngestionErrorType.CATALOG_ERROR)


def _ingest_locked(source_path: str | Path, *, paths: StoragePaths, reuse: bool) -> IngestionResult:
    run_id: UUID | None = None
    try:
        try:
            paths.ensure_directories()
            initialize_catalog(paths.catalog_db_path)
        except (CatalogError, duckdb.Error, OSError):
            return _failed(IngestionErrorType.CATALOG_ERROR)

        try:
            payload = Path(source_path).read_bytes()
        except OSError:
            return _failed(IngestionErrorType.WORKBOOK_READ_ERROR)
        identity = build_idempotency_identity(sha256_hexdigest(payload))

        if reuse:
            try:
                candidates = find_reusable_successful_runs(paths.catalog_db_path, identity=identity)
            except (CatalogError, duckdb.Error, OSError):
                return _failed(IngestionErrorType.CATALOG_ERROR)
            for candidate in candidates:
                verified = _verified_counts_for_run(paths, candidate)
                if verified is not None:
                    return _succeeded(candidate.run_id, verified, reused=True)

        run_id = uuid4()
        try:
            insert_started_run(
                paths.catalog_db_path,
                run_id=run_id,
                identity=identity,
                started_at_utc=datetime.now(UTC),
            )
        except (CatalogError, duckdb.Error, OSError):
            return _failed(IngestionErrorType.CATALOG_ERROR)

        try:
            records = normalize_worksheet(read_worksheet_bytes(payload))
        except WorkbookReadError:
            return _fail_registered(paths, run_id, IngestionErrorType.WORKBOOK_READ_ERROR)
        except (WorkbookStructureError, FormulaCellError, DuplicatePlayerError):
            return _fail_registered(paths, run_id, IngestionErrorType.WORKBOOK_VALIDATION_ERROR)
        except (InvalidCellValueError, ValidationError):
            return _fail_registered(paths, run_id, IngestionErrorType.NORMALIZATION_ERROR)

        target = paths.cash_game_run_dataset_path(run_id)
        try:
            write_cash_game_results_parquet(records, target)
        except (ParquetStorageError, duckdb.Error, OSError):
            return _fail_registered(paths, run_id, IngestionErrorType.SNAPSHOT_WRITE_ERROR)

        try:
            verified = verify_cash_game_results_snapshot(target)
        except (
            SnapshotVerificationError,
            ParquetStorageError,
            FileNotFoundError,
            OSError,
            duckdb.Error,
        ):
            return _fail_registered(paths, run_id, IngestionErrorType.SNAPSHOT_VALIDATION_ERROR)
        if verified != _counts_from_records(records):
            return _fail_registered(paths, run_id, IngestionErrorType.SNAPSHOT_VALIDATION_ERROR)

        try:
            mark_run_succeeded(
                paths.catalog_db_path,
                run_id=run_id,
                completed_at_utc=datetime.now(UTC),
                record_count=verified.record_count,
                player_count=verified.player_count,
                session_count=verified.session_count,
                dataset_path=target.relative_to(paths.data_dir).as_posix(),
            )
        except (CatalogError, duckdb.Error, OSError, ValueError):
            return _fail_registered(paths, run_id, IngestionErrorType.CATALOG_ERROR)

        return _succeeded(run_id, verified, reused=False)
    except Exception:
        if run_id is not None:
            return _fail_registered(paths, run_id, IngestionErrorType.UNEXPECTED_ERROR)
        return _failed(IngestionErrorType.UNEXPECTED_ERROR)


def _verified_counts_for_run(paths: StoragePaths, run: IngestionRun) -> SnapshotVerification | None:
    """Return verified counts iff the run's snapshot is eligible, else ``None``.

    Eligibility: stored relative path resolves safely inside the data
    directory, the file exists, verification passes, and independently
    calculated counts equal the stored catalog counts. Ineligible candidates
    are skipped silently; their path is never exposed.
    """

    if run.dataset_path is None:
        return None
    try:
        resolved = resolve_catalog_dataset_path(paths, run.dataset_path)
    except (CatalogError, RuntimeError, OSError):
        return None
    try:
        if not resolved.is_file():
            return None
    except OSError:
        return None
    try:
        verified = verify_cash_game_results_snapshot(resolved)
    except (
        SnapshotVerificationError,
        ParquetStorageError,
        FileNotFoundError,
        OSError,
        duckdb.Error,
    ):
        return None
    if (
        verified.record_count != run.record_count
        or verified.player_count != run.player_count
        or verified.session_count != run.session_count
    ):
        return None
    return verified


def _counts_from_records(
    records: list[CashGamePlayerResult],
) -> SnapshotVerification:
    return SnapshotVerification(
        record_count=len(records),
        player_count=len({record.player for record in records}),
        session_count=len({record.session_date for record in records}),
    )


def _succeeded(run_id: UUID, verified: SnapshotVerification, *, reused: bool) -> IngestionResult:
    return IngestionResult(
        status="succeeded",
        run_id=run_id,
        reused=reused,
        error_type=None,
        record_count=verified.record_count,
        player_count=verified.player_count,
        session_count=verified.session_count,
    )


def _failed(error_type: IngestionErrorType, *, run_id: UUID | None = None) -> IngestionResult:
    return IngestionResult(
        status="failed",
        run_id=run_id,
        reused=False,
        error_type=error_type,
        record_count=None,
        player_count=None,
        session_count=None,
    )


def _fail_registered(
    paths: StoragePaths, run_id: UUID, error_type: IngestionErrorType
) -> IngestionResult:
    """Best-effort terminal failure marking; never masks the original result."""

    with suppress(Exception):
        mark_run_failed(
            paths.catalog_db_path,
            run_id=run_id,
            completed_at_utc=datetime.now(UTC),
            error_type=error_type,
        )
    return _failed(error_type, run_id=run_id)
