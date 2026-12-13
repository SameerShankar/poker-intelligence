"""Normalize wide-format worksheet data into validated player-session records.

The normalizer owns layout and cell-level interpretation. Field validation for
the canonical record remains in :class:`CashGamePlayerResult`.
"""

from __future__ import annotations

import math
import re
from datetime import date
from decimal import Decimal

from pydantic import ValidationError

from poker_intelligence.ingestion.errors import (
    DuplicatePlayerError,
    InvalidCellValueError,
    WorkbookStructureError,
)
from poker_intelligence.ingestion.excel_reader import RawWorksheet
from poker_intelligence.models import CashGamePlayerResult

_DATE_HEADER_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def normalize_worksheet(worksheet: RawWorksheet) -> list[CashGamePlayerResult]:
    """Convert a wide-format worksheet into normalized player-session records.

    The first column is the player identifier. Every remaining column header
    must be an exact ``YYYY-MM-DD`` session date. Player identifiers must be
    unique across the worksheet. Blank cells are skipped, while numeric zero
    values produce a valid break-even record.
    """

    headers = worksheet.headers
    if len(headers) < 2:
        raise WorkbookStructureError(
            "worksheet must contain a player identifier column followed by "
            "at least one session date column"
        )

    _validate_player_identifier_header(headers[0])
    session_dates = _parse_session_date_headers(headers[1:])

    records: list[CashGamePlayerResult] = []
    first_row_by_player: dict[str, int] = {}
    for row_number, row in enumerate(worksheet.rows, start=2):
        if len(row) != len(headers):
            raise WorkbookStructureError(
                f"row {row_number} has {len(row)} cells; expected {len(headers)}"
            )

        # Formatting-only rows can appear in real workbooks. A row with no
        # player identifier and no values is not a player record.
        if _is_genuinely_blank_row(row):
            continue

        player = _validate_player_identifier(row[0], row_number=row_number, column_number=1)

        first_row_number = first_row_by_player.get(player)
        if first_row_number is not None:
            # Do not include the identifier itself: it may be a private
            # player name.
            raise DuplicatePlayerError(
                f"row {row_number}: duplicate player identifier; "
                f"first occurrence at row {first_row_number}"
            )
        first_row_by_player[player] = row_number

        for column_number, (value, session_date) in enumerate(
            zip(row[1:], session_dates, strict=True),
            start=2,
        ):
            if _is_blank(value):
                continue

            net_result = _to_decimal_input(
                value, row_number=row_number, column_number=column_number
            )
            records.append(
                _build_record(
                    player=player,
                    session_date=session_date,
                    net_result=net_result,
                    row_number=row_number,
                    column_number=column_number,
                )
            )

    return records


def _validate_player_identifier_header(value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise WorkbookStructureError(
            "worksheet first column must have a non-empty player identifier header"
        )

    # If the first header is itself a session date, the player identifier column
    # is missing and every column would be treated as a date.
    if _DATE_HEADER_PATTERN.fullmatch(value) is not None:
        raise WorkbookStructureError(
            "worksheet first column must contain player identifiers, not session dates"
        )


def _parse_session_date_headers(values: tuple[object, ...]) -> tuple[date, ...]:
    """Parse session-date headers and reject duplicate exact dates.

    Two columns with the same date would otherwise create ambiguous duplicate
    ``(player, session_date)`` records for a single player row. Error messages
    report column numbers only.
    """

    session_dates: list[date] = []
    first_column_by_date: dict[date, int] = {}
    for column_number, value in enumerate(values, start=2):
        session_date = _parse_session_date_header(value, column_number=column_number)
        first_column = first_column_by_date.get(session_date)
        if first_column is not None:
            raise WorkbookStructureError(
                f"column {column_number}: duplicate session date header; "
                f"first occurrence at column {first_column}"
            )
        first_column_by_date[session_date] = column_number
        session_dates.append(session_date)
    return tuple(session_dates)


def _parse_session_date_header(value: object, *, column_number: int) -> date:
    if not isinstance(value, str):
        raise WorkbookStructureError(
            f"column {column_number}: session date headers must be exact YYYY-MM-DD strings"
        )

    if _DATE_HEADER_PATTERN.fullmatch(value) is None:
        raise WorkbookStructureError(
            f"column {column_number}: session date header must use exact YYYY-MM-DD format"
        )

    try:
        return date.fromisoformat(value)
    except ValueError:
        raise WorkbookStructureError(
            f"column {column_number}: session date header is not a valid calendar date"
        ) from None


def _is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _is_genuinely_blank_row(row: tuple[object, ...]) -> bool:
    """Return True only when the row contains no entered values at all.

    Formatting-only rows (all cells missing/empty) are ignored. Rows that
    contain any entered content, including a whitespace-only or non-string
    player identifier, are validated rather than silently dropped.
    """

    return all(value is None or (isinstance(value, str) and value == "") for value in row)


def _to_decimal_input(value: object, *, row_number: int, column_number: int) -> object:
    """Return a value that is safe to pass to the canonical model.

    Floats are converted through ``str`` so binary floating-point artifacts do
    not leak into money values. Boolean and non-finite values are rejected
    before they reach the model.
    """

    if isinstance(value, bool):
        raise InvalidCellValueError(
            f"row {row_number}, column {column_number}: net_result must be numeric, not boolean"
        )

    if isinstance(value, float):
        if not math.isfinite(value):
            raise InvalidCellValueError(
                f"row {row_number}, column {column_number}: net_result must be a finite number"
            )
        return Decimal(str(value))

    if isinstance(value, int):
        return Decimal(str(value))

    if isinstance(value, Decimal):
        if not value.is_finite():
            raise InvalidCellValueError(
                f"row {row_number}, column {column_number}: net_result must be a finite number"
            )
        return value

    # Strings and unsupported types are left to the canonical model, which
    # performs the actual decimal/type validation.
    return value


def _validate_player_identifier(value: object, *, row_number: int, column_number: int) -> str:
    """Validate a player identifier using the canonical model's rules.

    This runs before duplicate detection so rows with only blank session cells
    still fail on an invalid identifier.
    """

    try:
        validated = CashGamePlayerResult.validate_player(value)
    except ValueError as exc:
        # Reuse the model's message; it does not include the raw identifier.
        raise InvalidCellValueError(
            f"row {row_number}, column {column_number}: invalid player ({exc})"
        ) from None
    return validated


def _build_record(
    *,
    player: object,
    session_date: date,
    net_result: object,
    row_number: int,
    column_number: int,
) -> CashGamePlayerResult:
    try:
        return CashGamePlayerResult(
            player=player,  # type: ignore[arg-type]
            session_date=session_date,
            net_result=net_result,  # type: ignore[arg-type]
        )
    except ValidationError as exc:
        field_name, reason = _describe_validation_error(exc)
        # Suppress the Pydantic cause: its error payload contains the original
        # cell value, which may include private player names or money amounts.
        raise InvalidCellValueError(
            f"row {row_number}, column {column_number}: invalid {field_name} ({reason})"
        ) from None


def _describe_validation_error(exc: ValidationError) -> tuple[str, str]:
    errors = exc.errors(include_url=False, include_input=False)
    if not errors:
        return "record", "invalid value"

    first_error = errors[0]
    location = ".".join(str(part) for part in first_error["loc"])
    return location or "record", str(first_error["type"])
