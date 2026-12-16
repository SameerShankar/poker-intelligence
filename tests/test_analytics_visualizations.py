from __future__ import annotations

import struct
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import matplotlib.pyplot as plt
import pytest

from poker_intelligence.analytics.descriptive import (
    DescriptiveAnalysis,
    MonthlyOutcome,
    PlayerPerformance,
    analyze_records,
)
from poker_intelligence.analytics.report import ReportGenerationError
from poker_intelligence.analytics.visualizations import (
    _LABEL_PANEL_RECT,
    FIGURE_FILENAMES,
    _monthly_activity_figure,
    _monthly_outcomes_figure,
    _monthly_rows,
    _ordered_players,
    _outcome_shares,
    _player_average_figure,
    _player_totals_figure,
    _player_win_rate_figure,
    _point_key_lines,
    _point_labels,
    _result_color,
    write_configured_descriptive_figures,
    write_descriptive_figures,
)
from poker_intelligence.models import CashGamePlayerResult
from poker_intelligence.storage.paths import StoragePaths

RUN_ID = UUID("11111111-2222-3333-4444-555555555555")


def _records() -> list[CashGamePlayerResult]:
    # Synthetic-only records: positive, negative, zero, missing month, and n=1.
    return [
        CashGamePlayerResult(
            player="P1", session_date=date(2025, 1, 10), net_result=Decimal("100")
        ),
        CashGamePlayerResult(
            player="P2", session_date=date(2025, 1, 10), net_result=Decimal("-25")
        ),
        CashGamePlayerResult(
            player="P1", session_date=date(2025, 3, 12), net_result=Decimal("-40")
        ),
        CashGamePlayerResult(player="P2", session_date=date(2025, 3, 12), net_result=Decimal("0")),
        CashGamePlayerResult(player="P3", session_date=date(2025, 3, 12), net_result=Decimal("10")),
    ]


def _output_dir(tmp_path: Path) -> Path:
    return tmp_path / "external-private" / "reports" / "cash_game"


def _records_28() -> list[CashGamePlayerResult]:
    # Synthetic-only, one session per player. All values are test placeholders.
    return [
        CashGamePlayerResult(
            player=f"Player {index:02d}",
            session_date=date(2025, 1, 10 + (index % 5)),
            net_result=Decimal(index - 14),
        )
        for index in range(28)
    ]


def _records_diverse_attendance() -> list[CashGamePlayerResult]:
    # Synthetic records with diverse attendance counts (1-10 sessions per player)
    records = []
    for player_idx in range(15):
        sessions = (player_idx % 10) + 1  # 1 to 10 sessions
        for session_idx in range(sessions):
            records.append(
                CashGamePlayerResult(
                    player=f"Player {player_idx:02d}",
                    session_date=date(2025, 1, 10 + session_idx),
                    net_result=Decimal(player_idx - 7),
                )
            )
    return records


def _analysis() -> DescriptiveAnalysis:
    return analyze_records(_records())


def _points(analysis: DescriptiveAnalysis) -> list[tuple[int, float, PlayerPerformance]]:
    return [
        (row.sessions_attended, float(row.average_net_per_attended_session), row)
        for row in _ordered_players(analysis)
        if row.average_net_per_attended_session is not None
    ]


def _assert_valid_png(path: Path) -> None:
    data = path.read_bytes()
    assert len(data) > 1000
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert data[12:16] == b"IHDR"
    width, height = struct.unpack(">II", data[16:24])
    assert width > 0
    assert height > 0


def test_write_descriptive_figures_creates_five_valid_pngs(tmp_path: Path) -> None:
    paths = write_descriptive_figures(_analysis(), output_dir=_output_dir(tmp_path))

    assert tuple(paths) == FIGURE_FILENAMES
    for name in FIGURE_FILENAMES:
        path = paths[name]
        assert path.parent.name == "figures"
        assert path.is_file()
        _assert_valid_png(path)


def test_figure_generation_is_deterministic(tmp_path: Path) -> None:
    analysis = _analysis()
    first = write_descriptive_figures(analysis, output_dir=_output_dir(tmp_path) / "first")
    second = write_descriptive_figures(analysis, output_dir=_output_dir(tmp_path) / "second")

    assert tuple(first) == tuple(second)
    for name in FIGURE_FILENAMES:
        assert first[name].read_bytes() == second[name].read_bytes()


def test_monthly_rows_are_chronological_and_do_not_fabricate_months() -> None:
    analysis = _analysis()
    reversed_analysis = replace(
        analysis, monthly_outcomes=tuple(reversed(analysis.monthly_outcomes))
    )

    rows = _monthly_rows(reversed_analysis)

    assert [row.month for row in rows] == ["2025-01", "2025-03"]
    assert len(rows) == 2


def test_player_ordering_is_by_total_result_then_player() -> None:
    rows = _ordered_players(_analysis())

    assert [row.player for row in rows] == ["P1", "P3", "P2"]
    assert [row.total_net_result for row in rows] == [Decimal("60"), Decimal("10"), Decimal("-25")]


def test_monthly_outcome_shares_use_player_session_denominator() -> None:
    march = next(row for row in _analysis().monthly_outcomes if row.month == "2025-03")

    shares = _outcome_shares(march)

    assert shares == pytest.approx((1 / 3, 1 / 3, 1 / 3))
    assert sum(shares) == pytest.approx(1.0)


def test_monthly_outcome_shares_are_correct_when_counts_reconcile() -> None:
    march = next(row for row in _analysis().monthly_outcomes if row.month == "2025-03")
    reconciled = replace(
        march,
        player_session_observations=5,
        winning_observations=2,
        break_even_observations=1,
        losing_observations=2,
    )

    assert _outcome_shares(reconciled) == pytest.approx((2 / 5, 1 / 5, 2 / 5))


def test_monthly_outcome_shares_reject_inconsistent_counts() -> None:
    march = next(row for row in _analysis().monthly_outcomes if row.month == "2025-03")
    inconsistent = replace(march, losing_observations=march.losing_observations + 1)

    with pytest.raises(ValueError, match="do not reconcile"):
        _outcome_shares(inconsistent)


@pytest.mark.parametrize(
    "make_row",
    [
        lambda row: replace(row, winning_observations=-1),
        lambda row: replace(row, break_even_observations=-1),
        lambda row: replace(row, losing_observations=-1),
    ],
)
def test_monthly_outcome_shares_reject_negative_counts(
    make_row: Callable[[MonthlyOutcome], MonthlyOutcome],
) -> None:
    march = next(row for row in _analysis().monthly_outcomes if row.month == "2025-03")

    with pytest.raises(ValueError, match="non-negative"):
        _outcome_shares(make_row(march))


def test_result_colors_distinguish_positive_negative_and_zero() -> None:
    colors = (
        _result_color(Decimal("1")),
        _result_color(Decimal("-1")),
        _result_color(Decimal("0")),
    )

    assert len(set(colors)) == 3


def test_single_session_players_and_unavailable_stddev_do_not_break_figures(
    tmp_path: Path,
) -> None:
    analysis = _analysis()
    single = next(row for row in analysis.player_performance if row.player == "P3")

    assert single.sessions_attended == 1
    assert single.session_result_standard_deviation is None

    paths = write_descriptive_figures(analysis, output_dir=_output_dir(tmp_path))

    for name in FIGURE_FILENAMES:
        _assert_valid_png(paths[name])


def test_point_labels_keep_identifiers_for_small_player_sets() -> None:
    points = _points(_analysis())

    assert _point_labels(points) == ["P1 (n=2)", "P3 (n=1)", "P2 (n=2)"]


def test_scatter_plots_with_28_players_use_numbered_key(tmp_path: Path) -> None:
    analysis = analyze_records(_records_28())
    points = _points(analysis)

    assert len(points) == 28
    assert _point_labels(points) == [f"#{index}" for index in range(1, 29)]

    key_lines = _point_key_lines(points)
    assert len(key_lines) == 28
    assert "Player 27 (n=1)" in key_lines[0]
    assert all("(n=1)" in line for line in key_lines)

    paths = write_descriptive_figures(analysis, output_dir=_output_dir(tmp_path))
    _assert_valid_png(paths["player_average_vs_attendance.png"])
    _assert_valid_png(paths["player_win_rate_vs_attendance.png"])


def test_write_rejects_output_inside_git_repository(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)

    with pytest.raises(ReportGenerationError, match="outside the Git repository"):
        write_descriptive_figures(_analysis(), output_dir=repo / "reports")


def test_configured_figures_use_run_specific_private_directory(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    data_dir = tmp_path / "private-data"
    paths = StoragePaths(data_dir=data_dir)

    written = write_configured_descriptive_figures(
        _analysis(), storage_paths=paths, git_root=repo, run_id=RUN_ID
    )

    expected_dir = data_dir / "reports" / "cash_game" / f"run_id={RUN_ID}" / "figures"
    for name in FIGURE_FILENAMES:
        assert written[name] == expected_dir / name
        _assert_valid_png(written[name])


def test_configured_figures_refuse_repository_storage(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    paths = StoragePaths(data_dir=repo / "data")

    with pytest.raises(ReportGenerationError, match="POKER_DATA_DIR"):
        write_configured_descriptive_figures(
            _analysis(), storage_paths=paths, git_root=repo, run_id=RUN_ID
        )


def test_figures_do_not_embed_absolute_paths(tmp_path: Path) -> None:
    output_dir = _output_dir(tmp_path)
    paths = write_descriptive_figures(_analysis(), output_dir=output_dir)
    path_bytes = str(output_dir).encode("utf-8")

    for name in FIGURE_FILENAMES:
        assert path_bytes not in paths[name].read_bytes()


def _records_many_months() -> list[CashGamePlayerResult]:
    # Synthetic records spanning 12 months to test label spacing
    records = []
    for month in range(1, 13):
        records.append(
            CashGamePlayerResult(
                player="P1", session_date=date(2025, month, 10), net_result=Decimal("100")
            )
        )
        records.append(
            CashGamePlayerResult(
                player="P2", session_date=date(2025, month, 10), net_result=Decimal("-25")
            )
        )
    return records


def _analysis_many_months() -> DescriptiveAnalysis:
    return analyze_records(_records_many_months())


def test_monthly_activity_legend_outside_axes(tmp_path: Path) -> None:
    analysis = _analysis_many_months()
    figure = _monthly_activity_figure(analysis)
    axes = figure.axes[0]
    legend = axes.get_legend()
    assert legend is not None

    # Force a draw to get rendered positions
    figure.canvas.draw()
    renderer = cast(Any, figure.canvas).get_renderer()

    # Get legend and axes bounding boxes in display coordinates
    legend_bbox = legend.get_window_extent(renderer)
    axes_bbox = axes.get_window_extent(renderer)

    # Legend should be to the right of the axes (x0 > axes x1)
    assert legend_bbox.x0 > axes_bbox.x1 - 1  # Allow 1px tolerance

    # The legend is intentionally placed outside the axes area.
    # bbox_inches="tight" in savefig will expand the saved image to include it.
    plt.close(figure)


def test_monthly_outcomes_legend_outside_axes(tmp_path: Path) -> None:
    analysis = _analysis_many_months()
    figure = _monthly_outcomes_figure(analysis)
    axes = figure.axes[0]
    legend = axes.get_legend()
    assert legend is not None

    figure.canvas.draw()
    renderer = cast(Any, figure.canvas).get_renderer()

    legend_bbox = legend.get_window_extent(renderer)
    axes_bbox = axes.get_window_extent(renderer)

    assert legend_bbox.x0 > axes_bbox.x1 - 1

    plt.close(figure)


def test_monthly_figures_use_legend_rect_for_save(tmp_path: Path) -> None:
    # Verify the monthly figures are saved without clipping the legend
    analysis = _analysis_many_months()
    paths = write_descriptive_figures(analysis, output_dir=_output_dir(tmp_path))
    _assert_valid_png(paths["monthly_activity.png"])
    _assert_valid_png(paths["monthly_outcomes.png"])
    # Check that the saved images have reasonable dimensions (wider due to legend)
    # The 14-inch figure at 180 DPI should be ~2520 pixels wide
    import struct

    for name in ("monthly_activity.png", "monthly_outcomes.png"):
        data = paths[name].read_bytes()
        width, height = struct.unpack(">II", data[16:24])
        assert width > 2000  # Should be wide enough for legend
        assert height > 800


def test_scatter_x_axis_tick_density_reduced(tmp_path: Path) -> None:
    # Create analysis with many players having diverse attendance counts
    analysis = analyze_records(_records_diverse_attendance())
    avg_figure, _ = _player_average_figure(analysis)
    wr_figure, _ = _player_win_rate_figure(analysis)

    for figure in (avg_figure, wr_figure):
        axes = figure.axes[0]
        locator = axes.xaxis.get_major_locator()
        # Should use MaxNLocator with limited nbins
        from matplotlib.ticker import MaxNLocator

        assert isinstance(locator, MaxNLocator)
        # Check that the number of ticks is reasonable (<= 8)
        ticks = axes.get_xticks()
        assert len(ticks) <= 9  # MaxNLocator may produce up to nbins+1
        # All ticks should be integers
        for tick in ticks:
            assert float(tick).is_integer()
        plt.close(figure)


def test_win_rate_figure_returns_label_panel_rect(tmp_path: Path) -> None:
    analysis = analyze_records(_records_28())
    figure, rect = _player_win_rate_figure(analysis)
    # With many players, should return the label panel rect for the point key
    assert rect is _LABEL_PANEL_RECT
    plt.close(figure)


def test_player_total_results_unchanged(tmp_path: Path) -> None:
    # Verify the player totals figure is generated without changes to its behavior
    analysis = _analysis()
    figure = _player_totals_figure(analysis)
    axes = figure.axes[0]
    # Should have horizontal bars
    bars = axes.patches
    assert len(bars) == 3  # Three players in test data
    # Y-axis should have player names
    ytick_labels = [label.get_text() for label in axes.get_yticklabels()]
    assert ytick_labels == ["P1", "P3", "P2"]
    plt.close(figure)


def test_point_key_layout_improved(tmp_path: Path) -> None:
    analysis = analyze_records(_records_28())
    points = _points(analysis)
    key_lines = _point_key_lines(points)
    # Key lines should be properly formatted
    assert len(key_lines) == 28
    assert key_lines[0].startswith("#1  Player")
    assert "(n=" in key_lines[0]
    # The key should have consistent formatting
    for line in key_lines:
        assert line.count("  ") == 1  # Two spaces between number and name


def test_monthly_labels_rotation_mode_anchor(tmp_path: Path) -> None:
    analysis = _analysis_many_months()
    for fig_func in (_monthly_activity_figure, _monthly_outcomes_figure):
        figure = fig_func(analysis)
        axes = figure.axes[0]
        for label in axes.get_xticklabels():
            # rotation_mode="anchor" should be set for better alignment
            assert label.get_rotation_mode() == "anchor"
        plt.close(figure)


def _records_single_attendance() -> list[CashGamePlayerResult]:
    # All players have the same attendance (1 session)
    return [
        CashGamePlayerResult(
            player=f"Player {index:02d}",
            session_date=date(2025, 1, 10),
            net_result=Decimal(index - 5),
        )
        for index in range(8)
    ]


def _records_narrow_attendance() -> list[CashGamePlayerResult]:
    # Players have attendance in narrow range (1-3)
    records = []
    for player_idx in range(8):
        sessions = (player_idx % 3) + 1  # 1, 2, or 3
        for session_idx in range(sessions):
            records.append(
                CashGamePlayerResult(
                    player=f"Player {player_idx:02d}",
                    session_date=date(2025, 1, 10 + session_idx),
                    net_result=Decimal(player_idx - 4),
                )
            )
    return records


def _records_wide_attendance() -> list[CashGamePlayerResult]:
    # Players have attendance in wide range (1-20)
    records = []
    for player_idx in range(15):
        sessions = player_idx + 1  # 1 to 15
        for session_idx in range(sessions):
            records.append(
                CashGamePlayerResult(
                    player=f"Player {player_idx:02d}",
                    session_date=date(2025, 1, 10 + session_idx),
                    net_result=Decimal(player_idx - 7),
                )
            )
    return records


def _records_many_players() -> list[CashGamePlayerResult]:
    # 50 players with varied attendance to test annotation placement
    records = []
    for player_idx in range(50):
        sessions = (player_idx % 12) + 1  # 1 to 12
        for session_idx in range(sessions):
            records.append(
                CashGamePlayerResult(
                    player=f"Player {player_idx:02d}",
                    session_date=date(2025, 1, 10 + session_idx),
                    net_result=Decimal((player_idx % 10) - 5),
                )
            )
    return records


def test_scatter_x_axis_single_attendance_value(tmp_path: Path) -> None:
    """Test x-axis ticks when all players have the same attendance."""
    analysis = analyze_records(_records_single_attendance())
    avg_figure, _ = _player_average_figure(analysis)
    wr_figure, _ = _player_win_rate_figure(analysis)

    for figure in (avg_figure, wr_figure):
        axes = figure.axes[0]
        ticks = axes.get_xticks()
        # Should have at least one tick at the attendance value
        assert len(ticks) >= 1
        # All ticks should be integers
        for tick in ticks:
            assert float(tick).is_integer()
        plt.close(figure)


def test_scatter_x_axis_narrow_attendance_range(tmp_path: Path) -> None:
    """Test x-axis ticks with narrow attendance range (1-3)."""
    analysis = analyze_records(_records_narrow_attendance())
    avg_figure, _ = _player_average_figure(analysis)
    wr_figure, _ = _player_win_rate_figure(analysis)

    for figure in (avg_figure, wr_figure):
        axes = figure.axes[0]
        ticks = axes.get_xticks()
        assert len(ticks) >= 2  # Should show multiple integer ticks
        assert len(ticks) <= 9
        for tick in ticks:
            assert float(tick).is_integer()
        plt.close(figure)


def test_scatter_x_axis_wide_attendance_range(tmp_path: Path) -> None:
    """Test x-axis ticks with wide attendance range (1-15)."""
    analysis = analyze_records(_records_wide_attendance())
    avg_figure, _ = _player_average_figure(analysis)
    wr_figure, _ = _player_win_rate_figure(analysis)

    for figure in (avg_figure, wr_figure):
        axes = figure.axes[0]
        ticks = axes.get_xticks()
        assert len(ticks) <= 9  # MaxNLocator nbins=8
        assert len(ticks) >= 3  # min_n_ticks=3
        for tick in ticks:
            assert float(tick).is_integer()
        plt.close(figure)


def _empty_analysis() -> DescriptiveAnalysis:
    """Construct a valid empty DescriptiveAnalysis."""
    return analyze_records([])


def test_scatter_x_axis_empty_dataset(tmp_path: Path) -> None:
    """Test x-axis behavior with no data points."""
    analysis = _empty_analysis()

    avg_figure, avg_rect = _player_average_figure(analysis)
    wr_figure, wr_rect = _player_win_rate_figure(analysis)

    # Both should return None rect for empty data
    assert avg_rect is None
    assert wr_rect is None

    # Figures should have empty plots (no crash)
    avg_axes = avg_figure.axes[0]
    wr_axes = wr_figure.axes[0]

    # No scatter points should be present
    def _has_no_points(ax):
        for coll in ax.collections:
            offsets = coll.get_offsets()
            if hasattr(offsets, "__len__") and len(offsets) > 0:
                return False
        return True

    assert _has_no_points(avg_axes)
    assert _has_no_points(wr_axes)

    # X-axis should be configured but with default limits
    plt.close(avg_figure)
    plt.close(wr_figure)


def test_monthly_figures_saved_with_sufficient_width_for_legend(tmp_path: Path) -> None:
    """Verify monthly figures are saved with enough width to include external legends."""
    analysis = _analysis_many_months()
    paths = write_descriptive_figures(analysis, output_dir=_output_dir(tmp_path))

    # Check image dimensions - should be wide enough for legend
    import struct

    for name in ("monthly_activity.png", "monthly_outcomes.png"):
        data = paths[name].read_bytes()
        width, height = struct.unpack(">II", data[16:24])
        # 14 inches at 180 DPI = 2520 pixels, should be at least 2200
        assert width >= 2200, f"{name} width {width} too small for legend"
        assert height >= 800


def test_monthly_legends_do_not_overlap_bars(tmp_path: Path) -> None:
    """Verify monthly legends are positioned outside the plotting area."""
    analysis = _analysis_many_months()
    for fig_func in (_monthly_activity_figure, _monthly_outcomes_figure):
        figure = fig_func(analysis)
        axes = figure.axes[0]
        legend = axes.get_legend()
        assert legend is not None

        figure.canvas.draw()
        renderer = cast(Any, figure.canvas).get_renderer()

        legend_bbox = legend.get_window_extent(renderer)
        axes_bbox = axes.get_window_extent(renderer)

        # Legend should be outside axes horizontally
        assert legend_bbox.x0 > axes_bbox.x1 - 1

        plt.close(figure)


def test_annotation_placement_many_players_returns_label_panel_rect(tmp_path: Path) -> None:
    """Test that figures with many players return label panel rect and save without errors."""
    analysis = analyze_records(_records_many_players())
    avg_figure, rect = _player_average_figure(analysis)
    wr_figure, rect2 = _player_win_rate_figure(analysis)

    # Both should return the label panel rect for point key
    assert rect is _LABEL_PANEL_RECT
    assert rect2 is _LABEL_PANEL_RECT

    # Save and verify PNGs are valid
    paths = write_descriptive_figures(analysis, output_dir=_output_dir(tmp_path))
    _assert_valid_png(paths["player_average_vs_attendance.png"])
    _assert_valid_png(paths["player_win_rate_vs_attendance.png"])

    plt.close(avg_figure)
    plt.close(wr_figure)


def test_configure_scatter_x_axis_helper(tmp_path: Path) -> None:
    """Test the _configure_scatter_x_axis helper function directly."""
    import matplotlib.pyplot as plt

    from poker_intelligence.analytics.visualizations import _configure_scatter_x_axis

    figure, axes = plt.subplots(figsize=(10, 5))

    # Test with single value
    _configure_scatter_x_axis(axes, [5])
    ticks = axes.get_xticks()
    assert 5.0 in ticks or 5 in ticks
    plt.close(figure)

    # Test with narrow range
    figure, axes = plt.subplots(figsize=(10, 5))
    _configure_scatter_x_axis(axes, [1, 2, 3])
    ticks = axes.get_xticks()
    assert len(ticks) >= 2
    for tick in ticks:
        assert float(tick).is_integer()
    plt.close(figure)

    # Test with wide range
    figure, axes = plt.subplots(figsize=(10, 5))
    _configure_scatter_x_axis(axes, list(range(1, 21)))
    ticks = axes.get_xticks()
    assert len(ticks) <= 9
    assert len(ticks) >= 3
    for tick in ticks:
        assert float(tick).is_integer()
    plt.close(figure)

    # Test with empty list (should not crash)
    figure, axes = plt.subplots(figsize=(10, 5))
    _configure_scatter_x_axis(axes, [])
    plt.close(figure)
