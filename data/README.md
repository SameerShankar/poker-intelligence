# Data directory (private-data safe)

This directory is reserved for **local** data files. The original poker workbook and any derived real data exports must **never** be committed.

## Rules
- Do not place the original private Excel workbook in this repository.
- Do not commit real session/player data in any format (Excel, CSV, Parquet, DB, JSON exports, etc.).
- Only commit synthetic/anonymized fixtures that are explicitly safe to publish, and name them `*.example.*` (or place under a clearly documented fixtures path if added later).
- Prefer keeping raw private data outside the repo and referencing it via local configuration.

## Notes
- `.gitignore` is configured to ignore files under `data/` by default, with narrow exceptions for documentation/placeholders.
- Default local storage base is this `data/` directory. You may export `POKER_DATA_DIR` (preferred, absolute path recommended) to use another local/private base directory; `POKER_INTELLIGENCE_DATA_DIR` is accepted as a legacy fallback (`POKER_DATA_DIR` wins). The same runtime structure is created under the selected base (`local/warehouse/...`, `processed/cash_game/...`). `.env.example` is a template only and is not loaded automatically. Never point storage at shared/public locations.
