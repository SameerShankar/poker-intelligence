"""Statistical dataset assembly and bootstrap inference for cash-game records.

This package builds deterministic, read-only dataset structures from canonical
``CashGamePlayerResult`` records (:mod:`poker_intelligence.statistics.assembly`)
and provides deterministic session-cluster percentile bootstrap intervals
(:mod:`poker_intelligence.statistics.bootstrap`). It performs no file I/O,
database access, or plotting, and does not mutate global random state.
"""

from poker_intelligence.statistics.assembly import (
    ACCOUNTING_TOLERANCE,
    PlayerAttendance,
    PlayerSessionOutcome,
    SessionSummary,
    StatisticalAssumption,
    StatisticalDataset,
    StatisticsAssemblyError,
    assemble_statistical_dataset,
)
from poker_intelligence.statistics.bootstrap import (
    BOOTSTRAP_ASSUMPTIONS,
    GROUP_BOOTSTRAP_ASSUMPTIONS,
    SESSION_GROUP_ESTIMANDS,
    BootstrapConfig,
    BootstrapError,
    BootstrapEstimate,
    BootstrapResult,
    SessionGroupBootstrapResult,
    SessionGroupEstimate,
    bootstrap_session_cluster_estimates,
    bootstrap_session_group_estimates,
)
from poker_intelligence.statistics.group_reporting import (
    SESSION_GROUP_REPORT_FILENAME,
    SESSION_GROUP_UNCERTAINTY_CSV_FILENAME,
    SessionGroupReportError,
    write_session_group_report,
)
from poker_intelligence.statistics.reporting import (
    PLAYER_UNCERTAINTY_CSV_FILENAME,
    STATISTICAL_REPORT_FILENAME,
    PlayerUncertaintyReportError,
    write_player_uncertainty_report,
)

__all__ = [
    "ACCOUNTING_TOLERANCE",
    "BOOTSTRAP_ASSUMPTIONS",
    "GROUP_BOOTSTRAP_ASSUMPTIONS",
    "PLAYER_UNCERTAINTY_CSV_FILENAME",
    "SESSION_GROUP_ESTIMANDS",
    "SESSION_GROUP_REPORT_FILENAME",
    "SESSION_GROUP_UNCERTAINTY_CSV_FILENAME",
    "STATISTICAL_REPORT_FILENAME",
    "BootstrapConfig",
    "BootstrapError",
    "BootstrapEstimate",
    "BootstrapResult",
    "PlayerAttendance",
    "PlayerSessionOutcome",
    "PlayerUncertaintyReportError",
    "SessionGroupBootstrapResult",
    "SessionGroupEstimate",
    "SessionGroupReportError",
    "SessionSummary",
    "StatisticalAssumption",
    "StatisticalDataset",
    "StatisticsAssemblyError",
    "assemble_statistical_dataset",
    "bootstrap_session_cluster_estimates",
    "bootstrap_session_group_estimates",
    "write_player_uncertainty_report",
    "write_session_group_report",
]
