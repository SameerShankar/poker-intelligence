"""Version identities for ingestion idempotency and persisted schemas.

Four independent identities are intentionally kept separate:

* the pipeline name identifies the ingestion contract;
* the pipeline version changes when ingestion behavior changes;
* the canonical schema version changes when ``CashGamePlayerResult`` or its
  persisted Parquet representation changes;
* the catalog schema version changes when the DuckDB metadata schema changes.

Package metadata and the installed application version must never influence
ingestion idempotency.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

PIPELINE_NAME = "cash_game_excel"
PIPELINE_VERSION = "1"
CANONICAL_SCHEMA_VERSION = "1"
CATALOG_SCHEMA_VERSION = 2

_SHA256_HEX_PATTERN = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class IdempotencyIdentity:
    """The stable identity used to detect duplicate ingestion attempts."""

    pipeline_name: str
    pipeline_version: str
    schema_version: str
    source_sha256: str


def build_idempotency_identity(source_sha256: str) -> IdempotencyIdentity:
    """Build the idempotency identity for a source workbook payload.

    ``source_sha256`` must be a lowercase hexadecimal SHA-256 digest calculated
    over the exact immutable source bytes.
    """

    if not isinstance(source_sha256, str) or _SHA256_HEX_PATTERN.fullmatch(source_sha256) is None:
        raise ValueError("source_sha256 must be a lowercase hexadecimal SHA-256 digest")
    return IdempotencyIdentity(
        pipeline_name=PIPELINE_NAME,
        pipeline_version=PIPELINE_VERSION,
        schema_version=CANONICAL_SCHEMA_VERSION,
        source_sha256=source_sha256,
    )
