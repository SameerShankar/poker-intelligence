"""Public entry point for cash-game Excel ingestion."""

from __future__ import annotations

from pathlib import Path

from poker_intelligence.ingestion.excel_reader import read_worksheet
from poker_intelligence.ingestion.normalizer import normalize_worksheet
from poker_intelligence.models import CashGamePlayerResult


def ingest_cash_game_workbook(path: str | Path) -> list[CashGamePlayerResult]:
    """Read and normalize a cash-game workbook into validated records."""

    return normalize_worksheet(read_worksheet(path))
