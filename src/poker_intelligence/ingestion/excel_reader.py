"""Read the raw contents of a single-sheet Excel workbook.

This module only deals with Excel I/O. It does not interpret headers or
financial values; that is the normalizer's responsibility.
"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from poker_intelligence.ingestion.errors import (
    FormulaCellError,
    WorkbookReadError,
    WorkbookStructureError,
)


@dataclass(frozen=True, slots=True)
class RawWorksheet:
    """Raw, unvalidated cell values from a worksheet.

    ``headers`` is the first row and ``rows`` contains every subsequent row,
    including rows that may turn out to be blank.
    """

    headers: tuple[object, ...]
    rows: tuple[tuple[object, ...], ...]


def read_worksheet(path: str | Path) -> RawWorksheet:
    """Read and return the raw contents of a workbook's only worksheet.

    The workbook must exist, be readable by ``openpyxl``, and contain exactly
    one worksheet. Formula cells are rejected rather than evaluated or read
    from a cached result, because formula evaluation is not part of this
    version's contract.

    The file is read into an immutable byte payload once and parsed from that
    payload, so callers that also hash the source can be sure the parsed bytes
    are exactly the hashed bytes.
    """

    workbook_path = Path(path)
    if not workbook_path.is_file():
        raise WorkbookReadError(f"workbook path is not a readable file: {workbook_path}")

    try:
        payload = workbook_path.read_bytes()
    except OSError:
        raise WorkbookReadError(f"could not read workbook: {workbook_path}") from None

    return read_worksheet_bytes(payload)


def read_worksheet_bytes(payload: bytes) -> RawWorksheet:
    """Read a workbook's only worksheet from an immutable byte payload.

    This is the exact-byte counterpart to :func:`read_worksheet`. The same
    validation rules apply, but no filesystem path is consulted, so hashing and
    parsing can operate on the same bytes object.
    """

    if not isinstance(payload, bytes):
        raise TypeError("workbook payload must be bytes")

    try:
        # Keep formulas as formulas. Opening with ``data_only=True`` would
        # replace them with cached results, and a formula without a cached
        # result would look like a blank cell.
        workbook = load_workbook(BytesIO(payload), read_only=True, data_only=False)
    except (InvalidFileException, BadZipFile, KeyError, OSError, ValueError) as exc:
        raise WorkbookReadError("could not read workbook payload") from exc

    try:
        worksheets = list(workbook.worksheets)
        if len(worksheets) != 1:
            raise WorkbookStructureError(
                f"workbook must contain exactly one worksheet; found {len(worksheets)}"
            )

        raw_rows: list[tuple[object, ...]] = []
        for row_number, row in enumerate(worksheets[0].iter_rows(), start=1):
            values: list[object] = []
            for column_number, cell in enumerate(row, start=1):
                if cell.data_type == "f":
                    raise FormulaCellError(
                        f"row {row_number}, column {column_number}: formula cells are not supported"
                    )
                values.append(cell.value)
            raw_rows.append(tuple(values))

        if not raw_rows:
            raise WorkbookStructureError(
                "worksheet is empty; expected a header row followed by player rows"
            )

        header_row, *data_rows = raw_rows
    finally:
        workbook.close()

    return RawWorksheet(headers=header_row, rows=tuple(data_rows))
