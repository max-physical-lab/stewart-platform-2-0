"""Who stopped the machine (#777): the one record of the stop that did it, kept where every POWER is written (host/rtclient/machine.py `power`), so a page's Stop, the host's own and a lost link's all pass it. A caller that knows who is behind a stop says so around its write
(`author`: host/served/stopadmission.py run_stop); any other host-written stop is the host's own. A stop sp2-daemon decides and writes itself
(a trip, a recovery whose evidence expired, a lost link: its `stop_outcome`) is recorded by `daemon_stop` at the same place, with the
daemon's cause: the first stop since the machine was last driven is the one that stopped it, whichever side wrote it (#1665)."""

from __future__ import annotations

import contextlib
import contextvars
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

BY = "_by"  # the key a page's Stop message carries its sender in (host/served/realcmd.py admit sets it, over whatever the page sent)
HOST = (
    "host",
    "the host itself (a guard, a calibration, a link that was lost or closed, or a fault's handling)",
)  # (cause, words)
_AUTHOR: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar("stop_author", default=None)
_CONFIRM: contextvars.ContextVar[Confirmation | None] = contextvars.ContextVar("stop_confirm", default=None)
CONFIRM_TIMEOUT_S = 2.0  # the daemon RPC's existing bound, including a public Stop's host Hold


class Confirmation:
    """A Stop sent now, whose board answer is awaited after the host has installed its Hold."""

    def __init__(self) -> None:
        self.finish: Callable[[], None] | None = None
        self.cancel: Callable[[], None] | None = None
        self.deadline = time.monotonic() + CONFIRM_TIMEOUT_S

    def wait(self) -> None:
        if self.finish is not None:
            self.finish()

    def remaining(self) -> float:
        return max(0.0, self.deadline - time.monotonic())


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


@contextlib.contextmanager
def confirmed() -> Iterator[Confirmation]:
    """The public Stop must report the board's own answer; internal emergency callers keep their non-waiting contract."""
    request = Confirmation()
    token = _CONFIRM.set(request)
    try:
        yield request
    finally:
        if request.cancel is not None:
            request.cancel()
        _CONFIRM.reset(token)


def confirmation_requested() -> bool:
    return _CONFIRM.get() is not None


def defer_confirmation(finish: Callable[[], None], cancel: Callable[[], None], deadline: float | None = None) -> None:
    request = _CONFIRM.get()
    if request is None or request.finish is not None:
        raise RuntimeError("no unique public Stop confirmation is active")
    request.finish, request.cancel = finish, cancel
    if deadline is not None:
        request.deadline = deadline


def from_client() -> bool:
    """Whether StopQueue is running a Stop admitted from a page or client."""
    return _AUTHOR.get() is not None


def noted(board: dict, machine: Any) -> dict:
    """frame.board with, while `stopped`, who did it and when: `cause` and `why` (the state's table words say what it is)."""
    if board["state"] != "stopped" or (link := machine.link) is None:
        return board
    last: Stop | None = link.stopped
    return board if last is None else {**board, "cause": last.cause, "why": last.words()}


def daemon_stop(last: Stop | None, cause: str, text: str, now: float, ok: bool) -> Stop | None:
    """The record after sp2-daemon reports a stop it wrote (`stop_outcome`, host/rtclient/machine.py `_on_stop_outcome`): a stop the board
    took (`ok`) decides who stopped the machine, under the daemon's cause (trip, recovery: its evidence expired, link_loss, client_eof, connect) and its words; a
    refused or failed one stopped nothing. An `operator` stop is the host's own written stop, which `written` already recorded with its
    author, so it adds nothing here. A `recovery_held` one is how the daemon carries out a Hold of the host's over a recovery move: the host stopped
    the machine. First since the last drive wins, as in `written`."""
    if last is not None or not ok or cause == "operator":
        return last
    if cause == "recovery_held":
        return Stop(HOST[0], "the host, which held a recovery move (the event log's `hold` row says why)", now)
    return Stop(cause, f"sp2-daemon ({cause}: {text})" if text else f"sp2-daemon ({cause})", now)


def written(last: Stop | None, action: str, now: float) -> Stop | None:
    """The record after a POWER `action` goes out: the first stop since the machine was last driven (an enable, a clear) is the one that
    stopped it; a second press finds it already stopped."""
    if action in ("enable", "clear"):
        return None
    if action != "stop" or last is not None:
        return last
    return Stop(*(_AUTHOR.get() or HOST), now)
