from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from poker_intelligence.analytics.descriptive import (
    ACCOUNTING_TOLERANCE,
    analyze_records,
    load_verified_snapshot_records,
)
from poker_intelligence.models import CashGamePlayerResult
from poker_intelligence.storage.parquet_store import write_cash_game_results_parquet


def _records() -> list[CashGamePlayerResult]:
    # Synthetic only. Two sessions, three players, unequal attendance.
    # 2025-06-20: A +100, B -100, C 0 (balanced)
    # 2025-07-05: A -30, B +30 (balanced, C absent)
    return [
        CashGamePlayerResult(
            player="Player A", session_date=date(2025, 6, 20), net_result=Decimal("100")
        ),
        CashGamePlayerResult(
            player="Player B", session_date=date(2025, 6, 20), net_result=Decimal("-100")
        ),
        CashGamePlayerResult(
            player="Player C", session_date=date(2025, 6, 20), net_result=Decimal("0")
        ),
        CashGamePlayerResult(
            player="Player A", session_date=date(2025, 7, 5), net_result=Decimal("-30")
        ),
        CashGamePlayerResult(
            player="Player B", session_date=date(2025, 7, 5), net_result=Decimal("30")
        ),
    ]


def test_analyze_records_computes_all_descriptive_areas() -> None:
    analysis = analyze_records(_records())

    quality = analysis.data_quality
    assert quality.record_count == 5
    assert quality.player_count == 3
    assert quality.session_count == 2
    assert quality.null_field_count == 0
    assert quality.duplicate_player_session_pairs == 0
    assert quality.schema_validated is True
    assert quality.currency_validated is True
    assert quality.decimal_values_validated is True
    assert quality.imbalanced_sessions == 0
    assert quality.max_abs_session_imbalance == Decimal("0")
    assert quality.accounting_tolerance == ACCOUNTING_TOLERANCE

    overall = analysis.overall
    assert overall.player_session_observations == 5
    assert overall.distinct_players == 3
    assert overall.distinct_sessions == 2
    assert overall.winning_observations == 2
    assert overall.break_even_observations == 1
    assert overall.losing_observations == 2
    assert overall.winning_observation_rate == Decimal("2") / Decimal("5")
    assert overall.min_sessions_attended_per_player == 1
    assert overall.max_sessions_attended_per_player == 2
    assert overall.average_sessions_attended_per_player == Decimal("5") / Decimal("3")
    assert overall.median_sessions_attended_per_player == Decimal("2")

    by_player = {row.player: row for row in analysis.player_performance}
    assert set(by_player) == {"Player A", "Player B", "Player C"}

    a = by_player["Player A"]
    assert a.sessions_attended == 2
    assert a.total_net_result == Decimal("70")
    assert a.average_net_per_attended_session == Decimal("35")
    assert a.median_net_per_attended_session == Decimal("35")
    assert a.winning_sessions == 1
    assert a.break_even_sessions == 0
    assert a.losing_sessions == 1
    assert a.winning_session_rate == Decimal("0.5")
    assert a.session_result_standard_deviation is not None
    # sample stddev of [100, -30] = sqrt(((65)^2 + (-65)^2)/(1)) = sqrt(8450)
    assert a.session_result_standard_deviation == Decimal("8450").sqrt()

    c = by_player["Player C"]
    assert c.sessions_attended == 1
    assert c.total_net_result == Decimal("0")
    assert c.average_net_per_attended_session == Decimal("0")
    assert c.median_net_per_attended_session == Decimal("0")
    assert c.session_result_standard_deviation is None  # n < 2
    assert c.break_even_sessions == 1
    assert c.winning_session_rate == Decimal("0")

    months = {row.month: row for row in analysis.monthly_outcomes}
    assert set(months) == {"2025-06", "2025-07"}

    june = months["2025-06"]
    assert june.sessions == 1
    assert june.player_session_observations == 3
    assert june.average_attendance_per_session == Decimal("3")
    assert june.winning_observations == 1
    assert june.break_even_observations == 1
    assert june.losing_observations == 1
    # Denominator is player-session observations.
    assert june.winning_session_rate == Decimal("1") / Decimal("3")

    july = months["2025-07"]
    assert july.sessions == 1
    assert july.player_session_observations == 2
    assert july.average_attendance_per_session == Decimal("2")
    assert july.winning_observations == 1
    assert july.losing_observations == 1
    assert july.winning_session_rate == Decimal("1") / Decimal("2")


def test_data_quality_flags_session_imbalance() -> None:
    # Intentionally imbalanced synthetic records (should be reported, not hidden).
    records = [
        CashGamePlayerResult(
            player="Player A", session_date=date(2025, 6, 20), net_result=Decimal("10")
        ),
        CashGamePlayerResult(
            player="Player B", session_date=date(2025, 6, 20), net_result=Decimal("-9")
        ),
    ]

    quality = analyze_records(records).data_quality

    assert quality.imbalanced_sessions == 1
    assert quality.max_abs_session_imbalance == Decimal("1")
    assert quality.max_abs_session_imbalance > ACCOUNTING_TOLERANCE


def test_load_verified_snapshot_records_reads_validated_snapshot(tmp_path: Path) -> None:
    path = tmp_path / "cash_game_results.parquet"
    records = _records()
    write_cash_game_results_parquet(records, path)

    loaded = load_verified_snapshot_records(path)

    # Reader returns rows ordered by session_date, player.
    assert loaded == sorted(records, key=lambda r: (r.session_date, r.player))


def test_load_verified_snapshot_records_rejects_missing_snapshot(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_verified_snapshot_records(tmp_path / "missing.parquet")
