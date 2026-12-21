"""The fake plate ESP behind the link's AUX side, shared by the IMU-stream share tests: a real
`espaux.Heard` on a link whose stream flows while link time passes, so `espaux.streaming`, the gate
and the listener are the production ones."""

from __future__ import annotations

import threading
from collections import deque
from types import SimpleNamespace
from typing import cast

from host.link import wire
from host.machine import espaux
from host.machine.machine import AuxLink

CFG = "ok imu accel=4g gyro=500dps dlpf=3"  # (what the ESP answers `imu cfg 1 1 3` with: IM.RANGE)


class _Meter:
    """The latency meter Heard files stamps in: none of it matters to the readers."""

    def reset(self, *a) -> None: ...

    def local(self, *a) -> float:
        return float("nan")

    def heard(self, *a, **k) -> float:
        return float("nan")


class Esp:
    """The link's AUX side (the AuxLink the daemon's machine exposes) with the real Heard on it, and the ESP behind it: its plate IMU stream flows at `rate` Hz while link time passes (the clock's
    `wall`, which `espaux.listen` waits on), `esp` answers a command as the ESP does and `sent` keeps what was sent."""

    def __init__(self, counts, *, stream: bool = True, rate: int = 200, cfg: str | None = CFG):
        self.cond = threading.Condition()
        self.aux_rx: deque = deque(maxlen=16384)
        self.t, self._next, self._seq = 100.0, 100.0, 0
        self.counts, self.rate, self.stream = counts, rate, stream
        self.query_supported = True
        self.dies_at: float | None = None  # link s the stream ends at (a recording's `imu 0`)
        self.sent: list[str] = []
        self.clock = SimpleNamespace(now=lambda: self.t, wall=self._pass)
        self.on_aux = espaux.Heard(_Meter())
        if cfg is not None:
            self.say(cfg)

    def stats_snapshot(self) -> dict:
        return {}

    def say(self, text: str) -> None:
        """A line from the ESP, filed as the link's reader does (host/rtclient/machine.py on_aux): into the buffer under the lock, then Heard."""
        self._seq = (self._seq + 1) & 0xFFFF
        m = wire.AuxLine(self._seq, text)
        with self.cond:
            self.aux_rx.append((self.t, m))
            self.cond.notify_all()
        self.on_aux(self.t, m, 0)

    def _pass(self, s: float) -> float:
        """`s` of link time pass, the stream's lines in them; nothing really waits."""
        end = self.t + s
        while self.stream and self._next <= end and (self.dies_at is None or self._next < self.dies_at):
            self.t = self._next
            x, y, z = self.counts
            self.say(f"imu {x} {y} {z} 0 0 0 0 {int((self.t % 100.0) * 1e5):07d}")
            self._next += 1.0 / self.rate
        self.t = end
        if not self.stream:
            self._next = end
        return 0.0

    def run_for(self, s: float) -> None:
        """The stream has been running for `s` (a recording's, already on)."""
        self._pass(s)

    def resume(self, s: float) -> None:
        """A stalled stream (`stream` false, nothing sent) comes back and runs for `s`."""
        self.stream, self._next = True, self.t
        self._pass(s)

    def esp(self, text: str, wait: float = 0.5) -> dict:
        """the machine's esp(): `text` to the ESP, its lines for up to `wait`."""
        self.sent.append(text)
        t0, w = self.t, text.split()
        if w[:2] == ["imu", "cfg"]:
            self.say(CFG)
        elif w[:2] == ["imu", "rate"] and len(w) == 3:
            self.say(
                f"ok imu rate={self.rate if self.stream else 0} query={w[2]}" if self.query_supported else "? imu rate"
            )
        elif w[0] == "imu" and len(w) == 2 and w[1].isdigit():
            self.stream, self._next = int(w[1]) > 0, self.t
            self.rate = int(w[1]) or self.rate
            self.say(f"ok imu rate={w[1]}")
        return {"lines": espaux.listen(cast(AuxLink, self), t0, wait), "lost": 0}


def sends_to(monkeypatch, esp, refuse: str | None = None) -> None:
    """recimu's sends (espaux.send) go to `esp` as the machine's esp() do; `refuse`: a line the G474 has no room for."""

    def send(link, text, wait):
        if text == refuse:
            raise espaux.Full("esp: transmit buffer is full")
        return esp.esp(text, wait)

    monkeypatch.setattr(espaux, "send", send)
