"""Background 2-minute scheduler for the Phase 2 5-stage vendor reply pipeline."""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Callable

from pymongo.database import Database

from vendor_sourcing.replies.pipeline import run_phase2_pipeline

_LOG = logging.getLogger(__name__)
_SCHEDULER_LOCK = threading.Lock()
_SCHEDULER_THREAD: threading.Thread | None = None

# The integrating application supplies the database: a function that returns a pymongo Database
# (with indexes/collections ready; see vendor_sourcing.db.connect_mongo).
ConnectFn = Callable[[], Database]


def _poll_seconds() -> int:
    try:
        return max(30, int(os.environ.get("VENDOR_REPLY_POLL_SECONDS") or os.environ.get("SCHEDULER_POLL_SECONDS") or "120"))
    except ValueError:
        return 120


def run_vendor_reply_sync_once(connect: ConnectFn) -> dict[str, Any]:
    """Run all 5 Phase 2 stages under the shared cross-process pipeline lock."""
    conn = connect()
    try:
        return run_phase2_pipeline(conn)
    finally:
        if isinstance(conn, Database):
            conn.client.close()
        else:
            close_fn = getattr(conn, "close", None)
            if callable(close_fn):
                close_fn()


def _scheduler_loop(connect: ConnectFn) -> None:
    while True:
        try:
            run_vendor_reply_sync_once(connect)
        except Exception as exc:
            _LOG.warning("Vendor reply scheduler iteration failed: %s", exc)
        time.sleep(_poll_seconds())


def start_vendor_reply_scheduler(connect: ConnectFn) -> bool:
    """Start the 2-minute background vendor reply pipeline thread once."""
    global _SCHEDULER_THREAD
    if os.environ.get("DISABLE_EXTRACTION_SCHEDULER", "").strip() in ("1", "true", "yes"):
        return False
    with _SCHEDULER_LOCK:
        if _SCHEDULER_THREAD is not None and _SCHEDULER_THREAD.is_alive():
            return False
        t = threading.Thread(target=_scheduler_loop, args=(connect,), name="vendor-reply-inbox-scheduler", daemon=True)
        t.start()
        _SCHEDULER_THREAD = t
        _LOG.info("Started vendor reply 5-stage scheduler (poll=%ss)", _poll_seconds())
        return True
