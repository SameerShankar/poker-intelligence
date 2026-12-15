from __future__ import annotations

import csv
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from poker_intelligence.analytics.report import ReportGenerationError
from poker_intelligence.models import CashGamePlayerResult
from poker_intelligence.statistics.assembly import (
    StatisticalAssumption,
    StatisticalDataset,
    assemble_statistical_dataset,
)
from poker_intelligence.statistics.bootstrap import (
    GROUP_BOOTSTRAP_ASSUMPTIONS,
    BootstrapConfig,
    SessionGroupBootstrapResult,
    bootstrap_session_cluster_estimates,
    bootstrap_session_group_estimates,
)
from poker_intelligence.statistics.group_reporting import (
    SessionGroupReportError,
    write_session_group_report,
)
from poker_intelligence.statistics.reporting import write_player_uncertainty_report

_GENERATED_AT = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
_EXPECTED_FIELDNAMES = [
    "estimand",
    "observed_value",
    "confidence_interval_lower",
    "confidence_interval_upper",
    "confidence_level",
    "valid_replicates",
    "invalid_replicates",
    "insufficient_data",
    "session_count",
]
_EXPECTED_ESTIMANDS = [
    "mean_session_win_share",
    "median_session_median_net_result",
    "mean_session_mean_abs_net_result",
]


def _records() -> list[CashGamePlayerResult]:
    # Same hand-verifiable fixture as the group bootstrap tests.
    # Attended players per session: 4, 2, 1, 4 -> min 1, median 3, max 4.
    return [
        CashGamePlayerResult(player="A", session_date=date(2025, 1, 1), net_result=Decimal("10")),
        CashGamePlayerResult(player="B", session_date=date(2025, 1, 1), net_result=Decimal("-10")),
        CashGamePlayerResult(player="C", session_date=date(2025, 1, 1), net_result=Decimal("0")),
        CashGamePlayerResult(player="D", session_date=date(2025, 1, 1), net_result=Decimal("6")),
        CashGamePlayerResult(player="A", session_date=date(2025, 1, 2), net_result=Decimal("-5")),
        CashGamePlayerResult(player="B", session_date=date(2025, 1, 2), net_result=Decimal("5")),
        CashGamePlayerResult(player="A", session_date=date(2025, 1, 3), net_result=Decimal("-7")),
        CashGamePlayerResult(player="A", session_date=date(2025, 1, 4), net_result=Decimal("30")),
        CashGamePlayerResult(player="B", session_date=date(2025, 1, 4), net_result=Decimal("10")),
        CashGamePlayerResult(player="C", session_date=date(2025, 1, 4), net_result=Decimal("-20")),
        CashGamePlayerResult(player="D", session_date=date(2025, 1, 4), net_result=Decimal("-20")),
    ]


def _dataset() -> StatisticalDataset:
    return assemble_statistical_dataset(_records())


def _result(dataset: StatisticalDataset, **config_kwargs) -> SessionGroupBootstrapResult:
    return bootstrap_session_group_estimates(dataset, config=BootstrapConfig(**config_kwargs))


def _write(tmp_path: Path, dataset: StatisticalDataset, result, **kwargs):
    return write_session_group_report(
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


def _assert_no_outputs(out_dir: Path) -> None:
    assert not (out_dir / "session_group_uncertainty.csv").exists()
    assert not (out_dir / "session_group_report.md").exists()


def test_csv_structure_and_rows(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    paths = _write(tmp_path, dataset, result)

    fieldnames, rows = _read_csv(paths["session_group_uncertainty_csv"])
    assert fieldnames == _EXPECTED_FIELDNAMES
    assert [row["estimand"] for row in rows] == _EXPECTED_ESTIMANDS
    assert all(row["session_count"] == "4" for row in rows)
    assert all(row["confidence_level"] == "0.95" for row in rows)
    assert all(row["valid_replicates"] == "10" for row in rows)
    assert all(row["invalid_replicates"] == "0" for row in rows)
    assert all(row["insufficient_data"] == "false" for row in rows)


def test_exact_decimal_serialization(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    paths = _write(tmp_path, dataset, result)
    _, rows = _read_csv(paths["session_group_uncertainty_csv"])

    assert rows[0]["observed_value"] == "0.375"
    assert rows[1]["observed_value"] == "-2.5"
    assert rows[2]["observed_value"] == "9.625"
    estimates = {e.estimand: e for e in result.estimates}
    for row in rows:
        estimate = estimates[row["estimand"]]
        assert Decimal(row["observed_value"]) == estimate.observed_value
        for cell, value in (
            (row["confidence_interval_lower"], estimate.ci_lower),
            (row["confidence_interval_upper"], estimate.ci_upper),
        ):
            assert cell == ("" if value is None else str(value))
            if value is not None:
                assert Decimal(cell) == value


def test_markdown_content_and_metadata(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=25, seed=7, confidence_level=Decimal("0.90"))
    paths = _write(tmp_path, dataset, result)
    markdown = paths["session_group_report"].read_text(encoding="utf-8")

    assert _GENERATED_AT.isoformat() in markdown
    assert "Sessions in dataset: 4" in markdown
    assert "Players in dataset: 4" in markdown
    assert "Player-session records in dataset: 11" in markdown
    assert result.method in markdown
    assert "Resampling unit: `session`" in markdown
    assert "Replicates: 25" in markdown
    assert "Seed: 7" in markdown
    assert "Confidence level: 0.90" in markdown
    for estimand, observed in (
        ("mean_session_win_share", "0.375"),
        ("median_session_median_net_result", "-2.5"),
        ("mean_session_mean_abs_net_result", "9.625"),
    ):
        assert estimand in markdown
        assert observed in markdown


def test_markdown_methodology_descriptions(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    paths = _write(tmp_path, dataset, result)
    markdown = paths["session_group_report"].read_text(encoding="utf-8")

    assert "equal weight" in markdown
    assert "pooled" in markdown
    assert "break-even" in markdown
    assert "absent" in markdown
    assert "counted repeatedly" in markdown
    assert "zero-sum" in markdown
    assert "near zero by construction" in markdown
    for assumption in result.assumptions:
        assert assumption.code in markdown
        assert assumption.description in markdown
    lowered = markdown.lower()
    assert "pure" in lowered and "skill" in lowered
    assert "causal" in lowered
    assert "risk-adjusted" in lowered
    assert "future profitability" in lowered
    assert "temporal dependence" in lowered
    assert "predictive validity" in lowered


def test_attendance_context_in_markdown(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    paths = _write(tmp_path, dataset, result)
    markdown = paths["session_group_report"].read_text(encoding="utf-8")

    # Attended counts per session are 4, 2, 1, 4 -> min 1, median 3, max 4.
    assert "ranged from 1 to 4" in markdown
    assert "median 3" in markdown
    assert "4 observed sessions" in markdown


def test_single_session_insufficient_reporting(tmp_path: Path) -> None:
    records = [
        CashGamePlayerResult(player="A", session_date=date(2025, 3, 1), net_result=Decimal("10")),
        CashGamePlayerResult(player="B", session_date=date(2025, 3, 1), net_result=Decimal("-10")),
    ]
    dataset = assemble_statistical_dataset(records)
    result = _result(dataset, replicates=50, seed=0)
    paths = _write(tmp_path, dataset, result)
    _, rows = _read_csv(paths["session_group_uncertainty_csv"])

    for row in rows:
        assert row["confidence_interval_lower"] == ""
        assert row["confidence_interval_upper"] == ""
        assert row["insufficient_data"] == "true"
        assert row["session_count"] == "1"
    assert rows[0]["observed_value"] == "0.5"

    markdown = paths["session_group_report"].read_text(encoding="utf-8")
    assert "Confidence intervals are unavailable" in markdown
    assert "at least two observed sessions" in markdown
    assert "fabricated zeroes" in markdown


def test_count_mismatches_rejected(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    cases = [
        (dataset, replace(result, session_count=99)),
        (dataset, replace(result, player_count=99)),
        (replace(dataset, session_count=99), result),
        (replace(dataset, attendance=()), result),
    ]
    for case_dataset, case_result in cases:
        out_dir = tmp_path / "out"
        with pytest.raises(SessionGroupReportError):
            _write(tmp_path, case_dataset, case_result, output_dir=out_dir)
        _assert_no_outputs(out_dir)


def test_invalid_estimands_rejected(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    first = result.estimates[0]
    tampered_results = [
        replace(result, estimates=result.estimates[:-1]),  # missing
        replace(result, estimates=(*result.estimates, first)),  # duplicate
        replace(  # unknown estimand
            result,
            estimates=(replace(first, estimand="bogus_estimand"),),
        ),
    ]
    for tampered in tampered_results:
        out_dir = tmp_path / "out"
        with pytest.raises(SessionGroupReportError, match=r"estimand|duplicate"):
            _write(tmp_path, dataset, tampered, output_dir=out_dir)
        _assert_no_outputs(out_dir)


def test_invalid_confidence_intervals_rejected(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    first = result.estimates[0]

    def with_first(**changes):
        return replace(result, estimates=(replace(first, **changes), *result.estimates[1:]))

    tampered_results = [
        with_first(ci_lower=Decimal("999999"), ci_upper=Decimal("-999999")),  # unordered
        with_first(ci_lower=None),  # one-sided interval
        with_first(ci_upper=None),  # one-sided interval
        with_first(ci_lower=1.5),  # float bound
    ]
    for tampered in tampered_results:
        out_dir = tmp_path / "out"
        with pytest.raises(SessionGroupReportError):
            _write(tmp_path, dataset, tampered, output_dir=out_dir)
        _assert_no_outputs(out_dir)


def test_invalid_replicate_counts_and_flags_rejected(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    first = result.estimates[0]

    def with_first(**changes):
        return replace(result, estimates=(replace(first, **changes), *result.estimates[1:]))

    tampered_results = [
        with_first(valid_replicates=first.valid_replicates + 1),  # sum != replicates
        with_first(valid_replicates=-1, invalid_replicates=11),  # negative count
        with_first(insufficient_data=True),  # contradicts interval availability
        with_first(insufficient_data=1),  # not a bool
        with_first(observed_value=None),  # missing observed
        with_first(session_count=3),  # disagrees with dataset
        with_first(confidence_level=Decimal("0.90")),  # disagrees with config
    ]
    for tampered in tampered_results:
        out_dir = tmp_path / "out"
        with pytest.raises(SessionGroupReportError):
            _write(tmp_path, dataset, tampered, output_dir=out_dir)
        _assert_no_outputs(out_dir)


def test_invalid_timestamps_and_metadata_rejected(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)

    for bad_timestamp in (
        None,
        datetime(2026, 1, 15, 12, 0),  # naive
        datetime(2026, 1, 15, 12, 0, tzinfo=timezone(timedelta(hours=2))),  # not UTC
    ):
        with pytest.raises(SessionGroupReportError):
            write_session_group_report(
                dataset,
                result,
                output_dir=tmp_path / "out",
                generated_at_utc=bad_timestamp,  # type: ignore[arg-type]
            )

    tampered_results = [
        replace(result, method="bogus_method"),
        replace(result, resampling_unit="player"),
        replace(result, assumptions=()),
        replace(
            result,
            config=replace(result.config, replicates=0),
        ),
    ]
    for tampered in tampered_results:
        out_dir = tmp_path / "out"
        with pytest.raises(SessionGroupReportError):
            _write(tmp_path, dataset, tampered, output_dir=out_dir)
        _assert_no_outputs(out_dir)
    assert not (tmp_path / "out").exists()


def test_invalid_input_types_rejected(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=5, seed=0)
    with pytest.raises(SessionGroupReportError):
        write_session_group_report(
            None,  # type: ignore[arg-type]
            result,
            output_dir=tmp_path / "out",
            generated_at_utc=_GENERATED_AT,
        )
    with pytest.raises(SessionGroupReportError):
        write_session_group_report(
            dataset,
            None,  # type: ignore[arg-type]
            output_dir=tmp_path / "out",
            generated_at_utc=_GENERATED_AT,
        )


def test_privacy_no_player_names_or_raw_results(tmp_path: Path) -> None:
    records = [
        CashGamePlayerResult(
            player="Zebra Player",
            session_date=date(2025, 5, 1),
            net_result=Decimal("98765.43"),
        ),
        CashGamePlayerResult(
            player="Yak Player", session_date=date(2025, 5, 2), net_result=Decimal("-100")
        ),
        CashGamePlayerResult(
            player="Zebra Player", session_date=date(2025, 5, 2), net_result=Decimal("100")
        ),
        CashGamePlayerResult(
            player="Yak Player", session_date=date(2025, 5, 3), net_result=Decimal("50")
        ),
        CashGamePlayerResult(
            player="Zebra Player", session_date=date(2025, 5, 3), net_result=Decimal("-50")
        ),
    ]
    dataset = assemble_statistical_dataset(records)
    result = _result(dataset, replicates=10, seed=0)
    paths = _write(tmp_path, dataset, result)

    csv_text = paths["session_group_uncertainty_csv"].read_text(encoding="utf-8")
    markdown = paths["session_group_report"].read_text(encoding="utf-8")
    for text in (csv_text, markdown):
        assert "Zebra Player" not in text
        assert "Yak Player" not in text
        assert "98765.43" not in text
    _, rows = _read_csv(paths["session_group_uncertainty_csv"])
    assert len(rows) == 3  # one row per estimand, never per player


def test_repository_local_output_refused(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=5, seed=0)
    repo_local = Path(__file__).resolve().parents[1] / ".stage4b2_should_not_exist"
    with pytest.raises(ReportGenerationError):
        _write(tmp_path, dataset, result, output_dir=repo_local)
    assert not repo_local.exists()


def test_markdown_write_failure_leaves_no_partial_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    out_dir = tmp_path / "out"
    original_write_text = Path.write_text

    def failing_write_text(self: Path, data, **kwargs):
        if self.name == "session_group_report.md":
            raise OSError("simulated markdown write failure")
        return original_write_text(self, data, **kwargs)

    monkeypatch.setattr(Path, "write_text", failing_write_text)
    with pytest.raises(OSError, match="simulated markdown write failure"):
        _write(tmp_path, dataset, result, output_dir=out_dir)
    _assert_no_outputs(out_dir)
    assert list(out_dir.iterdir()) == []


def test_player_report_artifacts_unchanged_when_both_used(tmp_path: Path) -> None:
    dataset = _dataset()
    player_result = bootstrap_session_cluster_estimates(
        dataset, config=BootstrapConfig(replicates=20, seed=0)
    )
    group_result = _result(dataset, replicates=20, seed=0)

    player_only_dir = tmp_path / "player_only"
    player_only = write_player_uncertainty_report(
        dataset,
        player_result,
        output_dir=player_only_dir,
        generated_at_utc=_GENERATED_AT,
    )

    both_dir = tmp_path / "both"
    both_player = write_player_uncertainty_report(
        dataset,
        player_result,
        output_dir=both_dir,
        generated_at_utc=_GENERATED_AT,
    )
    group_paths = _write(tmp_path, dataset, group_result, output_dir=both_dir)

    assert both_player["player_uncertainty_csv"].read_bytes() == (
        player_only["player_uncertainty_csv"].read_bytes()
    )
    assert both_player["statistical_report"].read_bytes() == (
        player_only["statistical_report"].read_bytes()
    )
    assert group_paths["session_group_uncertainty_csv"].exists()
    assert group_paths["session_group_report"].exists()
    assert not (player_only_dir / "session_group_uncertainty.csv").exists()


def test_deterministic_artifacts_except_timestamp(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=20, seed=3)
    first = _write(tmp_path, dataset, result, output_dir=tmp_path / "first")
    second = _write(tmp_path, dataset, result, output_dir=tmp_path / "second")
    assert first["session_group_uncertainty_csv"].read_bytes() == (
        second["session_group_uncertainty_csv"].read_bytes()
    )
    assert first["session_group_report"].read_bytes() == (
        second["session_group_report"].read_bytes()
    )

    later = datetime(2026, 1, 16, 12, 0, tzinfo=UTC)
    third = _write(tmp_path, dataset, result, output_dir=tmp_path / "third", generated_at_utc=later)
    assert third["session_group_report"].read_text(encoding="utf-8").replace(
        later.isoformat(), _GENERATED_AT.isoformat()
    ) == first["session_group_report"].read_text(encoding="utf-8")


def test_session_summary_attendance_mismatch_rejected(tmp_path: Path) -> None:
    # Session 3 summary claims 4 attending players; the outcome grid has 1.
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    tampered_sessions = (
        dataset.sessions[0],
        dataset.sessions[1],
        replace(dataset.sessions[2], player_count=4),
        dataset.sessions[3],
    )
    out_dir = tmp_path / "out"
    with pytest.raises(SessionGroupReportError, match="inconsistent with outcomes"):
        _write(tmp_path, replace(dataset, sessions=tampered_sessions), result, output_dir=out_dir)
    _assert_no_outputs(out_dir)


def test_record_count_and_outcomes_consistency_rejected(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    flipped_outcomes = tuple(
        replace(outcome, attended=False, net_result=None)
        if outcome.session_index == 3 and outcome.player == "A"
        else outcome
        for outcome in dataset.outcomes
    )
    tampered_datasets = [
        replace(dataset, record_count=999),
        replace(dataset, outcomes=()),
        replace(dataset, outcomes=flipped_outcomes),
    ]
    for tampered in tampered_datasets:
        out_dir = tmp_path / "out"
        with pytest.raises(SessionGroupReportError):
            _write(tmp_path, tampered, result, output_dir=out_dir)
        _assert_no_outputs(out_dir)


def test_assumption_injection_rejected(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    tampered_results = [
        replace(  # arbitrary injected text, incl. a name-like string and amount
            result,
            assumptions=(
                StatisticalAssumption(
                    code="injected",
                    description="Zebra Player netted 98765.43 in session 1",
                ),
            ),
        ),
        replace(result, assumptions=GROUP_BOOTSTRAP_ASSUMPTIONS[:-1]),  # one dropped
        replace(result, assumptions=()),  # empty
    ]
    for tampered in tampered_results:
        out_dir = tmp_path / "out"
        with pytest.raises(SessionGroupReportError, match="assumptions"):
            _write(tmp_path, dataset, tampered, output_dir=out_dir)
        _assert_no_outputs(out_dir)


def test_malformed_containers_rejected(tmp_path: Path) -> None:
    dataset = _dataset()
    result = _result(dataset, replicates=10, seed=0)
    cases = [
        (dataset, replace(result, estimates=None)),  # type: ignore[arg-type]
        (dataset, replace(result, estimates=list(result.estimates))),  # type: ignore[arg-type]
        (replace(dataset, sessions=None), result),  # type: ignore[arg-type]
        (replace(dataset, players=(["unhashable"],), player_count=1), result),  # type: ignore[arg-type]
        (replace(dataset, players=(123, *dataset.players[1:])), result),  # type: ignore[arg-type]
        (replace(dataset, sessions=(None, *dataset.sessions[1:])), result),  # type: ignore[arg-type]
        (replace(dataset, outcomes=(None, *dataset.outcomes[1:])), result),  # type: ignore[arg-type]
        (replace(dataset, outcomes=None), result),  # type: ignore[arg-type]
        (replace(dataset, attendance=(None, *dataset.attendance[1:])), result),  # type: ignore[arg-type]
        (replace(dataset, attendance=None), result),  # type: ignore[arg-type]
    ]
    for case_dataset, case_result in cases:
        out_dir = tmp_path / "out"
        # SessionGroupReportError specifically: raw TypeError/AttributeError
        # escaping validation would fail this assertion.
        with pytest.raises(SessionGroupReportError):
            _write(tmp_path, case_dataset, case_result, output_dir=out_dir)
        _assert_no_outputs(out_dir)
