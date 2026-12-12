from __future__ import annotations

from pathlib import Path
from uuid import UUID

from poker_intelligence.storage.paths import StoragePaths, default_storage_paths


def test_default_storage_paths_use_data_directory(tmp_path: Path) -> None:
    paths = default_storage_paths(project_root=tmp_path)

    assert paths.data_dir == tmp_path / "data"
    assert paths.warehouse_dir == tmp_path / "data" / "local" / "warehouse"
    assert paths.catalog_db_path == paths.warehouse_dir / "poker_intelligence.duckdb"
    assert paths.cash_game_runs_dir == tmp_path / "data" / "processed" / "cash_game" / "runs"


def test_cash_game_run_paths_are_immutable_and_run_specific() -> None:
    paths = StoragePaths(data_dir=Path("/tmp/poker-data"))
    run_id = UUID("00000000-0000-0000-0000-000000000001")

    run_dir = paths.cash_game_run_dir(run_id)
    dataset_path = paths.cash_game_run_dataset_path(str(run_id))

    assert run_dir == Path(
        "/tmp/poker-data/processed/cash_game/runs/run_id=00000000-0000-0000-0000-000000000001"
    )
    assert dataset_path == run_dir / "cash_game_results.parquet"


def test_ensure_directories_creates_only_runtime_structure(tmp_path: Path) -> None:
    paths = default_storage_paths(project_root=tmp_path)

    paths.ensure_directories()

    assert paths.warehouse_dir.is_dir()
    assert paths.cash_game_runs_dir.is_dir()
    assert not paths.catalog_db_path.exists()
    assert list(paths.cash_game_runs_dir.iterdir()) == []
