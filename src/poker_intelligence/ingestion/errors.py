"""Errors raised by the Excel ingestion pipeline.

The exceptions are intentionally small and separate so callers can distinguish
unreadable files, malformed workbook layouts, duplicate player identifiers,
formula cells, and invalid cell values.
"""

from __future__ import annotations


class IngestionError(Exception):
    """Base class for all Excel ingestion failures."""


class WorkbookReadError(IngestionError):
    """Raised when a workbook cannot be opened or read from disk."""


class WorkbookStructureError(IngestionError):
    """Raised when a workbook does not match the expected wide layout."""


class DuplicatePlayerError(IngestionError):
    """Raised when a player identifier appears on more than one worksheet row."""


class FormulaCellError(IngestionError):
    """Raised when a worksheet contains a formula cell, which is unsupported."""


class InvalidCellValueError(IngestionError):
    """Raised when a player/session cell cannot form a valid result record."""
