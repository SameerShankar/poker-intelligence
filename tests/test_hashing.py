from __future__ import annotations

import pytest

from poker_intelligence.hashing import sha256_hexdigest


def test_sha256_matches_known_vector() -> None:
    assert sha256_hexdigest(b"") == (
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )


def test_identical_bytes_hash_identically() -> None:
    payload = b"synthetic workbook bytes"

    assert sha256_hexdigest(payload) == sha256_hexdigest(bytes(payload))


def test_changed_bytes_change_the_digest() -> None:
    assert sha256_hexdigest(b"one") != sha256_hexdigest(b"two")


@pytest.mark.parametrize("payload", ["text", bytearray(b"bytes"), None, 123])
def test_non_bytes_payloads_are_rejected(payload: object) -> None:
    with pytest.raises(TypeError):
        sha256_hexdigest(payload)  # type: ignore[arg-type]
