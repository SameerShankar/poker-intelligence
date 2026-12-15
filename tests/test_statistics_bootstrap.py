from __future__ import annotations

import random
from dataclasses import FrozenInstanceError, replace
from datetime import date
from decimal import Decimal, localcontext

import pytest

from poker_intelligence.models import CashGamePlayerResult
from poker_intelligence.statistics.assembly import (
    ACCOUNTING_TOLERANCE,
    PlayerAttendance,
    PlayerSessionOutcome,
    SessionSummary,
    StatisticalDataset,
    assemble_statistical_dataset,
)
from poker_intelligence.statistics.bootstrap import (
    BOOTSTRAP_ASSUMPTIONS,
    BootstrapConfig,
    BootstrapError,
    bootstrap_session_cluster_estimates,
)


def _records() -> list[CashGamePlayerResult]:
    # Synthetic only. Sessions (chronological by date):
    # 2025-06-20: A +100, B -100, C 0 (attended break-even)
    # 2025-07-05: A -30, B +30, C absent
    # 2025-07-20: A +10, B absent, C absent (sparse attendance for C/B)
    return [
        CashGamePlayerResult(
            player="Player B", session_date=date(2025, 7, 5), net_result=Decimal("30")
        ),
        CashGamePlayerResult(
            player="Player A", session_date=date(2025, 6, 20), net_result=Decimal("100.00")
        ),
        CashGamePlayerResult(
            player="Player C", session_date=date(2025, 6, 20), net_result=Decimal("0")
        ),
        CashGamePlayerResult(
            player="Player B", session_date=date(2025, 6, 20), net_result=Decimal("-100.00")
        ),
        CashGamePlayerResult(
            player="Player A", session_date=date(2025, 7, 5), net_result=Decimal("-30")
        ),
        CashGamePlayerResult(
            player="Player A", session_date=date(2025, 7, 20), net_result=Decimal("10")
        ),
    ]


def _dataset() -> StatisticalDataset:
    return assemble_statistical_dataset(_records())


def _ratio(numerator: str, denominator: int) -> Decimal:
    # Expected quotient at the implementation's deterministic precision (50).
    with localcontext() as context:
        context.prec = 50
        return Decimal(numerator) / Decimal(denominator)


def _estimate(result, player: str, estimand: str):
    for estimate in result.estimates:
        if estimate.player == player and estimate.estimand == estimand:
            return estimate
    raise AssertionError(f"missing estimate for {player=} {estimand=}")


def test_observed_mean_and_session_win_rate() -> None:
    result = bootstrap_session_cluster_estimates(_dataset(), config=BootstrapConfig(replicates=10))

    a_mean = _estimate(result, "Player A", "mean_net_per_attended_session")
    a_wr = _estimate(result, "Player A", "session_win_rate")
    assert a_mean.sessions_attended_observed == 3
    assert a_mean.observed_value == _ratio("80", 3)
    assert a_wr.observed_value == _ratio("2", 3)

    b_mean = _estimate(result, "Player B", "mean_net_per_attended_session")
    b_wr = _estimate(result, "Player B", "session_win_rate")
    assert b_mean.sessions_attended_observed == 2
    assert b_mean.observed_value == Decimal("-35")
    assert b_wr.observed_value == Decimal("1") / Decimal("2")

    c_mean = _estimate(result, "Player C", "mean_net_per_attended_session")
    c_wr = _estimate(result, "Player C", "session_win_rate")
    assert c_mean.sessions_attended_observed == 1
    assert c_mean.observed_value == Decimal("0")
    assert c_wr.observed_value == Decimal("0")
    assert c_mean.insufficient_data is False  # observed exists; CI may be limited


def test_estimates_are_deterministically_ordered() -> None:
    result = bootstrap_session_cluster_estimates(_dataset(), config=BootstrapConfig(replicates=5))
    assert [(e.player, e.estimand) for e in result.estimates] == [
        ("Player A", "mean_net_per_attended_session"),
        ("Player A", "session_win_rate"),
        ("Player B", "mean_net_per_attended_session"),
        ("Player B", "session_win_rate"),
        ("Player C", "mean_net_per_attended_session"),
        ("Player C", "session_win_rate"),
    ]


def test_whole_session_cluster_preserved_and_repeated_draws_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dataset = _dataset()

    # session indices are 1:2025-06-20, 2:2025-07-05, 3:2025-07-20
    # Force a single replicate that draws session 1 three times.
    def fake_choices(self: random.Random, population, k: int = 1):
        assert list(population) == [1, 2, 3]
        assert k == 3
        return [1, 1, 1]

    monkeypatch.setattr(random.Random, "choices", fake_choices)
    result = bootstrap_session_cluster_estimates(
        dataset, config=BootstrapConfig(replicates=1, seed=123)
    )

    # Player A attended session 1 with +100. Three draws of session 1 => mean 100, win 1.
    a_mean = _estimate(result, "Player A", "mean_net_per_attended_session")
    _estimate(result, "Player A", "session_win_rate")
    assert a_mean.valid_replicates == 1
    assert a_mean.invalid_replicates == 0
    assert a_mean.ci_lower is None and a_mean.ci_upper is None  # <2 valid replicates
    assert a_mean.insufficient_data is True
    # Observed is still from original dataset.
    assert a_mean.observed_value == _ratio("80", 3)
    # The replicate-implied value is reflected only through CI logic not exposed; but
    # we can verify via two-replicate case below.

    # Player C attended session 1 with 0 (break-even). Absence in other sessions must not
    # be turned into a result; drawing only session 1 means 3 attended break-even draws.
    c_mean = _estimate(result, "Player C", "mean_net_per_attended_session")
    _estimate(result, "Player C", "session_win_rate")
    assert c_mean.valid_replicates == 1
    assert c_mean.invalid_replicates == 0


def test_repeated_draws_and_absence_break_even_with_controlled_replicates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dataset = _dataset()
    # Two replicates:
    # r1: [1,1,1] -> C attended 3 times, all zero; B attended 3 times, all -100
    # r2: [3,3,3] -> C absent all draws (invalid); B absent all draws (invalid); A +10
    calls: list[int] = []

    def fake_choices(self: random.Random, population, k: int = 1):
        calls.append(1)
        if len(calls) == 1:
            return [1, 1, 1]
        if len(calls) == 2:
            return [3, 3, 3]
        raise AssertionError("unexpected extra replicate")

    monkeypatch.setattr(random.Random, "choices", fake_choices)
    result = bootstrap_session_cluster_estimates(
        dataset, config=BootstrapConfig(replicates=2, seed=0)
    )

    c_mean = _estimate(result, "Player C", "mean_net_per_attended_session")
    c_wr = _estimate(result, "Player C", "session_win_rate")
    # r1 valid (3 attended zero draws), r2 invalid (all absent)
    assert c_mean.valid_replicates == 1
    assert c_mean.invalid_replicates == 1
    assert c_mean.insufficient_data is True
    assert c_mean.ci_lower is None and c_mean.ci_upper is None
    assert c_wr.valid_replicates == 1
    assert c_wr.invalid_replicates == 1

    b_mean = _estimate(result, "Player B", "mean_net_per_attended_session")
    assert b_mean.valid_replicates == 1
    assert b_mean.invalid_replicates == 1
    assert b_mean.observed_value == Decimal("-35")

    a_mean = _estimate(result, "Player A", "mean_net_per_attended_session")
    # A attended in both replicates (r1: +100,+100,+100; r2: +10,+10,+10)
    assert a_mean.valid_replicates == 2
    assert a_mean.invalid_replicates == 0
    assert a_mean.insufficient_data is False
    # Percentiles over [10, 100] with 95% CI: alpha=0.025, index=0.025, 0.975
    # lower = 10 + (100-10)*0.025 = 12.25; upper = 10 + (100-10)*0.975 = 97.75
    assert a_mean.ci_lower == Decimal("12.25")
    assert a_mean.ci_upper == Decimal("97.75")


def test_session_cluster_integrity_no_cross_session_mixing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Distinctive per-session values make mixing detectable.
    records = [
        CashGamePlayerResult(player="P1", session_date=date(2025, 1, 1), net_result=Decimal("1")),
        CashGamePlayerResult(player="P2", session_date=date(2025, 1, 1), net_result=Decimal("-1")),
        CashGamePlayerResult(player="P1", session_date=date(2025, 1, 2), net_result=Decimal("100")),
        CashGamePlayerResult(
            player="P2", session_date=date(2025, 1, 2), net_result=Decimal("-100")
        ),
    ]
    dataset = assemble_statistical_dataset(records)

    def fake_choices(self: random.Random, population, k: int = 1):
        # Draw session 2 twice -> both players should get 100/-100, never 1/-100 mix.
        return [2, 2]

    monkeypatch.setattr(random.Random, "choices", fake_choices)
    result = bootstrap_session_cluster_estimates(
        dataset, config=BootstrapConfig(replicates=2, seed=0)
    )
    # Both replicates are identical [2,2], so CI bounds collapse to observed replicate value.
    p1 = _estimate(result, "P1", "mean_net_per_attended_session")
    p2 = _estimate(result, "P2", "mean_net_per_attended_session")
    assert p1.ci_lower == Decimal("100")
    assert p1.ci_upper == Decimal("100")
    assert p2.ci_lower == Decimal("-100")
    assert p2.ci_upper == Decimal("-100")


def test_fixed_seed_reproducibility() -> None:
    dataset = _dataset()
    config = BootstrapConfig(replicates=200, seed=42, confidence_level=Decimal("0.90"))
    first = bootstrap_session_cluster_estimates(dataset, config=config)
    second = bootstrap_session_cluster_estimates(dataset, config=config)
    assert first == second


def test_different_seeds_produce_different_results() -> None:
    dataset = _dataset()
    first = bootstrap_session_cluster_estimates(
        dataset, config=BootstrapConfig(replicates=200, seed=1)
    )
    second = bootstrap_session_cluster_estimates(
        dataset, config=BootstrapConfig(replicates=200, seed=2)
    )
    # Same observed values, but intervals/replicate outcomes should differ.
    assert [e.observed_value for e in first.estimates] == [
        e.observed_value for e in second.estimates
    ]
    assert first.estimates != second.estimates


def test_percentile_interpolation_hand_computed(monkeypatch: pytest.MonkeyPatch) -> None:
    # Build a dataset where each replicate outcome is controlled to produce known values.
    # 5 one-session datasets are not directly controllable through the public API;
    # instead use 1-player/5-session dataset and control draws to single-session replicates.
    records = [
        CashGamePlayerResult(player="P", session_date=date(2025, 1, 1), net_result=Decimal("0")),
        CashGamePlayerResult(player="P", session_date=date(2025, 1, 2), net_result=Decimal("10")),
        CashGamePlayerResult(player="P", session_date=date(2025, 1, 3), net_result=Decimal("20")),
        CashGamePlayerResult(player="P", session_date=date(2025, 1, 4), net_result=Decimal("30")),
        CashGamePlayerResult(player="P", session_date=date(2025, 1, 5), net_result=Decimal("40")),
    ]
    dataset = assemble_statistical_dataset(records)

    # 5 replicates, each drawing the same session index 5 times so replicate mean is that value.
    # This yields replicate means [0,10,20,30,40] in order.
    draw_map = [[1, 1, 1, 1, 1], [2, 2, 2, 2, 2], [3, 3, 3, 3, 3], [4, 4, 4, 4, 4], [5, 5, 5, 5, 5]]
    it = iter(draw_map)

    def fake_choices(self: random.Random, population, k: int = 1):
        return next(it)

    monkeypatch.setattr(random.Random, "choices", fake_choices)
    result = bootstrap_session_cluster_estimates(
        dataset,
        config=BootstrapConfig(replicates=5, seed=0, confidence_level=Decimal("0.95")),
    )

    est = _estimate(result, "P", "mean_net_per_attended_session")
    # sorted [0,10,20,30,40], n=5, alpha=0.025
    # lower index = (4)*0.025 = 0.1 => 0 + (10-0)*0.1 = 1
    # upper index = (4)*0.975 = 3.9 => 30 + (40-30)*0.9 = 39
    assert est.ci_lower == Decimal("1")
    assert est.ci_upper == Decimal("39")


def test_identical_bootstrap_values_give_identical_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    dataset = _dataset()

    def fake_choices(self: random.Random, population, k: int = 1):
        return [2, 2, 2]  # always same session

    monkeypatch.setattr(random.Random, "choices", fake_choices)
    result = bootstrap_session_cluster_estimates(dataset, config=BootstrapConfig(replicates=10))

    a_mean = _estimate(result, "Player A", "mean_net_per_attended_session")
    assert a_mean.ci_lower == a_mean.ci_upper == Decimal("-30")
    assert a_mean.valid_replicates == 10
    assert a_mean.insufficient_data is False


def test_less_than_two_valid_replicates_returns_missing_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    dataset = _dataset()
    calls: list[int] = []

    def fake_choices(self: random.Random, population, k: int = 1):
        calls.append(1)
        # r1: only session 3 (C absent) => invalid for C
        # r2: only session 3 => invalid for C
        # r3: session 1 => valid for C
        return [3, 3, 3] if len(calls) < 3 else [1, 1, 1]

    monkeypatch.setattr(random.Random, "choices", fake_choices)
    result = bootstrap_session_cluster_estimates(dataset, config=BootstrapConfig(replicates=3))

    c_mean = _estimate(result, "Player C", "mean_net_per_attended_session")
    assert c_mean.valid_replicates == 1
    assert c_mean.invalid_replicates == 2
    assert c_mean.ci_lower is None
    assert c_mean.ci_upper is None
    assert c_mean.insufficient_data is True


def test_empty_dataset_is_rejected() -> None:
    empty = assemble_statistical_dataset([])
    with pytest.raises(BootstrapError, match="at least one observed session"):
        bootstrap_session_cluster_estimates(empty)


def test_invalid_config_rejected() -> None:
    dataset = _dataset()

    with pytest.raises(BootstrapError, match="replicates must be an integer"):
        bootstrap_session_cluster_estimates(dataset, config=BootstrapConfig(replicates=True))
    with pytest.raises(BootstrapError, match="replicates must be an integer"):
        bootstrap_session_cluster_estimates(dataset, config=BootstrapConfig(replicates=1.5))  # type: ignore[arg-type]
    with pytest.raises(BootstrapError, match="replicates must be at least 1"):
        bootstrap_session_cluster_estimates(dataset, config=BootstrapConfig(replicates=0))

    bad_seed: object = True
    with pytest.raises(BootstrapError, match="seed must be an integer"):
        bootstrap_session_cluster_estimates(
            dataset,
            config=BootstrapConfig(seed=bad_seed),  # type: ignore[arg-type]
        )
    with pytest.raises(BootstrapError, match="seed must be an integer"):
        bootstrap_session_cluster_estimates(dataset, config=BootstrapConfig(seed="x"))  # type: ignore[arg-type]

    for bad in [
        Decimal("0"),
        Decimal("1"),
        Decimal("-0.1"),
        Decimal("1.1"),
        Decimal("NaN"),
        Decimal("Infinity"),
    ]:
        with pytest.raises(BootstrapError, match="confidence_level"):
            bootstrap_session_cluster_estimates(
                dataset, config=BootstrapConfig(confidence_level=bad)
            )

    with pytest.raises(BootstrapError, match="confidence_level must be a finite Decimal"):
        bootstrap_session_cluster_estimates(dataset, config=BootstrapConfig(confidence_level=True))  # type: ignore[arg-type]
    with pytest.raises(BootstrapError, match="confidence_level must be a finite Decimal"):
        bootstrap_session_cluster_estimates(dataset, config=BootstrapConfig(confidence_level=0.95))  # type: ignore[arg-type]


def test_invalid_dataset_type_rejected() -> None:
    with pytest.raises(BootstrapError, match="dataset must be a StatisticalDataset"):
        bootstrap_session_cluster_estimates(None)  # type: ignore[arg-type]


def test_decimal_precision_not_rounded() -> None:
    # Values with >28 significant digits should survive mean/interpolation.
    high = Decimal("1." + ("0" * 40) + "1")  # 42 significant digits
    records = [
        CashGamePlayerResult(player="P1", session_date=date(2025, 1, 1), net_result=high),
        CashGamePlayerResult(player="P2", session_date=date(2025, 1, 1), net_result=Decimal("0")),
        CashGamePlayerResult(
            player="P1", session_date=date(2025, 1, 2), net_result=Decimal("2.00")
        ),
        CashGamePlayerResult(
            player="P2", session_date=date(2025, 1, 2), net_result=Decimal("-2.00")
        ),
    ]
    dataset = assemble_statistical_dataset(records)
    result = bootstrap_session_cluster_estimates(
        dataset, config=BootstrapConfig(replicates=50, seed=7)
    )
    p1 = _estimate(result, "P1", "mean_net_per_attended_session")
    # Exact mean: (high + 2.00) / 2 = 1.5 + 5e-42, beyond 28-digit rounding.
    assert p1.observed_value == Decimal("1.5" + ("0" * 40) + "5")
    # CI bounds are Decimal, lie within the observed value range, and are ordered.
    assert isinstance(p1.ci_lower, Decimal)
    assert isinstance(p1.ci_upper, Decimal)
    assert high <= p1.ci_lower <= p1.ci_upper <= Decimal("2.00")


def test_no_mutation_of_input_dataset() -> None:
    dataset = _dataset()
    before = (dataset, dataset.sessions, dataset.outcomes, dataset.attendance)
    bootstrap_session_cluster_estimates(dataset, config=BootstrapConfig(replicates=20, seed=3))
    assert before[0] == dataset
    assert before[1] == dataset.sessions
    assert before[2] == dataset.outcomes
    assert before[3] == dataset.attendance
    with pytest.raises(FrozenInstanceError):
        dataset.record_count = 0  # type: ignore[misc]


def test_no_global_random_state_mutation() -> None:
    dataset = _dataset()
    random.seed(999)
    state_before = random.getstate()
    bootstrap_session_cluster_estimates(dataset, config=BootstrapConfig(replicates=50, seed=1))
    state_after = random.getstate()
    assert state_before == state_after
    # Same sequence should continue.
    random.seed(999)
    expected = [random.random() for _ in range(3)]
    random.seed(999)
    bootstrap_session_cluster_estimates(dataset, config=BootstrapConfig(replicates=50, seed=1))
    actual = [random.random() for _ in range(3)]
    assert actual == expected


def test_privacy_safe_error_messages() -> None:
    # A manually constructed invalid dataset can trigger a BootstrapError in validation.
    bad = StatisticalDataset(
        record_count=1,
        session_count=1,
        player_count=1,
        sessions=(),
        players=("Secret Player",),
        attendance=(),
        outcomes=(),
        accounting_tolerance=ACCOUNTING_TOLERANCE,
        assumptions=(),
    )
    with pytest.raises(BootstrapError) as exc_info:
        bootstrap_session_cluster_estimates(bad)

    message = str(exc_info.value)
    assert "Secret Player" not in message
    assert "999" not in message


def test_existing_session_accounting_imbalance_preserved(monkeypatch: pytest.MonkeyPatch) -> None:
    # Dataset has a session with imbalance (within tolerance) - bootstrap must not rebalance.
    dataset = _dataset()
    june = next(s for s in dataset.sessions if s.session_date == date(2025, 6, 20))
    assert june.total_net_result == Decimal("0")  # actually balanced in this fixture
    # use a deliberately imbalanced dataset
    imbalanced = assemble_statistical_dataset(
        [
            CashGamePlayerResult(
                player="A", session_date=date(2025, 1, 1), net_result=Decimal("1.00")
            ),
            CashGamePlayerResult(
                player="B", session_date=date(2025, 1, 1), net_result=Decimal("-1.001")
            ),
        ]
    )
    [session] = imbalanced.sessions
    assert session.is_balanced is False
    assert session.total_net_result == Decimal("-0.001")

    def fake_choices(self: random.Random, population, k: int = 1):
        return [1]

    monkeypatch.setattr(random.Random, "choices", fake_choices)
    result = bootstrap_session_cluster_estimates(imbalanced, config=BootstrapConfig(replicates=2))
    # Estimation used the original outcomes as-is; no crash/rebalance. Observed means reflect actual values.
    a = _estimate(result, "A", "mean_net_per_attended_session")
    b = _estimate(result, "B", "mean_net_per_attended_session")
    assert a.observed_value == Decimal("1.00")
    assert b.observed_value == Decimal("-1.001")
    # Input dataset unchanged
    assert imbalanced.sessions[0].total_net_result == Decimal("-0.001")


def test_player_with_zero_observed_attendance() -> None:
    # Manually construct a dataset where a player is present but never attended.
    # (assemble_statistical_dataset would not produce this from canonical records,
    # but the public dataclass permits construction and the API must handle it safely.)
    dataset = StatisticalDataset(
        record_count=1,
        session_count=1,
        player_count=2,
        sessions=(
            SessionSummary(
                session_index=1,
                session_date=date(2025, 1, 1),
                player_count=1,
                total_net_result=Decimal("5"),
                accounting_imbalance=Decimal("5"),
                is_balanced=False,
            ),
        ),
        players=("A", "B"),
        attendance=(
            PlayerAttendance(
                player="A",
                sessions_attended=1,
                sessions_total=1,
                sessions_absent=0,
                attendance_rate=Decimal("1"),
            ),
            PlayerAttendance(
                player="B",
                sessions_attended=0,
                sessions_total=1,
                sessions_absent=1,
                attendance_rate=Decimal("0"),
            ),
        ),
        outcomes=(
            PlayerSessionOutcome(
                session_index=1,
                session_date=date(2025, 1, 1),
                player="A",
                attended=True,
                net_result=Decimal("5"),
            ),
            PlayerSessionOutcome(
                session_index=1,
                session_date=date(2025, 1, 1),
                player="B",
                attended=False,
                net_result=None,
            ),
        ),
        accounting_tolerance=ACCOUNTING_TOLERANCE,
        assumptions=(),
    )
    result = bootstrap_session_cluster_estimates(
        dataset, config=BootstrapConfig(replicates=10, seed=1)
    )
    b_mean = _estimate(result, "B", "mean_net_per_attended_session")
    b_wr = _estimate(result, "B", "session_win_rate")
    assert b_mean.observed_value is None
    assert b_mean.ci_lower is None and b_mean.ci_upper is None
    assert b_mean.insufficient_data is True
    assert b_mean.valid_replicates == 0
    assert b_mean.invalid_replicates == 10
    assert b_wr.observed_value is None
    assert b_wr.insufficient_data is True


def test_result_contains_config_and_assumptions() -> None:
    config = BootstrapConfig(replicates=10, seed=5, confidence_level=Decimal("0.90"))
    result = bootstrap_session_cluster_estimates(_dataset(), config=config)
    assert result.config == config
    assert result.method == "session_cluster_percentile_bootstrap"
    assert result.resampling_unit == "observed_session_cluster"
    assert result.session_count == 3
    assert result.player_count == 3
    assert result.assumptions == BOOTSTRAP_ASSUMPTIONS
    assert {a.code for a in result.assumptions} >= {
        "exchangeable_session_clusters",
        "session_cluster_dependence_preserved",
        "zero_attendance_replicates_excluded",
        "no_skill_causal_or_forecast_claim",
    }


def test_duplicate_session_indices_rejected() -> None:
    dataset = _dataset()
    tampered = replace(
        dataset,
        sessions=(dataset.sessions[0], dataset.sessions[0], dataset.sessions[2]),
    )
    with pytest.raises(BootstrapError, match="duplicate session indices"):
        bootstrap_session_cluster_estimates(tampered)


def test_duplicate_players_rejected() -> None:
    dataset = _dataset()
    tampered = replace(dataset, players=("Player A", "Player A", "Player C"))
    with pytest.raises(BootstrapError, match="players contain duplicates"):
        bootstrap_session_cluster_estimates(tampered)


def test_inconsistent_attendance_rejected() -> None:
    dataset = _dataset()
    attendance = tuple(
        replace(row, sessions_attended=1, sessions_absent=2) if row.player == "Player A" else row
        for row in dataset.attendance
    )
    tampered = replace(dataset, attendance=attendance)
    with pytest.raises(BootstrapError, match="attendance is inconsistent"):
        bootstrap_session_cluster_estimates(tampered)


def test_ambient_decimal_context_does_not_change_results() -> None:
    dataset = _dataset()
    config = BootstrapConfig(replicates=50, seed=4)
    expected = bootstrap_session_cluster_estimates(dataset, config=config)
    with localcontext() as context:
        context.prec = 6
        actual = bootstrap_session_cluster_estimates(dataset, config=config)
    assert actual == expected


def test_percentile_precision_large_nearly_equal_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Replicate means are two large, nearly equal values (61-digit span) and
    # the interpolation fraction has 60 digits. The exact interpolated result
    # needs ~121 significant digits; a span+8 precision bound (98) would
    # round it, so this fails if precision is undersized.
    lower_value = Decimal("1" + ("0" * 30) + "." + ("0" * 29) + "1")
    difference = Decimal("3" + ("0" * 30) + "." + ("0" * 29) + "3")
    with localcontext() as context:
        context.prec = 200
        upper_value = lower_value + difference
        alpha = Decimal("0." + ("1234567890" * 6))  # 60 digits
        confidence_level = Decimal("1") - Decimal(2) * alpha
        expected_lower = lower_value + difference * alpha
        expected_upper = lower_value + difference * (Decimal("1") - alpha)

    dataset = assemble_statistical_dataset(
        [
            CashGamePlayerResult(player="P", session_date=date(2025, 1, 1), net_result=lower_value),
            CashGamePlayerResult(player="P", session_date=date(2025, 1, 2), net_result=upper_value),
        ]
    )
    calls: list[int] = []

    def fake_choices(self: random.Random, population, k: int = 1):
        calls.append(1)
        return [1, 1] if len(calls) == 1 else [2, 2]

    monkeypatch.setattr(random.Random, "choices", fake_choices)
    result = bootstrap_session_cluster_estimates(
        dataset,
        config=BootstrapConfig(replicates=2, seed=0, confidence_level=confidence_level),
    )
    est = _estimate(result, "P", "mean_net_per_attended_session")
    assert est.ci_lower == expected_lower
    assert est.ci_upper == expected_upper


def test_percentile_precision_extreme_exponents(monkeypatch: pytest.MonkeyPatch) -> None:
    # Values combine 1E+100 with 1E-70 terms (171-digit span) and a 60-digit
    # fraction; the exact interpolated result needs ~231 significant digits.
    with localcontext() as context:
        context.prec = 600
        lower_value = Decimal("1E+100") + Decimal("1E-70")
        upper_value = lower_value + Decimal("1E-70")
        alpha = Decimal("0." + ("1234567890" * 6))
        confidence_level = Decimal("1") - Decimal(2) * alpha
        expected_lower = lower_value + (upper_value - lower_value) * alpha
        expected_upper = lower_value + (upper_value - lower_value) * (Decimal("1") - alpha)

    dataset = assemble_statistical_dataset(
        [
            CashGamePlayerResult(player="P", session_date=date(2025, 1, 1), net_result=lower_value),
            CashGamePlayerResult(player="P", session_date=date(2025, 1, 2), net_result=upper_value),
        ]
    )
    calls: list[int] = []

    def fake_choices(self: random.Random, population, k: int = 1):
        calls.append(1)
        return [1, 1] if len(calls) == 1 else [2, 2]

    monkeypatch.setattr(random.Random, "choices", fake_choices)
    result = bootstrap_session_cluster_estimates(
        dataset,
        config=BootstrapConfig(replicates=2, seed=0, confidence_level=confidence_level),
    )
    est = _estimate(result, "P", "mean_net_per_attended_session")
    assert est.ci_lower == expected_lower
    assert est.ci_upper == expected_upper


def test_non_integer_dataset_counts_rejected() -> None:
    dataset = _dataset()
    with pytest.raises(BootstrapError, match="session_count is inconsistent"):
        bootstrap_session_cluster_estimates(replace(dataset, session_count=3.0))  # type: ignore[arg-type]
    with pytest.raises(BootstrapError, match="player_count is inconsistent"):
        bootstrap_session_cluster_estimates(replace(dataset, player_count=True))


def test_session_summary_fields_do_not_affect_bootstrap_results() -> None:
    # Descriptive SessionSummary fields (date, per-session player_count,
    # totals, balance flag) are not used by the bootstrap computation, which
    # works from session indices and outcomes, so tampering with them cannot
    # change the result.
    dataset = _dataset()
    config = BootstrapConfig(replicates=20, seed=3)
    expected = bootstrap_session_cluster_estimates(dataset, config=config)
    tampered_sessions = tuple(
        replace(
            session,
            session_date=date(1999, 1, 1),
            player_count=99,
            total_net_result=Decimal("999"),
            accounting_imbalance=Decimal("999"),
            is_balanced=True,
        )
        for session in dataset.sessions
    )
    actual = bootstrap_session_cluster_estimates(
        replace(dataset, sessions=tampered_sessions), config=config
    )
    assert actual == expected
