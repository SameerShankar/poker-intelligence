"""Synthetic-only tests for Excel ingestion and normalization.

Every workbook in this module is created in a pytest temporary directory. No
private or real player/session data is required.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook

from poker_intelligence.ingestion import (
    DuplicatePlayerError,
    FormulaCellError,
    InvalidCellValueError,
    RawWorksheet,
    WorkbookReadError,
    WorkbookStructureError,
    ingest_cash_game_workbook,
    normalize_worksheet,
    read_worksheet,
    read_worksheet_bytes,
)
from poker_intelligence.models import CashGamePlayerResult


def _write_workbook(path: Path, worksheets: dict[str, list[list[object]]]) -> Path:
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, rows in worksheets.items():
        worksheet = workbook.create_sheet(title=title)
        for row in rows:
            worksheet.append(row)
    workbook.save(path)
    workbook.close()
    return path


def _write_single_sheet_workbook(path: Path, rows: list[list[object]]) -> Path:
    return _write_workbook(path, {"Sessions": rows})


def test_normalizes_positive_and_negative_results(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-06-20", "2025-06-21"],
            ["Player One", 125.5, -40],
            ["Player Two", 10, -2.5],
        ],
    )

    records = ingest_cash_game_workbook(workbook_path)

    assert records == [
        CashGamePlayerResult(
            player="Player One",
            session_date=date(2025, 6, 20),
            net_result=Decimal("125.5"),
        ),
        CashGamePlayerResult(
            player="Player One",
            session_date=date(2025, 6, 21),
            net_result=Decimal("-40"),
        ),
        CashGamePlayerResult(
            player="Player Two",
            session_date=date(2025, 6, 20),
            net_result=Decimal("10"),
        ),
        CashGamePlayerResult(
            player="Player Two",
            session_date=date(2025, 6, 21),
            net_result=Decimal("-2.5"),
        ),
    ]


def test_zero_is_retained_and_blank_cells_are_skipped(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-06-20", "2025-06-21", "2025-06-22"],
            ["Player One", 0, None, -10],
            ["Player Two", None, 5.25, None],
        ],
    )

    records = ingest_cash_game_workbook(workbook_path)

    assert [(record.player, record.session_date, record.net_result) for record in records] == [
        ("Player One", date(2025, 6, 20), Decimal("0")),
        ("Player One", date(2025, 6, 22), Decimal("-10")),
        ("Player Two", date(2025, 6, 21), Decimal("5.25")),
    ]


def test_dates_are_parsed_from_exact_headers(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-01-01", "2025-12-31"],
            ["Player One", 1, 2],
        ],
    )

    records = ingest_cash_game_workbook(workbook_path)

    assert [record.session_date for record in records] == [
        date(2025, 1, 1),
        date(2025, 12, 31),
    ]


def test_numeric_values_convert_to_decimal_without_float_artifacts(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-06-20", "2025-06-21", "2025-06-22"],
            ["Player One", 125, 0.1, 125.5],
        ],
    )

    records = ingest_cash_game_workbook(workbook_path)

    assert [record.net_result for record in records] == [
        Decimal("125"),
        Decimal("0.1"),
        Decimal("125.5"),
    ]


@pytest.mark.parametrize(
    "bad_header",
    [
        "2025-6-20",  # not zero-padded
        "20250620",  # ISO basic format
        "2025/06/20",  # non-ISO separators
        "2025-02-30",  # invalid calendar date
        "20-06-2025",  # wrong field order
        "not-a-date",  # non-date text
        datetime(2025, 6, 20),  # Excel date type instead of an exact string
    ],
)
def test_invalid_date_headers_are_rejected(tmp_path: Path, bad_header: object) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", bad_header],
            ["Player One", 10],
        ],
    )

    with pytest.raises(WorkbookStructureError):
        ingest_cash_game_workbook(workbook_path)


@pytest.mark.parametrize(
    "bad_value",
    [
        "abc",  # non-numeric text
        "12,50",  # non-dot decimal separator
        True,
        False,
        "NaN",  # non-finite decimal string
        "Infinity",
        "-Infinity",
        date(2025, 6, 20),  # wrong cell type
    ],
)
def test_invalid_financial_values_are_rejected(tmp_path: Path, bad_value: object) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-06-20"],
            ["Player One", bad_value],
        ],
    )

    with pytest.raises(InvalidCellValueError):
        ingest_cash_game_workbook(workbook_path)


@pytest.mark.parametrize(
    "bad_value",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
    ],
)
def test_non_finite_numeric_values_are_rejected(bad_value: object) -> None:
    worksheet = RawWorksheet(
        headers=("Player", "2025-06-20"),
        rows=(("Player One", bad_value),),
    )

    with pytest.raises(InvalidCellValueError, match="finite"):
        normalize_worksheet(worksheet)


@pytest.mark.parametrize(
    "bad_player",
    [
        None,
        "",
        "   ",
        123,
        True,
    ],
)
def test_invalid_or_blank_player_names_are_rejected(
    tmp_path: Path,
    bad_player: object,
) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-06-20"],
            [bad_player, 10],
        ],
    )

    with pytest.raises(InvalidCellValueError):
        ingest_cash_game_workbook(workbook_path)


def test_multiple_worksheets_are_rejected(tmp_path: Path) -> None:
    workbook_path = _write_workbook(
        tmp_path / "synthetic.xlsx",
        {
            "First": [
                ["Player", "2025-06-20"],
                ["Player One", 10],
            ],
            "Second": [
                ["Player", "2025-06-21"],
                ["Player Two", 20],
            ],
        },
    )

    with pytest.raises(WorkbookStructureError, match="exactly one worksheet"):
        ingest_cash_game_workbook(workbook_path)


def test_missing_player_identifier_header_is_rejected(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            [None, "2025-06-20"],
            ["Player One", 10],
        ],
    )

    with pytest.raises(WorkbookStructureError, match="player identifier"):
        ingest_cash_game_workbook(workbook_path)


def test_first_column_cannot_be_a_session_date(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["2025-06-20", "2025-06-21"],
            ["Player One", 10],
        ],
    )

    with pytest.raises(WorkbookStructureError, match="player identifiers"):
        ingest_cash_game_workbook(workbook_path)


def test_worksheet_without_date_columns_is_rejected(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player"],
            ["Player One"],
        ],
    )

    with pytest.raises(WorkbookStructureError, match="at least one session date column"):
        ingest_cash_game_workbook(workbook_path)


def test_empty_worksheet_is_rejected(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(tmp_path / "synthetic.xlsx", [])

    with pytest.raises(WorkbookStructureError, match="worksheet is empty"):
        ingest_cash_game_workbook(workbook_path)


def test_header_only_workbook_returns_no_records(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [["Player", "2025-06-20"]],
    )

    assert ingest_cash_game_workbook(workbook_path) == []


def test_fully_blank_rows_are_ignored(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-06-20"],
            ["Player One", 10],
            [None, None],
        ],
    )

    records = ingest_cash_game_workbook(workbook_path)

    assert len(records) == 1
    assert records[0].player == "Player One"


def test_whitespace_only_financial_cells_are_skipped() -> None:
    worksheet = RawWorksheet(
        headers=("Player", "2025-06-20"),
        rows=(("Player One", "   "),),
    )

    assert normalize_worksheet(worksheet) == []


def test_numeric_player_identifier_with_blank_session_cells_is_rejected() -> None:
    worksheet = RawWorksheet(
        headers=("Player", "2025-06-20"),
        rows=((123, None),),
    )

    with pytest.raises(InvalidCellValueError, match=r"row 2, column 1: invalid player"):
        normalize_worksheet(worksheet)


def test_whitespace_only_player_identifier_with_blank_session_cells_is_rejected() -> None:
    worksheet = RawWorksheet(
        headers=("Player", "2025-06-20"),
        rows=(("   ", None),),
    )

    with pytest.raises(InvalidCellValueError, match=r"row 2, column 1: invalid player"):
        normalize_worksheet(worksheet)


def test_valid_player_identifier_with_blank_session_cells_is_accepted() -> None:
    worksheet = RawWorksheet(
        headers=("Player", "2025-06-20", "2025-06-21"),
        rows=(("Player One", None, "   "),),
    )

    assert normalize_worksheet(worksheet) == []


def test_duplicate_player_rows_are_rejected(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-06-20", "2025-06-21"],
            ["Player One", 10, 20],
            ["Player Two", 30, 40],
            ["Player One", 50, 60],
        ],
    )

    with pytest.raises(
        DuplicatePlayerError,
        match=r"row 4: duplicate player identifier; first occurrence at row 2",
    ):
        ingest_cash_game_workbook(workbook_path)


def test_duplicate_player_with_blank_session_cells_is_rejected(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-06-20", "2025-06-21"],
            ["Player One", 10, None],
            ["Player One", None, None],
        ],
    )

    with pytest.raises(
        DuplicatePlayerError,
        match=r"row 3: duplicate player identifier; first occurrence at row 2",
    ):
        ingest_cash_game_workbook(workbook_path)


def test_duplicate_player_error_does_not_echo_player_name(tmp_path: Path) -> None:
    private_player = "PRIVATE-PLAYER-NAME"
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-06-20"],
            [private_player, 10],
            [private_player, 20],
        ],
    )

    with pytest.raises(DuplicatePlayerError) as exc_info:
        ingest_cash_game_workbook(workbook_path)

    assert private_player not in str(exc_info.value)


def test_formula_cell_without_cached_result_is_rejected(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-06-20", "2025-06-21"],
            ["Player One", 10, "=B2+5"],
        ],
    )

    with pytest.raises(
        FormulaCellError,
        match=r"row 2, column 3: formula cells are not supported",
    ):
        ingest_cash_game_workbook(workbook_path)


def test_formula_in_player_identifier_cell_is_rejected(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-06-20"],
            ['="Player " & "One"', 10],
        ],
    )

    with pytest.raises(
        FormulaCellError,
        match=r"row 2, column 1: formula cells are not supported",
    ):
        ingest_cash_game_workbook(workbook_path)


def test_formula_error_does_not_echo_formula_text(tmp_path: Path) -> None:
    private_formula = '="PRIVATE-FORMULA-TEXT"'
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-06-20"],
            ["Player One", private_formula],
        ],
    )

    with pytest.raises(FormulaCellError) as exc_info:
        ingest_cash_game_workbook(workbook_path)

    message = str(exc_info.value)
    assert "PRIVATE-FORMULA-TEXT" not in message
    assert private_formula not in message


def test_malformed_row_width_is_rejected() -> None:
    worksheet = RawWorksheet(
        headers=("Player", "2025-06-20"),
        rows=(("Player One",),),
    )

    with pytest.raises(WorkbookStructureError, match=r"row 2 has 1 cells"):
        normalize_worksheet(worksheet)


def test_missing_workbook_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(WorkbookReadError, match="not a readable file"):
        ingest_cash_game_workbook(tmp_path / "does-not-exist.xlsx")


def test_unreadable_workbook_is_rejected(tmp_path: Path) -> None:
    workbook_path = tmp_path / "not-a-workbook.xlsx"
    workbook_path.write_text("this is not an Excel file", encoding="utf-8")

    with pytest.raises(WorkbookReadError, match="could not read workbook"):
        ingest_cash_game_workbook(workbook_path)


def test_error_messages_do_not_echo_private_values(tmp_path: Path) -> None:
    private_player = "PRIVATE-PLAYER-NAME"
    private_amount = "PRIVATE-AMOUNT"
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-06-20"],
            [private_player, private_amount],
        ],
    )

    with pytest.raises(InvalidCellValueError) as exc_info:
        ingest_cash_game_workbook(workbook_path)

    message = str(exc_info.value)
    assert private_player not in message
    assert private_amount not in message
    assert exc_info.value.__cause__ is None


def test_duplicate_exact_session_date_headers_are_rejected(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-06-20", "2025-06-20"],
            ["Player One", 10, 20],
        ],
    )

    with pytest.raises(WorkbookStructureError) as exc_info:
        ingest_cash_game_workbook(workbook_path)

    message = str(exc_info.value)
    assert "column 3" in message
    assert "first occurrence at column 2" in message


def test_duplicate_date_headers_are_rejected_before_row_processing() -> None:
    worksheet = RawWorksheet(
        headers=("Player", "2025-06-20", "2025-06-20"),
        rows=(("Player One", 10),),  # malformed width is irrelevant
    )

    with pytest.raises(WorkbookStructureError, match="duplicate session date header"):
        normalize_worksheet(worksheet)


def test_byte_parsing_matches_path_parsing_and_is_repeatable(tmp_path: Path) -> None:
    workbook_path = _write_single_sheet_workbook(
        tmp_path / "synthetic.xlsx",
        [
            ["Player", "2025-06-20"],
            ["Player One", 10],
        ],
    )
    payload = workbook_path.read_bytes()

    from_path = read_worksheet(workbook_path)
    from_bytes = read_worksheet_bytes(payload)

    assert from_bytes == from_path
    assert read_worksheet_bytes(payload) == from_bytes
    assert normalize_worksheet(from_bytes) == normalize_worksheet(from_path)


def test_unreadable_workbook_payload_is_rejected() -> None:
    with pytest.raises(WorkbookReadError, match="could not read workbook"):
        read_worksheet_bytes(b"this is not an Excel file")


@pytest.mark.parametrize("payload", ["text", bytearray(b"bytes"), None])
def test_non_byte_workbook_payloads_are_rejected(payload: object) -> None:
    with pytest.raises(TypeError):
        read_worksheet_bytes(payload)  # type: ignore[arg-type]
