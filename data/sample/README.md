# Synthetic cash-game sample data

This directory contains a **fully synthetic, fictional** Excel workbook used to
demonstrate the Poker Intelligence Platform ingestion and descriptive-analytics
pipeline. It is safe to publish and contains no real player data.

## Privacy

- This workbook is **entirely synthetic** and programmatically generated.
- No real player names, session dates, attendance patterns, or monetary values
  are used or referenced.
- All player identifiers are fictional (``Player 001`` ... ``Player 025``).
- All dates and results are generated with a fixed random seed (``42``).

## Workbook structure

File: ``synthetic_cash_game_data.xlsx``

The workbook contains exactly one worksheet in wide format:

| Column | Meaning |
| --- | --- |
| A (``Player``) | Player identifier (fictional). |
| B onward | Session dates, each an exact ``YYYY-MM-DD`` string header. |

Each row is one player. Each date column is one session:

- **Blank cell** — the player did not attend that session (non-participation,
  represented by the absence of a record after ingestion).
- **``0`` / ``0.00``** — the player attended and broke even (a valid record with
  net result ``Decimal("0")``).
- **Positive value** — the player attended and finished with a net profit (CAD).
- **Negative value** — the player attended and finished with a net loss (CAD).

Player identifiers are preserved exactly as supplied; no trimming, case-folding,
or deduplication is applied.

## Zero-sum accounting

The synthetic games are zero-sum: there is no rake, so for every session the
combined net result of all attending players is exactly ``0.00``.

The archetype mean and standard deviation describe latent, pre-balancing
outcomes. Each session's attending players first receive independent latent
draws from their archetype distribution, then the session results are balanced
in integer cents so that the session total is exactly zero. Every attendee
participates in the reconciliation; no attendee is exempted, including those
whose latent result is zero. Residual cents are distributed deterministically
(round-robin, one cent at a time) as evenly as possible across all attending
players.

Consequently, the configured archetype means are not guaranteed final average
profits; they are latent parameters of the pre-balancing simulation. The final
observed results are relative outcomes within a zero-sum session. A final zero
may occur naturally after balancing.

Blank cells still represent non-attendance, and explicit ``0`` values still
represent players who attended and whose final result was break-even.

## Reproducibility

The dataset is generated with a fixed random seed (``42``), so regenerating
produces the same logical workbook contents (players, sessions, attendance, and
cell values) and the same analytical results and figures.

Openpyxl embeds creation and modification timestamps in XLSX metadata, so the
raw file bytes of ``synthetic_cash_game_data.xlsx`` may differ between runs even
when the logical contents are identical. Reproducibility is at the data and
analytical-output level, not at the raw XLSX byte level.

## Regenerating the sample

Run the generation script from the repository root:

```bash
python scripts/generate_synthetic_sample.py
```

The script:

1. Regenerates ``data/sample/synthetic_cash_game_data.xlsx`` deterministically
   (seed ``42``).
2. Ingests it via
   ``poker_intelligence.ingestion.ingest_cash_game_workbook`` (parse-only,
   in-memory).
3. Runs descriptive analytics via
   ``poker_intelligence.analytics.descriptive.analyze_records``.
4. Writes the five descriptive PNG figures to ``figures/descriptive/``:
   - ``monthly_activity.png``
   - ``monthly_outcomes.png``
   - ``player_total_results.png``
   - ``player_average_vs_attendance.png``
   - ``player_win_rate_vs_attendance.png``

The script never accesses the original private workbook and never writes to any
actual-data warehouse. Intermediate figure output is written to an isolated
temporary directory outside the Git repository before being copied into
``figures/descriptive/``.

## Figures

The generated figures live under ``figures/descriptive/`` and are produced by
the project's existing visualization pipeline (no analytical calculations are
duplicated or reimplemented).
