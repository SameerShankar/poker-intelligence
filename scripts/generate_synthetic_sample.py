#!/usr/bin/env python3
"""Generate a reproducible synthetic cash-game sample and descriptive figures.

All data is fictional and programmatically generated. No real player data is
accessed or referenced.

The script performs three steps using the project's existing public APIs:

1. Writes ``data/sample/synthetic_cash_game_data.xlsx`` — a wide-format
   Excel workbook conforming to the ingestion contract:
   - Column A: player identifier ("Player 001", "Player 002", ...).
   - Remaining columns: session dates as exact ``YYYY-MM-DD`` strings.
   - Blank cell: the player did not attend that session.
   - Zero value: the player attended and their final result broke even.
   - Positive/negative value: net session result in CAD.

2. Ingests the workbook via :func:`poker_intelligence.ingestion.ingest_cash_game_workbook`
   (parse-only, in-memory) and runs descriptive analytics via
   :func:`poker_intelligence.analytics.descriptive.analyze_records`.

3. Writes the five descriptive PNG figures via
   :func:`poker_intelligence.analytics.visualizations.write_descriptive_figures`
   into ``figures/descriptive/``. Figures are first written to an isolated
   private output directory outside the Git repository (respecting the
   project's output safeguard), then copied into ``figures/descriptive/``.

Run from the repository root:

    python scripts/generate_synthetic_sample.py

A fixed random seed makes the workbook, analytics, and figures reproducible.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from random import Random

# Ensure the src-layout package is importable when run directly from the repo root.
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

import openpyxl  # noqa: E402  (imported after path insertion)

from poker_intelligence.analytics.descriptive import analyze_records  # noqa: E402
from poker_intelligence.analytics.visualizations import (  # noqa: E402
    FIGURE_FILENAMES,
    write_descriptive_figures,
)
from poker_intelligence.ingestion import ingest_cash_game_workbook  # noqa: E402

# --- Configuration (all synthetic, fictional) -------------------------------

SEED = 42
PLAYER_COUNT = 25
SESSION_COUNT = 26
START_DATE = date(2025, 1, 8)
SESSION_INTERVAL_DAYS = 7  # weekly sessions -> spans ~6 months

WORKBOOK_PATH = REPO_ROOT / "data" / "sample" / "synthetic_cash_game_data.xlsx"
FIGURES_DIR = REPO_ROOT / "figures" / "descriptive"

# Player archetypes: (name, latent mean net result per session CAD, attendance
# probability, result standard deviation CAD). All fictional. The mean is a
# latent pre-balancing parameter; final observed results are balanced within
# each session to a zero sum.
ARCHETYPES = (
    ("winning", Decimal("30"), 0.70, Decimal("60")),
    ("slightly-winning", Decimal("10"), 0.60, Decimal("55")),
    ("break-even", Decimal("0"), 0.55, Decimal("50")),
    ("slightly-losing", Decimal("-10"), 0.50, Decimal("55")),
    ("losing", Decimal("-30"), 0.40, Decimal("60")),
)

CURRENCY = "CAD"


def _session_dates() -> list[date]:
    """Return the fictional session dates (weekly, starting 2025-01-08)."""
    return [START_DATE + timedelta(days=SESSION_INTERVAL_DAYS * i) for i in range(SESSION_COUNT)]


def _archetype_for_player(index: int) -> tuple[str, Decimal, float, Decimal]:
    """Assign a fictional player archetype by round-robin."""
    return ARCHETYPES[index % len(ARCHETYPES)]


def generate_synthetic_workbook(workbook_path: Path | str, *, seed: int = SEED) -> Path:
    """Write a deterministic wide-format synthetic Excel workbook.

    Results are generated per the archetype model and then balanced within
    each session so that the sum of all attending players' net results is
    exactly ``0.00`` (a zero-sum cash game with no rake). Archetype means and
    standard deviations are latent pre-balancing parameters; the final
    observed results represent relative outcomes within a session.

    ``workbook_path`` parent directories are created if missing. The workbook
    contains exactly one worksheet. Returns the written path.
    """

    rng = Random(seed)
    session_dates = _session_dates()
    workbook_path = Path(workbook_path)
    workbook_path.parent.mkdir(parents=True, exist_ok=True)

    # Latent outcomes in integer cents: None = non-attendance, otherwise the
    # pre-balancing cents for that player/session.
    latent_cents: list[list[int | None]] = [[None] * SESSION_COUNT for _ in range(PLAYER_COUNT)]

    for player_index in range(PLAYER_COUNT):
        _, mean_result, attend_prob, stddev = _archetype_for_player(player_index)

        for session_index in range(SESSION_COUNT):
            if rng.random() >= attend_prob:
                # Non-attendance: blank cell.
                continue

            result = round(rng.gauss(float(mean_result), float(stddev)), 2)
            latent_cents[player_index][session_index] = int(Decimal(str(result)) * 100)

    # Balance each session independently to a zero sum. Every attendee in a
    # session participates in the reconciliation; no attendee is exempted,
    # including those whose latent (pre-balancing) result is zero. Archetype
    # means and standard deviations are latent pre-balancing parameters; the
    # final observed results represent relative outcomes within a session.
    final_cents: list[list[int | None]] = [[None] * SESSION_COUNT for _ in range(PLAYER_COUNT)]
    for session_index in range(SESSION_COUNT):
        attendees = [p for p in range(PLAYER_COUNT) if latent_cents[p][session_index] is not None]
        if not attendees:
            continue

        session_sum = sum(latent_cents[p][session_index] for p in attendees)
        residual = -session_sum
        adjustments = _distribute_residual(attendees, residual)

        for p in attendees:
            final_cents[p][session_index] = latent_cents[p][session_index] + adjustments[p]

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Cash Game Results"

    # Header row: player identifier, then session dates as YYYY-MM-DD strings.
    header = ["Player"] + [session_date.isoformat() for session_date in session_dates]
    sheet.append(header)

    for player_index in range(PLAYER_COUNT):
        player_id = f"Player {player_index:03d}"
        row = [player_id]
        for session_index in range(SESSION_COUNT):
            cents = final_cents[player_index][session_index]
            if cents is None:
                # Non-attendance: blank cell.
                row.append(None)
                continue
            row.append(cents / 100)
        sheet.append(row)

    workbook.save(workbook_path)
    return workbook_path


def _distribute_residual(players: list[int], residual: int) -> dict[int, int]:
    """Distribute ``residual`` cents deterministically across ``players``.

    One cent is assigned at a time in round-robin order (by player index), so
    the adjustment is spread evenly across attendees rather than dumped on a
    single player. Returns a mapping of player index to adjustment in cents.
    """

    adjustments = {p: 0 for p in players}
    count = len(players)
    if count == 0 or residual == 0:
        return adjustments

    ordered = sorted(players)
    if residual > 0:
        for i in range(residual):
            adjustments[ordered[i % count]] += 1
    else:
        for i in range(-residual):
            adjustments[ordered[i % count]] -= 1
    return adjustments


def ingest_and_analyze(workbook_path: Path | str):
    """Ingest the workbook and return the descriptive analysis result."""

    records = ingest_cash_game_workbook(workbook_path)
    return analyze_records(records)


def write_figures(analysis, *, destination: Path | str | None = None) -> dict:
    """Write the five descriptive figures.

    Figures are generated by the existing visualization pipeline into an
    isolated private output directory outside the Git repository, then copied
    into ``destination``. When ``destination`` is ``None`` (the default),
    figures are written to ``figures/descriptive/`` under the repository root.
    Returns a mapping of figure name to final output path.
    """

    output_dir = Path(destination) if destination is not None else FIGURES_DIR
    output_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="poker-intelligence-synthetic-") as tmp:
        private_output = Path(tmp) / "reports" / "cash_game"
        paths = write_descriptive_figures(analysis, output_dir=private_output)

        written: dict[str, Path] = {}
        for name in FIGURE_FILENAMES:
            destination_path = output_dir / name
            shutil.copy2(paths[name], destination_path)
            written[name] = destination_path

    return written


def main() -> int:
    """Generate the synthetic workbook, run analytics, and write figures."""

    print("== Poker Intelligence: synthetic sample generation ==")
    print(f"Repository root: {REPO_ROOT}")
    print(f"Random seed: {SEED}")
    print(f"Players: {PLAYER_COUNT}, sessions: {SESSION_COUNT}")
    print()

    workbook_path = generate_synthetic_workbook(WORKBOOK_PATH, seed=SEED)
    print(f"Wrote synthetic workbook: {workbook_path}")

    analysis = ingest_and_analyze(workbook_path)
    quality = analysis.data_quality
    print(f"Ingested records: {quality.record_count}")
    print(f"Distinct players: {quality.player_count}")
    print(f"Distinct sessions: {quality.session_count}")
    print(f"Winning observations: {analysis.overall.winning_observations}")
    print()

    written = write_figures(analysis)
    print(f"Wrote {len(written)} figures to {FIGURES_DIR}:")
    for name in FIGURE_FILENAMES:
        path = written[name]
        size = path.stat().st_size
        print(f"  {name}: {size:,} bytes")

    print()
    print("Done. All data is synthetic; see data/sample/README.md.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
