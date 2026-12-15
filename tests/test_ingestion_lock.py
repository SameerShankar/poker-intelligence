from __future__ import annotations

import fcntl
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from poker_intelligence.storage import ingestion_lock as ingestion_lock_module
from poker_intelligence.storage.duckdb_catalog import CatalogError
from poker_intelligence.storage.ingestion_lock import ingestion_lock
from poker_intelligence.storage.paths import StoragePaths


def _paths(tmp_path: Path) -> StoragePaths:
    return StoragePaths(data_dir=tmp_path / "data")


def test_lock_acquire_release_and_reacquire(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    with ingestion_lock(paths, timeout_seconds=1.0):
        assert paths.warehouse_dir.is_dir()
        assert (paths.warehouse_dir / "ingestion.lock").is_file()

    # The lock file persists (never unlinked) and can be taken again.
    assert (paths.warehouse_dir / "ingestion.lock").is_file()
    with ingestion_lock(paths, timeout_seconds=1.0):
        pass


def test_lock_is_released_when_body_raises(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    with (
        pytest.raises(RuntimeError, match="body sentinel"),
        ingestion_lock(paths, timeout_seconds=1.0),
    ):
        raise RuntimeError("body sentinel")

    with ingestion_lock(paths, timeout_seconds=1.0):
        pass


def test_lock_timeout_while_held(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    with ingestion_lock(paths, timeout_seconds=5.0):
        started = time.monotonic()
        with (
            pytest.raises(CatalogError, match="could not be acquired"),
            ingestion_lock(paths, timeout_seconds=0.3),
        ):
            pass
        elapsed = time.monotonic() - started

    assert elapsed >= 0.25
    assert elapsed < 3.0


def test_lock_zero_timeout_while_held_fails_immediately(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    with ingestion_lock(paths, timeout_seconds=5.0):
        started = time.monotonic()
        with pytest.raises(CatalogError), ingestion_lock(paths, timeout_seconds=0.0):
            pass
        assert time.monotonic() - started < 1.0


@pytest.mark.parametrize("timeout_seconds", [-1.0, float("nan"), float("inf")])
def test_invalid_lock_timeout_is_rejected(tmp_path: Path, timeout_seconds: float) -> None:
    with (
        pytest.raises(ValueError, match="non-negative"),
        ingestion_lock(_paths(tmp_path), timeout_seconds=timeout_seconds),
    ):
        pass


def test_unlock_failure_is_suppressed_and_close_releases_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    path = tmp_path / "data"
    real_flock = fcntl.flock
    state = {"unlock_failed": False}

    def failing_unlock(fd: int, operation: int) -> None:
        if operation == fcntl.LOCK_UN and not state["unlock_failed"]:
            state["unlock_failed"] = True
            raise OSError("synthetic unlock failure at /private/path/ingestion.lock")
        real_flock(fd, operation)

    monkeypatch.setattr(ingestion_lock_module.fcntl, "flock", failing_unlock)

    with ingestion_lock(paths, timeout_seconds=1.0):
        pass

    assert state["unlock_failed"]
    # Descriptor closure released the flock despite LOCK_UN raising: the lock
    # can be taken again immediately (the fake now delegates LOCK_UN).
    with ingestion_lock(paths, timeout_seconds=1.0):
        pass
    assert path.is_dir()


def test_unlock_failure_does_not_mask_body_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    real_flock = fcntl.flock
    state = {"unlock_failed": False}

    def failing_unlock(fd: int, operation: int) -> None:
        if operation == fcntl.LOCK_UN and not state["unlock_failed"]:
            state["unlock_failed"] = True
            raise OSError("synthetic unlock failure")
        real_flock(fd, operation)

    monkeypatch.setattr(ingestion_lock_module.fcntl, "flock", failing_unlock)

    with (
        pytest.raises(RuntimeError, match="body sentinel"),
        ingestion_lock(paths, timeout_seconds=1.0),
    ):
        raise RuntimeError("body sentinel")

    assert state["unlock_failed"]
    with ingestion_lock(paths, timeout_seconds=1.0):
        pass


def test_close_failure_is_suppressed_and_success_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    real_close = os.close
    state = {"close_failed": False}

    def failing_close(fd: int) -> None:
        if not state["close_failed"]:
            state["close_failed"] = True
            raise OSError("synthetic close failure")
        real_close(fd)

    monkeypatch.setattr(ingestion_lock_module.os, "close", failing_close)

    with ingestion_lock(paths, timeout_seconds=1.0):
        pass

    assert state["close_failed"]
    # LOCK_UN already released the lock before the failing close.
    with ingestion_lock(paths, timeout_seconds=1.0):
        pass


_CHILD_HOLDS_LOCK_SCRIPT = """
import sys
import time
from pathlib import Path

from poker_intelligence.storage.ingestion_lock import ingestion_lock
from poker_intelligence.storage.paths import StoragePaths

paths = StoragePaths(data_dir=Path(sys.argv[1]))
ready = Path(sys.argv[2])
with ingestion_lock(paths, timeout_seconds=5.0):
    ready.write_text("ready")
    time.sleep(2.0)
"""


def test_lock_is_held_across_processes(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    ready = tmp_path / "child-ready.txt"
    src_dir = Path(__file__).resolve().parents[1] / "src"
    env = {**os.environ, "PYTHONPATH": str(src_dir)}
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            _CHILD_HOLDS_LOCK_SCRIPT,
            str(paths.data_dir),
            str(ready),
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 10.0
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert ready.exists(), "child process did not acquire the lock"
        assert child.poll() is None

        with pytest.raises(CatalogError), ingestion_lock(paths, timeout_seconds=0.3):
            pass
    finally:
        stdout, stderr = child.communicate(timeout=15)

    assert child.returncode == 0, stderr
    assert stdout == ""
    with ingestion_lock(paths, timeout_seconds=1.0):
        pass


_CHILD_UNLOCK_FAILS_SCRIPT = """
import fcntl
import sys
import time
from pathlib import Path

from poker_intelligence.storage import ingestion_lock as ingestion_lock_module
from poker_intelligence.storage.ingestion_lock import ingestion_lock
from poker_intelligence.storage.paths import StoragePaths

paths = StoragePaths(data_dir=Path(sys.argv[1]))
ready = Path(sys.argv[2])
real_flock = fcntl.flock
state = {"raised": False}

def failing_unlock(fd, operation):
    if operation == fcntl.LOCK_UN and not state["raised"]:
        state["raised"] = True
        raise OSError("synthetic unlock failure")
    return real_flock(fd, operation)

ingestion_lock_module.fcntl.flock = failing_unlock
with ingestion_lock(paths, timeout_seconds=5.0):
    ready.write_text("ready")
    time.sleep(0.2)
# context exits with suppressed unlock failure; close releases fd
"""


def test_unlock_failure_in_subprocess_still_releases_lock(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    ready = tmp_path / "child-ready.txt"
    src_dir = Path(__file__).resolve().parents[1] / "src"
    env = {**os.environ, "PYTHONPATH": str(src_dir)}
    child = subprocess.run(
        [sys.executable, "-c", _CHILD_UNLOCK_FAILS_SCRIPT, str(paths.data_dir), str(ready)],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert child.returncode == 0, child.stderr
    assert ready.exists()
    # The child exited after a suppressed LOCK_UN failure; process exit/descriptor
    # release must leave the lock acquirable (the same-process test above proves
    # cleanup suppression/close-release behavior directly).
    with ingestion_lock(paths, timeout_seconds=1.0):
        pass
