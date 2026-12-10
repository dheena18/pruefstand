"""The non-blocking gpu.lock probe (D1512): busy while held, free after, missing = busy."""

import fcntl
import os
from pathlib import Path

import pytest
from vast.gpu_lock import DEFAULT_LOCK, lock_is_free, lock_path


def test_a_held_lock_is_busy_and_free_once_released(tmp_path: Path) -> None:
    lock = tmp_path / "gpu.lock"
    lock.touch()
    assert lock_is_free(lock)
    with lock.open("rb") as holder:  # another open file description, like pruefstand-lock
        fcntl.flock(holder, fcntl.LOCK_EX)
        assert not lock_is_free(lock)
    assert lock_is_free(lock)
    assert lock_is_free(lock)  # the probe released its own lock


def test_a_missing_lock_file_counts_as_busy_and_is_not_created(tmp_path: Path) -> None:
    lock = tmp_path / "gpu.lock"
    assert not lock_is_free(lock)
    assert not lock.exists()


def test_the_lock_path_defaults_to_the_executor_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PRUEFSTAND_GPU_LOCK", raising=False)
    assert lock_path() == DEFAULT_LOCK
    monkeypatch.setenv("PRUEFSTAND_GPU_LOCK", os.devnull)
    assert lock_path() == Path(os.devnull)
