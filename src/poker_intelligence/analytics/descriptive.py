"""Pure descriptive metric calculations for cash-game snapshots.

The functions in this module operate on already-validated canonical records.
They do not access private workbooks, mutate storage, or perform statistical
inference. Monetary calculations use ``Decimal`` only.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from statistics import median

from poker_intelligence.models import CashGamePlayerResult
from poker_intelligence.storage.parquet_store import read_cash_game_results_parquet
from poker_intelligence.storage.snapshot_verification import verify_cash_game_results_snapshot

ACCOUNTING_TOLERANCE = Decimal("0.000001")
_DECIMAL_ZERO = Decimal("0")
_DECIMAL_ONE = Decimal("1")


@dataclass(frozen=True, slots=True)
class DataQualityMetrics:
    """Snapshot-level integrity checks.

    Null/uniqueness/schema/currency/decimal checks are enforced by the
    canonical Parquet reader and snapshot verification before analysis.
    """

    record_count: int
    player_count: int
    session_count: int
    null_field_count: int
    duplicate_player_session_pairs: int
    schema_validated: bool
    currency_validated: bool
    decimal_values_validated: bool
    imbalanced_sessions: int
    max_abs_session_imbalance: Decimal
    accounting_tolerance: Decimal


@dataclass(frozen=True, slots=True)
class OverallOutcomeMetrics:
    """Aggregate attendance/outcome counts across player-session observations."""

    player_session_observations: int
    distinct_players: int
    distinct_sessions: int
    winning_observations: int
    break_even_observations: int
    losing_observations: int
    winning_observation_rate: Decimal | None
    min_sessions_attended_per_player: int | None
    max_sessions_attended_per_player: int | None
    average_sessions_attended_per_player: Decimal | None
    median_sessions_attended_per_player: Decimal | None


@dataclass(frozen=True, slots=True)
class PlayerPerformance:
    """Observed per-player outcomes. Not a skill ranking."""

    player: str
    sessions_attended: int
    total_net_result: Decimal
    average_net_per_attended_session: Decimal | None
    median_net_per_attended_session: Decimal | None
    session_result_standard_deviation: Decimal | None
    winning_sessions: int
    break_even_sessions: int
    losing_sessions: int
    winning_session_rate: Decimal | None


@dataclass(frozen=True, slots=True)
class MonthlyOutcome:
    """Observed monthly activity and outcomes.

    ``winning_session_rate`` uses total player-session observations as the
    denominator.
    """

    month: str
    sessions: int
    player_session_observations: int
    average_attendance_per_session: Decimal | None
    winning_observations: int
    break_even_observations: int
    losing_observations: int
    winning_session_rate: Decimal | None


@dataclass(frozen=True, slots=True)
class DescriptiveAnalysis:
    """Complete descriptive-analysis result for one verified snapshot."""

    data_quality: DataQualityMetrics
    overall: OverallOutcomeMetrics
    player_performance: tuple[PlayerPerformance, ...]
    monthly_outcomes: tuple[MonthlyOutcome, ...]


def load_verified_snapshot_records(path: str | Path) -> list[CashGamePlayerResult]:
    """Load a snapshot after independent verification.

    Verification is performed first to enforce collection-level guarantees
    (notably duplicate player/session pairs) before metrics are computed.
    """

    source = Path(path)
    verify_cash_game_results_snapshot(source)
    return read_cash_game_results_parquet(source)


def analyze_records(records: list[CashGamePlayerResult]) -> DescriptiveAnalysis:
    """Compute all descriptive-analysis areas from canonical records."""

    players = {record.player for record in records}
    sessions = {record.session_date for record in records}
    player_performance = tuple(_player_performance(records))
    monthly_outcomes = tuple(_monthly_outcomes(records))
    return DescriptiveAnalysis(
        data_quality=_data_quality(records, player_count=len(players), session_count=len(sessions)),
        overall=_overall_outcomes(records, players=players, sessions=sessions),
        player_performance=player_performance,
        monthly_outcomes=monthly_outcomes,
    )


def _data_quality(
    records: list[CashGamePlayerResult], *, player_count: int, session_count: int
) -> DataQualityMetrics:
    seen_pairs: set[tuple[str, date]] = set()
    duplicate_pairs = 0
    null_field_count = 0
    currency_validated = True
    decimal_values_validated = True
    session_totals: dict[date, Decimal] = defaultdict(lambda: _DECIMAL_ZERO)

    for record in records:
        # The canonical model forbids null/empty required values, but we keep
        # this explicit so the report states the check outcome.
        if record.player is None or record.session_date is None or record.net_result is None:
            null_field_count += 1
        if not isinstance(record.net_result, Decimal) or not record.net_result.is_finite():
            decimal_values_validated = False
        pair = (record.player, record.session_date)
        if pair in seen_pairs:
            duplicate_pairs += 1
        else:
            seen_pairs.add(pair)
        session_totals[record.session_date] += record.net_result

    imbalanced_sessions = 0
    max_abs_imbalance = _DECIMAL_ZERO
    for total in session_totals.values():
        imbalance = abs(total)
        if imbalance > max_abs_imbalance:
            max_abs_imbalance = imbalance
        if imbalance > ACCOUNTING_TOLERANCE:
            imbalanced_sessions += 1

    return DataQualityMetrics(
        record_count=len(records),
        player_count=player_count,
        session_count=session_count,
        null_field_count=null_field_count,
        duplicate_player_session_pairs=duplicate_pairs,
        schema_validated=True,
        currency_validated=currency_validated,
        decimal_values_validated=decimal_values_validated,
        imbalanced_sessions=imbalanced_sessions,
        max_abs_session_imbalance=max_abs_imbalance,
        accounting_tolerance=ACCOUNTING_TOLERANCE,
    )


def _overall_outcomes(
    records: list[CashGamePlayerResult], *, players: set[str], sessions: set[date]
) -> OverallOutcomeMetrics:
    wins = sum(1 for record in records if record.net_result > 0)
    break_evens = sum(1 for record in records if record.net_result == 0)
    losses = sum(1 for record in records if record.net_result < 0)
    attendance = _attendance_by_player(records)
    attendance_values = list(attendance.values())
    return OverallOutcomeMetrics(
        player_session_observations=len(records),
        distinct_players=len(players),
        distinct_sessions=len(sessions),
        winning_observations=wins,
        break_even_observations=break_evens,
        losing_observations=losses,
        winning_observation_rate=_ratio(wins, len(records)),
        min_sessions_attended_per_player=min(attendance_values) if attendance_values else None,
        max_sessions_attended_per_player=max(attendance_values) if attendance_values else None,
        average_sessions_attended_per_player=(
            _decimal_mean([Decimal(value) for value in attendance_values])
            if attendance_values
            else None
        ),
        median_sessions_attended_per_player=(
            Decimal(str(median(attendance_values))) if attendance_values else None
        ),
    )


def _attendance_by_player(records: list[CashGamePlayerResult]) -> dict[str, int]:
    sessions_by_player: dict[str, set[date]] = defaultdict(set)
    for record in records:
        sessions_by_player[record.player].add(record.session_date)
    return {player: len(player_sessions) for player, player_sessions in sessions_by_player.items()}


def _player_performance(records: list[CashGamePlayerResult]) -> list[PlayerPerformance]:
    results_by_player: dict[str, list[Decimal]] = defaultdict(list)
    sessions_by_player: dict[str, set[date]] = defaultdict(set)
    wins_by_player: dict[str, int] = defaultdict(int)
    break_evens_by_player: dict[str, int] = defaultdict(int)
    losses_by_player: dict[str, int] = defaultdict(int)

    for record in records:
        results_by_player[record.player].append(record.net_result)
        sessions_by_player[record.player].add(record.session_date)
        if record.net_result > 0:
            wins_by_player[record.player] += 1
        elif record.net_result == 0:
            break_evens_by_player[record.player] += 1
        else:
            losses_by_player[record.player] += 1

    rows: list[PlayerPerformance] = []
    for player in sorted(results_by_player):
        values = results_by_player[player]
        sessions_attended = len(sessions_by_player[player])
        wins = wins_by_player[player]
        rows.append(
            PlayerPerformance(
                player=player,
                sessions_attended=sessions_attended,
                total_net_result=sum(values, _DECIMAL_ZERO),
                average_net_per_attended_session=_decimal_mean(values),
                median_net_per_attended_session=_decimal_median(values),
                session_result_standard_deviation=_sample_stddev(values),
                winning_sessions=wins,
                break_even_sessions=break_evens_by_player[player],
                losing_sessions=losses_by_player[player],
                winning_session_rate=_ratio(wins, sessions_attended),
            )
        )
    return rows


def _monthly_outcomes(records: list[CashGamePlayerResult]) -> list[MonthlyOutcome]:
    grouped: dict[str, list[CashGamePlayerResult]] = defaultdict(list)
    for record in records:
        grouped[record.session_date.strftime("%Y-%m")].append(record)

    rows: list[MonthlyOutcome] = []
    for month in sorted(grouped):
        month_records = grouped[month]
        session_count = len({record.session_date for record in month_records})
        observations = len(month_records)
        wins = sum(1 for record in month_records if record.net_result > 0)
        break_evens = sum(1 for record in month_records if record.net_result == 0)
        losses = sum(1 for record in month_records if record.net_result < 0)
        rows.append(
            MonthlyOutcome(
                month=month,
                sessions=session_count,
                player_session_observations=observations,
                average_attendance_per_session=(
                    Decimal(observations) / Decimal(session_count) if session_count else None
                ),
                winning_observations=wins,
                break_even_observations=break_evens,
                losing_observations=losses,
                # Denominator is total player-session observations by design.
                winning_session_rate=_ratio(wins, observations),
            )
        )
    return rows


def _decimal_mean(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    return sum(values, _DECIMAL_ZERO) / Decimal(len(values))


def _decimal_median(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / Decimal("2")


def _sample_stddev(values: list[Decimal]) -> Decimal | None:
    # Sample standard deviation (n-1). Undefined for fewer than two observations.
    if len(values) < 2:
        return None
    mean = _decimal_mean(values)
    assert mean is not None
    variance_numerator = sum((value - mean) * (value - mean) for value in values)
    return (variance_numerator / Decimal(len(values) - 1)).sqrt()


def _ratio(numerator: int, denominator: int) -> Decimal | None:
    if denominator == 0:
        return None
    return Decimal(numerator) / Decimal(denominator)
