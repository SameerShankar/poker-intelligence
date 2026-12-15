# Descriptive Analytics

This document describes the local descriptive-analysis workflow. It covers
observed outcomes only. It does not perform statistical inference, estimate
uncertainty, predict future results, or measure poker skill.

## Privacy boundary

- Analysis code and tests live in the repository.
- Real workbooks, real Parquet snapshots, and real reports do not.
- Real-data outputs are written only under the configured private data
  directory, normally `POKER_DATA_DIR`, and must be outside the Git repository.
- The report and visualization writers refuse repository-local output paths.
  They never fall back to a repository directory.
- Tests use synthetic records in pytest temporary directories.

## Workflow

```python
from datetime import UTC, datetime

from poker_intelligence.analytics import (
    analyze_records,
    load_verified_snapshot_records,
    write_configured_descriptive_report,
)
from poker_intelligence.analytics.visualizations import (
    write_configured_descriptive_figures,
)

# The caller supplies an already-configured private snapshot path.
records = load_verified_snapshot_records(snapshot_path)
analysis = analyze_records(records)

generated_at = datetime.now(UTC)
report_paths = write_configured_descriptive_report(analysis, generated_at_utc=generated_at)
figure_paths = write_configured_descriptive_figures(analysis, run_id=run_id)
```

`write_descriptive_report()` and `write_descriptive_figures()` are also
available for callers that have already resolved an approved private output
directory. Figure generation is explicit; ordinary report generation does not
silently create images.

With a `run_id`, real-data figures are written to:

```text
<POKER_DATA_DIR>/reports/cash_game/run_id=<run_id>/figures/
```

Without a `run_id`, the configured base is:

```text
<POKER_DATA_DIR>/reports/cash_game/figures/
```

## Report outputs

`write_configured_descriptive_report()` writes:

- `run_metadata.json` — safe aggregate metadata; no player identifiers,
  financial values, or absolute paths;
- `data_quality.csv` — integrity checks and accounting reconciliation;
- `overall_summary.csv` — aggregate attendance and outcome metrics;
- `player_performance.csv` — per-player observed outcomes with sample sizes;
- `monthly_summary.csv` — monthly activity and outcome metrics;
- `report.md` — methodology, findings, and limitations.

## Figures

Figure generation writes five static PNG files. All use Matplotlib with a
non-interactive backend and a target resolution of 180 DPI.

| Filename | What it measures | Interpretation note |
| --- | --- | --- |
| `monthly_activity.png` | Monthly poker sessions and player-session observations | Distinguishes distinct sessions from observations and preserves only months present in the analysis. |
| `monthly_outcomes.png` | Monthly winning, break-even, and losing shares as a 100% stacked bar | The denominator is total player-session observations for that month, not poker hands. Sample size is shown in each month label. |
| `player_total_results.png` | Each player's observed historical total net result in CAD | Horizontal bars include a zero line and attended-session count. It is not a skill ranking. |
| `player_average_vs_attendance.png` | Average observed net result per attended session against sessions attended | Different sample sizes are compared visually; the result does not establish underlying skill. |
| `player_win_rate_vs_attendance.png` | Observed winning-session rate against sessions attended | Includes the pooled observed rate when available. Small-sample rates are less stable. |

Player-ordered figures are sorted by observed historical total result, then by
player identifier for deterministic ties. Monthly figures are sorted by
calendar month. Missing months are not filled with zero rows.

For small player sets, scatter points are labeled directly with the player
identifier and attendance count. For larger sets (more than ten plotted
players), direct labels become unreliable, so points use numbered markers with
a Matplotlib side key containing every identifier and attendance count. The
trade-off is a lookup step from point number to key, which keeps the plot area
readable without dropping the sample-size context.

Monthly outcome shares require winning, break-even, and losing observation
counts to be non-negative and to sum exactly to total player-session
observations. Figure generation raises `ValueError` when those counts do not
reconcile; no discrepancy is assigned to the losing category.

## Metric conventions

- Money remains `Decimal` in Stage 1 calculations and is converted to a
  floating-point value only at the Matplotlib drawing boundary.
- Sample standard deviation uses `n - 1` and is blank for fewer than two
  observations.
- Accounting reconciliation uses a tolerance of `Decimal("0.000001")`.
- The monthly winning-session rate uses total player-session observations as
  its denominator.
- All players are included; there is no minimum-attendance filter.
- Every player comparison includes sessions attended as its sample size.

## Limitations

Historical profit is an observed outcome, not a definitive skill ranking.
Unequal attendance affects totals, averages, rates, and dispersion. A player
with one or two sessions may appear extreme because the sample is small. These
charts describe the recorded dataset only; they do not estimate future
performance or underlying ability.
