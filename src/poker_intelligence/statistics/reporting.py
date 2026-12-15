"""Privacy-safe reporting of player-level bootstrap uncertainty estimates.

This module only *reads* an existing
:class:`~poker_intelligence.statistics.assembly.StatisticalDataset` and
:class:`~poker_intelligence.statistics.bootstrap.BootstrapResult`. It never
recalculates observed estimates, bootstrap replicates, or confidence
intervals, performs no file reads of source data, and adds no statistical
method. Outputs are written only to an explicitly supplied output directory
that passes the same Git-repository refusal used by descriptive reports.
"""

from __future__ import annotations

import contextlib
import csv
import io
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from poker_intelligence.analytics.report import ensure_private_output_dir
from poker_intelligence.statistics.assembly import (
    PlayerAttendance,
    StatisticalAssumption,
    StatisticalDataset,
)
from poker_intelligence.statistics.bootstrap import (
    BootstrapConfig,
    BootstrapEstimate,
    BootstrapResult,
)

__all__ = [
    "PLAYER_UNCERTAINTY_CSV_FILENAME",
    "STATISTICAL_REPORT_FILENAME",
    "PlayerUncertaintyReportError",
    "write_player_uncertainty_report",
]

PLAYER_UNCERTAINTY_CSV_FILENAME = "player_uncertainty.csv"
STATISTICAL_REPORT_FILENAME = "statistical_report.md"

_MEAN_ESTIMAND = "mean_net_per_attended_session"
_WIN_RATE_ESTIMAND = "session_win_rate"
_ESTIMANDS: tuple[str, ...] = (_MEAN_ESTIMAND, _WIN_RATE_ESTIMAND)
_ESTIMAND_DESCRIPTIONS: dict[str, str] = {
    _MEAN_ESTIMAND: (
        "observed mean net result per attended session (total net result divided "
        "by attended sessions; absences are excluded from numerator and denominator)"
    ),
    _WIN_RATE_ESTIMAND: (
        "share of attended sessions with a positive net result (attended "
        "break-even sessions count in the denominator but not as wins)"
    ),
}

_CSV_FIELDNAMES: tuple[str, ...] = (
    "player",
    "estimand",
    "sessions_attended",
    "observed_value",
    "confidence_interval_lower",
    "confidence_interval_upper",
    "confidence_level",
    "valid_replicates",
    "invalid_replicates",
    "insufficient_data",
)


class PlayerUncertaintyReportError(ValueError):
    """Raised when uncertainty-report inputs are invalid or inconsistent."""


def write_player_uncertainty_report(
    dataset: StatisticalDataset,
    bootstrap_result: BootstrapResult,
    *,
    output_dir: str | Path,
    generated_at_utc: datetime,
) -> dict[str, Path]:
    """Write player uncertainty CSV and Markdown artifacts for a bootstrap result.

    The estimates are read exactly as retained in ``bootstrap_result``; no
    observed value, replicate, or interval is recalculated. ``output_dir``
    must resolve outside the Git repository (the same safeguard as the
    descriptive report writers) and is created when missing.

    Returns:
        Mapping with ``player_uncertainty_csv`` and ``statistical_report``
        paths.

    Raises:
        PlayerUncertaintyReportError: If the dataset, bootstrap result, or
            timestamp is invalid or mutually inconsistent.
        ReportGenerationError: If ``output_dir`` is inside the Git repository.
        OSError: If writing either artifact fails; any partial output from
            this call is removed before the error propagates.
    """

    ordered_estimates = _validate_inputs(dataset, bootstrap_result)
    _validate_generated_at_utc(generated_at_utc)

    target = ensure_private_output_dir(output_dir, purpose="statistical report output")
    target.mkdir(parents=True, exist_ok=True)

    # Render both artifacts fully in memory before writing anything, then
    # write the pair. If a write fails, remove both target files so a failed
    # call never leaves a partial output set behind.
    csv_path = target / PLAYER_UNCERTAINTY_CSV_FILENAME
    markdown_path = target / STATISTICAL_REPORT_FILENAME
    csv_text = _render_csv(ordered_estimates)
    markdown_text = _render_markdown(dataset, bootstrap_result, ordered_estimates, generated_at_utc)
    try:
        csv_path.write_text(csv_text, encoding="utf-8", newline="")
        markdown_path.write_text(markdown_text, encoding="utf-8", newline="")
    except OSError:
        for path in (csv_path, markdown_path):
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
        raise
    return {
        "player_uncertainty_csv": csv_path,
        "statistical_report": markdown_path,
    }


def _validate_inputs(
    dataset: StatisticalDataset,
    bootstrap_result: BootstrapResult,
) -> list[BootstrapEstimate]:
    if not isinstance(dataset, StatisticalDataset):
        raise PlayerUncertaintyReportError("dataset must be a StatisticalDataset instance")
    if not isinstance(bootstrap_result, BootstrapResult):
        raise PlayerUncertaintyReportError("bootstrap_result must be a BootstrapResult instance")

    config = bootstrap_result.config
    if not isinstance(config, BootstrapConfig):
        raise PlayerUncertaintyReportError("bootstrap_result config is invalid")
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
        raise PlayerUncertaintyReportError("bootstrap_result config is invalid")
    if not isinstance(bootstrap_result.method, str) or not bootstrap_result.method:
        raise PlayerUncertaintyReportError("bootstrap_result method is invalid")
    if (
        not isinstance(bootstrap_result.resampling_unit, str)
        or not bootstrap_result.resampling_unit
    ):
        raise PlayerUncertaintyReportError("bootstrap_result resampling_unit is invalid")
    if not isinstance(bootstrap_result.assumptions, tuple) or not all(
        isinstance(assumption, StatisticalAssumption) for assumption in bootstrap_result.assumptions
    ):
        raise PlayerUncertaintyReportError("bootstrap_result assumptions are invalid")

    if dataset.session_count != len(dataset.sessions) or dataset.player_count != len(
        dataset.players
    ):
        raise PlayerUncertaintyReportError("dataset counts are inconsistent with dataset contents")
    if len(set(dataset.players)) != len(dataset.players):
        raise PlayerUncertaintyReportError("dataset players contain duplicates")
    if bootstrap_result.session_count != dataset.session_count:
        raise PlayerUncertaintyReportError("bootstrap_result is inconsistent with dataset sessions")
    if bootstrap_result.player_count != dataset.player_count:
        raise PlayerUncertaintyReportError("bootstrap_result is inconsistent with dataset players")

    attendance_by_player = _attendance_by_player(dataset)
    players = set(dataset.players)

    lookup: dict[tuple[str, str], BootstrapEstimate] = {}
    for estimate in bootstrap_result.estimates:
        if not isinstance(estimate, BootstrapEstimate):
            raise PlayerUncertaintyReportError("bootstrap_result estimates are invalid")
        if estimate.player not in players or estimate.estimand not in _ESTIMANDS:
            raise PlayerUncertaintyReportError(
                "bootstrap_result estimates are inconsistent with dataset players/estimands"
            )
        key = (estimate.player, estimate.estimand)
        if key in lookup:
            raise PlayerUncertaintyReportError("bootstrap_result contains duplicate estimates")
        lookup[key] = estimate

    expected_keys = {(player, estimand) for player in dataset.players for estimand in _ESTIMANDS}
    if set(lookup) != expected_keys:
        raise PlayerUncertaintyReportError(
            "bootstrap_result estimates are inconsistent with dataset players/estimands"
        )

    for estimate in lookup.values():
        _validate_estimate(estimate, config=config, dataset=dataset)
        if attendance_by_player is not None:
            row = attendance_by_player[estimate.player]
            if row.sessions_attended != estimate.sessions_attended_observed:
                raise PlayerUncertaintyReportError(
                    "bootstrap_result estimates are inconsistent with dataset attendance"
                )

    return [lookup[(player, estimand)] for player in dataset.players for estimand in _ESTIMANDS]


def _attendance_by_player(dataset: StatisticalDataset) -> dict[str, PlayerAttendance] | None:
    if not dataset.attendance:
        if dataset.players:
            raise PlayerUncertaintyReportError("dataset attendance is inconsistent with players")
        return None
    by_player: dict[str, PlayerAttendance] = {}
    for row in dataset.attendance:
        _validate_attendance_row(row, dataset)
        if row.player in by_player:
            raise PlayerUncertaintyReportError("dataset attendance contains duplicates")
        by_player[row.player] = row
    if set(by_player) != set(dataset.players):
        raise PlayerUncertaintyReportError("dataset attendance is inconsistent with players")
    return by_player


def _validate_attendance_row(row: PlayerAttendance, dataset: StatisticalDataset) -> None:
    for count in (row.sessions_attended, row.sessions_absent, row.sessions_total):
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise PlayerUncertaintyReportError("dataset attendance counts are invalid")
    if row.sessions_total != dataset.session_count:
        raise PlayerUncertaintyReportError("dataset attendance is inconsistent with sessions")
    if row.sessions_attended + row.sessions_absent != row.sessions_total:
        raise PlayerUncertaintyReportError("dataset attendance counts are inconsistent")


def _validate_estimate(
    estimate: BootstrapEstimate,
    *,
    config: BootstrapConfig,
    dataset: StatisticalDataset,
) -> None:
    if estimate.confidence_level != config.confidence_level:
        raise PlayerUncertaintyReportError("estimate confidence_level is inconsistent with config")
    for count in (
        estimate.sessions_attended_observed,
        estimate.sessions_total_observed,
        estimate.valid_replicates,
        estimate.invalid_replicates,
    ):
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise PlayerUncertaintyReportError("estimate counts are invalid")
    if estimate.valid_replicates + estimate.invalid_replicates != config.replicates:
        raise PlayerUncertaintyReportError("estimate replicate counts are inconsistent with config")
    if estimate.sessions_total_observed != dataset.session_count:
        raise PlayerUncertaintyReportError("estimate session totals are inconsistent with dataset")
    if estimate.sessions_attended_observed > estimate.sessions_total_observed:
        raise PlayerUncertaintyReportError("estimate attended sessions exceed total sessions")
    if (estimate.ci_lower is None) != (estimate.ci_upper is None):
        raise PlayerUncertaintyReportError("estimate confidence interval is incomplete")
    for value in (estimate.observed_value, estimate.ci_lower, estimate.ci_upper):
        if value is not None and (not isinstance(value, Decimal) or not value.is_finite()):
            raise PlayerUncertaintyReportError("estimate values must be finite Decimals or missing")
    if (
        estimate.ci_lower is not None
        and estimate.ci_upper is not None
        and estimate.ci_lower > estimate.ci_upper
    ):
        raise PlayerUncertaintyReportError("estimate confidence interval bounds are inconsistent")
    if estimate.observed_value is None and (
        estimate.ci_lower is not None or estimate.valid_replicates != 0
    ):
        raise PlayerUncertaintyReportError("estimate with no observed value is inconsistent")
    if not isinstance(estimate.insufficient_data, bool):
        raise PlayerUncertaintyReportError("estimate insufficient_data must be a boolean")
    # Contract invariants of BootstrapResult construction: an observed value
    # exists exactly when the player attended at least one observed session,
    # a confidence interval exists exactly when at least two replicates are
    # valid, and insufficient_data marks exactly those cases.
    if (estimate.observed_value is None) != (estimate.sessions_attended_observed == 0):
        raise PlayerUncertaintyReportError(
            "estimate observed value is inconsistent with attendance"
        )
    if (estimate.ci_lower is None) != (estimate.valid_replicates < 2):
        raise PlayerUncertaintyReportError("estimate interval availability is inconsistent")
    if estimate.insufficient_data != (estimate.valid_replicates < 2):
        raise PlayerUncertaintyReportError("estimate insufficient_data is inconsistent")


def _validate_generated_at_utc(value: datetime) -> None:
    if not isinstance(value, datetime):
        raise PlayerUncertaintyReportError("generated_at_utc must be a datetime")
    offset = value.utcoffset()
    if value.tzinfo is None or offset is None:
        raise PlayerUncertaintyReportError("generated_at_utc must be timezone-aware")
    if offset.total_seconds() != 0:
        raise PlayerUncertaintyReportError("generated_at_utc must be UTC")


def _format_decimal(value: Decimal | None) -> str:
    return "" if value is None else str(value)


def _render_csv(estimates: list[BootstrapEstimate]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=_CSV_FIELDNAMES, lineterminator="\n")
    writer.writeheader()
    for estimate in estimates:
        writer.writerow(_csv_row(estimate))
    return buffer.getvalue()


def _csv_row(estimate: BootstrapEstimate) -> dict[str, str]:
    return {
        "player": estimate.player,
        "estimand": estimate.estimand,
        "sessions_attended": str(estimate.sessions_attended_observed),
        "observed_value": _format_decimal(estimate.observed_value),
        "confidence_interval_lower": _format_decimal(estimate.ci_lower),
        "confidence_interval_upper": _format_decimal(estimate.ci_upper),
        "confidence_level": str(estimate.confidence_level),
        "valid_replicates": str(estimate.valid_replicates),
        "invalid_replicates": str(estimate.invalid_replicates),
        "insufficient_data": "true" if estimate.insufficient_data else "false",
    }


def _markdown_cell(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ").replace("|", "\\|")


def _render_markdown(
    dataset: StatisticalDataset,
    bootstrap_result: BootstrapResult,
    estimates: list[BootstrapEstimate],
    generated_at_utc: datetime,
) -> str:
    config = bootstrap_result.config
    lines = [
        "# Player Statistical Uncertainty Report",
        "",
        "## Provenance",
        "",
        f"- Generated at (UTC): `{generated_at_utc.isoformat()}`",
        f"- Bootstrap method: `{bootstrap_result.method}`",
        f"- Resampling unit: `{bootstrap_result.resampling_unit}`",
        f"- Replicates: {config.replicates}",
        f"- Seed: {config.seed}",
        f"- Confidence level: {config.confidence_level}",
        f"- Sessions in dataset: {dataset.session_count}",
        f"- Players in dataset: {dataset.player_count}",
        "",
        "## Estimands",
        "",
        f"- `{_MEAN_ESTIMAND}`: {_ESTIMAND_DESCRIPTIONS[_MEAN_ESTIMAND]}.",
        f"- `{_WIN_RATE_ESTIMAND}`: {_ESTIMAND_DESCRIPTIONS[_WIN_RATE_ESTIMAND]}.",
        "",
        "## How resampling works",
        "",
        "Each bootstrap replicate resamples complete observed sessions with "
        "replacement, drawing exactly as many sessions as were observed. A "
        "repeated selection of the same original session is a separate draw "
        "and is counted separately. Resampling whole sessions preserves "
        "within-session dependence and the observed attendance/outcome "
        "structure of each session.",
        "",
        "## Attendance semantics",
        "",
        "Absence from a session is not a result: absent draws contribute to "
        "neither the numerator nor the denominator of a player's estimands. "
        "An attended break-even session (net result exactly zero) is an "
        "attended observation: it counts in denominators and, for the win "
        "rate, does not count as a win.",
        "",
        "## Replicate handling",
        "",
        "A replicate in which a player attends zero drawn sessions is invalid "
        "for that player's estimands. Invalid replicates are excluded from "
        "that player's interval and counted in the report; intervals are "
        "therefore conditional on replicates where the player attended at "
        "least one drawn session. Players with fewer than two valid "
        "replicates have no interval (empty fields, not fabricated zeroes).",
        "",
        "## Results",
        "",
        "| Player | Estimand | Sessions attended | Observed | CI lower | CI upper | "
        "Valid replicates | Invalid replicates | Insufficient data |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for estimate in estimates:
        lines.append(
            "| "
            + " | ".join(
                [
                    _markdown_cell(estimate.player),
                    _markdown_cell(estimate.estimand),
                    str(estimate.sessions_attended_observed),
                    _markdown_cell(_format_decimal(estimate.observed_value)),
                    _markdown_cell(_format_decimal(estimate.ci_lower)),
                    _markdown_cell(_format_decimal(estimate.ci_upper)),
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
            "## Assumptions and limitations",
            "",
        ]
    )
    for assumption in bootstrap_result.assumptions:
        lines.append(f"- `{assumption.code}`: {assumption.description}")
    lines.extend(
        [
            "- These intervals describe resampling uncertainty for observed "
            "summaries. They do not show that a player is more or less "
            "skillful in any pure sense: observed results also reflect the "
            "particular sessions, opponents, stakes, and conditions that "
            "were played.",
            "- The estimates are observational. They establish no causal "
            "effect of attendance, strategy, or any other factor on results.",
            "- They are not a forecast or guarantee of future profitability; "
            "future sessions occur under new, unobserved conditions.",
            "- Percentile intervals are approximate and can be unstable or "
            "degenerate for players with sparse attendance.",
            "",
            "## Files",
            "",
            f"- `{PLAYER_UNCERTAINTY_CSV_FILENAME}`: the table above in "
            "machine-readable form (one row per player per estimand; "
            "unavailable values are empty fields).",
            "",
        ]
    )
    return "\n".join(lines)
