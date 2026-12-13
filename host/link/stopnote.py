"""Who stopped the machine (#777): the one record of the stop that did it, kept where every POWER is written (host/link/linkcore.py
`write`), so a page's Stop, the host's own and a lost link's all pass it. A caller that knows who is behind a stop says so around its write
(`author`: host/served/stopadmission.py run_stop); any other stop is the host's own."""

from __future__ import annotations

import contextlib
import contextvars
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

BY = "_by"  # the key a page's Stop message carries its sender in (host/served/realcmd.py admit sets it, over whatever the page sent)
HOST = ("host", "the host itself (a guard, a calibration, a link that was lost or closed, or a fault's handling)")  # (cause, words)
_AUTHOR: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar("stop_author", default=None)


@dataclass(frozen=True)
class Stop:
    cause: str  # who, as a word: agent, playground, host (status.stopped.cause)
    by: str
    at: float  # link s (the frames' t)

    def words(self) -> str:
        return f"stopped by {self.by} at t={self.at:.1f} s"


def client(role: str, who: object) -> tuple[str, str]:
    """A page's Stop, from its role (host/session/leasing.py: gui, agent) and its label: what the Stop says, else what its claim gave."""
    who = str(who)[:40] if who else None  # (shown, never trusted: host/session/leasing.py WHO_MAX)
    cause, name = ("playground", "the playground") if role == "gui" else ("agent", "an agent")
    return cause, f"{name} {who!r} (power stop)" if who else f"{name} (power stop)"


@contextlib.contextmanager
def author(who: tuple[str, str] | None) -> Iterator[None]:
    token = _AUTHOR.set(who)
    try:
        yield
    finally:
        _AUTHOR.reset(token)


def noted(board: dict, machine: Any) -> dict:
    """frame.board with, while `stopped`, who did it and when: `cause` and `why` (the state's table words say what it is)."""
    if board["state"] != "stopped":  # (stopped is a G474's state: an absent machine, which has no link, never reads it)
        return board
    last: Stop | None = machine.link.stopped
    return board if last is None else {**board, "cause": last.cause, "why": last.words()}


def written(last: Stop | None, action: str, now: float) -> Stop | None:
    """The record after a POWER `action` goes out: the first stop since the machine was last driven (an enable, a clear) is the one that
    stopped it; a second press finds it already stopped."""
    if action in ("enable", "clear"):
        return None
    if action != "stop" or last is not None:
        return last
    return Stop(*(_AUTHOR.get() or HOST), now)
