"""The real machine's console read (fw.log, 13 §A4): LOG! with the link's reader held and the drives off (RealMachine.diag). A mixin:
the machine's own pipe, pump lock and write lock are its; this module is the read and its refusals. Split out of host/served/realmachine.py (the
300-line rule)."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from .served import realdiag
from .link.linkcore import LOCK_WAIT, REPLY_TIMEOUT
from .link.linkio import Clock, LinkClosed, LinkError, Transport

if TYPE_CHECKING:
    from .machine import Status


class DiagRefused(ValueError):
    """`diag` refused: `code` names why (streaming: a drive may be on; no_link: no live pipe; busy: the reader or the writer did not let go)."""

    def __init__(self, code: str, why: str):
        super().__init__(f"fw log refused ({code}): {why}")
        self.code = code


class ConsoleRead:
    """The console read, a mixin of RealMachine (it uses the machine's link: pipe, pump_lock, wlock, clock, lost, status). The attributes are
    declared for the type checker only: the machine (LinkCore, Supervisor) sets them, and the mixin comes first in the MRO, so no method is here."""

    if TYPE_CHECKING:
        tp: Transport | None
        lost: str | None
        clock: Clock
        pump_lock: threading.Lock
        wlock: threading.Lock
        rx: float

        def status(self) -> Status: ...

    def diag(self, wait: float = 1.0) -> dict:
        """LOG! -> {text, complete, wait}: the console's text (host/served/realdiag.py), read with the reader held. Refused (DiagRefused, with a
        `code`) while a drive may be on (streaming: nothing is read) or without a live pipe. The reader is held for this read only and is let
        go in a finally; the freshness it had is restored (this host's own silence is not the G474's). The binary frames are not touched:
        they go on being decoded by the reader once it resumes; the ones that come during the read are not decoded."""
        if not 0 < wait <= 5:
            raise ValueError(f"fw log: wait {wait!r} s: 0 < wait <= 5")
        try:
            st = self.status()
        except LinkError as e:
            raise DiagRefused("no_link", str(e)) from e
        if st.state == "on" or "on" in st.drives:
            raise DiagRefused("streaming", f"the drives are {st.state} {list(st.drives)}: Release first (the console is read with the drives off)")
        if self.tp is None or self.lost is not None:
            raise DiagRefused("no_link", str(self.lost or "not connected"))
        if not self.pump_lock.acquire(timeout=REPLY_TIMEOUT):
            raise DiagRefused("busy", "the reader did not let the pipe go")
        raw = bytearray()
        try:
            if not self.wlock.acquire(timeout=LOCK_WAIT):
                raise DiagRefused("busy", "the pipe's write lock is held")
            try:
                self.tp.write(realdiag.LOG_WORD)
            finally:
                self.wlock.release()
            end = self.clock.now() + wait
            while self.clock.now() < end and not realdiag.done(bytes(raw)):
                raw += self.tp.read(self.clock.wall(0.05))
        except LinkClosed as e:
            raise DiagRefused("no_link", str(e)) from e
        finally:
            self.rx = self.clock.now()  # (the silence was this read's: the reader resumes with a fresh stamp)
            self.pump_lock.release()
        text = realdiag.text_of(bytes(raw))
        return {"text": text, "complete": realdiag.END.decode() in text, "wait": wait}
