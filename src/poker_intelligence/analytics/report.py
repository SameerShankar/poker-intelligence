"""CSV, JSON metadata, and Markdown report exports for descriptive analytics.

This module formats results from the Stage 1 analytics API. It deliberately
does not recompute metrics, read private data itself, add a CLI, or implement
figures. Callers supply validated canonical records and an explicitly resolved
private output directory.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from poker_intelligence.analytics.descriptive import DescriptiveAnalysis
from poker_intelligence.storage.paths import StoragePaths, default_storage_paths

REPORT_METADATA_FIELDS: tuple[str, ...] = (
    "generated_at_utc",
    "analysis_version",
    "record_count",
    "player_count",
    "session_count",
    "accounting_tolerance",
    "monthly_winning_rate_denominator",
    "minimum_attendance_filter",
)
ANALYSIS_VERSION = "descriptive-v1"


class ReportGenerationError(ValueError):
    """Raised when report inputs are invalid or would breach output rules."""


def resolve_private_reports_dir(
    data_dir: str | Path,
    *,
    git_root: str | Path | None = None,
) -> Path:
    """Resolve the private reports directory under a configured data directory.

    The caller is responsible for configuring ``data_dir`` outside the Git
    repository (normally via ``POKER_DATA_DIR``). This function refuses to
    resolve outputs inside the detected repository root; it never falls back
    to a repository-local directory.
    """

    root = Path(data_dir).expanduser().resolve()
    repository_root = Path(git_root).expanduser().resolve() if git_root else _detect_git_root(root)
    if repository_root is not None and _is_relative_to(root, repository_root):
        raise ReportGenerationError(
            "private reports directory must be outside the Git repository; "
            "configure POKER_DATA_DIR outside the repository"
        )
    return root / "reports" / "cash_game"


def resolve_configured_reports_dir(
    *,
    storage_paths: StoragePaths | None = None,
    git_root: str | Path | None = None,
) -> Path:
    """Resolve report outputs from configured storage paths.

    This is the privacy-preserving entry point for real-data runs: the base
    directory comes from ``POKER_DATA_DIR`` (or its legacy fallback) and must
    be outside a Git repository.
    """

    paths = storage_paths if storage_paths is not None else default_storage_paths()
    return resolve_private_reports_dir(paths.data_dir, git_root=git_root)


def ensure_private_output_dir(output_dir: str | Path, *, purpose: str = "analysis output") -> Path:
    """Resolve an output directory and refuse repository-local destinations.

    Plotting and report writers share this safeguard so real-data outputs never
    silently fall back into the Git repository.
    """

    target = Path(output_dir).expanduser().resolve()
    repository_root = _detect_git_root(target)
    if repository_root is not None and _is_relative_to(target, repository_root):
        raise ReportGenerationError(
            f"{purpose} must be outside the Git repository; "
            "use a private directory configured by POKER_DATA_DIR"
        )
    return target


def write_configured_descriptive_report(
    analysis: DescriptiveAnalysis,
    *,
    generated_at_utc: datetime,
    storage_paths: StoragePaths | None = None,
    git_root: str | Path | None = None,
) -> dict[str, Path]:
    """Write a descriptive report under the configured private data directory."""

    output_dir = resolve_configured_reports_dir(storage_paths=storage_paths, git_root=git_root)
    return write_descriptive_report(
        analysis, output_dir=output_dir, generated_at_utc=generated_at_utc
    )


def write_descriptive_report(
    analysis: DescriptiveAnalysis,
    *,
    output_dir: str | Path,
    generated_at_utc: datetime,
) -> dict[str, Path]:
    """Write CSVs, safe JSON metadata, and a Markdown report.

    ``output_dir`` must already be resolved outside the Git repository for
    real-data use; this function refuses an output directory inside the
    repository. All written values are derived from ``analysis``; no metric is
    recalculated here.
    """

    target = ensure_private_output_dir(output_dir, purpose="report output")
    _validate_utc_datetime(generated_at_utc)

    figures_dir = target / "figures"
    target.mkdir(parents=True, exist_ok=True)
    figures_dir.mkdir(parents=True, exist_ok=True)

    paths = {
        "run_metadata": target / "run_metadata.json",
        "data_quality": target / "data_quality.csv",
        "overall_summary": target / "overall_summary.csv",
        "player_performance": target / "player_performance.csv",
        "monthly_summary": target / "monthly_summary.csv",
        "report": target / "report.md",
        "figures_dir": figures_dir,
    }

    _write_csv(
        paths["data_quality"],
        rows=(asdict(analysis.data_quality),),
        fieldnames=tuple(asdict(analysis.data_quality)),
    )
    _write_csv(
        paths["overall_summary"],
        rows=(asdict(analysis.overall),),
        fieldnames=tuple(asdict(analysis.overall)),
    )
    _write_csv(
        paths["player_performance"],
        rows=tuple(asdict(row) for row in analysis.player_performance),
        fieldnames=tuple(asdict(analysis.player_performance[0]))
        if analysis.player_performance
        else (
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
        ),
    )
    _write_csv(
        paths["monthly_summary"],
        rows=tuple(asdict(row) for row in analysis.monthly_outcomes),
        fieldnames=tuple(asdict(analysis.monthly_outcomes[0]))
        if analysis.monthly_outcomes
        else (
            "month",
            "sessions",
            "player_session_observations",
            "average_attendance_per_session",
            "winning_observations",
            "break_even_observations",
            "losing_observations",
            "winning_session_rate",
        ),
    )

    metadata: dict[str, str] = {
        "generated_at_utc": generated_at_utc.isoformat(),
        "analysis_version": ANALYSIS_VERSION,
        "record_count": str(analysis.data_quality.record_count),
        "player_count": str(analysis.data_quality.player_count),
        "session_count": str(analysis.data_quality.session_count),
        "accounting_tolerance": _format_value(analysis.data_quality.accounting_tolerance),
        "monthly_winning_rate_denominator": "total_player_session_observations",
        "minimum_attendance_filter": "none",
    }
    paths["run_metadata"].write_text(
        json.dumps(metadata, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    paths["report"].write_text(_render_markdown(analysis, metadata), encoding="utf-8")
    return paths


def _detect_git_root(path: Path) -> Path | None:
    """Return the nearest repository root at or above ``path``."""

    current = path.expanduser().resolve()
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _validate_utc_datetime(value: datetime) -> None:
    offset = value.utcoffset()
    if value.tzinfo is None or offset is None:
        raise ReportGenerationError("generated_at_utc must be timezone-aware")
    if offset.total_seconds() != 0:
        raise ReportGenerationError("generated_at_utc must be UTC")


def _write_csv(path: Path, *, rows: Sequence[Mapping[str, Any]], fieldnames: Sequence[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: _format_value(row[field]) for field in fieldnames})


def _format_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _render_markdown(analysis: DescriptiveAnalysis, metadata: Mapping[str, str]) -> str:
    quality = analysis.data_quality
    overall = analysis.overall
    lines = [
        "# Descriptive Analysis Report",
        "",
        "## Scope and source",
        "",
        f"- Analysis version: `{metadata['analysis_version']}`",
        f"- Generated at (UTC): `{metadata['generated_at_utc']}`",
        f"- Records analysed: `{quality.record_count}`",
        f"- Distinct players: `{quality.player_count}`",
        f"- Distinct sessions: `{quality.session_count}`",
        "- Source: validated canonical Parquet snapshot records supplied by the caller. "
        "No absolute private paths are included in this report.",
        "",
        "## Methodology",
        "",
        "- All monetary values are `Decimal` values in the fixed snapshot currency (CAD).",
        "- Player identifiers are preserved exactly as supplied.",
        "- Absence of a record means non-participation; a zero result means participation "
        "with a break-even outcome.",
        f"- Accounting reconciliation tolerance: `{metadata['accounting_tolerance']}`.",
        "- Sample standard deviation uses n-1; it is blank when fewer than two observations "
        "are available.",
        "- Winning-session rate is winning attended sessions divided by attended sessions.",
        "- Monthly winning-session rate denominator: "
        f"`{metadata['monthly_winning_rate_denominator']}`.",
        f"- Minimum attendance filter: `{metadata['minimum_attendance_filter']}`; all players "
        "are included.",
        "- Results are sorted deterministically by player identifier or calendar month.",
        "",
        "## 1. Data quality and integrity",
        "",
        "| Check | Result |",
        "| --- | --- |",
        f"| Records | {_format_value(quality.record_count)} |",
        f"| Distinct players | {_format_value(quality.player_count)} |",
        f"| Distinct sessions | {_format_value(quality.session_count)} |",
        f"| Null required fields | {_format_value(quality.null_field_count)} |",
        f"| Duplicate player/session pairs | "
        f"{_format_value(quality.duplicate_player_session_pairs)} |",
        f"| Schema validated | {_format_value(quality.schema_validated)} |",
        f"| Currency validated | {_format_value(quality.currency_validated)} |",
        f"| Decimal values validated | {_format_value(quality.decimal_values_validated)} |",
        f"| Sessions outside accounting tolerance | {_format_value(quality.imbalanced_sessions)} |",
        f"| Maximum absolute session imbalance | "
        f"{_format_value(quality.max_abs_session_imbalance)} |",
        f"| Accounting tolerance | {_format_value(quality.accounting_tolerance)} |",
        "",
        "Schema, currency, decimal, null, and duplicate guarantees are enforced by the "
        "existing snapshot verification path before analysis. Session reconciliation is "
        "reported as the count of sessions whose absolute net balance exceeds the stated "
        "tolerance.",
        "",
        "## 2. Overall attendance and outcomes",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Player-session observations | {_format_value(overall.player_session_observations)} |",
        f"| Distinct players | {_format_value(overall.distinct_players)} |",
        f"| Distinct sessions | {_format_value(overall.distinct_sessions)} |",
        f"| Winning observations | {_format_value(overall.winning_observations)} |",
        f"| Break-even observations | {_format_value(overall.break_even_observations)} |",
        f"| Losing observations | {_format_value(overall.losing_observations)} |",
        f"| Winning observation rate | {_format_value(overall.winning_observation_rate)} |",
        f"| Minimum sessions attended per player | "
        f"{_format_value(overall.min_sessions_attended_per_player)} |",
        f"| Maximum sessions attended per player | "
        f"{_format_value(overall.max_sessions_attended_per_player)} |",
        f"| Average sessions attended per player | "
        f"{_format_value(overall.average_sessions_attended_per_player)} |",
        f"| Median sessions attended per player | "
        f"{_format_value(overall.median_sessions_attended_per_player)} |",
        "",
        "## 3. Player-level performance distributions",
        "",
        "Each row below is one player's observed distribution over attended sessions "
        "only. Every row includes the number of attended sessions as its sample size. "
        "Blank sample standard deviation means fewer than two observations.",
        "",
    ]
    lines.extend(_markdown_table(_player_rows(analysis)))
    lines.extend(
        [
            "",
            "## 4. Monthly activity and outcomes",
            "",
            "Monthly winning-session rate uses total player-session observations "
            "in that month as the denominator.",
            "",
        ]
    )
    lines.extend(_markdown_table(_monthly_rows(analysis)))
    lines.extend(
        [
            "",
            "## 5. Player comparisons",
            "",
            "The comparison below repeats the player-level observed outcomes. It is "
            "not a definitive skill ranking: historical results are affected by "
            "attendance, game selection, variance, and opponent mix. Unequal attendance "
            "makes totals and rates non-comparable across rows; sample size is shown on "
            "every row so that unstable low-attendance estimates are visible.",
            "",
        ]
    )
    lines.extend(_markdown_table(_player_rows(analysis)))
    lines.extend(
        [
            "",
            "## Limitations",
            "",
            "- This is descriptive analysis only; no statistical inference, confidence "
            "intervals, predictive modelling, or risk modelling is performed.",
            "- Historical profit is not definitive evidence of skill.",
            "- Players have unequal attendance; totals, averages, rates, and dispersion "
            "must be interpreted with each row's sample size.",
            "- Sample standard deviation is unavailable for fewer than two sessions.",
            "- Results assume the fixed CAD currency represented by the canonical snapshot schema.",
            "- The source snapshot may not represent all sessions or players outside "
            "the recorded dataset.",
            "",
            "## Output files",
            "",
            "- `run_metadata.json` — safe aggregate metadata",
            "- `data_quality.csv` — data quality and reconciliation results",
            "- `overall_summary.csv` — overall attendance and outcome metrics",
            "- `player_performance.csv` — per-player observed outcomes with sample sizes",
            "- `monthly_summary.csv` — monthly activity and outcome metrics",
            "- `report.md` — this consolidated report",
            "- `figures/` — reserved for static figures",
            "",
        ]
    )
    return "\n".join(lines)


def _player_rows(analysis: DescriptiveAnalysis) -> tuple[tuple[str, ...], ...]:
    header = (
        "Player",
        "Sessions attended",
        "Total net result",
        "Average per session",
        "Median per session",
        "Std dev (n-1)",
        "Wins",
        "Break-even",
        "Losses",
        "Winning-session rate",
    )
    rows = [
        (
            row.player,
            _format_value(row.sessions_attended),
            _format_value(row.total_net_result),
            _format_value(row.average_net_per_attended_session),
            _format_value(row.median_net_per_attended_session),
            _format_value(row.session_result_standard_deviation),
            _format_value(row.winning_sessions),
            _format_value(row.break_even_sessions),
            _format_value(row.losing_sessions),
            _format_value(row.winning_session_rate),
        )
        for row in analysis.player_performance
    ]
    return (header, *rows)


def _monthly_rows(analysis: DescriptiveAnalysis) -> tuple[tuple[str, ...], ...]:
    header = (
        "Month",
        "Sessions",
        "Player-session observations",
        "Average attendance",
        "Wins",
        "Break-even",
        "Losses",
        "Winning-session rate",
    )
    rows = [
        (
            row.month,
            _format_value(row.sessions),
            _format_value(row.player_session_observations),
            _format_value(row.average_attendance_per_session),
            _format_value(row.winning_observations),
            _format_value(row.break_even_observations),
            _format_value(row.losing_observations),
            _format_value(row.winning_session_rate),
        )
        for row in analysis.monthly_outcomes
    ]
    return (header, *rows)


def _markdown_table(rows: Iterable[tuple[str, ...]]) -> list[str]:
    materialized = tuple(rows)
    if not materialized:
        return ["_No rows._"]
    header = materialized[0]
    widths = [len(value) for value in header]
    for row in materialized[1:]:
        for index, value in enumerate(row):
            widths[index] = max(widths[index], len(value))
    lines = [
        "| "
        + " | ".join(value.ljust(width) for value, width in zip(header, widths, strict=True))
        + " |",
        "| " + " | ".join("-" * width for width in widths) + " |",
    ]
    for row in materialized[1:]:
        lines.append(
            "| "
            + " | ".join(value.ljust(width) for value, width in zip(row, widths, strict=True))
            + " |"
        )
    return lines
