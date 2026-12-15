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
    BootstrapConfig,
    BootstrapError,
    BootstrapEstimate,
    BootstrapResult,
    bootstrap_session_cluster_estimates,
)

__all__ = [
    "ACCOUNTING_TOLERANCE",
    "BOOTSTRAP_ASSUMPTIONS",
    "BootstrapConfig",
    "BootstrapError",
    "BootstrapEstimate",
    "BootstrapResult",
    "PlayerAttendance",
    "PlayerSessionOutcome",
    "SessionSummary",
    "StatisticalAssumption",
    "StatisticalDataset",
    "StatisticsAssemblyError",
    "assemble_statistical_dataset",
    "bootstrap_session_cluster_estimates",
]
