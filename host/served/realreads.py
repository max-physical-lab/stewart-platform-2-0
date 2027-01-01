"""Reads answered off the command thread (a verb row's `observe`), so a command that holds that thread (a calibration's recording, a
certification) delays no reader. A page's read still waits behind that page's own unfinished command: it never answers ahead of what the page
wrote."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

from host.contract.verbtable import VERBS as verbs

_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="real-read")
_LOCK = threading.Lock()
_MARKS = "queued_by_page"  # on each live: {page: its newest queued command not yet run}


def offload(live, msg: dict, page) -> bool:
    """True: `msg` is a read and is on the read pool; False: it goes to the queue as every command does."""
    key = live.policy.key(msg)
    with _LOCK:
        last = vars(live).setdefault(_MARKS, {})
        if key not in verbs.observe_keys() or page in last:
            if (
                key not in live.policy.urgent
            ):  # (an urgent one runs ahead of the queue: noted, its end would clear the mark of what it passed)
                last[page] = msg
            return False
    _POOL.submit(live.run_command, page, msg)
    return True


def ran(live, page, msg: dict) -> None:
    """`msg` has run: the page's reads go to the pool again if it was the newest of the page's commands."""
    with _LOCK:
        if (last := vars(live).get(_MARKS)) is not None and last.get(page) is msg:
            del last[page]
