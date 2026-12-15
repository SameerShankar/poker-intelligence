from __future__ import annotations

import csv
import json
import random
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from pathlib import Path

import pytest

from poker_intelligence.analytics.descriptive import analyze_records
from poker_intelligence.analytics.report import (
    REPORT_METADATA_FIELDS,
    ReportGenerationError,
    write_descriptive_report,
)
from poker_intelligence.models import CashGamePlayerResult
from poker_intelligence.statistics.assembly import (
    StatisticalDataset,
    assemble_statistical_dataset,
)
from poker_intelligence.statistics.bootstrap import (
    BootstrapConfig,
    BootstrapResult,
    bootstrap_session_cluster_estimates,
)
from poker_intelligence.statistics.reporting import (
    PlayerUncertaintyReportError,
    write_player_uncertainty_report,
)

_GENERATED_AT = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
_EXPECTED_FIELDNAMES = [
    "player",
    "estimand",
    "sessions_attended",
    "observed_value",
    "confidence_interval_lower",
    "confidence_interval_upper",
    "confidence_level",
    "valid_replicates",
    "invalid_replicates",
    "insufficient_data",
]


def _records() -> list[CashGamePlayerResult]:
    # Synthetic only. Sessions (chronological by date):
    # 2025-06-20: A +100, B -100, C 0 (attended break-even)
    # 2025-07-05: A -30, B +30, C absent
    # 2025-07-20: A +10, B absent, C absent (sparse attendance for C/B)
    return [
        CashGamePlayerResult(
            player="Player B", session_date=date(2025, 7, 5), net_result=Decimal("30")
        ),
        CashGamePlayerResult(
            player="Player A", session_date=date(2025, 6, 20), net_result=Decimal("100.00")
        ),
        CashGamePlayerResult(
            player="Player C", session_date=date(2025, 6, 20), net_result=Decimal("0")
        ),
        CashGamePlayerResult(
            player="Player B", session_date=date(2025, 6, 20), net_result=Decimal("-100.00")
        ),
        CashGamePlayerResult(
            player="Player A", session_date=date(2025, 7, 5), net_result=Decimal("-30")
        ),
        CashGamePlayerResult(
            player="Player A", session_date=date(2025, 7, 20), net_result=Decimal("10")
        ),
    ]


def _dataset() -> StatisticalDataset:
    return assemble_statistical_dataset(_records())


def _result(dataset: StatisticalDataset, **config_kwargs) -> BootstrapResult:
    return bootstrap_session_cluster_estimates(dataset, config=BootstrapConfig(**config_kwargs))


def _write(tmp_path: Path, dataset: StatisticalDataset, result: BootstrapResult, **kwargs):
    return write_player_uncertainty_report(
        dataset,
        result,
        output_dir=kwargs.pop("output_dir", tmp_path / "out"),
        generated_at_utc=kwargs.pop("generated_at_utc", _GENERATED_AT),
        **kwargs,
    )


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def _controlled_result(monkeypatch: pytest.MonkeyPatch):
    # r1: [1,1,1] -> A +100 x3, B -100 x3, C 0 x3 (all valid)
    # r2: [3,3,3] -> A +10 x3 (valid); B, C absent (invalid)
    dataset = _dataset()
    calls: list[int] = []

    def fake_choices(self: random.Random, population, k: int = 1):
        calls.append(1)
        return [1, 1, 1] if len(calls) == 1 else [3, 3, 3]

    monkeypatch.setattr(random.Random, "choices", fake_choices)
    result = _result(dataset, replicates=2, seed=0)
    return dataset, result


def test_csv_rows_for_both_estimands(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    paths = _write(tmp_path, dataset, result)

    fieldnames, rows = _read_csv(paths["player_uncertainty_csv"])
    assert fieldnames == _EXPECTED_FIELDNAMES
    assert [(row["player"], row["estimand"]) for row in rows] == [
        ("Player A", "mean_net_per_attended_session"),
        ("Player A", "session_win_rate"),
        ("Player B", "mean_net_per_attended_session"),
        ("Player B", "session_win_rate"),
        ("Player C", "mean_net_per_attended_session"),
        ("Player C", "session_win_rate"),
    ]
    assert [row["sessions_attended"] for row in rows] == ["3", "3", "2", "2", "1", "1"]
    assert all(row["confidence_level"] == "0.95" for row in rows)


def test_exact_decimal_serialization(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    paths = _write(tmp_path, dataset, result)
    _, rows = _read_csv(paths["player_uncertainty_csv"])

    with localcontext() as context:
        context.prec = 50
        expected_a_mean = Decimal("80") / Decimal(3)
        expected_a_win_rate = Decimal("2") / Decimal(3)
    assert rows[0]["observed_value"] == str(expected_a_mean)
    assert rows[1]["observed_value"] == str(expected_a_win_rate)
    # Every serialized Decimal round-trips exactly to the retained estimate.
    estimates = {(e.player, e.estimand): e for e in result.estimates}
    for row in rows:
        estimate = estimates[(row["player"], row["estimand"])]
        assert Decimal(row["observed_value"]) == estimate.observed_value
        for cell, value in (
            (row["confidence_interval_lower"], estimate.ci_lower),
            (row["confidence_interval_upper"], estimate.ci_upper),
        ):
            assert cell == ("" if value is None else str(value))


def test_csv_observed_matches_descriptive_player_performance(tmp_path: Path) -> None:
    # Terminating means/win rates, so descriptive (ambient-precision) and
    # bootstrap (fixed-precision) observed values are exactly equal.
    records = [
        CashGamePlayerResult(player="A", session_date=date(2025, 1, 1), net_result=Decimal("100")),
        CashGamePlayerResult(player="B", session_date=date(2025, 1, 1), net_result=Decimal("-100")),
        CashGamePlayerResult(player="A", session_date=date(2025, 1, 2), net_result=Decimal("-30")),
        CashGamePlayerResult(player="B", session_date=date(2025, 1, 2), net_result=Decimal("30")),
        CashGamePlayerResult(player="B", session_date=date(2025, 1, 3), net_result=Decimal("10")),
        CashGamePlayerResult(player="B", session_date=date(2025, 1, 4), net_result=Decimal("0")),
    ]
    dataset = assemble_statistical_dataset(records)
    result = _result(dataset, replicates=10, seed=1)
    paths = _write(tmp_path, dataset, result)
    _, rows = _read_csv(paths["player_uncertainty_csv"])

    descriptive = {row.player: row for row in analyze_records(records).player_performance}
    for row in rows:
        performance = descriptive[row["player"]]
        if row["estimand"] == "mean_net_per_attended_session":
            assert Decimal(row["observed_value"]) == performance.average_net_per_attended_session
        else:
            assert Decimal(row["observed_value"]) == performance.winning_session_rate


def test_ci_and_replicate_counts_match_estimates_exactly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset, result = _controlled_result(monkeypatch)
    paths = _write(tmp_path, dataset, result)
    _, rows = _read_csv(paths["player_uncertainty_csv"])

    assert Decimal(rows[0]["confidence_interval_lower"]) == Decimal("12.25")
    assert Decimal(rows[0]["confidence_interval_upper"]) == Decimal("97.75")
    assert (rows[0]["valid_replicates"], rows[0]["invalid_replicates"]) == ("2", "0")
    assert (rows[4]["valid_replicates"], rows[4]["invalid_replicates"]) == ("1", "1")

    estimates = {(e.player, e.estimand): e for e in result.estimates}
    for row in rows:
        estimate = estimates[(row["player"], row["estimand"])]
        assert int(row["valid_replicates"]) == estimate.valid_replicates
        assert int(row["invalid_replicates"]) == estimate.invalid_replicates
        assert row["insufficient_data"] == ("true" if estimate.insufficient_data else "false")
        assert row["confidence_interval_lower"] == (
            "" if estimate.ci_lower is None else str(estimate.ci_lower)
        )
        assert row["confidence_interval_upper"] == (
            "" if estimate.ci_upper is None else str(estimate.ci_upper)
        )


def test_insufficient_data_players_have_empty_ci_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset, result = _controlled_result(monkeypatch)
    paths = _write(tmp_path, dataset, result)
    _, rows = _read_csv(paths["player_uncertainty_csv"])

    # Player C and Player B have only one valid replicate: observed value is
    # retained, CI fields are empty (never fabricated zeroes).
    for row in rows[2:]:
        assert row["confidence_interval_lower"] == ""
        assert row["confidence_interval_upper"] == ""
        assert row["insufficient_data"] == "true"
    assert rows[4]["observed_value"] == "0"  # C attended once, break-even
    assert rows[5]["observed_value"] == "0"  # C win rate
    assert rows[0]["insufficient_data"] == "false"


def test_invalid_player_estimand_combinations_rejected(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    first = result.estimates[0]

    tampered_results = [
        replace(result, estimates=result.estimates[:-1]),  # missing estimate
        replace(result, estimates=(*result.estimates, first)),  # duplicate
        replace(  # unknown player (also missing the real one)
            result,
            estimates=(replace(first, player="Unknown Player"), *result.estimates[1:]),
        ),
        replace(  # unknown estimand
            result,
            estimates=(replace(first, estimand="bogus_estimand"), *result.estimates[1:]),
        ),
        replace(result, session_count=99),  # inconsistent with dataset
        replace(result, player_count=99),
        replace(  # estimate confidence disagrees with retained config
            result,
            estimates=(
                replace(first, confidence_level=Decimal("0.90")),
                *result.estimates[1:],
            ),
        ),
        replace(  # replicate counts disagree with retained config
            result,
            estimates=(
                replace(first, valid_replicates=first.valid_replicates + 1),
                *result.estimates[1:],
            ),
        ),
    ]
    for tampered in tampered_results:
        out_dir = tmp_path / "out"
        with pytest.raises(PlayerUncertaintyReportError):
            _write(tmp_path, dataset, tampered, output_dir=out_dir)
        assert not (out_dir / "player_uncertainty.csv").exists()
        assert not (out_dir / "statistical_report.md").exists()


def test_invalid_player_name_not_leaked_in_errors(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    tampered = replace(
        result,
        estimates=(
            replace(result.estimates[0], player="Secret Player"),
            *result.estimates[1:],
        ),
    )
    with pytest.raises(PlayerUncertaintyReportError) as exc_info:
        _write(tmp_path, dataset, tampered)
    assert "Secret Player" not in str(exc_info.value)


def test_invalid_input_types_rejected(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=5, seed=0)
    with pytest.raises(PlayerUncertaintyReportError):
        write_player_uncertainty_report(
            None,  # type: ignore[arg-type]
            result,
            output_dir=tmp_path / "out",
            generated_at_utc=_GENERATED_AT,
        )
    with pytest.raises(PlayerUncertaintyReportError):
        write_player_uncertainty_report(
            dataset,
            None,  # type: ignore[arg-type]
            output_dir=tmp_path / "out",
            generated_at_utc=_GENERATED_AT,
        )


def test_missing_or_invalid_timestamps_rejected(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=5, seed=0)
    for bad_timestamp in (
        None,
        datetime(2026, 1, 15, 12, 0),  # naive
        datetime(2026, 1, 15, 12, 0, tzinfo=timezone(timedelta(hours=2))),  # not UTC
    ):
        with pytest.raises(PlayerUncertaintyReportError):
            write_player_uncertainty_report(
                dataset,
                result,
                output_dir=tmp_path / "out",
                generated_at_utc=bad_timestamp,  # type: ignore[arg-type]
            )
    assert not (tmp_path / "out").exists()


def test_markdown_contains_method_configuration_and_assumptions(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=25, seed=7, confidence_level=Decimal("0.90"))
    paths = _write(tmp_path, dataset, result)
    markdown = paths["statistical_report"].read_text(encoding="utf-8")

    assert _GENERATED_AT.isoformat() in markdown
    assert result.method in markdown
    assert result.resampling_unit in markdown
    assert "Replicates: 25" in markdown
    assert "Seed: 7" in markdown
    assert "Confidence level: 0.90" in markdown
    assert "mean_net_per_attended_session" in markdown
    assert "session_win_rate" in markdown
    assert "complete observed sessions with replacement" in markdown
    assert "break-even" in markdown
    assert "Absence" in markdown
    for assumption in result.assumptions:
        assert assumption.code in markdown
        assert assumption.description in markdown
    lowered = markdown.lower()
    assert "skill" in lowered
    assert "causal" in lowered
    assert "future profitability" in lowered


def test_output_directory_protections_reject_repository_local(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=5, seed=0)
    repo_local = Path(__file__).resolve().parents[1] / ".stage4b1_should_not_exist"
    with pytest.raises(ReportGenerationError):
        _write(tmp_path, dataset, result, output_dir=repo_local)
    assert not repo_local.exists()


def test_identical_inputs_produce_identical_artifacts_except_timestamp(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=20, seed=3)
    first = _write(tmp_path, dataset, result, output_dir=tmp_path / "first")
    second = _write(tmp_path, dataset, result, output_dir=tmp_path / "second")
    assert first["player_uncertainty_csv"].read_bytes() == (
        second["player_uncertainty_csv"].read_bytes()
    )
    assert first["statistical_report"].read_bytes() == second["statistical_report"].read_bytes()

    later = datetime(2026, 1, 16, 12, 0, tzinfo=UTC)
    third = _write(tmp_path, dataset, result, output_dir=tmp_path / "third", generated_at_utc=later)
    assert third["player_uncertainty_csv"].read_bytes() == (
        first["player_uncertainty_csv"].read_bytes()
    )
    assert third["statistical_report"].read_text(encoding="utf-8").replace(
        later.isoformat(), _GENERATED_AT.isoformat()
    ) == first["statistical_report"].read_text(encoding="utf-8")


def test_existing_descriptive_report_output_unchanged(tmp_path: Path) -> None:
    records = _records()
    out_dir = tmp_path / "descriptive"
    paths = write_descriptive_report(
        analyze_records(records), output_dir=out_dir, generated_at_utc=_GENERATED_AT
    )
    metadata = json.loads(paths["run_metadata"].read_text(encoding="utf-8"))
    assert set(metadata) == set(REPORT_METADATA_FIELDS)
    assert not (out_dir / "player_uncertainty.csv").exists()
    assert not (out_dir / "statistical_report.md").exists()
    fieldnames, player_rows = _read_csv(paths["player_performance"])
    assert fieldnames == [
        "player",
        "sessions_attended",
        "total_net_result",
        "average_net_per_attended_session",
        "median_net_per_attended_session",
        "session_result_standard_deviation",
        "winning_sessions",
        "break_even_sessions",
        "losing_sessions",
        "winning_session_rate",
    ]
    assert len(player_rows) == 3


def _tamper_attendance(dataset: StatisticalDataset, player: str, **changes):
    return replace(
        dataset,
        attendance=tuple(
            replace(row, **changes) if row.player == player else row for row in dataset.attendance
        ),
    )


def test_malformed_attendance_metadata_rejected(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    # Player A attends 3 of 3 sessions in the assembled dataset.
    tampered_datasets = [
        # attended + absent != total
        _tamper_attendance(dataset, "Player A", sessions_absent=1),
        # total != dataset.session_count (row internally consistent: 3 + 96 = 99)
        _tamper_attendance(dataset, "Player A", sessions_total=99, sessions_absent=96),
        # negative count (row internally consistent: -1 + 4 = 3)
        _tamper_attendance(dataset, "Player A", sessions_attended=-1, sessions_absent=4),
        # boolean count (row internally consistent: True + 2 = 3)
        _tamper_attendance(dataset, "Player A", sessions_attended=True, sessions_absent=2),
        # attendance rows no longer correspond exactly to the players
        replace(
            dataset,
            attendance=tuple(row for row in dataset.attendance if row.player != "Player C"),
        ),
        # duplicate attendance row for one player
        replace(dataset, attendance=(*dataset.attendance, dataset.attendance[0])),
    ]
    for tampered in tampered_datasets:
        out_dir = tmp_path / "out"
        with pytest.raises(PlayerUncertaintyReportError, match="attendance"):
            _write(tmp_path, tampered, result, output_dir=out_dir)
        assert not (out_dir / "player_uncertainty.csv").exists()
        assert not (out_dir / "statistical_report.md").exists()


def test_empty_attendance_rejected_for_populated_dataset(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    tampered = replace(dataset, attendance=())
    out_dir = tmp_path / "out"
    with pytest.raises(PlayerUncertaintyReportError, match="attendance"):
        _write(tmp_path, tampered, result, output_dir=out_dir)
    assert not (out_dir / "player_uncertainty.csv").exists()
    assert not (out_dir / "statistical_report.md").exists()


def test_malformed_estimates_rejected(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    first = result.estimates[0]  # Player A mean; attended all sessions.
    assert first.valid_replicates == 10
    assert first.insufficient_data is False
    assert first.ci_lower is not None

    def with_first(**changes):
        return replace(result, estimates=(replace(first, **changes), *result.estimates[1:]))

    tampered_results = [
        with_first(insufficient_data=1),  # not a boolean
        with_first(insufficient_data=True),  # valid >= 2 but flagged insufficient
        with_first(sessions_attended_observed=0),  # zero attendance, observed present
        with_first(observed_value=None),  # attended > 0 but observed missing
        with_first(  # interval present with fewer than two valid replicates
            valid_replicates=1,
            invalid_replicates=9,
            insufficient_data=True,
        ),
        with_first(ci_lower=None, ci_upper=None),  # interval missing, valid >= 2
    ]
    for tampered in tampered_results:
        out_dir = tmp_path / "out"
        with pytest.raises(PlayerUncertaintyReportError):
            _write(tmp_path, dataset, tampered, output_dir=out_dir)
        assert not (out_dir / "player_uncertainty.csv").exists()
        assert not (out_dir / "statistical_report.md").exists()


def test_zero_attendance_estimates_accepted_with_empty_fields(tmp_path: Path) -> None:
    # A contract-consistent zero-attendance state (attended = 0, observed and
    # CI missing, zero valid replicates) is accepted and serialized as empty
    # fields, never fabricated zeroes. Dataset attendance is tampered
    # consistently so metadata agrees with the estimates.
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    zero_dataset = _tamper_attendance(dataset, "Player C", sessions_attended=0, sessions_absent=3)
    zero_estimates = tuple(
        replace(
            estimate,
            sessions_attended_observed=0,
            observed_value=None,
            ci_lower=None,
            ci_upper=None,
            valid_replicates=0,
            invalid_replicates=10,
            insufficient_data=True,
        )
        if estimate.player == "Player C"
        else estimate
        for estimate in result.estimates
    )
    tampered = replace(result, estimates=zero_estimates)
    paths = _write(tmp_path, zero_dataset, tampered)
    _, rows = _read_csv(paths["player_uncertainty_csv"])
    for row in rows[4:]:
        assert row["player"] == "Player C"
        assert row["sessions_attended"] == "0"
        assert row["observed_value"] == ""
        assert row["confidence_interval_lower"] == ""
        assert row["confidence_interval_upper"] == ""
        assert row["valid_replicates"] == "0"
        assert row["invalid_replicates"] == "10"
        assert row["insufficient_data"] == "true"


def test_markdown_write_failure_leaves_no_partial_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    out_dir = tmp_path / "out"
    original_write_text = Path.write_text

    def failing_write_text(self: Path, data, **kwargs):
        if self.name == "statistical_report.md":
            raise OSError("simulated markdown write failure")
        return original_write_text(self, data, **kwargs)

    monkeypatch.setattr(Path, "write_text", failing_write_text)
    with pytest.raises(OSError, match="simulated markdown write failure"):
        _write(tmp_path, dataset, result, output_dir=out_dir)
    assert not (out_dir / "player_uncertainty.csv").exists()
    assert not (out_dir / "statistical_report.md").exists()
    assert list(out_dir.iterdir()) == []
