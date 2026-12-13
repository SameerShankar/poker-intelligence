from __future__ import annotations

import pytest

from poker_intelligence import versioning
from poker_intelligence.versioning import (
    CANONICAL_SCHEMA_VERSION,
    CATALOG_SCHEMA_VERSION,
    PIPELINE_NAME,
    PIPELINE_VERSION,
    IdempotencyIdentity,
    build_idempotency_identity,
)

_DIGEST = "a" * 64


def test_identity_uses_only_contract_versions() -> None:
    identity = build_idempotency_identity(_DIGEST)

    assert identity == IdempotencyIdentity(
        pipeline_name=PIPELINE_NAME,
        pipeline_version=PIPELINE_VERSION,
        schema_version=CANONICAL_SCHEMA_VERSION,
        source_sha256=_DIGEST,
    )
    assert {field for field in IdempotencyIdentity.__dataclass_fields__} == {
        "pipeline_name",
        "pipeline_version",
        "schema_version",
        "source_sha256",
    }


def test_identity_is_frozen() -> None:
    identity = build_idempotency_identity(_DIGEST)

    with pytest.raises(AttributeError):
        identity.schema_version = "other"  # type: ignore[misc]


def test_pipeline_and_schema_versions_are_independent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    baseline = build_idempotency_identity(_DIGEST)

    monkeypatch.setattr(versioning, "PIPELINE_VERSION", "2")
    pipeline_changed = build_idempotency_identity(_DIGEST)
    assert pipeline_changed != baseline
    assert pipeline_changed.schema_version == baseline.schema_version

    monkeypatch.setattr(versioning, "PIPELINE_VERSION", baseline.pipeline_version)
    monkeypatch.setattr(versioning, "CANONICAL_SCHEMA_VERSION", "2")
    schema_changed = build_idempotency_identity(_DIGEST)
    assert schema_changed != baseline
    assert schema_changed.pipeline_version == baseline.pipeline_version


def test_catalog_schema_version_is_separate_from_canonical_schema_version() -> None:
    assert isinstance(CATALOG_SCHEMA_VERSION, int)
    assert isinstance(CANONICAL_SCHEMA_VERSION, str)


@pytest.mark.parametrize(
    "digest",
    [
        "",
        "a" * 63,
        "a" * 65,
        "A" * 64,
        "g" * 64,
        " " + "a" * 63,
    ],
)
def test_invalid_source_digests_are_rejected(digest: str) -> None:
    with pytest.raises(ValueError):
        build_idempotency_identity(digest)


@pytest.mark.parametrize("digest", [None, b"a" * 64, 123])
def test_non_string_source_digests_are_rejected(digest: object) -> None:
    with pytest.raises(ValueError):
        build_idempotency_identity(digest)  # type: ignore[arg-type]
