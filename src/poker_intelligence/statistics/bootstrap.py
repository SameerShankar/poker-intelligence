"""Session-cluster bootstrap estimates for cash-game statistical datasets.

This module provides deterministic, nonparametric bootstrap uncertainty estimates
from an existing :class:`~poker_intelligence.statistics.assembly.StatisticalDataset`.
It performs no file I/O, database access, plotting, or global random-state mutation.

Statistical interpretation (important):
- Observed sessions are treated as approximately exchangeable resampling clusters.
- Resampling is done at the complete-session level to preserve within-session
  dependence and approximately zero-sum session structure.
- Repeated selection of the same original session is a separate bootstrap draw.
- Temporal dependence, game-condition changes, and selection effects may violate
  exchangeability; intervals are approximate.
- Unequal attendance means players have different uncertainty; sparse-attendance
  players may have unstable or degenerate intervals.
- Replicates where a player has zero attended draws are invalid for that player's
  estimand and are excluded from that player's interval (counts are reported).
- Percentile intervals can have poor coverage for small samples, skewed
  distributions, or extreme win rates.
- Intervals do not establish skill, causal effects, or future profitability.
- Only observed sessions represented by the dataset are resampled; existing
  session accounting imbalances are preserved.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from decimal import Decimal, localcontext

from poker_intelligence.statistics.assembly import (
    PlayerAttendance,
    StatisticalAssumption,
    StatisticalDataset,
)

_DECIMAL_ZERO = Decimal("0")
_DECIMAL_ONE = Decimal("1")
_MEAN_ESTIMAND = "mean_net_per_attended_session"
_WIN_RATE_ESTIMAND = "session_win_rate"
_METHOD = "session_cluster_percentile_bootstrap"
_RESAMPLING_UNIT = "observed_session_cluster"
_MEAN_SESSION_WIN_SHARE_ESTIMAND = "mean_session_win_share"
_MEDIAN_SESSION_MEDIAN_ESTIMAND = "median_session_median_net_result"
_MEAN_SESSION_MEAN_ABS_ESTIMAND = "mean_session_mean_abs_net_result"
_GROUP_RESAMPLING_UNIT = "session"

SESSION_GROUP_ESTIMANDS: tuple[str, ...] = (
    _MEAN_SESSION_WIN_SHARE_ESTIMAND,
    _MEDIAN_SESSION_MEDIAN_ESTIMAND,
    _MEAN_SESSION_MEAN_ABS_ESTIMAND,
)


class BootstrapError(ValueError):
    """Raised when bootstrap configuration or dataset input is invalid."""


@dataclass(frozen=True, slots=True)
class BootstrapConfig:
    """Configuration for session-cluster percentile bootstrap.

    ``replicates`` is the number of bootstrap resamples. ``confidence_level`` is
    a Decimal in the open interval (0, 1). ``seed`` initializes a local RNG;
    the same dataset and config produce the same result.
    """

    replicates: int = 2000
    confidence_level: Decimal = Decimal("0.95")
    seed: int = 0


@dataclass(frozen=True, slots=True)
class BootstrapEstimate:
    """Bootstrap estimate for one player and one estimand.

    ``observed_value`` and confidence bounds are ``None`` when no valid estimate
    is available. ``insufficient_data`` is true when the player had no observed
    attendance or when fewer than two valid bootstrap replicates were available.
    Confidence intervals are conditional on replicates where the player attended
    at least one drawn session.
    """

    player: str
    estimand: str
    sessions_attended_observed: int
    sessions_total_observed: int
    observed_value: Decimal | None
    ci_lower: Decimal | None
    ci_upper: Decimal | None
    confidence_level: Decimal
    valid_replicates: int
    invalid_replicates: int
    insufficient_data: bool


@dataclass(frozen=True, slots=True)
class BootstrapResult:
    """Deterministic result of session-cluster bootstrap estimation."""

    config: BootstrapConfig
    method: str
    resampling_unit: str
    session_count: int
    player_count: int
    estimates: tuple[BootstrapEstimate, ...]
    assumptions: tuple[StatisticalAssumption, ...]


@dataclass(frozen=True, slots=True)
class SessionGroupEstimate:
    """Bootstrap estimate for one session-level group estimand.

    ``insufficient_data`` is true when no confidence interval is reported:
    fewer than two observed sessions (every replicate would be identical) or
    fewer than two bootstrap replicates.
    """

    estimand: str
    observed_value: Decimal | None
    ci_lower: Decimal | None
    ci_upper: Decimal | None
    confidence_level: Decimal
    valid_replicates: int
    invalid_replicates: int
    session_count: int
    insufficient_data: bool


@dataclass(frozen=True, slots=True)
class SessionGroupBootstrapResult:
    """Deterministic result of session-level group bootstrap estimation."""

    config: BootstrapConfig
    method: str
    resampling_unit: str
    session_count: int
    player_count: int
    estimates: tuple[SessionGroupEstimate, ...]
    assumptions: tuple[StatisticalAssumption, ...]


BOOTSTRAP_ASSUMPTIONS: tuple[StatisticalAssumption, ...] = (
    StatisticalAssumption(
        code="exchangeable_session_clusters",
        description=(
            "Observed sessions are treated as approximately exchangeable clusters for "
            "resampling; temporal dependence or game-condition changes may violate this."
        ),
    ),
    StatisticalAssumption(
        code="session_cluster_dependence_preserved",
        description=(
            "Each bootstrap draw resamples complete observed sessions with replacement, "
            "preserving within-session dependence and observed attendance/outcome structure."
        ),
    ),
    StatisticalAssumption(
        code="unequal_attendance_uncertainty",
        description=(
            "Players attend different numbers of sessions; sparse-attendance players can "
            "have unstable or degenerate uncertainty estimates."
        ),
    ),
    StatisticalAssumption(
        code="zero_attendance_replicates_excluded",
        description=(
            "A bootstrap replicate is invalid for a player estimand when that player "
            "attends zero drawn sessions; such replicates are excluded and counted."
        ),
    ),
    StatisticalAssumption(
        code="percentile_interval_limitations",
        description=(
            "Two-sided percentile intervals are approximate and can have poor coverage "
            "for small samples, skewed distributions, or extreme win rates."
        ),
    ),
    StatisticalAssumption(
        code="no_skill_causal_or_forecast_claim",
        description=(
            "Bootstrap intervals describe resampling uncertainty for observed summaries; "
            "they do not establish skill, causal effects, or future profitability."
        ),
    ),
    StatisticalAssumption(
        code="observed_sessions_only",
        description=(
            "Only observed sessions represented in the dataset are resampled; unobserved "
            "sessions are unknown and existing session accounting imbalances are preserved."
        ),
    ),
)

GROUP_BOOTSTRAP_ASSUMPTIONS: tuple[StatisticalAssumption, ...] = (
    StatisticalAssumption(
        code="exchangeable_session_clusters",
        description=(
            "Observed sessions are treated as approximately exchangeable clusters for "
            "resampling; temporal dependence or game-condition changes may violate this."
        ),
    ),
    StatisticalAssumption(
        code="session_equal_weighting",
        description=(
            "Each session receives equal weight in group estimands regardless of "
            "attendance; this differs from pooled player-session rates, which weight "
            "sessions by their number of attended player outcomes."
        ),
    ),
    StatisticalAssumption(
        code="zero_sum_no_group_mean",
        description=(
            "Session totals are approximately zero-sum, so an overall mean net result "
            "would be near zero by accounting construction; no group mean-profit "
            "estimand is reported."
        ),
    ),
    StatisticalAssumption(
        code="median_estimator_instability",
        description=(
            "The median-of-medians estimand and its interval can be unstable when "
            "the number of observed sessions is small."
        ),
    ),
    StatisticalAssumption(
        code="magnitude_not_risk_or_skill",
        description=(
            "Mean absolute net result describes outcome magnitude only; it is not "
            "risk-adjusted performance, skill, a causal effect, or a forecast."
        ),
    ),
    StatisticalAssumption(
        code="observed_sessions_only",
        description=(
            "Only observed sessions represented in the dataset are resampled; unobserved "
            "sessions are unknown and existing session accounting imbalances are preserved."
        ),
    ),
)


def _decimal_sum_exact(values: list[Decimal]) -> Decimal:
    """Sum Decimal values without applying the active context's precision limit."""

    if not values:
        return _DECIMAL_ZERO
    if len(values) == 1:
        return values[0]

    min_exponent = min(int(value.as_tuple().exponent) for value in values)
    max_adjusted = max((value.adjusted() if value != _DECIMAL_ZERO else 0) for value in values)
    carry_digits = len(str(len(values) - 1))
    precision = max(max_adjusted - min_exponent + 1 + carry_digits, 1)
    with localcontext() as context:
        context.prec = max(context.prec, precision)
        total = sum(values, _DECIMAL_ZERO)
    return total


def _validate_config(config: BootstrapConfig) -> BootstrapConfig:
    if not isinstance(config, BootstrapConfig):
        raise BootstrapError("config must be a BootstrapConfig instance")

    replicates = config.replicates
    if isinstance(replicates, bool) or not isinstance(replicates, int):
        raise BootstrapError("replicates must be an integer")
    if replicates < 1:
        raise BootstrapError("replicates must be at least 1")

    seed = config.seed
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise BootstrapError("seed must be an integer")

    confidence_level = config.confidence_level
    if (
        isinstance(confidence_level, bool)
        or not isinstance(confidence_level, Decimal)
        or not confidence_level.is_finite()
    ):
        raise BootstrapError("confidence_level must be a finite Decimal")
    if not (_DECIMAL_ZERO < confidence_level < _DECIMAL_ONE):
        raise BootstrapError("confidence_level must be between 0 and 1 (exclusive)")

    return config


def _validate_dataset(dataset: StatisticalDataset) -> StatisticalDataset:
    if not isinstance(dataset, StatisticalDataset):
        raise BootstrapError("dataset must be a StatisticalDataset instance")
    if isinstance(dataset.session_count, bool) or not isinstance(dataset.session_count, int):
        raise BootstrapError("dataset session_count is inconsistent with sessions")
    if isinstance(dataset.player_count, bool) or not isinstance(dataset.player_count, int):
        raise BootstrapError("dataset player_count is inconsistent with players")
    if dataset.session_count < 1 or len(dataset.sessions) < 1:
        raise BootstrapError("dataset must contain at least one observed session")
    if dataset.player_count < 1 or len(dataset.players) < 1:
        raise BootstrapError("dataset must contain at least one player")
    if dataset.session_count != len(dataset.sessions):
        raise BootstrapError("dataset session_count is inconsistent with sessions")
    if dataset.player_count != len(dataset.players):
        raise BootstrapError("dataset player_count is inconsistent with players")
    session_indices = [session.session_index for session in dataset.sessions]
    if len(set(session_indices)) != len(session_indices):
        raise BootstrapError("dataset sessions contain duplicate session indices")
    if len(set(dataset.players)) != len(dataset.players):
        raise BootstrapError("dataset players contain duplicates")
    return dataset


def _build_session_outcomes(
    dataset: StatisticalDataset,
) -> dict[int, dict[str, tuple[bool, Decimal | None]]]:
    """Index outcomes as session_index -> player -> (attended, net_result).

    This uses the assembled dataset directly and does not reassemble or mutate it.
    """

    session_indices = {session.session_index for session in dataset.sessions}
    players = set(dataset.players)
    by_session: dict[int, dict[str, tuple[bool, Decimal | None]]] = {
        index: {} for index in session_indices
    }

    expected_outcomes = dataset.session_count * dataset.player_count
    if len(dataset.outcomes) != expected_outcomes:
        raise BootstrapError("dataset outcomes are inconsistent with session/player counts")

    for outcome in dataset.outcomes:
        session_map = by_session.get(outcome.session_index)
        if session_map is None or outcome.player not in players:
            raise BootstrapError("dataset outcomes are inconsistent with sessions or players")
        if outcome.player in session_map:
            raise BootstrapError("dataset outcomes contain duplicate player/session entries")
        if outcome.attended:
            if not isinstance(outcome.net_result, Decimal) or not outcome.net_result.is_finite():
                raise BootstrapError("dataset outcomes contain an invalid attended net_result")
        else:
            if outcome.net_result is not None:
                raise BootstrapError("dataset outcomes contain an invalid absent net_result")
        session_map[outcome.player] = (outcome.attended, outcome.net_result)

    for session_index in session_indices:
        if len(by_session[session_index]) != dataset.player_count:
            raise BootstrapError("dataset outcomes are missing player/session entries")

    return by_session


def _observed_attended_sessions(
    dataset: StatisticalDataset,
) -> dict[str, tuple[int, list[Decimal]]]:
    """Return observed attended session counts and attended net results by player."""

    observed: dict[str, tuple[int, list[Decimal]]] = {player: (0, []) for player in dataset.players}
    players = set(dataset.players)
    session_indices = {session.session_index for session in dataset.sessions}

    for outcome in dataset.outcomes:
        if outcome.session_index not in session_indices or outcome.player not in players:
            raise BootstrapError("dataset outcomes are inconsistent with sessions or players")
        if not outcome.attended:
            continue
        if not isinstance(outcome.net_result, Decimal) or not outcome.net_result.is_finite():
            raise BootstrapError("dataset outcomes contain an invalid attended net_result")
        count, values = observed[outcome.player]
        values.append(outcome.net_result)
        observed[outcome.player] = (count + 1, values)

    # If attendance metadata is present, it must describe every player exactly
    # once and agree with the outcomes; inconsistent metadata is rejected
    # rather than silently ignored.
    if dataset.attendance:
        attendance_by_player: dict[str, PlayerAttendance] = {}
        for row in dataset.attendance:
            if row.player not in players or row.player in attendance_by_player:
                raise BootstrapError("dataset attendance is inconsistent with players")
            attendance_by_player[row.player] = row
        if set(attendance_by_player) != players:
            raise BootstrapError("dataset attendance is inconsistent with players")
        for player in dataset.players:
            row = attendance_by_player[player]
            if (
                row.sessions_total != dataset.session_count
                or row.sessions_attended < 0
                or row.sessions_attended > row.sessions_total
                or row.sessions_absent != row.sessions_total - row.sessions_attended
            ):
                raise BootstrapError("dataset attendance is inconsistent with sessions")
            count, values = observed[player]
            if row.sessions_attended != count:
                raise BootstrapError("dataset attendance is inconsistent with outcomes")
            observed[player] = (count, values)

    return observed


def _divide(numerator: Decimal, denominator: int) -> Decimal:
    """Divide with precision independent of the caller's Decimal context.

    Precision is sized from the numerator's digit count (plus denominator
    digits and guard digits, minimum 50) so results are reproducible across
    ambient context settings and do not silently lose significant digits of
    terminating quotients.
    """

    precision = max(
        50,
        len(numerator.as_tuple().digits) + len(str(abs(denominator))) + 8,
    )
    with localcontext() as context:
        context.prec = precision
        return numerator / Decimal(denominator)


def _mean(values: list[Decimal]) -> Decimal:
    return _divide(_decimal_sum_exact(values), len(values))


def _session_win_rate(values: list[Decimal]) -> Decimal:
    wins = sum(1 for value in values if value > _DECIMAL_ZERO)
    return _divide(Decimal(wins), len(values))


def _percentile_linear_interpolated(sorted_values: list[Decimal], quantile: Decimal) -> Decimal:
    """Interpolate a percentile with deterministic linear interpolation.

    ``quantile`` must be in [0, 1]. The index is ``(n - 1) * quantile`` in the
    sorted sample. When interpolation is needed, the fractional weight is computed
    with local Decimal precision sized to represent the index exactly and avoid
    accidental float rounding.
    """

    if not sorted_values:
        raise BootstrapError("cannot compute a percentile from no values")
    if quantile < _DECIMAL_ZERO or quantile > _DECIMAL_ONE:
        raise BootstrapError("quantile must be between 0 and 1")

    if len(sorted_values) == 1:
        return sorted_values[0]

    upper_index = len(sorted_values) - 1
    # Compute (n-1)*quantile exactly as Decimal, with precision sized to the
    # quantile's own digits so the result does not depend on ambient context.
    with localcontext() as context:
        context.prec = max(
            50,
            len(quantile.as_tuple().digits) + len(str(upper_index)) + 8,
        )
        position = Decimal(upper_index) * quantile
        lower = int(position)  # truncation toward zero; position is non-negative
        if lower < 0:
            lower = 0
        if lower >= upper_index:
            return sorted_values[upper_index]
        # Exact fractional part at current precision.
        fraction = position - Decimal(lower)
        if fraction == _DECIMAL_ZERO:
            return sorted_values[lower]
        upper = lower + 1
        lower_value = sorted_values[lower]
        upper_value = sorted_values[upper]
        # Size precision for exact interpolation arithmetic. The exact result
        # can require up to ~2*span+4 significant digits: (upper-lower) may
        # span the operands' full exponent range under cancellation, the
        # product may add the fraction's full digit span, and adding back the
        # lower value may span both. 2*span+8 (minimum 50) covers each
        # intermediate exactly, including extreme exponents.
        values = [lower_value, upper_value, fraction, _DECIMAL_ONE - fraction]
        min_exponent = min(int(value.as_tuple().exponent) for value in values)
        max_adjusted = max((value.adjusted() if value != _DECIMAL_ZERO else 0) for value in values)
        span = max(max_adjusted - min_exponent, 0)
        precision = max(2 * span + 8, 50)
        context.prec = precision
        return lower_value + (upper_value - lower_value) * fraction


def _confidence_interval(
    values: list[Decimal],
    *,
    confidence_level: Decimal,
) -> tuple[Decimal | None, Decimal | None]:
    if len(values) < 2:
        return (None, None)

    sorted_values = sorted(values)
    # Alpha arithmetic uses context-independent precision sized to the
    # confidence level's own digits.
    with localcontext() as context:
        context.prec = max(50, len(confidence_level.as_tuple().digits) + 8)
        alpha = (_DECIMAL_ONE - confidence_level) / Decimal(2)
        upper_quantile = _DECIMAL_ONE - alpha
    lower = _percentile_linear_interpolated(sorted_values, alpha)
    upper = _percentile_linear_interpolated(sorted_values, upper_quantile)
    return (lower, upper)


def _empty_estimate(
    *,
    player: str,
    estimand: str,
    sessions_attended_observed: int,
    sessions_total_observed: int,
    confidence_level: Decimal,
    replicates: int,
    insufficient_data: bool,
) -> BootstrapEstimate:
    return BootstrapEstimate(
        player=player,
        estimand=estimand,
        sessions_attended_observed=sessions_attended_observed,
        sessions_total_observed=sessions_total_observed,
        observed_value=None,
        ci_lower=None,
        ci_upper=None,
        confidence_level=confidence_level,
        valid_replicates=0,
        invalid_replicates=replicates,
        insufficient_data=insufficient_data,
    )


def _generate_session_draws(
    session_indices: list[int], *, replicates: int, seed: int
) -> list[list[int]]:
    """Generate bootstrap draw sequences with a local RNG.

    Each of the ``replicates`` draws selects ``len(session_indices)`` session
    indices with replacement; duplicates are allowed and meaningful. The draw
    sequence depends only on the population order, replicate count, and seed.
    """

    rng = random.Random(seed)
    return [rng.choices(session_indices, k=len(session_indices)) for _ in range(replicates)]


def bootstrap_session_cluster_estimates(
    dataset: StatisticalDataset,
    *,
    config: BootstrapConfig | None = None,
) -> BootstrapResult:
    """Estimate player-level uncertainty with session-cluster bootstrap.

    The input dataset is used directly. Bootstrap draws sample observed session
    clusters with replacement; repeated draws of the same original session are
    separate replicates. Absences remain absent and attended zero results remain
    attended zero results.

    Returns:
        A frozen ``BootstrapResult`` with deterministic player/estimand ordering.

    Raises:
        BootstrapError: If configuration or dataset input is invalid.
    """

    resolved_config = _validate_config(config or BootstrapConfig())
    validated_dataset = _validate_dataset(dataset)
    session_outcomes = _build_session_outcomes(validated_dataset)
    observed = _observed_attended_sessions(validated_dataset)

    session_indices = [session.session_index for session in validated_dataset.sessions]
    if len(session_indices) != validated_dataset.session_count:
        raise BootstrapError("dataset sessions are inconsistent with session_count")

    replicates = resolved_config.replicates

    # Precompute replicate draw sequences once for determinism and consistency.
    # Each draw is a session index; duplicates are allowed and meaningful.
    draws = _generate_session_draws(
        session_indices, replicates=replicates, seed=resolved_config.seed
    )

    estimates: list[BootstrapEstimate] = []
    for player in validated_dataset.players:
        sessions_attended_observed, attended_values = observed.get(player, (0, []))
        sessions_total_observed = validated_dataset.session_count

        if sessions_attended_observed == 0:
            for estimand in (_MEAN_ESTIMAND, _WIN_RATE_ESTIMAND):
                estimates.append(
                    _empty_estimate(
                        player=player,
                        estimand=estimand,
                        sessions_attended_observed=sessions_attended_observed,
                        sessions_total_observed=sessions_total_observed,
                        confidence_level=resolved_config.confidence_level,
                        replicates=replicates,
                        insufficient_data=True,
                    )
                )
            continue

        observed_mean = _mean(attended_values)
        observed_win_rate = _session_win_rate(attended_values)

        mean_replicates: list[Decimal] = []
        win_rate_replicates: list[Decimal] = []
        invalid_replicates = 0

        for replicate_draws in draws:
            replicate_attended_values: list[Decimal] = []
            for session_index in replicate_draws:
                attended, net_result = session_outcomes[session_index][player]
                if not attended:
                    continue
                if net_result is None or not isinstance(net_result, Decimal):
                    raise BootstrapError("dataset outcomes contain an invalid attended net_result")
                replicate_attended_values.append(net_result)

            if not replicate_attended_values:
                invalid_replicates += 1
                continue

            mean_replicates.append(_mean(replicate_attended_values))
            win_rate_replicates.append(_session_win_rate(replicate_attended_values))

        valid_replicates = replicates - invalid_replicates
        mean_ci_lower, mean_ci_upper = _confidence_interval(
            mean_replicates,
            confidence_level=resolved_config.confidence_level,
        )
        win_ci_lower, win_ci_upper = _confidence_interval(
            win_rate_replicates,
            confidence_level=resolved_config.confidence_level,
        )

        estimates.append(
            BootstrapEstimate(
                player=player,
                estimand=_MEAN_ESTIMAND,
                sessions_attended_observed=sessions_attended_observed,
                sessions_total_observed=sessions_total_observed,
                observed_value=observed_mean,
                ci_lower=mean_ci_lower,
                ci_upper=mean_ci_upper,
                confidence_level=resolved_config.confidence_level,
                valid_replicates=valid_replicates,
                invalid_replicates=invalid_replicates,
                insufficient_data=valid_replicates < 2,
            )
        )
        estimates.append(
            BootstrapEstimate(
                player=player,
                estimand=_WIN_RATE_ESTIMAND,
                sessions_attended_observed=sessions_attended_observed,
                sessions_total_observed=sessions_total_observed,
                observed_value=observed_win_rate,
                ci_lower=win_ci_lower,
                ci_upper=win_ci_upper,
                confidence_level=resolved_config.confidence_level,
                valid_replicates=valid_replicates,
                invalid_replicates=invalid_replicates,
                insufficient_data=valid_replicates < 2,
            )
        )

    return BootstrapResult(
        config=resolved_config,
        method=_METHOD,
        resampling_unit=_RESAMPLING_UNIT,
        session_count=validated_dataset.session_count,
        player_count=validated_dataset.player_count,
        estimates=tuple(estimates),
        assumptions=BOOTSTRAP_ASSUMPTIONS,
    )


def _median_decimal(values: list[Decimal]) -> Decimal:
    """Median of a non-empty Decimal list; even counts average the middle two."""

    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[middle]
    return _divide(_decimal_sum_exact([ordered[middle - 1], ordered[middle]]), 2)


def _session_functionals(
    values_by_session: list[list[Decimal]],
) -> tuple[list[Decimal], list[Decimal], list[Decimal]]:
    """Per-session win shares, medians, and mean absolute results."""

    win_shares: list[Decimal] = []
    medians: list[Decimal] = []
    mean_absolutes: list[Decimal] = []
    for values in values_by_session:
        wins = sum(1 for value in values if value > _DECIMAL_ZERO)
        win_shares.append(_divide(Decimal(wins), len(values)))
        medians.append(_median_decimal(values))
        mean_absolutes.append(
            _divide(_decimal_sum_exact([value.copy_abs() for value in values]), len(values))
        )
    return win_shares, medians, mean_absolutes


def _group_estimand_values(
    win_shares: list[Decimal],
    medians: list[Decimal],
    mean_absolutes: list[Decimal],
) -> tuple[Decimal, Decimal, Decimal]:
    """Combine per-session functionals into the three group estimands."""

    return (
        _divide(_decimal_sum_exact(win_shares), len(win_shares)),
        _median_decimal(medians),
        _divide(_decimal_sum_exact(mean_absolutes), len(mean_absolutes)),
    )


def bootstrap_session_group_estimates(
    dataset: StatisticalDataset,
    *,
    config: BootstrapConfig | None = None,
) -> SessionGroupBootstrapResult:
    """Estimate session-level group summaries with session-cluster bootstrap.

    The three estimands weight every observed session equally, regardless of
    attendance (see ``GROUP_BOOTSTRAP_ASSUMPTIONS``). Each bootstrap replicate
    resamples complete sessions with replacement — exactly as many draws as
    observed sessions, repeated draws counted repeatedly — and recalculates
    all three estimands. Every drawn session contains at least one attended
    player in a valid assembled dataset, so every replicate is valid; with
    fewer than two observed sessions no interval is reported because every
    replicate would be identical.

    Returns:
        A frozen ``SessionGroupBootstrapResult`` with estimands in
        ``SESSION_GROUP_ESTIMANDS`` order.

    Raises:
        BootstrapError: If configuration or dataset input is invalid.
    """

    resolved_config = _validate_config(config or BootstrapConfig())
    validated_dataset = _validate_dataset(dataset)
    session_outcomes = _build_session_outcomes(validated_dataset)

    session_indices = [session.session_index for session in validated_dataset.sessions]
    if len(session_indices) != validated_dataset.session_count:
        raise BootstrapError("dataset sessions are inconsistent with session_count")

    values_by_session: list[list[Decimal]] = []
    for session_index in session_indices:
        attended_values: list[Decimal] = []
        for attended, net_result in session_outcomes[session_index].values():
            if not attended:
                continue
            if net_result is None or not isinstance(net_result, Decimal):
                raise BootstrapError("dataset outcomes contain an invalid attended net_result")
            attended_values.append(net_result)
        if not attended_values:
            raise BootstrapError("dataset sessions must contain at least one attended player")
        values_by_session.append(attended_values)

    win_shares, medians, mean_absolutes = _session_functionals(values_by_session)
    observed_values = _group_estimand_values(win_shares, medians, mean_absolutes)

    replicates = resolved_config.replicates
    draws = _generate_session_draws(
        session_indices, replicates=replicates, seed=resolved_config.seed
    )
    position_by_index = {session_index: pos for pos, session_index in enumerate(session_indices)}
    replicate_values: tuple[list[Decimal], list[Decimal], list[Decimal]] = ([], [], [])
    for draw in draws:
        positions = [position_by_index[session_index] for session_index in draw]
        values = _group_estimand_values(
            [win_shares[pos] for pos in positions],
            [medians[pos] for pos in positions],
            [mean_absolutes[pos] for pos in positions],
        )
        for accumulated, value in zip(replicate_values, values, strict=True):
            accumulated.append(value)

    estimates: list[SessionGroupEstimate] = []
    for estimand, observed_value, replicates_for_estimand in zip(
        SESSION_GROUP_ESTIMANDS, observed_values, replicate_values, strict=True
    ):
        if validated_dataset.session_count >= 2:
            ci_lower, ci_upper = _confidence_interval(
                replicates_for_estimand,
                confidence_level=resolved_config.confidence_level,
            )
        else:
            ci_lower, ci_upper = None, None
        estimates.append(
            SessionGroupEstimate(
                estimand=estimand,
                observed_value=observed_value,
                ci_lower=ci_lower,
                ci_upper=ci_upper,
                confidence_level=resolved_config.confidence_level,
                valid_replicates=replicates,
                invalid_replicates=0,
                session_count=validated_dataset.session_count,
                insufficient_data=ci_lower is None,
            )
        )

    return SessionGroupBootstrapResult(
        config=resolved_config,
        method=_METHOD,
        resampling_unit=_GROUP_RESAMPLING_UNIT,
        session_count=validated_dataset.session_count,
        player_count=validated_dataset.player_count,
        estimates=tuple(estimates),
        assumptions=GROUP_BOOTSTRAP_ASSUMPTIONS,
    )
