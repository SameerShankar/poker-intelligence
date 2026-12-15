"""Local storage path conventions for the poker intelligence platform.

All paths default under the repository's existing ``data/`` directory. The
runtime directories are local/private and must remain Git-ignored by the
repository's data rules. This module defines conventions only; it does not
create datasets or access real data.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from poker_intelligence.versioning import PIPELINE_NAME

DEFAULT_CURRENCY = "CAD"
PIPELINE_NAME_CASH_GAME = PIPELINE_NAME
DATA_DIR_ENV_VAR = "POKER_DATA_DIR"
LEGACY_DATA_DIR_ENV_VAR = "POKER_INTELLIGENCE_DATA_DIR"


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


def resolve_data_dir(
    *,
    project_root: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path:
    """Resolve the base data directory for local storage.

    Precedence:
    1. An explicitly supplied ``project_root`` (uses ``<project_root>/data``)
    2. ``POKER_DATA_DIR`` (preferred env var), if set and non-empty
    3. ``POKER_INTELLIGENCE_DATA_DIR`` (legacy), if set and non-empty
    4. ``<cwd>/data`` (existing default)

    Environment variables are read from ``environ`` (or ``os.environ``). They
    are not loaded from ``.env`` files; values must be exported in the shell or
    otherwise supplied by the execution environment. Values should be absolute
    paths; ``~`` is expanded.
    """

    if project_root is not None:
        return project_root / "data"

    env = os.environ if environ is None else environ
    for name in (DATA_DIR_ENV_VAR, LEGACY_DATA_DIR_ENV_VAR):
        value = env.get(name)
        if value is not None and value.strip():
            return Path(value).expanduser()
    return Path.cwd() / "data"


def default_storage_paths(*, project_root: Path | None = None) -> StoragePaths:
    """Return default storage paths rooted at the resolved data directory.

    An explicitly supplied ``project_root`` takes precedence over environment
    variables. When ``project_root`` is ``None``, ``POKER_DATA_DIR`` is used,
    then ``POKER_INTELLIGENCE_DATA_DIR``, then ``<cwd>/data``.
    """

    return StoragePaths(data_dir=resolve_data_dir(project_root=project_root))
