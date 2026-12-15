from __future__ import annotations

import struct
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest

from poker_intelligence.analytics.descriptive import (
    DescriptiveAnalysis,
    MonthlyOutcome,
    PlayerPerformance,
    analyze_records,
)
from poker_intelligence.analytics.report import ReportGenerationError
from poker_intelligence.analytics.visualizations import (
    FIGURE_FILENAMES,
    _monthly_rows,
    _ordered_players,
    _outcome_shares,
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
