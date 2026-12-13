"""Local storage path conventions for the poker intelligence platform.

All paths default under the repository's existing ``data/`` directory. The
runtime directories are local/private and must remain Git-ignored by the
repository's data rules. This module defines conventions only; it does not
create datasets or access real data.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from poker_intelligence.versioning import PIPELINE_NAME

DEFAULT_CURRENCY = "CAD"
PIPELINE_NAME_CASH_GAME = PIPELINE_NAME


@dataclass(frozen=True, slots=True)
class StoragePaths:
    """Concrete local paths used by the storage layer.

    ``data_dir`` is the base data directory (normally ``<repo>/data``). The
    warehouse holds the local DuckDB catalog; processed data holds canonical
    Parquet datasets derived from private source inputs.
    """

    data_dir: Path

    @property
    def local_dir(self) -> Path:
        return self.data_dir / "local"

    @property
    def warehouse_dir(self) -> Path:
        return self.local_dir / "warehouse"

    @property
    def catalog_db_path(self) -> Path:
        return self.warehouse_dir / "poker_intelligence.duckdb"

    @property
    def processed_dir(self) -> Path:
        return self.data_dir / "processed"

    @property
    def cash_game_dir(self) -> Path:
        return self.processed_dir / "cash_game"

    @property
    def cash_game_runs_dir(self) -> Path:
        return self.cash_game_dir / "runs"

    def cash_game_run_dir(self, run_id: UUID | str) -> Path:
        """Return the immutable run directory for a cash-game ingestion run."""

        run_value = run_id if isinstance(run_id, UUID) else UUID(str(run_id))
        return self.cash_game_runs_dir / f"run_id={run_value}"

    def cash_game_run_dataset_path(self, run_id: UUID | str) -> Path:
        """Return the canonical Parquet dataset path for a cash-game run."""

        return self.cash_game_run_dir(run_id) / "cash_game_results.parquet"

    def ensure_directories(self) -> None:
        """Create local runtime directories if they do not already exist.

        This creates only directory structure. It never creates or reads data.
        """

        for path in (self.warehouse_dir, self.cash_game_runs_dir):
            path.mkdir(parents=True, exist_ok=True)


def default_storage_paths(*, project_root: Path | None = None) -> StoragePaths:
    """Return default storage paths rooted at the repository's ``data`` dir.

    The project root defaults to the current working directory, which is the
    expected invocation context for local development in this repository.
    """

    root = Path.cwd() if project_root is None else project_root
    return StoragePaths(data_dir=root / "data")
