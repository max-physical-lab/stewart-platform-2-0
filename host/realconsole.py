"""The bring-up console's line reader and its signal handlers (host/realsession.py has the Session they drive).

Commands: status | power <action> [leg] [force] | mode hold|balance | wait <state> | quit. `leg` (0-5) is `reboot`'s; `force` is the
release guard's override, for `release` only; any other word is refused (a typo never runs as a plainer command).
"""

from __future__ import annotations

import json
import signal
import sys
import threading
import time

HELP = "commands: status | power enable|release|stop|clear [force] | power reboot <leg> | mode hold|balance | wait <state> | quit"


def parse_power(words: list[str]) -> tuple[str, bool, int | None]:
    """`power <action> [leg] [force]` -> (action, force, leg); ValueError on any other word."""
    action, force, leg = words[1], False, None
    for w in words[2:]:
        if w == "force":
            force = True
        elif w.isdigit() and leg is None:
            leg = int(w)
        else:
            raise ValueError(f"power {action}: unexpected {w!r} (a leg number or force)")
    return action, force, leg


def console(s) -> None:
    print(HELP, flush=True)
    for line in sys.stdin:
        words = line.split()
        if not words:
            continue
        try:
            if words[0] == "quit":
                break
            elif words[0] == "status":
                print(json.dumps(s.report()), flush=True)
            elif words[0] == "power" and len(words) >= 2:
                action, force, leg = parse_power(words)
                s.power(action, force=force, leg=leg)
                print(f"{action}{'' if leg is None else f' {leg}'}: sent", flush=True)
            elif words[0] == "mode" and len(words) == 2:
                s.set_mode(words[1])
                print(f"mode {words[1]}", flush=True)
            elif words[0] == "wait" and len(words) == 2:
                print("reached" if s.wait(words[1]) else f"not within 20 s: {s.status().state}", flush=True)
            else:
                print("?", flush=True)
        except (ValueError, RuntimeError, OSError) as e:
            print(f"refused: {e}", flush=True)
        time.sleep(0)


class Terminated(Exception):
    """SIGTERM or SIGHUP, raised in the main thread so the console's `finally` runs `close()` (which stops the drives)."""


def terminating():
    """Signal handlers for SIGTERM and SIGHUP that raise Terminated once (a second signal during the close is ignored);
    {signal: the old handler} to restore. Only in the main thread."""
    if threading.current_thread() is not threading.main_thread():
        return {}
    fired = []

    def handler(signum, _frame):
        if not fired:
            fired.append(signum)
            raise Terminated(signal.Signals(signum).name)
    return {sig: signal.signal(sig, handler) for sig in (signal.SIGTERM, signal.SIGHUP)}
