"""Global inter-process ingestion lock.

The lock is an advisory ``flock`` on ``data/local/warehouse/ingestion.lock``.
It coordinates cooperating Poker Intelligence processes only: unrelated
external programs that modify the DuckDB catalog or Parquet snapshots without
taking this lock are not prevented from doing so. The lock file is never
unlinked during normal operation, because deleting it while held would let
another process create a new inode and lock it concurrently. ``fcntl`` is
POSIX-only; Windows support is out of scope for Phase 3C.
"""

from __future__ import annotations

import errno
import fcntl
import math
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress

from poker_intelligence.storage.duckdb_catalog import CatalogError
from poker_intelligence.storage.paths import StoragePaths

_LOCK_FILENAME = "ingestion.lock"
_LOCK_POLL_INTERVAL_SECONDS = 0.05
_RETRYABLE_ERRNOS = frozenset({errno.EWOULDBLOCK, errno.EAGAIN, errno.EINTR})


@contextmanager
def ingestion_lock(storage_paths: StoragePaths, *, timeout_seconds: float = 60.0) -> Iterator[None]:
    """Hold the global ingestion lock, waiting up to ``timeout_seconds``.

    Raises ``CatalogError`` with a generic privacy-safe message on timeout or
    unexpected filesystem failure. Cleanup never masks an exception from the
    protected body: ``LOCK_UN`` and descriptor close are each attempted in
    ``finally`` with their own errors suppressed, and closing the descriptor
    is the authoritative release even if ``LOCK_UN`` fails. If both cleanup
    steps failed, the lock remains held until process exit (fail-closed).
    The lock is not reentrant: a nested acquisition in the same process uses
    a separate open file description and will time out.
    """

    if not math.isfinite(timeout_seconds) or timeout_seconds < 0:
        raise ValueError("lock timeout must be a finite non-negative number")

    warehouse_dir = storage_paths.warehouse_dir
    lock_path = warehouse_dir / _LOCK_FILENAME
    fd: int | None = None
    acquired = False
    try:
        try:
            warehouse_dir.mkdir(parents=True, exist_ok=True)
            fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
        except OSError:
            raise CatalogError("ingestion lock could not be acquired") from None

        deadline = time.monotonic() + timeout_seconds
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError as exc:
                if exc.errno not in _RETRYABLE_ERRNOS:
                    raise CatalogError("ingestion lock could not be acquired") from None
                if time.monotonic() >= deadline:
                    raise CatalogError("ingestion lock could not be acquired") from None
                time.sleep(_LOCK_POLL_INTERVAL_SECONDS)

        yield
    finally:
        if acquired and fd is not None:
            with suppress(Exception):
                fcntl.flock(fd, fcntl.LOCK_UN)
        if fd is not None:
            with suppress(Exception):
                os.close(fd)
