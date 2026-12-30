"""Cross-process + thread lock for the Phase 2 vendor reply pipeline."""

from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

PROJECT_ROOT = Path(__file__).resolve().parents[3]
_THREAD_LOCK = threading.Lock()


def _lock_file_path() -> Path:
    raw = os.environ.get("VENDOR_REPLY_LOCK_PATH", "data/vendor_reply_pipeline.lock").strip()
    p = Path(raw)
    return p if p.is_absolute() else (PROJECT_ROOT / p)


@contextmanager
def acquire_pipeline_lock() -> Iterator[bool]:
    """Acquire both an in-process thread lock and an OS file lock (non-blocking)."""
    if not _THREAD_LOCK.acquire(blocking=False):
        yield False
        return

    lock_path = _lock_file_path()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+", encoding="utf-8")
    locked_os = False
    try:
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                if fh.tell() == 0 and os.path.getsize(lock_path) == 0:
                    fh.write("0")
                    fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                locked_os = True
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked_os = True
        except OSError:
            yield False
            return

        yield True
    finally:
        if locked_os:
            try:
                if os.name == "nt":
                    import msvcrt

                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        try:
            fh.close()
        except OSError:
            pass
        _THREAD_LOCK.release()
