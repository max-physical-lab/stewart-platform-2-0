"""Process groups for the job runners (tools/stages.py, host/cal/caljobs.py). A job starts in its own session, so its group id is its
leader's pid and one killpg reaches the whole job, its children included."""

from __future__ import annotations

import os
import signal
import subprocess
import time


def group_alive(pgid: int) -> bool:
    """Whether any process is still in group `pgid` (a zombie leader counts until its parent reaps it)."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # (a group of another user's processes: it exists)
        pass
    return True


def kill_group(pgid: int, leader: subprocess.Popen | None = None, grace: float = 5.0) -> None:
    """SIGTERM the group, then SIGKILL whatever is still in it after `grace` s. `leader` is the group's Popen when this process started it:
    it is waited on here, because a zombie leader keeps the group visible until it is reaped."""
    try:
        os.killpg(pgid, signal.SIGTERM)
    except OSError:  # (gone, or a zombie that macOS answers with EPERM: nothing left to kill)
        return
    end = time.monotonic() + grace
    if leader is not None:
        try:
            leader.wait(grace)
        except subprocess.TimeoutExpired:
            pass
    while group_alive(pgid) and time.monotonic() < end:
        time.sleep(0.05)
    if group_alive(pgid):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except OSError:  # (EPERM on a zombie leader, on macOS: the group is dying)
            pass
