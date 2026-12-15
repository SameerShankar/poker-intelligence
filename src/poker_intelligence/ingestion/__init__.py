"""Excel ingestion and normalization for cash-game player results."""

from __future__ import annotations

from poker_intelligence.ingestion.errors import (
    DuplicatePlayerError,
    FormulaCellError,
    IngestionError,
    InvalidCellValueError,
    WorkbookReadError,
    WorkbookStructureError,
)
from poker_intelligence.ingestion.excel_reader import (
    RawWorksheet,
    read_worksheet,
    read_worksheet_bytes,
)
from poker_intelligence.ingestion.normalizer import normalize_worksheet
from poker_intelligence.ingestion.orchestration import (
    IngestionResult,
    LatestValidSnapshot,
    find_latest_valid_snapshot,
    ingest_workbook,
    recover_stale_runs,
    reprocess_workbook,
)
from poker_intelligence.ingestion.pipeline import ingest_cash_game_workbook

__all__ = [
    "DuplicatePlayerError",
    "FormulaCellError",
    "IngestionError",
    "IngestionResult",
    "InvalidCellValueError",
    "LatestValidSnapshot",
    "RawWorksheet",
    "WorkbookReadError",
    "WorkbookStructureError",
    "find_latest_valid_snapshot",
    "ingest_cash_game_workbook",
    "ingest_workbook",
    "normalize_worksheet",
    "read_worksheet",
    "read_worksheet_bytes",
    "recover_stale_runs",
    "reprocess_workbook",
]
