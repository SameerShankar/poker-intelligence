from __future__ import annotations

import csv
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from poker_intelligence.analytics.descriptive import analyze_records
from poker_intelligence.analytics.report import (
    ANALYSIS_VERSION,
    ReportGenerationError,
    resolve_configured_reports_dir,
    resolve_private_reports_dir,
    write_configured_descriptive_report,
    write_descriptive_report,
)
from poker_intelligence.models import CashGamePlayerResult
from poker_intelligence.storage.paths import StoragePaths

GENERATED_AT = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def _records() -> list[CashGamePlayerResult]:
    return [
        CashGamePlayerResult(
            player="Player B", session_date=date(2025, 6, 20), net_result=Decimal("-100")
        ),
        CashGamePlayerResult(
            player="Player A", session_date=date(2025, 6, 20), net_result=Decimal("100")
        ),
        CashGamePlayerResult(
            player="Player B", session_date=date(2025, 7, 5), net_result=Decimal("30")
        ),
        CashGamePlayerResult(
            player="Player A", session_date=date(2025, 7, 5), net_result=Decimal("-30")
        ),
    ]


def _output_dir(tmp_path: Path) -> Path:
    return tmp_path / "outside-repo" / "reports" / "cash_game"


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames is not None
        return list(reader.fieldnames), list(reader)


def test_write_descriptive_report_creates_expected_files(tmp_path: Path) -> None:
    analysis = analyze_records(_records())
    output_dir = _output_dir(tmp_path)

    paths = write_descriptive_report(analysis, output_dir=output_dir, generated_at_utc=GENERATED_AT)

    for name in (
        "run_metadata",
        "data_quality",
        "overall_summary",
        "player_performance",
        "monthly_summary",
        "report",
    ):
        assert paths[name].is_file()
    assert paths["figures_dir"].is_dir()
    assert list(paths["figures_dir"].iterdir()) == []


def test_csv_outputs_have_correct_serialization_and_deterministic_order(tmp_path: Path) -> None:
    analysis = analyze_records(_records())
    first_dir = _output_dir(tmp_path) / "first"
    second_dir = _output_dir(tmp_path) / "second"

    first = write_descriptive_report(analysis, output_dir=first_dir, generated_at_utc=GENERATED_AT)
    second = write_descriptive_report(
        analysis, output_dir=second_dir, generated_at_utc=GENERATED_AT
    )

    for name in (
        "data_quality",
        "overall_summary",
        "player_performance",
        "monthly_summary",
    ):
        assert first[name].read_bytes() == second[name].read_bytes()

    player_fields, player_rows = _read_csv(first["player_performance"])
    assert player_fields[0] == "player"
    assert [row["player"] for row in player_rows] == ["Player A", "Player B"]
    assert all(row["sessions_attended"] == "2" for row in player_rows)
    assert player_rows[0]["total_net_result"] == "70"
    assert Decimal(player_rows[0]["session_result_standard_deviation"]) == Decimal("8450").sqrt()
    assert player_rows[0]["winning_session_rate"] == "0.5"

    monthly_fields, monthly_rows = _read_csv(first["monthly_summary"])
    assert monthly_fields[0] == "month"
    assert [row["month"] for row in monthly_rows] == ["2025-06", "2025-07"]
    assert monthly_rows[0]["winning_session_rate"] == "0.5"

    quality_fields, quality_rows = _read_csv(first["data_quality"])
    assert quality_fields[0] == "record_count"
    assert quality_rows[0]["accounting_tolerance"] == "0.000001"

    overall_fields, overall_rows = _read_csv(first["overall_summary"])
    assert overall_fields[0] == "player_session_observations"
    assert overall_rows[0]["player_session_observations"] == "4"


def test_blank_serialization_for_unavailable_sample_stddev(tmp_path: Path) -> None:
    records = [
        CashGamePlayerResult(
            player="Player A", session_date=date(2025, 6, 20), net_result=Decimal("10")
        )
    ]
    analysis = analyze_records(records)
    paths = write_descriptive_report(
        analysis, output_dir=_output_dir(tmp_path), generated_at_utc=GENERATED_AT
    )

    _fields, rows = _read_csv(paths["player_performance"])
    assert rows[0]["session_result_standard_deviation"] == ""


def test_metadata_is_safe_and_deterministic(tmp_path: Path) -> None:
    analysis = analyze_records(_records())
    output_dir = _output_dir(tmp_path)

    paths = write_descriptive_report(analysis, output_dir=output_dir, generated_at_utc=GENERATED_AT)
    raw = paths["run_metadata"].read_text(encoding="utf-8")
    metadata = json.loads(raw)

    assert raw == raw.strip() + "\n"
    assert metadata == {
        "accounting_tolerance": "0.000001",
        "analysis_version": ANALYSIS_VERSION,
        "generated_at_utc": "2026-12-15T12:00:00+00:00",
        "minimum_attendance_filter": "none",
        "monthly_winning_rate_denominator": "total_player_session_observations",
        "player_count": "2",
        "record_count": "4",
        "session_count": "2",
    }
    forbidden = ("Player A", "Player B", "70", "100", "/", str(output_dir))
    for value in forbidden:
        assert value not in raw


def test_report_covers_all_areas_and_limitations(tmp_path: Path) -> None:
    analysis = analyze_records(_records())
    paths = write_descriptive_report(
        analysis, output_dir=_output_dir(tmp_path), generated_at_utc=GENERATED_AT
    )
    text = paths["report"].read_text(encoding="utf-8")

    for heading in (
        "## 1. Data quality and integrity",
        "## 2. Overall attendance and outcomes",
        "## 3. Player-level performance distributions",
        "## 4. Monthly activity and outcomes",
        "## 5. Player comparisons",
        "## Methodology",
        "## Limitations",
    ):
        assert heading in text
    assert "0.000001" in text
    assert "total_player_session_observations" in text
    assert "not a definitive skill ranking" in text
    assert "Unequal attendance" in text
    assert "sample size" in text
    assert "n-1" in text
    assert "Player A" in text and "Player B" in text


def test_write_rejects_output_inside_git_repository(tmp_path: Path) -> None:
    analysis = analyze_records(_records())
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)

    with pytest.raises(ReportGenerationError, match="outside the Git repository"):
        write_descriptive_report(
            analysis,
            output_dir=repo / "reports",
            generated_at_utc=GENERATED_AT,
        )


def test_resolve_private_reports_dir_refuses_repo_data_dir(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)

    with pytest.raises(ReportGenerationError, match="POKER_DATA_DIR"):
        resolve_private_reports_dir(repo / "data", git_root=repo)


def test_resolve_private_reports_dir_uses_external_data_dir(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    external_data = tmp_path / "private" / "data"

    resolved = resolve_private_reports_dir(external_data, git_root=repo)

    assert resolved == external_data / "reports" / "cash_game"


def test_configured_reports_dir_refuses_repo_storage(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    paths = StoragePaths(data_dir=repo / "data")

    with pytest.raises(ReportGenerationError, match="POKER_DATA_DIR"):
        resolve_configured_reports_dir(storage_paths=paths, git_root=repo)
    with pytest.raises(ReportGenerationError, match="POKER_DATA_DIR"):
        write_configured_descriptive_report(
            analyze_records(_records()),
            generated_at_utc=GENERATED_AT,
            storage_paths=paths,
            git_root=repo,
        )


def test_configured_reports_dir_uses_external_storage(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    data_dir = tmp_path / "private-data"
    paths = StoragePaths(data_dir=data_dir)

    resolved = resolve_configured_reports_dir(storage_paths=paths, git_root=repo)
    assert resolved == data_dir / "reports" / "cash_game"

    written = write_configured_descriptive_report(
        analyze_records(_records()),
        generated_at_utc=GENERATED_AT,
        storage_paths=paths,
        git_root=repo,
    )
    assert written["report"].is_file()
    assert written["report"].parent == resolved


def test_write_rejects_naive_datetime(tmp_path: Path) -> None:
    analysis = analyze_records(_records())

    with pytest.raises(ReportGenerationError, match="generated_at_utc"):
        write_descriptive_report(
            analysis,
            output_dir=_output_dir(tmp_path),
            generated_at_utc=datetime(2026, 12, 15, 12, 0),
        )
