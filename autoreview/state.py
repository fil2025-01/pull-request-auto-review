"""Per-PR state in state.json and the single-run lock."""

from __future__ import annotations

import datetime as dt
import json
import shutil
import time

from .config import LOCK_DIR, STATE_FILE
from .util import log


def load_state() -> dict:
    return json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}


def save_state(state: dict) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True))
    tmp.replace(STATE_FILE)


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def mark_not_waiting(entry: dict) -> None:
    """Record when a PR stopped waiting on me (merged, closed, or review no longer requested).
    Readers such as the status report and the dashboard use it to set the PR aside."""
    entry.setdefault("not_waiting_since", now_utc())


def sync_waiting(state: dict, open_keys: list[str]) -> None:
    """After a full search: PRs in the search are waiting on me, every other PR in state is not."""
    waiting = set(open_keys)
    for key, entry in state.items():
        if key in waiting:
            entry.pop("not_waiting_since", None)
        else:
            mark_not_waiting(entry)


def acquire_lock() -> bool:
    try:
        LOCK_DIR.mkdir()
        return True
    except FileExistsError:
        if time.time() - LOCK_DIR.stat().st_mtime > 1800:
            log("stale lock (>30 min), taking it over")
            LOCK_DIR.touch()
            return True
        return False


def release_lock() -> None:
    shutil.rmtree(LOCK_DIR, ignore_errors=True)
