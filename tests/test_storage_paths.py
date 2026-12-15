from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest

from poker_intelligence.storage.paths import (
    DATA_DIR_ENV_VAR,
    LEGACY_DATA_DIR_ENV_VAR,
    StoragePaths,
    default_storage_paths,
    resolve_data_dir,
)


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


def test_explicit_project_root_takes_precedence_over_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(DATA_DIR_ENV_VAR, str(tmp_path / "preferred-env"))
    monkeypatch.setenv(LEGACY_DATA_DIR_ENV_VAR, str(tmp_path / "legacy-env"))
    project_root = tmp_path / "explicit-root"

    paths = default_storage_paths(project_root=project_root)

    assert paths.data_dir == project_root / "data"
    assert (
        paths.catalog_db_path
        == project_root / "data" / "local" / "warehouse" / "poker_intelligence.duckdb"
    )


def test_default_storage_paths_prefers_poker_data_dir_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(DATA_DIR_ENV_VAR, str(tmp_path / "preferred-data"))
    monkeypatch.setenv(LEGACY_DATA_DIR_ENV_VAR, str(tmp_path / "legacy-data"))

    paths = default_storage_paths(project_root=None)

    assert paths.data_dir == tmp_path / "preferred-data"
    assert (
        paths.catalog_db_path
        == tmp_path / "preferred-data" / "local" / "warehouse" / "poker_intelligence.duckdb"
    )
    assert (
        paths.cash_game_runs_dir == tmp_path / "preferred-data" / "processed" / "cash_game" / "runs"
    )


def test_default_storage_paths_uses_legacy_env_when_preferred_unset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(DATA_DIR_ENV_VAR, raising=False)
    monkeypatch.setenv(LEGACY_DATA_DIR_ENV_VAR, str(tmp_path / "legacy-data"))

    paths = default_storage_paths()

    assert paths.data_dir == tmp_path / "legacy-data"


def test_default_storage_paths_ignores_empty_or_whitespace_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(DATA_DIR_ENV_VAR, "   ")
    monkeypatch.setenv(LEGACY_DATA_DIR_ENV_VAR, "")
    monkeypatch.chdir(tmp_path)

    paths = default_storage_paths()

    assert paths.data_dir == tmp_path / "data"


def test_default_storage_paths_preserves_default_when_env_unset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(DATA_DIR_ENV_VAR, raising=False)
    monkeypatch.delenv(LEGACY_DATA_DIR_ENV_VAR, raising=False)

    paths = default_storage_paths(project_root=tmp_path)

    assert paths.data_dir == tmp_path / "data"


def test_resolve_data_dir_returns_path_without_creating_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configured = tmp_path / "configured-data"
    monkeypatch.setenv(DATA_DIR_ENV_VAR, str(configured))
    monkeypatch.delenv(LEGACY_DATA_DIR_ENV_VAR, raising=False)

    resolved = resolve_data_dir()

    assert resolved == configured
    assert not resolved.exists()


def test_resolve_data_dir_expands_tilde(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv(DATA_DIR_ENV_VAR, "~/poker-data")
    monkeypatch.delenv(LEGACY_DATA_DIR_ENV_VAR, raising=False)

    resolved = resolve_data_dir()

    assert resolved == tmp_path / "poker-data"
