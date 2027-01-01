"""The machine's ESP AUX link: lines out through one daemon command, the ESP's lines in as the daemon's `aux_line` events tell them."""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from typing import Any

from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.base.linkvocab import AUX_KEEP, aux_lost
from host.link import wire


class DaemonAuxLink:
    """The AUX link (host/machine/machine.py `AuxLink`) over `sp2-daemon`, so `espaux`, `TiltWatch`, `realsense` and recordings work on `RtMachine`.
    `rpc` sends a daemon command (ValueError: refused), `lost` says why the link is down (None: up), `jitter` the daemon's `jitter_max_ms`."""

    msg = None
    stopped: Any = None
    on_aux: Any = None
    _seq: int | None = None

    def __init__(
        self,
        clock: Clock,
        log: EventLog,
        rpc: Callable[[str, dict[str, Any]], str],
        lost: Callable[[], str | None],
        jitter: Callable[[], float | None],
    ) -> None:
        self.clock, self.log = clock, log
        self._rpc, self._why_lost, self._jitter = rpc, lost, jitter
        self._lost = 0
        self._out = 0
        self.cond, self.aux_rx = threading.Condition(), deque[tuple[float, wire.AuxLine]](maxlen=AUX_KEEP)
        self._rep: dict[int, wire.Reply] = {}

    def _next(self) -> int:
        with self.cond:
            self._out = (self._out + 1) & 0xFFFF
            return self._out

    def _mark_waiting(self, _seq: int) -> None:
        pass

    _unmark_waiting = _mark_waiting

    def write(self, msg: wire.AuxCmd) -> None:
        try:
            self._rpc("aux", {"text": msg.text})
            self._rep[msg.seq] = wire.Reply(msg.seq, True, "")
        except ValueError as e:
            self._rep[msg.seq] = wire.Reply(msg.seq, False, str(e))

    def _await_reply(self, seq: int) -> wire.Reply:
        return self._rep.pop(seq)

    def feed(self, now: float, seq: int, text: str, *, sensor_receipt: float | None = None) -> None:
        m = wire.AuxLine(seq, text)
        with self.cond:
            lost = aux_lost(self._seq, seq)
            self._lost += lost
            self._seq = seq
            self.aux_rx.append((now, m))
            self.cond.notify_all()
        if (hear := self.on_aux) is not None:
            hear(now if sensor_receipt is None else sensor_receipt, m, lost)

    def stats_snapshot(self) -> dict[str, int]:
        return {"aux_lost": self._lost}

    @property
    def lost(self) -> str | None:
        return self._why_lost()

    @property
    def up(self) -> bool:
        return self._why_lost() is None

    def target_gap_ms(self) -> float | None:
        """The daemon's RT tick lateness max over its recent ring, in ms: the host-load signal. Not a gap between TARGET writes; the name is kept for jobdesk's reader. None until the daemon has measured it (its first telemetry)."""
        if (ms := self._jitter()) is None:
            return None
        return float(ms)
