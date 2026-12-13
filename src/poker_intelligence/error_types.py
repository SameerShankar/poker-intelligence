"""Controlled error classifications for ingestion catalog rows.

Only these values may be persisted in ``ingestion_runs.error_type``. Raw
exception messages and tracebacks are deliberately never stored because they
may contain player identifiers, monetary values, or private file paths.
"""

from __future__ import annotations

from enum import StrEnum


class IngestionErrorType(StrEnum):
    """Privacy-safe, fixed classifications for failed ingestion runs."""

    WORKBOOK_READ_ERROR = "workbook_read_error"
    WORKBOOK_VALIDATION_ERROR = "workbook_validation_error"
    NORMALIZATION_ERROR = "normalization_error"
    SNAPSHOT_WRITE_ERROR = "snapshot_write_error"
    SNAPSHOT_VALIDATION_ERROR = "snapshot_validation_error"
    CATALOG_ERROR = "catalog_error"
    UNEXPECTED_ERROR = "unexpected_error"
    INTERRUPTED_RUN = "interrupted_run"


CONTROLLED_ERROR_TYPES: frozenset[str] = frozenset(
    error_type.value for error_type in IngestionErrorType
)
