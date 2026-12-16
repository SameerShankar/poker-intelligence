"""Static descriptive visualizations for cash-game analysis results.

This module consumes the existing ``DescriptiveAnalysis`` output. It does not
read source data, recompute metrics, add a CLI, or perform statistical
inference. Decimal metrics are converted to floating-point values only at the
Matplotlib drawing boundary.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, cast
from uuid import UUID

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator, PercentFormatter

from poker_intelligence.analytics.descriptive import (
    DescriptiveAnalysis,
    MonthlyOutcome,
    PlayerPerformance,
)
from poker_intelligence.analytics.report import (
    ReportGenerationError,
    ensure_private_output_dir,
    resolve_configured_reports_dir,
)
from poker_intelligence.storage.paths import StoragePaths

FigureName = Literal[
    "monthly_activity.png",
    "monthly_outcomes.png",
    "player_total_results.png",
    "player_average_vs_attendance.png",
    "player_win_rate_vs_attendance.png",
]

FIGURE_FILENAMES: tuple[FigureName, ...] = (
    "monthly_activity.png",
    "monthly_outcomes.png",
    "player_total_results.png",
    "player_average_vs_attendance.png",
    "player_win_rate_vs_attendance.png",
)
LayoutRect = tuple[float, float, float, float]
DEFAULT_DPI = 180
_MIN_DPI = 160
_MAX_DPI = 200
_DIRECT_LABEL_LIMIT = 10
_LABEL_PANEL_RECT: LayoutRect = (0.0, 0.0, 0.72, 1.0)
_SAVEFIG_METADATA = {"Software": "poker-intelligence"}
_STYLE = {
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "axes.grid": True,
    "grid.alpha": 0.18,
    "grid.linestyle": "-",
    "axes.axisbelow": True,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "font.size": 10,
    "axes.titlesize": 13,
    "axes.titleweight": "bold",
    "axes.labelsize": 10,
    "legend.frameon": False,
}
_POSITIVE_COLOR = "#2a9d8f"
_NEGATIVE_COLOR = "#e76f51"
_ZERO_COLOR = "#8d99ae"
_ACTIVITY_COLOR = "#4c72b0"
_OBSERVATIONS_COLOR = "#dd8452"
_WIN_COLOR = "#2a9d8f"
_BREAK_EVEN_COLOR = "#8d99ae"
_LOSS_COLOR = "#e76f51"


def write_descriptive_figures(
    analysis: DescriptiveAnalysis,
    *,
    output_dir: str | Path,
    dpi: int = DEFAULT_DPI,
) -> dict[FigureName, Path]:
    """Write the five descriptive PNG figures under ``output_dir/figures``.

    ``output_dir`` is an approved private report directory; repository-local
    destinations are refused before any figure is created.
    """

    _validate_dpi(dpi)
    report_dir = ensure_private_output_dir(output_dir, purpose="figure output")
    figures_dir = report_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    paths: dict[FigureName, Path] = {
        "monthly_activity.png": figures_dir / "monthly_activity.png",
        "monthly_outcomes.png": figures_dir / "monthly_outcomes.png",
        "player_total_results.png": figures_dir / "player_total_results.png",
        "player_average_vs_attendance.png": figures_dir / "player_average_vs_attendance.png",
        "player_win_rate_vs_attendance.png": figures_dir / "player_win_rate_vs_attendance.png",
    }

    with plt.rc_context(cast(Any, _STYLE)):
        _save_figure(
            _monthly_activity_figure(analysis),
            paths["monthly_activity.png"],
            dpi,
            bbox_inches="tight",
        )
        _save_figure(
            _monthly_outcomes_figure(analysis),
            paths["monthly_outcomes.png"],
            dpi,
            bbox_inches="tight",
        )
        _save_figure(_player_totals_figure(analysis), paths["player_total_results.png"], dpi)

        average_figure, average_rect = _player_average_figure(analysis)
        _save_figure(
            average_figure, paths["player_average_vs_attendance.png"], dpi, rect=average_rect
        )

        win_rate_figure, win_rate_rect = _player_win_rate_figure(analysis)
        _save_figure(
            win_rate_figure, paths["player_win_rate_vs_attendance.png"], dpi, rect=win_rate_rect
        )
    return paths


def write_configured_descriptive_figures(
    analysis: DescriptiveAnalysis,
    *,
    storage_paths: StoragePaths | None = None,
    git_root: str | Path | None = None,
    run_id: UUID | str | None = None,
    dpi: int = DEFAULT_DPI,
) -> dict[FigureName, Path]:
    """Write figures under the configured private reports directory.

    When ``run_id`` is supplied, figures are written to the existing
    ``run_id=<uuid>`` convention beneath ``reports/cash_game``.
    """

    report_dir = resolve_configured_reports_dir(storage_paths=storage_paths, git_root=git_root)
    if run_id is not None:
        report_dir = report_dir / _run_directory_name(run_id)
    return write_descriptive_figures(analysis, output_dir=report_dir, dpi=dpi)


def _validate_dpi(dpi: int) -> None:
    if not isinstance(dpi, int) or not _MIN_DPI <= dpi <= _MAX_DPI:
        raise ValueError(f"dpi must be an integer between {_MIN_DPI} and {_MAX_DPI}")


def _run_directory_name(run_id: UUID | str) -> str:
    try:
        parsed = run_id if isinstance(run_id, UUID) else UUID(str(run_id))
    except (ValueError, AttributeError, TypeError):
        raise ReportGenerationError("run_id must be a valid UUID") from None
    return f"run_id={parsed}"


def _save_figure(
    figure: Figure,
    path: Path,
    dpi: int,
    *,
    rect: LayoutRect | None = None,
    bbox_inches: str | None = None,
) -> None:
    if rect is not None:
        figure.tight_layout(rect=rect)
    else:
        figure.tight_layout()
    figure.savefig(path, dpi=dpi, format="png", metadata=_SAVEFIG_METADATA, bbox_inches=bbox_inches)
    plt.close(figure)


def _monthly_rows(analysis: DescriptiveAnalysis) -> tuple[MonthlyOutcome, ...]:
    return tuple(sorted(analysis.monthly_outcomes, key=lambda row: row.month))


def _ordered_players(analysis: DescriptiveAnalysis) -> tuple[PlayerPerformance, ...]:
    return tuple(
        sorted(analysis.player_performance, key=lambda row: (-row.total_net_result, row.player))
    )


def _monthly_labels(rows: tuple[MonthlyOutcome, ...]) -> list[str]:
    return [f"{row.month}\nn={row.player_session_observations}" for row in rows]


def _outcome_shares(row: MonthlyOutcome) -> tuple[float, float, float]:
    denominator = row.player_session_observations
    counts = (
        row.winning_observations,
        row.break_even_observations,
        row.losing_observations,
    )
    if denominator < 0 or any(count < 0 for count in counts):
        raise ValueError(f"monthly outcome counts for {row.month} must be non-negative")
    if sum(counts) != denominator:
        raise ValueError(
            f"monthly outcome counts do not reconcile for {row.month}: "
            f"winning + break-even + losing must equal player-session observations"
        )
    if denominator == 0:
        return (0.0, 0.0, 0.0)
    return (
        row.winning_observations / denominator,
        row.break_even_observations / denominator,
        row.losing_observations / denominator,
    )


def _result_color(total: Decimal) -> str:
    value = float(total)
    if value > 0:
        return _POSITIVE_COLOR
    if value < 0:
        return _NEGATIVE_COLOR
    return _ZERO_COLOR


def _prepare_axes(axes: Axes, *, title: str, xlabel: str, ylabel: str) -> None:
    axes.set_title(title, pad=12)
    axes.set_xlabel(xlabel)
    axes.set_ylabel(ylabel)
    axes.grid(axis="y")


def _monthly_activity_figure(analysis: DescriptiveAnalysis) -> Figure:
    rows = _monthly_rows(analysis)
    figure, axes = plt.subplots(figsize=(14, 5))
    _prepare_axes(
        axes,
        title="Monthly activity",
        xlabel="Month",
        ylabel="Count",
    )

    if not rows:
        _empty_message(axes, "No monthly activity recorded")
        return figure

    positions = list(range(len(rows)))
    width = 0.38
    sessions = [row.sessions for row in rows]
    observations = [row.player_session_observations for row in rows]
    axes.bar(
        [position - width / 2 for position in positions],
        sessions,
        width=width,
        label="Sessions",
        color=_ACTIVITY_COLOR,
    )
    axes.bar(
        [position + width / 2 for position in positions],
        observations,
        width=width,
        label="Player-session observations",
        color=_OBSERVATIONS_COLOR,
    )
    axes.set_xticks(
        positions, _monthly_labels(rows), rotation=45, ha="right", rotation_mode="anchor"
    )
    axes.legend(loc="upper left", bbox_to_anchor=(1.02, 1.0), borderaxespad=0.0, frameon=False)
    return figure


def _monthly_outcomes_figure(analysis: DescriptiveAnalysis) -> Figure:
    rows = _monthly_rows(analysis)
    figure, axes = plt.subplots(figsize=(14, 5))
    _prepare_axes(
        axes,
        title="Monthly player-session outcomes",
        xlabel="Month (n = player-session observations)",
        ylabel="Share of player-session observations",
    )

    if not rows:
        _empty_message(axes, "No monthly outcomes recorded")
        return figure

    positions = list(range(len(rows)))
    shares = [_outcome_shares(row) for row in rows]
    bottoms = [0.0] * len(rows)
    categories = (
        ("Winning", _WIN_COLOR),
        ("Break-even", _BREAK_EVEN_COLOR),
        ("Losing", _LOSS_COLOR),
    )
    for index, (label, color) in enumerate(categories):
        values = [share[index] for share in shares]
        axes.bar(
            positions,
            values,
            bottom=bottoms,
            width=0.65,
            label=label,
            color=color,
            edgecolor="white",
            linewidth=0.6,
        )
        bottoms = [bottom + value for bottom, value in zip(bottoms, values, strict=True)]

    axes.set_ylim(0, 1)
    axes.yaxis.set_major_formatter(PercentFormatter(xmax=1))
    axes.set_xticks(
        positions, _monthly_labels(rows), rotation=45, ha="right", rotation_mode="anchor"
    )
    axes.legend(loc="upper left", bbox_to_anchor=(1.02, 1.0), borderaxespad=0.0, frameon=False)
    return figure


def _player_totals_figure(analysis: DescriptiveAnalysis) -> Figure:
    players = _ordered_players(analysis)
    height = max(4.0, 1.2 + 0.38 * len(players))
    figure, axes = plt.subplots(figsize=(10, height))
    _prepare_axes(
        axes,
        title="Observed historical total net result (not a skill ranking)",
        xlabel="Total historical net result (CAD)",
        ylabel="Player",
    )
    axes.grid(axis="x")

    if not players:
        _empty_message(axes, "No player results recorded")
        return figure

    positions = list(range(len(players)))
    values = [float(row.total_net_result) for row in players]
    colors = [_result_color(row.total_net_result) for row in players]
    axes.barh(positions, values, color=colors, height=0.68)
    axes.set_yticks(positions, [row.player for row in players])
    axes.invert_yaxis()
    axes.axvline(0, color="#333333", linewidth=1.0, zorder=3)

    max_abs = max([abs(value) for value in values] + [1.0])
    axes.set_xlim(-max_abs * 1.3, max_abs * 1.45)
    for position, row, value in zip(positions, players, values, strict=True):
        if value >= 0:
            x = value + max_abs * 0.02
            ha = "left"
        else:
            x = value - max_abs * 0.02
            ha = "right"
        axes.text(x, position, f"n={row.sessions_attended}", va="center", ha=ha, fontsize=9)
    return figure


def _configure_scatter_x_axis(axes: Axes, x_values: list[int]) -> None:
    """Configure x-axis for scatter plots with integer attendance ticks."""
    if not x_values:
        return
    x_min, x_max = min(x_values), max(x_values)
    axes.set_xlim(x_min - 0.5, x_max + 0.5)
    # Use MaxNLocator but ensure integer ticks by constraining to integer steps
    # When range is very narrow, explicitly set integer ticks
    if x_min == x_max:
        # Single value - just show that integer
        axes.set_xticks([x_min])
    else:
        axes.xaxis.set_major_locator(
            MaxNLocator(nbins=8, integer=True, min_n_ticks=3, steps=[1, 2, 5, 10])
        )


def _player_average_figure(
    analysis: DescriptiveAnalysis,
) -> tuple[Figure, LayoutRect | None]:
    points = [
        (row.sessions_attended, float(row.average_net_per_attended_session), row)
        for row in _ordered_players(analysis)
        if row.average_net_per_attended_session is not None
    ]
    figure_width = 12 if len(points) > _DIRECT_LABEL_LIMIT else 10
    figure, axes = plt.subplots(figsize=(figure_width, max(4.5, 0.3 * len(points) + 3.5)))
    _prepare_axes(
        axes,
        title="Observed average result per attended session (not a skill measure)",
        xlabel="Sessions attended (sample size)",
        ylabel="Average net result per attended session (CAD)",
    )

    axes.axhline(0, color="#333333", linewidth=1.0, zorder=1)
    if not points:
        _empty_message(axes, "No average session results available")
        return figure, None

    x_values = [point[0] for point in points]
    y_values = [point[1] for point in points]
    axes.scatter(x_values, y_values, s=70, alpha=0.82, edgecolor="white", zorder=3)
    rect = _annotate_points(axes, points)
    _configure_scatter_x_axis(axes, x_values)
    _sample_note(axes, "Players with different sample sizes are shown together.")
    return figure, rect


def _player_win_rate_figure(
    analysis: DescriptiveAnalysis,
) -> tuple[Figure, LayoutRect | None]:
    points = [
        (row.sessions_attended, float(row.winning_session_rate) * 100, row)
        for row in _ordered_players(analysis)
        if row.winning_session_rate is not None
    ]
    figure_width = 12 if len(points) > _DIRECT_LABEL_LIMIT else 10
    figure, axes = plt.subplots(figsize=(figure_width, max(4.5, 0.3 * len(points) + 3.5)))
    _prepare_axes(
        axes,
        title="Observed winning-session rate by attendance",
        xlabel="Sessions attended (sample size)",
        ylabel="Winning-session rate (%)",
    )

    pooled_rate = analysis.overall.winning_observation_rate
    if pooled_rate is not None:
        axes.axhline(
            float(pooled_rate) * 100,
            color=_ZERO_COLOR,
            linestyle="--",
            linewidth=1.2,
            label="Pooled observed rate",
            zorder=2,
        )
        axes.legend(loc="upper right")
    if not points:
        _empty_message(axes, "No winning-session rates available")
        return figure, None

    x_values = [point[0] for point in points]
    y_values = [point[1] for point in points]
    axes.scatter(x_values, y_values, s=70, alpha=0.82, edgecolor="white", zorder=3)
    rect = _annotate_points(axes, points)
    _configure_scatter_x_axis(axes, x_values)
    axes.set_ylim(-2, 102)
    axes.yaxis.set_major_formatter(PercentFormatter(xmax=100))
    _sample_note(axes, "Small-sample rates are less stable; points are observed outcomes.")
    return figure, rect


def _annotate_points(
    axes: Axes, points: list[tuple[int, float, PlayerPerformance]]
) -> LayoutRect | None:
    labels = _point_labels(points)
    if len(points) > _DIRECT_LABEL_LIMIT:
        for (x_value, y_value, _), label in zip(points, labels, strict=True):
            axes.annotate(
                label,
                (x_value, y_value),
                xytext=(0, 10),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=7,
                zorder=4,
                bbox={
                    "boxstyle": "circle,pad=0.18",
                    "facecolor": "white",
                    "edgecolor": "#555555",
                    "linewidth": 0.6,
                    "alpha": 0.92,
                },
                arrowprops={
                    "arrowstyle": "-",
                    "color": "#555555",
                    "linewidth": 0.5,
                    "alpha": 0.6,
                    "shrinkA": 0,
                    "shrinkB": 2,
                },
            )
        _point_key(axes, points)
        return _LABEL_PANEL_RECT

    for index, ((x_value, y_value, _), label) in enumerate(zip(points, labels, strict=True)):
        offset = ((index % 3) - 1) * 7
        vertical = 7 + (index % 2) * 8
        axes.annotate(
            label,
            (x_value, y_value),
            xytext=(offset, vertical),
            textcoords="offset points",
            ha="center",
            fontsize=8,
            zorder=4,
            bbox={
                "boxstyle": "round,pad=0.15",
                "facecolor": "white",
                "edgecolor": "none",
                "alpha": 0.85,
            },
        )
    return None


def _point_labels(points: list[tuple[int, float, PlayerPerformance]]) -> list[str]:
    if len(points) > _DIRECT_LABEL_LIMIT:
        return [f"#{index}" for index in range(1, len(points) + 1)]
    return [f"{row.player} (n={row.sessions_attended})" for _, _, row in points]


def _point_key_lines(points: list[tuple[int, float, PlayerPerformance]]) -> list[str]:
    return [
        f"#{index}  {row.player} (n={row.sessions_attended})"
        for index, (_, _, row) in enumerate(points, start=1)
    ]


def _point_key(axes: Axes, points: list[tuple[int, float, PlayerPerformance]]) -> None:
    figure = axes.figure
    key = "Point key\n" + "\n".join(_point_key_lines(points))
    figure.text(
        0.74,
        0.5,
        key,
        transform=figure.transFigure,
        ha="left",
        va="center",
        fontsize=7,
        family="monospace",
        zorder=5,
        bbox={
            "boxstyle": "round,pad=0.4",
            "facecolor": "white",
            "edgecolor": "#cccccc",
            "linewidth": 0.6,
            "alpha": 0.96,
        },
    )
    axes.text(
        0.99,
        0.02,
        "Numbers map to the point key at right.",
        transform=axes.transAxes,
        ha="right",
        fontsize=8,
        color="#555555",
    )


def _sample_note(axes: Axes, message: str) -> None:
    axes.text(
        0.02,
        0.02,
        message,
        transform=axes.transAxes,
        fontsize=8,
        color="#555555",
        bbox={"boxstyle": "round", "facecolor": "white", "alpha": 0.85, "edgecolor": "none"},
    )


def _empty_message(axes: Axes, message: str) -> None:
    axes.text(0.5, 0.5, message, ha="center", va="center", transform=axes.transAxes)
    axes.set_xticks([])
    axes.set_yticks([])
