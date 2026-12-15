"""Descriptive analytics for validated cash-game snapshots.

This package computes privacy-safe aggregate metrics from canonical
``CashGamePlayerResult`` records. It does not read real private data by
default, does not modify ingestion/storage behavior, and does not implement
statistical inference or machine learning.
"""

from poker_intelligence.analytics.descriptive import (
    ACCOUNTING_TOLERANCE,
    DataQualityMetrics,
    DescriptiveAnalysis,
    MonthlyOutcome,
    OverallOutcomeMetrics,
    PlayerPerformance,
    analyze_records,
    load_verified_snapshot_records,
)
from poker_intelligence.analytics.report import (
    ANALYSIS_VERSION,
    ReportGenerationError,
    ensure_private_output_dir,
    resolve_configured_reports_dir,
    resolve_private_reports_dir,
    write_configured_descriptive_report,
    write_descriptive_report,
)
from poker_intelligence.analytics.visualizations import (
    DEFAULT_DPI,
    FIGURE_FILENAMES,
    write_configured_descriptive_figures,
    write_descriptive_figures,
)

__all__ = [
    "ACCOUNTING_TOLERANCE",
    "ANALYSIS_VERSION",
    "DEFAULT_DPI",
    "FIGURE_FILENAMES",
    "DataQualityMetrics",
    "DescriptiveAnalysis",
    "MonthlyOutcome",
    "OverallOutcomeMetrics",
    "PlayerPerformance",
    "ReportGenerationError",
    "analyze_records",
    "ensure_private_output_dir",
    "load_verified_snapshot_records",
    "resolve_configured_reports_dir",
    "resolve_private_reports_dir",
    "write_configured_descriptive_figures",
    "write_configured_descriptive_report",
    "write_descriptive_figures",
    "write_descriptive_report",
]
