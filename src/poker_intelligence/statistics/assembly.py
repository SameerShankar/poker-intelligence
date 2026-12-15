"""Deterministic assembly of statistical datasets from cash-game records.

The assembly functions are pure: they accept already-validated canonical records
and return immutable in-memory structures. They perform no file I/O, database
access, plotting, or statistical inference.

Representation notes:
- Absence is represented by a ``PlayerSessionOutcome`` with ``attended=False``
  and ``net_result=None``.
- An attended break-even session is represented by ``attended=True`` and
  ``net_result=Decimal("0")``. These states are intentionally distinct.
- ``PlayerAttendance.attendance_rate`` is a ``Decimal`` ratio
  (``sessions_attended / sessions_total``) computed with Python's active
  ``Decimal`` context precision. The representation and calculation are
  intentionally kept as ``Decimal`` values (not floats).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext

from poker_intelligence.analytics.descriptive import ACCOUNTING_TOLERANCE
from poker_intelligence.models import CashGamePlayerResult

_DECIMAL_ZERO = Decimal("0")


def _decimal_sum_exact(values: list[Decimal]) -> Decimal:
    """Sum Decimal values without applying the active context's precision limit.

    ``CashGamePlayerResult`` validates finiteness but does not cap coefficient
    length, so valid inputs can exceed the default ``Decimal`` context precision
    (28 significant digits). Using a local context sized to the operands avoids
    silent rounding during aggregation.
    """

    if not values:
        return _DECIMAL_ZERO
    if len(values) == 1:
        return values[0]

    min_exponent = min(int(value.as_tuple().exponent) for value in values)
    # Use adjusted() for non-zero values; for zero use 0 so zero's exponent
    # representation does not inflate precision requirements.
    max_adjusted = max((value.adjusted() if value != _DECIMAL_ZERO else 0) for value in values)
    # Enough digits to represent every operand at the shared minimum exponent,
    # plus carry digits that summing N operands can introduce.
    carry_digits = len(str(len(values) - 1))
    precision = max(max_adjusted - min_exponent + 1 + carry_digits, 1)
    with localcontext() as context:
        context.prec = max(context.prec, precision)
        total = sum(values, _DECIMAL_ZERO)
    return total


class StatisticsAssemblyError(ValueError):
    """Raised when records cannot be assembled into a statistical dataset."""


@dataclass(frozen=True, slots=True)
class StatisticalAssumption:
    """An explicit assumption or limitation of the assembled dataset."""

    code: str
    description: str


@dataclass(frozen=True, slots=True)
class SessionSummary:
    """Per-session accounting and attendance summary.

    ``total_net_result`` is the sum of attended player net results for the
    session. ``accounting_imbalance`` is the absolute value of that total.
    A session is considered accounting-balanced when the imbalance is within
    ``ACCOUNTING_TOLERANCE``.
    """

    session_index: int
    session_date: date
    player_count: int
    total_net_result: Decimal
    accounting_imbalance: Decimal
    is_balanced: bool


@dataclass(frozen=True, slots=True)
class PlayerAttendance:
    """Attendance representation for one player across the dataset sessions.

    ``attendance_rate`` is ``sessions_attended / sessions_total`` as a
    ``Decimal`` ratio, or ``None`` when ``sessions_total`` is zero. The ratio is
    subject to the active ``Decimal`` context precision at assembly time.
    """

    player: str
    sessions_attended: int
    sessions_total: int
    sessions_absent: int
    attendance_rate: Decimal | None


@dataclass(frozen=True, slots=True)
class PlayerSessionOutcome:
    """Outcome representation for one player in one session.

    ``attended`` distinguishes participation from absence. When ``attended`` is
    ``False``, ``net_result`` is ``None``. When ``attended`` is ``True``,
    ``net_result`` is the canonical Decimal net result for that session
    (including ``Decimal("0")`` for a break-even attended session).
    """

    session_index: int
    session_date: date
    player: str
    attended: bool
    net_result: Decimal | None


@dataclass(frozen=True, slots=True)
class StatisticalDataset:
    """Deterministic, read-only dataset assembled for statistical analysis.

    The dataset preserves canonical player identifiers and session dates as
    supplied by the input records. It makes absence explicit by including a
    ``PlayerSessionOutcome`` for every player/session combination.
    """

    record_count: int
    session_count: int
    player_count: int
    sessions: tuple[SessionSummary, ...]
    players: tuple[str, ...]
    attendance: tuple[PlayerAttendance, ...]
    outcomes: tuple[PlayerSessionOutcome, ...]
    accounting_tolerance: Decimal
    assumptions: tuple[StatisticalAssumption, ...]


DEFAULT_ASSUMPTIONS: tuple[StatisticalAssumption, ...] = (
    StatisticalAssumption(
        code="canonical_records_only",
        description=(
            "Input records are treated as canonical cash-game observations; "
            "assembly does not read files or databases and does not infer missing records."
        ),
    ),
    StatisticalAssumption(
        code="absence_not_observed",
        description=(
            "A missing player/session record is represented as absence "
            "(attended=False, net_result=None), which is distinct from an attended "
            "break-even result (attended=True, net_result=Decimal('0'))."
        ),
    ),
    StatisticalAssumption(
        code="observed_sessions_only",
        description=(
            "The session universe is the set of distinct session dates present in the "
            "input records; sessions with no records are unknown and not represented."
        ),
    ),
    StatisticalAssumption(
        code="unequal_attendance",
        description=(
            "Players may attend different numbers of sessions; per-player comparisons "
            "should account for unequal attendance and sample size."
        ),
    ),
    StatisticalAssumption(
        code="accounting_tolerance",
        description=(
            "Per-session totals are evaluated with an absolute accounting tolerance of "
            f"{ACCOUNTING_TOLERANCE}; imbalanced sessions are reported, not hidden."
        ),
    ),
    StatisticalAssumption(
        code="no_causal_inference",
        description=(
            "The dataset is descriptive and observational; assembly performs no causal "
            "inference, skill modeling, or statistical hypothesis testing."
        ),
    ),
)


def assemble_statistical_dataset(
    records: Iterable[CashGamePlayerResult],
) -> StatisticalDataset:
    """Assemble a deterministic statistical dataset from canonical records.

    Args:
        records: Canonical cash-game player results. Records are not mutated.

    Returns:
        A frozen ``StatisticalDataset`` containing deterministic session/player
        ordering, explicit absence-vs-zero outcomes, per-session totals, and
        declared assumptions/limitations.

    Raises:
        StatisticsAssemblyError: If inputs are not canonical records or contain
            duplicate player/session observations.
    """

    validated = _validate_records(records)
    if not validated:
        return StatisticalDataset(
            record_count=0,
            session_count=0,
            player_count=0,
            sessions=(),
            players=(),
            attendance=(),
            outcomes=(),
            accounting_tolerance=ACCOUNTING_TOLERANCE,
            assumptions=DEFAULT_ASSUMPTIONS,
        )

    session_dates = tuple(sorted({record.session_date for record in validated}))
    session_index_by_date = {
        session_date: index for index, session_date in enumerate(session_dates, start=1)
    }
    players = tuple(sorted({record.player for record in validated}))

    outcomes_by_pair: dict[tuple[str, date], Decimal] = {}
    for record in validated:
        outcomes_by_pair[(record.player, record.session_date)] = record.net_result

    sessions = _build_sessions(validated, session_dates, session_index_by_date)
    attendance = _build_attendance(players, session_dates, outcomes_by_pair)
    outcomes = _build_outcomes(players, session_dates, session_index_by_date, outcomes_by_pair)

    return StatisticalDataset(
        record_count=len(validated),
        session_count=len(session_dates),
        player_count=len(players),
        sessions=sessions,
        players=players,
        attendance=attendance,
        outcomes=outcomes,
        accounting_tolerance=ACCOUNTING_TOLERANCE,
        assumptions=DEFAULT_ASSUMPTIONS,
    )


def _validate_records(records: Iterable[CashGamePlayerResult]) -> list[CashGamePlayerResult]:
    if isinstance(records, (str, bytes, bytearray)) or not isinstance(records, Iterable):
        raise StatisticsAssemblyError(
            "records must be an iterable of CashGamePlayerResult instances"
        )

    validated: list[CashGamePlayerResult] = []
    seen_pairs: dict[tuple[str, date], int] = {}
    try:
        for index, record in enumerate(records):
            if not isinstance(record, CashGamePlayerResult):
                raise StatisticsAssemblyError(
                    f"record {index}: expected CashGamePlayerResult, got {type(record).__name__}"
                )
            if not isinstance(record.net_result, Decimal) or not record.net_result.is_finite():
                # Defensive: canonical model should prevent this, but assembly keeps
                # the invariant explicit and privacy-safe.
                raise StatisticsAssemblyError(
                    f"record {index}: net_result must be a finite Decimal"
                )

            pair = (record.player, record.session_date)
            first_index = seen_pairs.get(pair)
            if first_index is not None:
                # Do not include player identifiers or monetary values.
                raise StatisticsAssemblyError(
                    "duplicate player/session observation: "
                    f"record {index} conflicts with record {first_index}"
                )
            seen_pairs[pair] = index
            validated.append(record)
    except StatisticsAssemblyError:
        raise
    except Exception:
        raise StatisticsAssemblyError("records could not be iterated") from None
    return validated


def _build_sessions(
    records: list[CashGamePlayerResult],
    session_dates: tuple[date, ...],
    session_index_by_date: dict[date, int],
) -> tuple[SessionSummary, ...]:
    values_by_date: dict[date, list[Decimal]] = defaultdict(list)
    for record in records:
        values_by_date[record.session_date].append(record.net_result)

    sessions: list[SessionSummary] = []
    for session_date in session_dates:
        values = values_by_date[session_date]
        total = _decimal_sum_exact(values)
        # copy_abs() preserves the exact Decimal value; abs() would round to the
        # active context precision.
        imbalance = total.copy_abs()
        sessions.append(
            SessionSummary(
                session_index=session_index_by_date[session_date],
                session_date=session_date,
                player_count=len(values),
                total_net_result=total,
                accounting_imbalance=imbalance,
                is_balanced=imbalance <= ACCOUNTING_TOLERANCE,
            )
        )
    return tuple(sessions)


def _build_attendance(
    players: tuple[str, ...],
    session_dates: tuple[date, ...],
    outcomes_by_pair: dict[tuple[str, date], Decimal],
) -> tuple[PlayerAttendance, ...]:
    sessions_total = len(session_dates)
    attendance: list[PlayerAttendance] = []
    for player in players:
        sessions_attended = sum(
            1 for session_date in session_dates if (player, session_date) in outcomes_by_pair
        )
        sessions_absent = sessions_total - sessions_attended
        attendance_rate = (
            Decimal(sessions_attended) / Decimal(sessions_total) if sessions_total else None
        )
        attendance.append(
            PlayerAttendance(
                player=player,
                sessions_attended=sessions_attended,
                sessions_total=sessions_total,
                sessions_absent=sessions_absent,
                attendance_rate=attendance_rate,
            )
        )
    return tuple(attendance)


def _build_outcomes(
    players: tuple[str, ...],
    session_dates: tuple[date, ...],
    session_index_by_date: dict[date, int],
    outcomes_by_pair: dict[tuple[str, date], Decimal],
) -> tuple[PlayerSessionOutcome, ...]:
    outcomes: list[PlayerSessionOutcome] = []
    for player in players:
        for session_date in session_dates:
            net_result = outcomes_by_pair.get((player, session_date))
            attended = net_result is not None
            outcomes.append(
                PlayerSessionOutcome(
                    session_index=session_index_by_date[session_date],
                    session_date=session_date,
                    player=player,
                    attended=attended,
                    net_result=net_result,
                )
            )
    return tuple(outcomes)
