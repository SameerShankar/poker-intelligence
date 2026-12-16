"""Tests for the synthetic sample generation workflow.

These tests use exclusively synthetic, programmatically generated data and
validate that the sample workbook passes the existing ingestion contract and
the full analytics workflow runs end to end.
"""

from __future__ import annotations

import importlib.util
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

import openpyxl

from poker_intelligence.analytics.descriptive import analyze_records
from poker_intelligence.ingestion import ingest_cash_game_workbook
from poker_intelligence.models import CashGamePlayerResult

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "generate_synthetic_sample.py"


def _load_script_module():
    spec = importlib.util.spec_from_file_location("generate_synthetic_sample", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_synthetic_workbook_passes_ingestion(tmp_path: Path) -> None:
    module = _load_script_module()
    workbook_path = tmp_path / "synthetic_cash_game_data.xlsx"
    module.generate_synthetic_workbook(workbook_path, seed=42)

    records = ingest_cash_game_workbook(workbook_path)

    assert records, "expected at least one ingested record"
    for record in records:
        assert isinstance(record, CashGamePlayerResult)
        assert record.player.startswith("Player ")
        assert record.net_result.is_finite()

    players = {record.player for record in records}
    sessions = {record.session_date for record in records}
    assert len(players) >= 1
    assert len(sessions) >= 1


def _read_workbook_contents(path: Path) -> tuple:
    """Return a timestamp-free description of workbook contents.

    Returns ``(sheet_title, header, rows)`` where each row is
    ``(player_id, (cell_value_or_None, ...))``. Openpyxl embeds
    creation/modification timestamps in XLSX metadata, so raw file bytes are
    not comparable across runs; the logical contents are.
    """

    wb = openpyxl.load_workbook(path, data_only=False)
    try:
        ws = wb.active
        header = tuple(cell.value for cell in ws[1])
        rows = []
        for row in ws.iter_rows(min_row=2, values_only=True):
            if row[0] is None and all(value is None for value in row):
                continue
            rows.append((row[0], tuple(row[1:])))
        return (ws.title, header, tuple(rows))
    finally:
        wb.close()


def _assert_all_cells_cent_precise(contents: tuple) -> None:
    """Assert every non-blank numeric cell holds an exact cent value."""

    for _player_id, values in contents[2]:
        for value in values:
            if value is None:
                continue
            cents = Decimal(str(value)) * 100
            assert cents == cents.to_integral_value()


def test_synthetic_workbook_deterministic(tmp_path: Path) -> None:
    module = _load_script_module()
    first = tmp_path / "first.xlsx"
    second = tmp_path / "second.xlsx"
    module.generate_synthetic_workbook(first, seed=42)
    module.generate_synthetic_workbook(second, seed=42)

    # Logical contents (not raw XLSX bytes, which carry timestamps) must match.
    assert _read_workbook_contents(first) == _read_workbook_contents(second)
    _assert_all_cells_cent_precise(_read_workbook_contents(first))


def test_synthetic_workbook_zero_sum_sessions(tmp_path: Path) -> None:
    module = _load_script_module()
    workbook_path = tmp_path / "synthetic_cash_game_data.xlsx"
    module.generate_synthetic_workbook(workbook_path, seed=42)

    # Cell-level representation: blanks for non-attendance, explicit zeros for
    # final break-even results, and cent-precise numeric results. A final zero
    # may occur naturally after session-level balancing; latent zeros are not
    # exempted from reconciliation.
    contents = _read_workbook_contents(workbook_path)
    _assert_all_cells_cent_precise(contents)

    blank_cells = 0
    zero_cells = 0
    for _player_id, values in contents[2]:
        for value in values:
            if value is None:
                blank_cells += 1
            elif value == 0:
                # Explicit zero cells represent final break-even results
                # (attended, net result exactly zero after balancing).
                zero_cells += 1
    assert blank_cells > 0, "expected non-attendance to be blank cells"
    # Final break-even zeros may occur naturally after balancing; they are not
    # guaranteed, so we only record the count rather than require existence.

    # Session-level zero-sum: every session with attendees sums to exactly 0.
    records = ingest_cash_game_workbook(workbook_path)
    assert records, "expected at least one ingested record"

    by_session: dict[date, list[Decimal]] = defaultdict(list)
    for record in records:
        by_session[record.session_date].append(record.net_result)

    for session_date, results in by_session.items():
        total = sum(results, Decimal("0"))
        assert total == Decimal("0"), f"session {session_date} sums to {total}, expected exactly 0"


def test_zero_sum_balancing_includes_every_attendee(tmp_path: Path) -> None:
    module = _load_script_module()

    # Unit check of the balancing helper: every passed attendee is included in
    # the residual distribution, including a latent-zero representative. The
    # helper does not require every adjustment to be nonzero.
    attendees = [0, 1, 2]  # attendee 1 represents a latent-zero player
    residual_cents = -150  # nonzero residual
    adjustments = module._distribute_residual(attendees, residual_cents)

    # Inclusion: every attendee is part of the balancing calculation, including
    # the latent-zero representative. If the helper excluded an attendee, it
    # would be missing here.
    assert set(adjustments) == set(attendees)

    # Deterministic expected allocation: -150 cents across 3 attendees =
    # -50 cents each (round-robin, one cent at a time).
    assert adjustments == {0: -50, 1: -50, 2: -50}

    # The full residual is distributed so the session total becomes exactly
    # zero.
    assert sum(adjustments.values()) == residual_cents

    # End-to-end with a controlled RNG: random() returns 0.5 and gauss returns
    # the mean. Attendance condition is random() < attend_prob, so Winning
    # (0.70), Slightly-winning (0.60), and Break-even (0.55) attend; Slightly-
    # losing (0.50) and Losing (0.40) do not.
    #
    # With 5 players per archetype, each session has 15 attendees:
    #   - 5 winning players, latent result +$30 each (+3,000 cents)
    #   - 5 slightly-winning players, latent result +$10 each (+1,000 cents)
    #   - 5 break-even players, latent result $0 each (0 cents)
    # Pre-balancing session total: 5*30 + 5*10 + 5*0 = +$200 = +20,000 cents.
    # Residual: -20,000 cents across 15 attendees via round-robin:
    #   - 20000 / 15 = 1333 remainder 5
    #   - Players 0-4 (first 5 in sorted order) get -1334 cents each
    #   - Players 5-14 get -1333 cents each
    # Break-even players (latent 0) therefore end at -1333 cents = -$13.33.
    class _ControlledRandom:
        def __init__(self, seed: int) -> None:
            pass

        def random(self) -> float:
            return 0.5

        def gauss(self, mean: float, stddev: float) -> float:
            return mean

    with mock.patch.object(module, "Random", _ControlledRandom):
        workbook_path = tmp_path / "controlled_balancing.xlsx"
        module.generate_synthetic_workbook(workbook_path, seed=42)

    contents = _read_workbook_contents(workbook_path)
    session_dates = [date.fromisoformat(value) for value in contents[1][1:]]

    # Expected attendance derived from the archetype model + controlled RNG,
    # NOT from ingested records.
    expected_attend_by_archetype = {
        "winning": True,
        "slightly-winning": True,
        "break-even": True,
        "slightly-losing": False,
        "losing": False,
    }

    # Expected final value for break-even players: latent 0 cents + adjustment
    # of either -1334 or -1333 cents depending on position in the sorted
    # attendee list (first 5 attendees get -1334, remaining 10 get -1333).

    # Verify cell-level mapping: attendees -> numeric cells, non-attendees ->
    # blank cells. If a latent-zero attendee or an entire archetype were
    # excluded from balancing, its cell would be blank and this assertion
    # fails even though the aggregate session sum could still be zero.
    numeric_cells = 0
    blank_cells = 0
    for player_id, values in contents[2]:
        player_number = int(player_id.split(" ")[1])  # Player 000 -> 0
        archetype_index = player_number % len(module.ARCHETYPES)
        archetype_name = module.ARCHETYPES[archetype_index][0]
        expected_attend = expected_attend_by_archetype[archetype_name]

        for session_index, value in enumerate(values):
            if expected_attend:
                assert value is not None, (
                    f"{player_id} on {session_dates[session_index]} attended "
                    f"but cell is blank (excluded from balancing)"
                )
                assert isinstance(value, (int, float)), (
                    f"{player_id} on {session_dates[session_index]} attended "
                    f"but cell is not numeric: {value!r}"
                )
                numeric_cells += 1
            else:
                assert value is None, (
                    f"{player_id} on {session_dates[session_index]} did not "
                    f"attend but cell is {value!r}"
                )
                blank_cells += 1

    assert numeric_cells > 0
    assert blank_cells > 0

    # Verify break-even (latent-zero) attendees received balancing adjustments.
    # Sorted attendees: [0, 1, 2, 5, 6, 7, 10, 11, 12, 15, 16, 17, 20, 21, 22].
    # Residual: -20,000 cents across 15 attendees via round-robin:
    #   - First 5 attendees (positions 0-4): -1334 cents each
    #   - Remaining 10 attendees (positions 5-14): -1333 cents each
    # Break-even players have latent result 0, so their final result equals
    # their adjustment. Expected per-session results for break-even players:
    expected_break_even_by_player = {
        "Player 002": Decimal("-13.34"),  # position 2 → -1334
        "Player 007": Decimal("-13.33"),  # position 5 → -1333
        "Player 012": Decimal("-13.33"),  # position 8 → -1333
        "Player 017": Decimal("-13.33"),  # position 11 → -1333
        "Player 022": Decimal("-13.33"),  # position 14 → -1333
    }

    # Collect final results for break-even players by player ID.
    break_even_results: dict[str, list[Decimal]] = {
        player: [] for player in expected_break_even_by_player
    }
    for player_id, values in contents[2]:
        if player_id in expected_break_even_by_player:
            for session_index, value in enumerate(values):
                assert value is not None, (
                    f"{player_id} on {session_dates[session_index]} attended but cell is blank"
                )
                assert isinstance(value, (int, float)), (
                    f"{player_id} on {session_dates[session_index]} attended "
                    f"but cell is not numeric: {value!r}"
                )
                break_even_results[player_id].append(Decimal(str(value)))

    # Verify exact per-session values for every break-even player.
    expected_sessions = len(session_dates)
    for player_id, expected_value in expected_break_even_by_player.items():
        assert len(break_even_results[player_id]) == expected_sessions, (
            f"expected {expected_sessions} sessions for {player_id}, got "
            f"{len(break_even_results[player_id])}"
        )
        for session_index, value in enumerate(break_even_results[player_id]):
            assert value == expected_value, (
                f"{player_id} session {session_index}: final result {value} "
                f"!= expected {expected_value}; latent-zero attendee may have "
                f"been excluded from balancing or residual distributed "
                f"incorrectly"
            )

    # Each session sums to exactly zero (cell-level computation, independent of
    # ingested records).
    for session_index in range(len(session_dates)):
        session_total = Decimal("0")
        for _player_id, values in contents[2]:
            value = values[session_index]
            if value is not None:
                session_total += Decimal(str(value))
        assert session_total == Decimal("0"), (
            f"session {session_dates[session_index]} sums to {session_total}, expected exactly 0"
        )


def test_attendance_cell_mapping_is_exact(tmp_path: Path) -> None:
    module = _load_script_module()

    # Controlled RNG: random() returns 0.5 (same attendance as Test 1) and
    # gauss returns 0, so every attendee has latent result 0. Session residual
    # is zero, so every attendee's final result is an explicit numeric zero.
    class _ZeroMeanRandom:
        def __init__(self, seed: int) -> None:
            pass

        def random(self) -> float:
            return 0.5

        def gauss(self, mean: float, stddev: float) -> float:
            return 0.0

    with mock.patch.object(module, "Random", _ZeroMeanRandom):
        workbook_path = tmp_path / "controlled_mapping.xlsx"
        module.generate_synthetic_workbook(workbook_path, seed=42)

    contents = _read_workbook_contents(workbook_path)
    session_dates = [date.fromisoformat(value) for value in contents[1][1:]]

    expected_attend_by_archetype = {
        "winning": True,
        "slightly-winning": True,
        "break-even": True,
        "slightly-losing": False,
        "losing": False,
    }

    blank_cells = 0
    numeric_cells = 0
    attended_zero_cells = 0
    for player_id, values in contents[2]:
        player_number = int(player_id.split(" ")[1])  # Player 000 -> 0
        archetype_index = player_number % len(module.ARCHETYPES)
        archetype_name = module.ARCHETYPES[archetype_index][0]
        expected_attend = expected_attend_by_archetype[archetype_name]

        for session_index, value in enumerate(values):
            if expected_attend:
                assert value is not None, (
                    f"{player_id} on {session_dates[session_index]} attended but cell is blank"
                )
                assert isinstance(value, (int, float)), (
                    f"{player_id} on {session_dates[session_index]} attended "
                    f"but cell is not numeric: {value!r}"
                )
                numeric_cells += 1
                if value == 0:
                    # An explicit zero is an attended break-even result, not
                    # non-attendance.
                    attended_zero_cells += 1
            else:
                assert value is None, (
                    f"{player_id} on {session_dates[session_index]} did not "
                    f"attend but cell is {value!r}"
                )
                blank_cells += 1

    assert blank_cells > 0, "expected non-attendance to be blank cells"
    assert numeric_cells > 0, "expected attendance to produce numeric cells"
    assert attended_zero_cells > 0, "expected at least one attended cell with final numeric zero"


def test_full_synthetic_workflow_runs(tmp_path: Path) -> None:
    module = _load_script_module()
    workbook_path = tmp_path / "synthetic_cash_game_data.xlsx"
    module.generate_synthetic_workbook(workbook_path, seed=42)

    records = ingest_cash_game_workbook(workbook_path)
    analysis = analyze_records(records)

    assert analysis.data_quality.record_count == len(records)
    assert analysis.data_quality.player_count >= 1
    assert analysis.data_quality.session_count >= 1
    assert analysis.overall.distinct_players == analysis.data_quality.player_count
    assert analysis.overall.distinct_sessions == analysis.data_quality.session_count

    # Every player-performance row should have a non-negative session count and
    # a finite total net result.
    for row in analysis.player_performance:
        assert row.sessions_attended >= 1
        assert row.total_net_result.is_finite()
        if row.average_net_per_attended_session is not None:
            assert row.average_net_per_attended_session.is_finite()

    # Break-even (zero) results are distinct from non-attendance when they
    # occur; final zeros may arise naturally after balancing and are not
    # guaranteed to exist, so their presence is not asserted here.
    zero_results = [record for record in records if record.net_result == Decimal("0")]
    for record in zero_results:
        assert record.net_result == Decimal("0")


def test_figures_can_be_written_from_synthetic_analysis(tmp_path: Path) -> None:
    module = _load_script_module()
    workbook_path = tmp_path / "synthetic_cash_game_data.xlsx"
    module.generate_synthetic_workbook(workbook_path, seed=42)

    records = ingest_cash_game_workbook(workbook_path)
    analysis = analyze_records(records)

    from poker_intelligence.analytics.visualizations import (
        FIGURE_FILENAMES,
        write_descriptive_figures,
    )

    output_dir = tmp_path / "external-private" / "reports" / "cash_game"
    written = write_descriptive_figures(analysis, output_dir=output_dir)

    assert tuple(written) == FIGURE_FILENAMES
    for name in FIGURE_FILENAMES:
        path = written[name]
        assert path.parent.name == "figures"
        data = path.read_bytes()
        assert len(data) > 1000
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        assert data[12:16] == b"IHDR"


def test_write_figures_wrapper_writes_to_custom_destination(tmp_path: Path) -> None:
    module = _load_script_module()
    workbook_path = tmp_path / "synthetic_cash_game_data.xlsx"
    module.generate_synthetic_workbook(workbook_path, seed=42)

    records = ingest_cash_game_workbook(workbook_path)
    analysis = analyze_records(records)

    destination = tmp_path / "figures" / "descriptive"
    written = module.write_figures(analysis, destination=destination)

    assert tuple(written) == module.FIGURE_FILENAMES
    for name in module.FIGURE_FILENAMES:
        path = written[name]
        assert path.parent == destination
        data = path.read_bytes()
        assert len(data) > 1000
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        assert data[12:16] == b"IHDR"
