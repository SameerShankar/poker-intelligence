from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from poker_intelligence.models import CashGamePlayerResult
from poker_intelligence.storage.parquet_store import (
    ParquetStorageError,
    write_cash_game_results_parquet,
)
from poker_intelligence.storage.snapshot_verification import (
    SnapshotVerification,
    SnapshotVerificationError,
    verify_cash_game_results_snapshot,
)

_DECIMAL = "DECIMAL(38, 18)"


def _write_raw_parquet(path: Path, query: str) -> None:
    with duckdb.connect(":memory:") as connection:
        connection.execute(f"COPY ({query}) TO ? (FORMAT PARQUET)", [str(path)])


def test_valid_snapshot_returns_independent_counts(tmp_path: Path) -> None:
    path = tmp_path / "snapshot.parquet"
    write_cash_game_results_parquet(
        [
            CashGamePlayerResult(
                player="Player A",
                session_date=date(2025, 6, 20),
                net_result=Decimal("10.00"),
            ),
            CashGamePlayerResult(
                player="Player A",
                session_date=date(2025, 6, 21),
                net_result=Decimal("-5.00"),
            ),
            CashGamePlayerResult(
                player="Player B",
                session_date=date(2025, 6, 20),
                net_result=Decimal("0"),
            ),
        ],
        path,
    )

    verification = verify_cash_game_results_snapshot(path)

    assert verification == SnapshotVerification(record_count=3, player_count=2, session_count=2)


def test_empty_snapshot_is_valid_with_zero_counts(tmp_path: Path) -> None:
    path = tmp_path / "snapshot.parquet"
    write_cash_game_results_parquet([], path)

    assert verify_cash_game_results_snapshot(path) == SnapshotVerification(
        record_count=0, player_count=0, session_count=0
    )


def test_duplicate_player_session_pairs_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "snapshot.parquet"
    _write_raw_parquet(
        path,
        f"""
        SELECT 'Player A' AS player, DATE '2025-06-20' AS session_date,
               CAST(10 AS {_DECIMAL}) AS net_result, 'CAD' AS currency
        UNION ALL
        SELECT 'Player A', DATE '2025-06-20', CAST(20 AS {_DECIMAL}), 'CAD'
        """,
    )

    with pytest.raises(SnapshotVerificationError, match="duplicate"):
        verify_cash_game_results_snapshot(path)


@pytest.mark.parametrize(
    ("query", "expected_error"),
    [
        (
            f"""
            SELECT 'Player A' AS player, DATE '2025-06-20' AS session_date,
                   CAST(10 AS {_DECIMAL}) AS net_result, 'USD' AS currency
            """,
            ParquetStorageError,
        ),
        (
            f"""
            SELECT 'Player A' AS player, DATE '2025-06-20' AS session_date,
                   CAST(10 AS {_DECIMAL}) AS net_result
            """,
            ParquetStorageError,
        ),
        (
            f"""
            SELECT 'Player A' AS player, DATE '2025-06-20' AS session_date,
                   CAST(10 AS {_DECIMAL}) AS net_result, CAST(NULL AS VARCHAR) AS currency
            """,
            ParquetStorageError,
        ),
        (
            """
            SELECT 'Player A' AS player, DATE '2025-06-20' AS session_date,
                   CAST(10 AS DOUBLE) AS net_result, 'CAD' AS currency
            """,
            ParquetStorageError,
        ),
    ],
    ids=["unexpected_currency", "missing_column", "null_currency", "wrong_type"],
)
def test_invalid_snapshots_are_rejected(
    tmp_path: Path, query: str, expected_error: type[Exception]
) -> None:
    path = tmp_path / "snapshot.parquet"
    _write_raw_parquet(path, query)

    with pytest.raises(expected_error):
        verify_cash_game_results_snapshot(path)


def test_missing_snapshot_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        verify_cash_game_results_snapshot(tmp_path / "does-not-exist.parquet")


def test_unreadable_snapshot_is_rejected_without_leaking_path(tmp_path: Path) -> None:
    path = tmp_path / "snapshot.parquet"
    path.write_text("not a parquet file", encoding="utf-8")

    with pytest.raises(SnapshotVerificationError) as exc_info:
        verify_cash_game_results_snapshot(path)

    assert str(path) not in str(exc_info.value)
    assert exc_info.value.__cause__ is None


def test_duplicate_error_does_not_echo_private_values(tmp_path: Path) -> None:
    path = tmp_path / "snapshot.parquet"
    private_player = "PRIVATE-PLAYER-NAME"
    _write_raw_parquet(
        path,
        f"""
        SELECT '{private_player}' AS player, DATE '2025-06-20' AS session_date,
               CAST(1234.56 AS {_DECIMAL}) AS net_result, 'CAD' AS currency
        UNION ALL
        SELECT '{private_player}', DATE '2025-06-20', CAST(9999.99 AS {_DECIMAL}), 'CAD'
        """,
    )

    with pytest.raises(SnapshotVerificationError) as exc_info:
        verify_cash_game_results_snapshot(path)

    message = str(exc_info.value)
    assert private_player not in message
    assert "1234.56" not in message
    assert "9999.99" not in message
    assert exc_info.value.__cause__ is None
