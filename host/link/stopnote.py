"""Who stopped the machine (#777): the one record of the stop that did it, kept where every POWER is written (host/link/linkcore.py
`write`), so a page's Stop, the host's own and a lost link's all pass it. A caller that knows who is behind a stop says so around its write
(`author`: host/served/stopadmission.py run_stop); any other stop is the host's own."""

from __future__ import annotations

import contextlib
import contextvars
from collections.abc import Iterator
from dataclasses import dataclass

BY = "_by"  # the key a page's Stop message carries its sender in (host/served/realcmd.py admit sets it, over whatever the page sent)
HOST = "the host itself (a guard, a calibration, a link that was lost or closed, or a fault's handling)"
_AUTHOR: contextvars.ContextVar[str | None] = contextvars.ContextVar("stop_author", default=None)


@dataclass(frozen=True)
class Stop:
    by: str
    at: float  # link s (the frames' t)

    def words(self) -> str:
        return f"stopped by {self.by} at t={self.at:.1f} s"


def client(role: str, who: object) -> str:
    """A page's Stop, from its role (host/session/leasing.py: gui, agent) and its label: what the Stop says, else what its claim gave."""
    who = str(who)[:40] if who else None  # (shown, never trusted: host/session/leasing.py WHO_MAX)
    name = "the playground" if role == "gui" else "an agent"
    return f"{name} {who!r} (power stop)" if who else f"{name} (power stop)"


@contextlib.contextmanager
def author(words: str | None) -> Iterator[None]:
    token = _AUTHOR.set(words)
    try:
        yield
    finally:
        _AUTHOR.reset(token)


def noted(board: dict, machine: object) -> dict:
    """frame.board with, while `stopped`, who did it and when as its `why` (the state's table words say what it is)."""
    last = getattr(getattr(machine, "link", None), "stopped", None)  # (no link: no session, no record)
    return {**board, "why": last.words()} if board["state"] == "stopped" and last is not None else board


def written(last: Stop | None, action: str, now: float) -> Stop | None:
    """The record after a POWER `action` goes out: the first stop since the machine was last driven (an enable, a clear) is the one that
    stopped it; a second press finds it already stopped."""
    if action in ("enable", "clear"):
        return None
    if action != "stop" or last is not None:
        return last
    return Stop(_AUTHOR.get() or HOST, now)
