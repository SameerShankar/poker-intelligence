from __future__ import annotations

import random
from dataclasses import FrozenInstanceError, replace
from datetime import date
from decimal import Decimal

import pytest

from poker_intelligence.analytics.descriptive import analyze_records
from poker_intelligence.models import CashGamePlayerResult
from poker_intelligence.statistics.assembly import (
    PlayerSessionOutcome,
    StatisticalDataset,
    assemble_statistical_dataset,
)
from poker_intelligence.statistics.bootstrap import (
    BootstrapConfig,
    BootstrapError,
    SessionGroupBootstrapResult,
    bootstrap_session_cluster_estimates,
    bootstrap_session_group_estimates,
)


def _records() -> list[CashGamePlayerResult]:
    # Synthetic only, hand-verifiable. Per-session functionals:
    # S1 2025-01-01: A +10, B -10, C 0 (break-even), D +6
    #   attended 4, wins 2 -> share 1/2; sorted [-10, 0, 6, 10] median 3;
    #   mean |net| = (10+10+0+6)/4 = 6.5
    # S2 2025-01-02: A -5, B +5
    #   share 1/2; median 0; mean |net| 5
    # S3 2025-01-03: A -7
    #   share 0; median -7; mean |net| 7
    # S4 2025-01-04: A +30, B +10, C -20, D -20
    #   share 1/2; sorted [-20, -20, 10, 30] median -5; mean |net| 20
    # Observed group estimands (equal session weights):
    #   mean win share = (1/2 + 1/2 + 0 + 1/2) / 4 = 0.375
    #   median of medians over [3, 0, -7, -5] = (-5 + 0) / 2 = -2.5
    #   mean of mean-abs = (6.5 + 5 + 7 + 20) / 4 = 9.625
    # Pooled win rate (attendance-weighted) = 5 wins / 11 observations.
    return [
        CashGamePlayerResult(player="A", session_date=date(2025, 1, 1), net_result=Decimal("10")),
        CashGamePlayerResult(player="B", session_date=date(2025, 1, 1), net_result=Decimal("-10")),
        CashGamePlayerResult(player="C", session_date=date(2025, 1, 1), net_result=Decimal("0")),
        CashGamePlayerResult(player="D", session_date=date(2025, 1, 1), net_result=Decimal("6")),
        CashGamePlayerResult(player="A", session_date=date(2025, 1, 2), net_result=Decimal("-5")),
        CashGamePlayerResult(player="B", session_date=date(2025, 1, 2), net_result=Decimal("5")),
        CashGamePlayerResult(player="A", session_date=date(2025, 1, 3), net_result=Decimal("-7")),
        CashGamePlayerResult(player="A", session_date=date(2025, 1, 4), net_result=Decimal("30")),
        CashGamePlayerResult(player="B", session_date=date(2025, 1, 4), net_result=Decimal("10")),
        CashGamePlayerResult(player="C", session_date=date(2025, 1, 4), net_result=Decimal("-20")),
        CashGamePlayerResult(player="D", session_date=date(2025, 1, 4), net_result=Decimal("-20")),
    ]


def _dataset() -> StatisticalDataset:
    return assemble_statistical_dataset(_records())


def _estimate(result: SessionGroupBootstrapResult, estimand: str):
    for estimate in result.estimates:
        if estimate.estimand == estimand:
            return estimate
    raise AssertionError(f"missing estimate for {estimand=}")


def test_observed_estimands_hand_calculated() -> None:
    result = bootstrap_session_group_estimates(
        _dataset(), config=BootstrapConfig(replicates=10, seed=0)
    )
    assert [e.estimand for e in result.estimates] == [
        "mean_session_win_share",
        "median_session_median_net_result",
        "mean_session_mean_abs_net_result",
    ]
    assert _estimate(result, "mean_session_win_share").observed_value == Decimal("0.375")
    assert _estimate(result, "median_session_median_net_result").observed_value == Decimal("-2.5")
    assert _estimate(result, "mean_session_mean_abs_net_result").observed_value == Decimal("9.625")
    for estimate in result.estimates:
        assert estimate.session_count == 4
        assert estimate.valid_replicates == 10
        assert estimate.invalid_replicates == 0
        assert estimate.insufficient_data is False
        assert estimate.ci_lower is not None and estimate.ci_upper is not None
        assert estimate.ci_lower <= estimate.ci_upper


def test_session_equal_weighting_differs_from_pooled_rate() -> None:
    records = _records()
    result = bootstrap_session_group_estimates(
        assemble_statistical_dataset(records), config=BootstrapConfig(replicates=10)
    )
    win_share = _estimate(result, "mean_session_win_share")

    pooled = analyze_records(records).overall.winning_observation_rate
    assert pooled == Decimal(5) / Decimal(11)
    assert win_share.observed_value == Decimal("0.375")
    assert win_share.observed_value != pooled


def test_break_even_in_denominator_not_a_win() -> None:
    # S1: two break-evens -> win share 0, median 0, mean-abs 0.
    # S2: +10 / -10 -> win share 1/2, median 0, mean-abs 10.
    records = [
        CashGamePlayerResult(player="A", session_date=date(2025, 2, 1), net_result=Decimal("0")),
        CashGamePlayerResult(player="B", session_date=date(2025, 2, 1), net_result=Decimal("0")),
        CashGamePlayerResult(player="A", session_date=date(2025, 2, 2), net_result=Decimal("10")),
        CashGamePlayerResult(player="B", session_date=date(2025, 2, 2), net_result=Decimal("-10")),
    ]
    result = bootstrap_session_group_estimates(
        assemble_statistical_dataset(records), config=BootstrapConfig(replicates=10)
    )
    assert _estimate(result, "mean_session_win_share").observed_value == Decimal("0.25")
    assert _estimate(result, "median_session_median_net_result").observed_value == Decimal("0")
    assert _estimate(result, "mean_session_mean_abs_net_result").observed_value == Decimal("5")


def test_repeated_session_draws_count_with_multiplicity(monkeypatch: pytest.MonkeyPatch) -> None:
    dataset = _dataset()
    calls: list[int] = []

    def fake_choices(self: random.Random, population, k: int = 1):
        assert list(population) == [1, 2, 3, 4]
        assert k == 4
        calls.append(1)
        # r1: session 1 four times -> (win share 1/2, median 3, mean-abs 6.5)
        # r2: session 2 four times -> (win share 1/2, median 0, mean-abs 5)
        return [1, 1, 1, 1] if len(calls) == 1 else [2, 2, 2, 2]

    monkeypatch.setattr(random.Random, "choices", fake_choices)
    result = bootstrap_session_group_estimates(
        dataset, config=BootstrapConfig(replicates=2, seed=0)
    )

    win_share = _estimate(result, "mean_session_win_share")
    assert win_share.ci_lower == win_share.ci_upper == Decimal("0.5")

    median_est = _estimate(result, "median_session_median_net_result")
    # Percentiles over [0, 3] at 95%: lower 0 + 3*0.025, upper 0 + 3*0.975.
    assert median_est.ci_lower == Decimal("0.075")
    assert median_est.ci_upper == Decimal("2.925")

    mean_abs = _estimate(result, "mean_session_mean_abs_net_result")
    # Percentiles over [5, 6.5]: 5 + 1.5*0.025 and 5 + 1.5*0.975.
    assert mean_abs.ci_lower == Decimal("5.0375")
    assert mean_abs.ci_upper == Decimal("6.4625")


def test_deterministic_for_identical_seed_and_config() -> None:
    dataset = _dataset()
    config = BootstrapConfig(replicates=100, seed=42)
    first = bootstrap_session_group_estimates(dataset, config=config)
    second = bootstrap_session_group_estimates(dataset, config=config)
    assert first == second

    other = bootstrap_session_group_estimates(
        dataset, config=BootstrapConfig(replicates=100, seed=43)
    )
    assert [e.observed_value for e in first.estimates] == [
        e.observed_value for e in other.estimates
    ]
    assert first.estimates != other.estimates


def test_no_global_random_state_mutation() -> None:
    dataset = _dataset()
    random.seed(999)
    state_before = random.getstate()
    bootstrap_session_group_estimates(dataset, config=BootstrapConfig(replicates=20, seed=1))
    assert random.getstate() == state_before


def test_no_mutation_of_input_dataset() -> None:
    dataset = _dataset()
    bootstrap_session_group_estimates(dataset, config=BootstrapConfig(replicates=20, seed=3))
    assert dataset == _dataset()
    with pytest.raises(FrozenInstanceError):
        dataset.session_count = 0  # type: ignore[misc]


def test_empty_dataset_rejected() -> None:
    empty = assemble_statistical_dataset([])
    with pytest.raises(BootstrapError, match="at least one observed session"):
        bootstrap_session_group_estimates(empty)


def test_single_session_observed_without_interval() -> None:
    records = [
        CashGamePlayerResult(player="A", session_date=date(2025, 3, 1), net_result=Decimal("10")),
        CashGamePlayerResult(player="B", session_date=date(2025, 3, 1), net_result=Decimal("-10")),
    ]
    result = bootstrap_session_group_estimates(
        assemble_statistical_dataset(records),
        config=BootstrapConfig(replicates=50, seed=0),
    )
    assert _estimate(result, "mean_session_win_share").observed_value == Decimal("0.5")
    assert _estimate(result, "median_session_median_net_result").observed_value == Decimal("0")
    assert _estimate(result, "mean_session_mean_abs_net_result").observed_value == Decimal("10")
    for estimate in result.estimates:
        assert estimate.ci_lower is None and estimate.ci_upper is None
        assert estimate.insufficient_data is True
        assert estimate.valid_replicates == 50
        assert estimate.invalid_replicates == 0
        assert estimate.session_count == 1


def test_single_replicate_no_interval() -> None:
    result = bootstrap_session_group_estimates(
        _dataset(), config=BootstrapConfig(replicates=1, seed=0)
    )
    for estimate in result.estimates:
        assert estimate.observed_value is not None
        assert estimate.ci_lower is None and estimate.ci_upper is None
        assert estimate.insufficient_data is True
        assert estimate.valid_replicates == 1


def test_decimal_precision_beyond_default_context() -> None:
    high = Decimal("1." + ("0" * 40) + "1")  # 42 significant digits
    records = [
        CashGamePlayerResult(player="P", session_date=date(2025, 4, 1), net_result=high),
        CashGamePlayerResult(player="P", session_date=date(2025, 4, 2), net_result=Decimal("2.00")),
    ]
    result = bootstrap_session_group_estimates(
        assemble_statistical_dataset(records),
        config=BootstrapConfig(replicates=20, seed=7),
    )
    # (high + 2.00) / 2 = 1.5 + 5e-42 exactly; not rounded at 28 digits.
    expected = Decimal("1.5" + ("0" * 40) + "5")
    assert _estimate(result, "median_session_median_net_result").observed_value == expected
    assert _estimate(result, "mean_session_mean_abs_net_result").observed_value == expected
    assert _estimate(result, "mean_session_win_share").observed_value == Decimal("1")


def test_result_metadata_and_assumptions() -> None:
    config = BootstrapConfig(replicates=10, seed=5, confidence_level=Decimal("0.90"))
    result = bootstrap_session_group_estimates(_dataset(), config=config)
    assert result.config == config
    assert result.method == "session_cluster_percentile_bootstrap"
    assert result.resampling_unit == "session"
    assert result.session_count == 4
    assert result.player_count == 4
    assert {a.code for a in result.assumptions} >= {
        "exchangeable_session_clusters",
        "session_equal_weighting",
        "zero_sum_no_group_mean",
        "median_estimator_instability",
        "magnitude_not_risk_or_skill",
    }


def test_invalid_config_rejected() -> None:
    dataset = _dataset()
    with pytest.raises(BootstrapError, match="replicates must be at least 1"):
        bootstrap_session_group_estimates(dataset, config=BootstrapConfig(replicates=0))
    with pytest.raises(BootstrapError, match="replicates must be an integer"):
        bootstrap_session_group_estimates(dataset, config=BootstrapConfig(replicates=True))
    with pytest.raises(BootstrapError, match="confidence_level"):
        bootstrap_session_group_estimates(
            dataset, config=BootstrapConfig(confidence_level=Decimal("1"))
        )
    with pytest.raises(BootstrapError, match="dataset must be a StatisticalDataset"):
        bootstrap_session_group_estimates(None)  # type: ignore[arg-type]


def test_tampered_dataset_rejected() -> None:
    dataset = _dataset()
    result_config = BootstrapConfig(replicates=10)

    # Duplicate session index (session 2 replaced by a copy of session 1).
    duplicate_sessions = replace(
        dataset,
        sessions=(dataset.sessions[0], dataset.sessions[0], *dataset.sessions[2:]),
    )
    with pytest.raises(BootstrapError, match="duplicate session indices"):
        bootstrap_session_group_estimates(duplicate_sessions, config=result_config)

    # One session with no attendees: every outcome in session 1 absent.
    no_attendee_outcomes = tuple(
        PlayerSessionOutcome(
            session_index=outcome.session_index,
            session_date=outcome.session_date,
            player=outcome.player,
            attended=False,
            net_result=None,
        )
        if outcome.session_index == 1
        else outcome
        for outcome in dataset.outcomes
    )
    with pytest.raises(BootstrapError, match="at least one attended player"):
        bootstrap_session_group_estimates(
            replace(dataset, outcomes=no_attendee_outcomes), config=result_config
        )

    # Missing outcome row (count inconsistent with sessions x players).
    with pytest.raises(BootstrapError, match="inconsistent with session/player counts"):
        bootstrap_session_group_estimates(
            replace(dataset, outcomes=dataset.outcomes[:-1]), config=result_config
        )


def test_player_level_bootstrap_behavior_unchanged() -> None:
    # The shared draw helper must not change Stage 4A.2 player-level results.
    dataset = _dataset()
    config = BootstrapConfig(replicates=50, seed=11)
    first = bootstrap_session_cluster_estimates(dataset, config=config)
    second = bootstrap_session_cluster_estimates(dataset, config=config)
    assert first == second
    assert {e.estimand for e in first.estimates} == {
        "mean_net_per_attended_session",
        "session_win_rate",
    }
    assert first.method == "session_cluster_percentile_bootstrap"
    assert first.resampling_unit == "observed_session_cluster"
