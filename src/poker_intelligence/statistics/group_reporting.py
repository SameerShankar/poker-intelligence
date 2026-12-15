"""Privacy-safe reporting of session-level group bootstrap estimates.

This module only *reads* an existing
:class:`~poker_intelligence.statistics.assembly.StatisticalDataset` and
:class:`~poker_intelligence.statistics.bootstrap.SessionGroupBootstrapResult`.
It never recalculates estimands, bootstrap replicates, or confidence
intervals. Unlike the player-level report, these artifacts contain no
player-level data at all: only session-level group summaries. Outputs are
written only to an explicitly supplied output directory that passes the same
Git-repository refusal used by the descriptive and player reports.
"""

from __future__ import annotations

import contextlib
import csv
import io
from datetime import datetime
from decimal import Decimal, localcontext
from pathlib import Path

from poker_intelligence.analytics.report import ensure_private_output_dir
from poker_intelligence.statistics.assembly import (
    PlayerAttendance,
    PlayerSessionOutcome,
    SessionSummary,
    StatisticalDataset,
)
from poker_intelligence.statistics.bootstrap import (
    GROUP_BOOTSTRAP_ASSUMPTIONS,
    SESSION_GROUP_ESTIMANDS,
    BootstrapConfig,
    BootstrapError,
    SessionGroupBootstrapResult,
    SessionGroupEstimate,
    _build_session_outcomes,
)
from poker_intelligence.statistics.reporting import (
    PlayerUncertaintyReportError,
    _attendance_by_player,
)

__all__ = [
    "SESSION_GROUP_REPORT_FILENAME",
    "SESSION_GROUP_UNCERTAINTY_CSV_FILENAME",
    "SessionGroupReportError",
    "write_session_group_report",
]

SESSION_GROUP_UNCERTAINTY_CSV_FILENAME = "session_group_uncertainty.csv"
SESSION_GROUP_REPORT_FILENAME = "session_group_report.md"

_EXPECTED_METHOD = "session_cluster_percentile_bootstrap"
_EXPECTED_RESAMPLING_UNIT = "session"

_CSV_FIELDNAMES: tuple[str, ...] = (
    "estimand",
    "observed_value",
    "confidence_interval_lower",
    "confidence_interval_upper",
    "confidence_level",
    "valid_replicates",
    "invalid_replicates",
    "insufficient_data",
    "session_count",
)

_ESTIMAND_DEFINITIONS: dict[str, str] = {
    "mean_session_win_share": (
        "For each session, winning attended players divided by attended players "
        "(attended break-even players count in the denominator but are not wins); "
        "the estimand is the arithmetic mean of these per-session shares across "
        "all sessions, so each session receives equal weight."
    ),
    "median_session_median_net_result": (
        "For each session, the median net result across attending players "
        "(averaging the two middle values when the count is even); the estimand "
        "is the median of those per-session medians across sessions. Monetary "
        "values are in CAD."
    ),
    "mean_session_mean_abs_net_result": (
        "For each session, the mean absolute net result across attending players; "
        "the estimand is the arithmetic mean of these per-session means across "
        "all sessions, so each session receives equal weight. It describes "
        "outcome magnitude, not risk-adjusted performance."
    ),
}


class SessionGroupReportError(ValueError):
    """Raised when session-group report inputs are invalid or inconsistent."""


def write_session_group_report(
    dataset: StatisticalDataset,
    group_result: SessionGroupBootstrapResult,
    *,
    output_dir: str | Path,
    generated_at_utc: datetime,
) -> dict[str, Path]:
    """Write session-group uncertainty CSV and Markdown artifacts.

    The estimates are read exactly as retained in ``group_result``; no
    observed value, replicate, or interval is recalculated. ``output_dir``
    must resolve outside the Git repository (the same safeguard as the
    descriptive and player-level report writers) and is created when missing.

    Returns:
        Mapping with ``session_group_uncertainty_csv`` and
        ``session_group_report`` paths.

    Raises:
        SessionGroupReportError: If the dataset, group result, or timestamp
            is invalid or mutually inconsistent.
        ReportGenerationError: If ``output_dir`` is inside the Git repository.
        OSError: If writing either artifact fails; any partial output from
            this call is removed before the error propagates.
    """

    ordered_estimates, attendance_context = _validate_inputs(dataset, group_result)
    _validate_generated_at_utc(generated_at_utc)

    target = ensure_private_output_dir(output_dir, purpose="session-group report output")
    target.mkdir(parents=True, exist_ok=True)

    # Render both artifacts fully in memory before writing anything, then
    # write the pair. If a write fails, remove both target files so a failed
    # call never leaves a partial output set behind.
    csv_path = target / SESSION_GROUP_UNCERTAINTY_CSV_FILENAME
    markdown_path = target / SESSION_GROUP_REPORT_FILENAME
    csv_text = _render_csv(ordered_estimates)
    markdown_text = _render_markdown(
        dataset, group_result, ordered_estimates, attendance_context, generated_at_utc
    )
    try:
        csv_path.write_text(csv_text, encoding="utf-8", newline="")
        markdown_path.write_text(markdown_text, encoding="utf-8", newline="")
    except OSError:
        for path in (csv_path, markdown_path):
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
        raise
    return {
        "session_group_uncertainty_csv": csv_path,
        "session_group_report": markdown_path,
    }


def _validate_inputs(
    dataset: StatisticalDataset,
    group_result: SessionGroupBootstrapResult,
) -> tuple[list[SessionGroupEstimate], tuple[int, Decimal, int]]:
    if not isinstance(dataset, StatisticalDataset):
        raise SessionGroupReportError("dataset must be a StatisticalDataset instance")
    if not isinstance(group_result, SessionGroupBootstrapResult):
        raise SessionGroupReportError("group_result must be a SessionGroupBootstrapResult instance")

    config = group_result.config
    if not isinstance(config, BootstrapConfig):
        raise SessionGroupReportError("group_result config is invalid")
    if (
        isinstance(config.replicates, bool)
        or not isinstance(config.replicates, int)
        or config.replicates < 1
        or isinstance(config.seed, bool)
        or not isinstance(config.seed, int)
        or not isinstance(config.confidence_level, Decimal)
        or not config.confidence_level.is_finite()
        or not (Decimal("0") < config.confidence_level < Decimal("1"))
    ):
        raise SessionGroupReportError("group_result config is invalid")
    if group_result.method != _EXPECTED_METHOD:
        raise SessionGroupReportError("group_result method is inconsistent with session bootstrap")
    if group_result.resampling_unit != _EXPECTED_RESAMPLING_UNIT:
        raise SessionGroupReportError("group_result resampling_unit is inconsistent")
    if group_result.assumptions != GROUP_BOOTSTRAP_ASSUMPTIONS:
        raise SessionGroupReportError("group_result assumptions are invalid")

    attendance_context = _validate_dataset(dataset, group_result)

    if not isinstance(group_result.estimates, tuple):
        raise SessionGroupReportError("group_result estimates are invalid")
    lookup: dict[str, SessionGroupEstimate] = {}
    for estimate in group_result.estimates:
        if not isinstance(estimate, SessionGroupEstimate):
            raise SessionGroupReportError("group_result estimates are invalid")
        if estimate.estimand not in SESSION_GROUP_ESTIMANDS:
            raise SessionGroupReportError("group_result estimands are inconsistent")
        if estimate.estimand in lookup:
            raise SessionGroupReportError("group_result contains duplicate estimates")
        lookup[estimate.estimand] = estimate
    if set(lookup) != set(SESSION_GROUP_ESTIMANDS):
        raise SessionGroupReportError("group_result estimands are inconsistent")

    ordered = [lookup[estimand] for estimand in SESSION_GROUP_ESTIMANDS]
    for estimate in ordered:
        _validate_estimate(estimate, config=config, dataset=dataset)
    return ordered, attendance_context


def _validate_dataset(
    dataset: StatisticalDataset,
    group_result: SessionGroupBootstrapResult,
) -> tuple[int, Decimal, int]:
    for count in (dataset.session_count, dataset.player_count, dataset.record_count):
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise SessionGroupReportError("dataset counts are invalid")
    # Structural guards before any len()/iteration/set()/attribute access on
    # the container fields, so malformed containers fail with this module's
    # error type instead of raw TypeError/AttributeError.
    if not isinstance(dataset.sessions, tuple) or not isinstance(dataset.players, tuple):
        raise SessionGroupReportError("dataset sessions/players are invalid")
    if not isinstance(dataset.outcomes, tuple) or not isinstance(dataset.attendance, tuple):
        raise SessionGroupReportError("dataset outcomes/attendance are invalid")
    if not all(isinstance(session, SessionSummary) for session in dataset.sessions):
        raise SessionGroupReportError("dataset sessions are invalid")
    if not all(isinstance(player, str) for player in dataset.players):
        raise SessionGroupReportError("dataset players are invalid")
    if not all(isinstance(outcome, PlayerSessionOutcome) for outcome in dataset.outcomes):
        raise SessionGroupReportError("dataset outcomes are invalid")
    if not all(isinstance(row, PlayerAttendance) for row in dataset.attendance):
        raise SessionGroupReportError("dataset attendance is invalid")
    if dataset.session_count < 1 or len(dataset.sessions) < 1:
        raise SessionGroupReportError("dataset must contain at least one session")
    if dataset.session_count != len(dataset.sessions) or dataset.player_count != len(
        dataset.players
    ):
        raise SessionGroupReportError("dataset counts are inconsistent with dataset contents")
    if len(set(dataset.players)) != len(dataset.players):
        raise SessionGroupReportError("dataset players contain duplicates")
    if group_result.session_count != dataset.session_count:
        raise SessionGroupReportError("group_result is inconsistent with dataset sessions")
    if group_result.player_count != dataset.player_count:
        raise SessionGroupReportError("group_result is inconsistent with dataset players")

    session_indices = [session.session_index for session in dataset.sessions]
    try:
        has_duplicate_indices = len(set(session_indices)) != len(session_indices)
    except TypeError as exc:
        raise SessionGroupReportError("dataset session indices are invalid") from exc
    if has_duplicate_indices:
        raise SessionGroupReportError("dataset sessions contain duplicate session indices")

    attended_counts: list[int] = []
    for session in dataset.sessions:
        count = session.player_count
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise SessionGroupReportError("dataset session attendance counts are invalid")
        if count > dataset.player_count:
            raise SessionGroupReportError("dataset session attendance exceeds player count")
        attended_counts.append(count)

    try:
        _attendance_by_player(dataset)
    except PlayerUncertaintyReportError as exc:
        raise SessionGroupReportError(str(exc)) from exc
    except (TypeError, AttributeError, KeyError, ValueError) as exc:
        raise SessionGroupReportError("dataset attendance is invalid") from exc

    # Cross-validate the outcome grid against the summaries: the bootstrap
    # outcome builder enforces grid completeness and attended/absent
    # semantics, then per-session attended counts must match each summary
    # and their sum must equal record_count.
    try:
        session_outcomes = _build_session_outcomes(dataset)
    except BootstrapError as exc:
        raise SessionGroupReportError(str(exc)) from exc
    except (TypeError, AttributeError, KeyError, ValueError) as exc:
        raise SessionGroupReportError("dataset outcomes are invalid") from exc
    attended_total = 0
    for session in dataset.sessions:
        outcome_attended_count = sum(
            1
            for attended, _net_result in session_outcomes[session.session_index].values()
            if attended
        )
        if outcome_attended_count != session.player_count:
            raise SessionGroupReportError(
                "dataset session attendance is inconsistent with outcomes"
            )
        attended_total += outcome_attended_count
    if attended_total != dataset.record_count:
        raise SessionGroupReportError(
            "dataset record_count is inconsistent with session attendance"
        )

    ordered_counts = sorted(attended_counts)
    middle = len(ordered_counts) // 2
    if len(ordered_counts) % 2 == 1:
        median_count = Decimal(ordered_counts[middle])
    else:
        with localcontext() as context:
            context.prec = 50
            median_count = (
                Decimal(ordered_counts[middle - 1]) + Decimal(ordered_counts[middle])
            ) / Decimal(2)
    return ordered_counts[0], median_count, ordered_counts[-1]


def _validate_estimate(
    estimate: SessionGroupEstimate,
    *,
    config: BootstrapConfig,
    dataset: StatisticalDataset,
) -> None:
    if estimate.confidence_level != config.confidence_level:
        raise SessionGroupReportError("estimate confidence_level is inconsistent with config")
    for count in (
        estimate.valid_replicates,
        estimate.invalid_replicates,
        estimate.session_count,
    ):
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise SessionGroupReportError("estimate counts are invalid")
    if estimate.valid_replicates + estimate.invalid_replicates != config.replicates:
        raise SessionGroupReportError("estimate replicate counts are inconsistent with config")
    if estimate.session_count != dataset.session_count:
        raise SessionGroupReportError("estimate session_count is inconsistent with dataset")
    if not isinstance(estimate.insufficient_data, bool):
        raise SessionGroupReportError("estimate insufficient_data must be a boolean")
    if not isinstance(estimate.observed_value, Decimal) or not estimate.observed_value.is_finite():
        raise SessionGroupReportError("estimate observed_value must be a finite Decimal")
    if (estimate.ci_lower is None) != (estimate.ci_upper is None):
        raise SessionGroupReportError("estimate confidence interval is incomplete")
    for value in (estimate.ci_lower, estimate.ci_upper):
        if value is not None and (not isinstance(value, Decimal) or not value.is_finite()):
            raise SessionGroupReportError("estimate interval bounds must be finite Decimals")
    if (
        estimate.ci_lower is not None
        and estimate.ci_upper is not None
        and estimate.ci_lower > estimate.ci_upper
    ):
        raise SessionGroupReportError("estimate confidence interval bounds are inconsistent")
    # Interval availability contract: an interval exists exactly when at
    # least two sessions were observed and at least two replicates were run;
    # insufficient_data marks exactly the cases where it does not.
    expected_insufficient = dataset.session_count < 2 or config.replicates < 2
    if estimate.insufficient_data != expected_insufficient:
        raise SessionGroupReportError("estimate insufficient_data is inconsistent")
    if (estimate.ci_lower is None) != expected_insufficient:
        raise SessionGroupReportError("estimate interval availability is inconsistent")


def _validate_generated_at_utc(value: datetime) -> None:
    if not isinstance(value, datetime):
        raise SessionGroupReportError("generated_at_utc must be a datetime")
    offset = value.utcoffset()
    if value.tzinfo is None or offset is None:
        raise SessionGroupReportError("generated_at_utc must be timezone-aware")
    if offset.total_seconds() != 0:
        raise SessionGroupReportError("generated_at_utc must be UTC")


def _format_decimal(value: Decimal | None) -> str:
    return "" if value is None else str(value)


def _render_csv(estimates: list[SessionGroupEstimate]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=_CSV_FIELDNAMES, lineterminator="\n")
    writer.writeheader()
    for estimate in estimates:
        writer.writerow(
            {
                "estimand": estimate.estimand,
                "observed_value": _format_decimal(estimate.observed_value),
                "confidence_interval_lower": _format_decimal(estimate.ci_lower),
                "confidence_interval_upper": _format_decimal(estimate.ci_upper),
                "confidence_level": str(estimate.confidence_level),
                "valid_replicates": str(estimate.valid_replicates),
                "invalid_replicates": str(estimate.invalid_replicates),
                "insufficient_data": "true" if estimate.insufficient_data else "false",
                "session_count": str(estimate.session_count),
            }
        )
    return buffer.getvalue()


def _markdown_cell(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ").replace("|", "\\|")


def _render_markdown(
    dataset: StatisticalDataset,
    group_result: SessionGroupBootstrapResult,
    estimates: list[SessionGroupEstimate],
    attendance_context: tuple[int, Decimal, int],
    generated_at_utc: datetime,
) -> str:
    config = group_result.config
    attendance_min, attendance_median, attendance_max = attendance_context
    lines = [
        "# Session-Level Group Statistical Report",
        "",
        "## Provenance",
        "",
        f"- Generated at (UTC): `{generated_at_utc.isoformat()}`",
        f"- Bootstrap method: `{group_result.method}`",
        f"- Resampling unit: `{group_result.resampling_unit}`",
        f"- Replicates: {config.replicates}",
        f"- Seed: {config.seed}",
        f"- Confidence level: {config.confidence_level}",
        f"- Sessions in dataset: {dataset.session_count}",
        f"- Players in dataset: {dataset.player_count}",
        f"- Player-session records in dataset: {dataset.record_count}",
        "",
        "## Results",
        "",
        "| Estimand | Observed | CI lower | CI upper | Valid replicates | "
        "Invalid replicates | Insufficient data |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for estimate in estimates:
        lines.append(
            "| "
            + " | ".join(
                [
                    estimate.estimand,
                    _format_decimal(estimate.observed_value),
                    _format_decimal(estimate.ci_lower),
                    _format_decimal(estimate.ci_upper),
                    str(estimate.valid_replicates),
                    str(estimate.invalid_replicates),
                    "true" if estimate.insufficient_data else "false",
                ]
            )
            + " |"
        )
    lines.extend(
        [
            "",
            "## Estimand definitions",
            "",
        ]
    )
    for estimand in SESSION_GROUP_ESTIMANDS:
        lines.append(f"- `{estimand}`: {_ESTIMAND_DEFINITIONS[estimand]}")
    lines.extend(
        [
            "",
            "## Methodology",
            "",
            "- Session-equal weighting: each observed session receives equal weight "
            "(1/S) in these group estimands, regardless of how many players "
            "attended. This deliberately differs from pooled player-session "
            "weighting, where a session's influence grows with its attendance; "
            "the two weightings answer different questions and are not "
            "interchangeable when attendance is unequal.",
            "- Break-even and absence: an attended break-even outcome (net result "
            "exactly zero) counts as an attended observation — in win-share "
            "denominators and as a zero in median and mean-absolute calculations — "
            "but never as a win. An absent player-session is not an outcome at "
            "all and contributes to no numerator or denominator.",
            "- Repeated draws: each bootstrap replicate resamples complete "
            "sessions with replacement, drawing exactly as many sessions as were "
            "observed; a session drawn more than once is counted repeatedly, "
            "preserving within-session outcomes and dependence.",
            f"- Attendance context: attended players per session ranged from "
            f"{attendance_min} to {attendance_max} across the {dataset.session_count} "
            f"observed sessions (median {attendance_median}).",
            "",
            "## Why there is no group mean profit",
            "",
            "Session totals are approximately zero-sum by accounting construction: "
            "one player's gain is another's loss within the same session. An "
            "overall mean net result across the group would therefore be near "
            "zero by construction, regardless of how the sessions were played, "
            "and reporting it as group performance would be misleading. No such "
            "estimand is included.",
        ]
    )
    if any(estimate.insufficient_data for estimate in estimates):
        lines.extend(
            [
                "",
                "## Interval availability",
                "",
                "Confidence intervals are unavailable for these results "
                f"(sessions observed: {dataset.session_count}; replicates generated: "
                f"{config.replicates}). An interval requires at least two observed "
                "sessions — with one session every replicate is identical — and "
                "at least two bootstrap replicates. Observed values are still "
                "reported; unavailable interval fields are empty, never "
                "fabricated zeroes.",
            ]
        )
    lines.extend(["", "## Assumptions and limitations", ""])
    for assumption in group_result.assumptions:
        lines.append(f"- `{assumption.code}`: {assumption.description}")
    lines.extend(
        [
            "- These are descriptive summaries of historical sessions with "
            "bootstrap resampling uncertainty. They are not measures of pure "
            "skill, establish no causal effects, and are not risk-adjusted "
            "performance measures.",
            "- They do not forecast or guarantee future profitability. Future "
            "sessions occur under new, unobserved conditions.",
            "- Bootstrap intervals do not resolve temporal dependence between "
            "sessions or changes in game conditions over time, and they do not "
            "establish predictive validity for unobserved sessions.",
            "",
            "## Files",
            "",
            f"- `{SESSION_GROUP_UNCERTAINTY_CSV_FILENAME}`: the table above in "
            "machine-readable form (one row per estimand; unavailable values are "
            "empty fields).",
            "",
        ]
    )
    return "\n".join(lines)
