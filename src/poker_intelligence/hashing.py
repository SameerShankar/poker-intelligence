"""Hash helpers for immutable source payloads."""

from __future__ import annotations

import hashlib


def sha256_hexdigest(payload: bytes) -> str:
    """Return the lowercase hexadecimal SHA-256 digest of ``payload``.

    Callers must pass the exact immutable bytes that will be parsed so the
    digest always identifies the same content.
    """

    if not isinstance(payload, bytes):
        raise TypeError("payload must be bytes")
    return hashlib.sha256(payload).hexdigest()
