from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import date
from decimal import Decimal

import pytest

from poker_intelligence.analytics.descriptive import ACCOUNTING_TOLERANCE
from poker_intelligence.models import CashGamePlayerResult
from poker_intelligence.statistics.assembly import (
    StatisticsAssemblyError,
    assemble_statistical_dataset,
)


def _records() -> list[CashGamePlayerResult]:
    # Synthetic only. Includes: unequal attendance, zero-result attendance,
    # a single-session player, and a tiny accounting imbalance.
    return [
        CashGamePlayerResult(
            player="Player B",
            session_date=date(2025, 7, 5),
            net_result=Decimal("30"),
        ),
        CashGamePlayerResult(
            player="Player A",
            session_date=date(2025, 6, 20),
            net_result=Decimal("100.00"),
        ),
        CashGamePlayerResult(
            player="Player C",
            session_date=date(2025, 6, 20),
            net_result=Decimal("0"),
        ),
        CashGamePlayerResult(
            player="Player B",
            session_date=date(2025, 6, 20),
            net_result=Decimal("-100.000001"),
        ),
        CashGamePlayerResult(
            player="Player A",
            session_date=date(2025, 7, 5),
            net_result=Decimal("-30"),
        ),
    ]


def test_assemble_statistical_dataset_builds_deterministic_structure() -> None:
    dataset = assemble_statistical_dataset(_records())

    assert dataset.record_count == 5
    assert dataset.session_count == 2
    assert dataset.player_count == 3
    assert dataset.accounting_tolerance == ACCOUNTING_TOLERANCE
    assert dataset.players == ("Player A", "Player B", "Player C")
    assert [session.session_date for session in dataset.sessions] == [
        date(2025, 6, 20),
        date(2025, 7, 5),
    ]
    assert [session.session_index for session in dataset.sessions] == [1, 2]


def test_assemble_statistical_dataset_preserves_player_identifiers_exactly() -> None:
    records = [
        CashGamePlayerResult(
            player=" alice ", session_date=date(2025, 1, 1), net_result=Decimal("5")
        ),
        CashGamePlayerResult(
            player="Alice", session_date=date(2025, 1, 1), net_result=Decimal("-5")
        ),
    ]

    dataset = assemble_statistical_dataset(records)

    assert dataset.players == (" alice ", "Alice")
    assert [row.player for row in dataset.attendance] == [" alice ", "Alice"]
    assert [row.player for row in dataset.outcomes[:2]] == [" alice ", "Alice"]


def test_session_summaries_include_totals_and_accounting_imbalance() -> None:
    dataset = assemble_statistical_dataset(_records())
    by_date = {summary.session_date: summary for summary in dataset.sessions}

    june = by_date[date(2025, 6, 20)]
    assert june.player_count == 3
    assert june.total_net_result == Decimal("-0.000001")
    assert june.accounting_imbalance == Decimal("0.000001")
    assert june.is_balanced is True

    july = by_date[date(2025, 7, 5)]
    assert july.player_count == 2
    assert july.total_net_result == Decimal("0")
    assert july.accounting_imbalance == Decimal("0")
    assert july.is_balanced is True


def test_session_imbalance_beyond_tolerance_is_reported() -> None:
    records = [
        CashGamePlayerResult(
            player="Player A", session_date=date(2025, 1, 1), net_result=Decimal("1.00")
        ),
        CashGamePlayerResult(
            player="Player B",
            session_date=date(2025, 1, 1),
            net_result=Decimal("-1.00001"),
        ),
    ]

    dataset = assemble_statistical_dataset(records)
    [session] = dataset.sessions

    assert session.total_net_result == Decimal("-0.00001")
    assert session.accounting_imbalance == Decimal("0.00001")
    assert session.is_balanced is False
    assert session.accounting_imbalance > ACCOUNTING_TOLERANCE


def test_attendance_representation_covers_unequal_and_single_session_players() -> None:
    dataset = assemble_statistical_dataset(_records())
    by_player = {row.player: row for row in dataset.attendance}

    assert by_player["Player A"].sessions_attended == 2
    assert by_player["Player A"].sessions_total == 2
    assert by_player["Player A"].sessions_absent == 0
    assert by_player["Player A"].attendance_rate == Decimal("1")

    assert by_player["Player B"].sessions_attended == 2
    assert by_player["Player B"].sessions_absent == 0

    # Single-session player across a two-session dataset.
    assert by_player["Player C"].sessions_attended == 1
    assert by_player["Player C"].sessions_total == 2
    assert by_player["Player C"].sessions_absent == 1
    assert by_player["Player C"].attendance_rate == Decimal("1") / Decimal("2")


def test_outcomes_distinguish_absence_from_attended_zero_result() -> None:
    dataset = assemble_statistical_dataset(_records())
    outcomes = {(row.player, row.session_date): row for row in dataset.outcomes}

    attended_zero = outcomes[("Player C", date(2025, 6, 20))]
    assert attended_zero.attended is True
    assert attended_zero.net_result == Decimal("0")
    assert attended_zero.net_result is not None

    absent = outcomes[("Player C", date(2025, 7, 5))]
    assert absent.attended is False
    assert absent.net_result is None

    attended_nonzero = outcomes[("Player A", date(2025, 6, 20))]
    assert attended_nonzero.attended is True
    assert attended_nonzero.net_result == Decimal("100.00")


def test_outcomes_cover_full_player_session_grid_in_deterministic_order() -> None:
    dataset = assemble_statistical_dataset(_records())

    assert [(row.player, row.session_index, row.session_date) for row in dataset.outcomes] == [
        ("Player A", 1, date(2025, 6, 20)),
        ("Player A", 2, date(2025, 7, 5)),
        ("Player B", 1, date(2025, 6, 20)),
        ("Player B", 2, date(2025, 7, 5)),
        ("Player C", 1, date(2025, 6, 20)),
        ("Player C", 2, date(2025, 7, 5)),
    ]


def test_dataset_is_deterministic_for_reordered_input() -> None:
    records = _records()
    reordered = [records[3], records[0], records[4], records[2], records[1]]

    first = assemble_statistical_dataset(records)
    second = assemble_statistical_dataset(reordered)

    assert first == second


def test_empty_input_returns_empty_deterministic_dataset() -> None:
    dataset = assemble_statistical_dataset([])

    assert dataset.record_count == 0
    assert dataset.session_count == 0
    assert dataset.player_count == 0
    assert dataset.sessions == ()
    assert dataset.players == ()
    assert dataset.attendance == ()
    assert dataset.outcomes == ()
    assert dataset.accounting_tolerance == ACCOUNTING_TOLERANCE
    assert {assumption.code for assumption in dataset.assumptions} == {
        "canonical_records_only",
        "absence_not_observed",
        "observed_sessions_only",
        "unequal_attendance",
        "accounting_tolerance",
        "no_causal_inference",
    }


def test_duplicate_player_session_pair_is_rejected_without_private_values() -> None:
    private_player = "Secret Player"
    private_amount = Decimal("999.99")
    records = [
        CashGamePlayerResult(
            player=private_player, session_date=date(2025, 1, 1), net_result=private_amount
        ),
        CashGamePlayerResult(
            player=private_player, session_date=date(2025, 1, 1), net_result=Decimal("-5")
        ),
    ]

    with pytest.raises(StatisticsAssemblyError) as exc_info:
        assemble_statistical_dataset(records)

    message = str(exc_info.value)
    assert "record 1 conflicts with record 0" in message
    assert private_player not in message
    assert str(private_amount) not in message
    assert "999.99" not in message


def test_invalid_record_type_is_rejected() -> None:
    records: list[object] = [
        CashGamePlayerResult(
            player="Player A", session_date=date(2025, 1, 1), net_result=Decimal("1")
        ),
        {"player": "Player B", "session_date": date(2025, 1, 1), "net_result": Decimal("-1")},
    ]

    with pytest.raises(StatisticsAssemblyError, match="record 1: expected CashGamePlayerResult"):
        assemble_statistical_dataset(records)  # type: ignore[arg-type]


def test_non_iterable_input_is_rejected() -> None:
    with pytest.raises(StatisticsAssemblyError, match="iterable of CashGamePlayerResult"):
        assemble_statistical_dataset(None)  # type: ignore[arg-type]


def test_non_finite_decimal_is_rejected_defensively() -> None:
    bad = CashGamePlayerResult(
        player="Player A",
        session_date=date(2025, 1, 1),
        net_result=Decimal("1.00"),
    ).model_copy(update={"net_result": Decimal("NaN")})

    with pytest.raises(
        StatisticsAssemblyError, match="record 0: net_result must be a finite Decimal"
    ):
        assemble_statistical_dataset([bad])


def test_dataset_is_immutable() -> None:
    dataset = assemble_statistical_dataset(_records())

    with pytest.raises(FrozenInstanceError):
        dataset.record_count = 99  # type: ignore[misc]


def test_iterator_exception_is_normalized_without_leaking_details() -> None:
    secret = "Secret Player 999.99"

    def records() -> object:
        yield CashGamePlayerResult(
            player="Player A", session_date=date(2025, 1, 1), net_result=Decimal("1")
        )
        raise RuntimeError(secret)

    with pytest.raises(StatisticsAssemblyError) as exc_info:
        assemble_statistical_dataset(records())  # type: ignore[arg-type]

    message = str(exc_info.value)
    assert message == "records could not be iterated"
    assert exc_info.value.__cause__ is None
    assert secret not in message
    assert "Secret Player" not in message
    assert "999.99" not in message


def test_keyboard_interrupt_during_iteration_is_not_caught() -> None:
    def records() -> object:
        yield CashGamePlayerResult(
            player="Player A", session_date=date(2025, 1, 1), net_result=Decimal("1")
        )
        raise KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        assemble_statistical_dataset(records())  # type: ignore[arg-type]


def test_per_session_aggregation_preserves_high_precision_decimal_inputs() -> None:
    # CashGamePlayerResult accepts finite Decimals without a coefficient-length
    # cap; values with >28 significant digits are valid and must not be rounded
    # by the default Decimal context (prec=28).
    high_precision = Decimal("1." + ("0" * 40) + "1")  # 42 significant digits
    other = Decimal("2.00")

    from decimal import localcontext

    with localcontext() as context:
        context.prec = 28
        dataset = assemble_statistical_dataset(
            [
                CashGamePlayerResult(
                    player="Player A",
                    session_date=date(2025, 1, 1),
                    net_result=high_precision,
                ),
                CashGamePlayerResult(
                    player="Player B",
                    session_date=date(2025, 1, 1),
                    net_result=other,
                ),
            ]
        )

    [session] = dataset.sessions
    assert session.total_net_result == Decimal("3." + ("0" * 40) + "1")
    assert session.accounting_imbalance == Decimal("3." + ("0" * 40) + "1")
    assert session.is_balanced is False


def test_decimal_sum_handles_carry_under_low_context_precision() -> None:
    # Regression: 9.99 + 9.99 requires a carry digit (3 -> 4 significant digits).
    # The sum must be exact even when the caller's context precision is too small.
    from decimal import localcontext

    with localcontext() as context:
        context.prec = 3
        dataset = assemble_statistical_dataset(
            [
                CashGamePlayerResult(
                    player="Player A",
                    session_date=date(2025, 1, 1),
                    net_result=Decimal("9.99"),
                ),
                CashGamePlayerResult(
                    player="Player B",
                    session_date=date(2025, 1, 1),
                    net_result=Decimal("9.99"),
                ),
            ]
        )

    [session] = dataset.sessions
    assert session.total_net_result == Decimal("19.98")
    assert session.accounting_imbalance == Decimal("19.98")


def test_decimal_sum_handles_multi_operand_carry_under_low_context_precision() -> None:
    # Regression: summing many operands can introduce multiple carry digits.
    # 999.99 * 10 = 9999.90 (6 significant digits) but per-operand precision is 5.
    from decimal import localcontext

    values = [Decimal("999.99")] * 10
    records = [
        CashGamePlayerResult(
            player=f"Player {index}",
            session_date=date(2025, 1, 1),
            net_result=value,
        )
        for index, value in enumerate(values, start=1)
    ]

    with localcontext() as context:
        context.prec = 5
        dataset = assemble_statistical_dataset(records)

    [session] = dataset.sessions
    assert session.total_net_result == Decimal("9999.90")
    assert session.accounting_imbalance == Decimal("9999.90")


def test_decimal_sum_preserves_high_precision_mixed_signs_under_low_context() -> None:
    # Mixed positive/negative values with high precision must not be rounded by
    # the caller's active context and must preserve exact Decimal results.
    high_pos = Decimal("1." + ("0" * 40) + "1")  # 42 significant digits
    high_neg = Decimal("-0." + ("0" * 39) + "1")  # small-magnitude, high precision
    other = Decimal("-1.00")

    from decimal import localcontext

    with localcontext() as context:
        context.prec = 3
        dataset = assemble_statistical_dataset(
            [
                CashGamePlayerResult(
                    player="Player A",
                    session_date=date(2025, 1, 1),
                    net_result=high_pos,
                ),
                CashGamePlayerResult(
                    player="Player B",
                    session_date=date(2025, 1, 1),
                    net_result=high_neg,
                ),
                CashGamePlayerResult(
                    player="Player C",
                    session_date=date(2025, 1, 1),
                    net_result=other,
                ),
            ]
        )

    [session] = dataset.sessions
    # Exact: (1 + 1e-41) + (-1e-40) + (-1.00) = -9e-41
    assert session.total_net_result == Decimal("-0." + ("0" * 40) + "9")
    assert session.accounting_imbalance == Decimal("0." + ("0" * 40) + "9")
