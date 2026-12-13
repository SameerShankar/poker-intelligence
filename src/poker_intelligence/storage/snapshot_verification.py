"""Independent verification of persisted cash-game snapshots.

The canonical Parquet reader already enforces the explicit schema, exact
column types, non-null required values, the fixed currency, decimal storage
limits, and canonical record validation. Verification adds the
collection-level guarantees that a snapshot can be trusted as a completed
ingestion result: unique ``(player, session_date)`` records and independently
calculated counts.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import duckdb

from poker_intelligence.models import CashGamePlayerResult
from poker_intelligence.storage.parquet_store import (
    ParquetStorageError,
    read_cash_game_results_parquet,
)


class SnapshotVerificationError(ParquetStorageError):
    """Raised when a snapshot exists but cannot be trusted as canonical data."""


@dataclass(frozen=True, slots=True)
class SnapshotVerification:
    """Independently calculated facts about a verified snapshot."""

    record_count: int
    player_count: int
    session_count: int


def verify_cash_game_results_snapshot(path: str | Path) -> SnapshotVerification:
    """Verify a cash-game Parquet snapshot and return its counts.

    Record uniqueness is a collection-level invariant that the canonical reader
    deliberately does not enforce. Verification does, so a snapshot containing
    duplicate ``(player, session_date)`` pairs is never accepted as complete.
    """

    source = Path(path)
    try:
        records = read_cash_game_results_parquet(source)
    except (FileNotFoundError, ParquetStorageError):
        raise
    except duckdb.Error:
        # DuckDB errors can include the private snapshot path. Suppress them.
        raise SnapshotVerificationError("snapshot is not readable as a Parquet dataset") from None

    return _verify_records(records)


def _verify_records(records: list[CashGamePlayerResult]) -> SnapshotVerification:
    seen: set[tuple[str, object]] = set()
    players: set[str] = set()
    sessions: set[object] = set()

    for index, record in enumerate(records):
        pair = (record.player, record.session_date)
        if pair in seen:
            raise SnapshotVerificationError(
                f"record {index}: duplicate (player, session_date) pair in snapshot"
            )
        seen.add(pair)
        players.add(record.player)
        sessions.add(record.session_date)

    return SnapshotVerification(
        record_count=len(records),
        player_count=len(players),
        session_count=len(sessions),
    )
