"""The ESP32-C3 behind the G474 (firmware/g474/core/fw_aux.h): one line to it and the lines it answers (RealMachine.esp, the `esp` verb).

The G474 is a tunnel here: it sends our line on (AUX, answered by a REPLY once queued) and passes up every line the ESP sends that is
not its heartbeat (AUXLINE), unread. What the lines mean is the ESP's (firmware/esp32c3-link/src/main.cpp lists its commands). So an
answer is "the lines that came after ours": `wait` bounds how long we listen, and the listening ends QUIET s after the last line once one
has come (a command answers with one line at once; a stream keeps coming until `wait`).

The ESP's clock (`Heard`, the link's `on_aux`): its `imu` lines carry their sample's micros() mod 1 s and its `pong` its millis() and
micros() mod 1 s (firmware/esp32c3-link/src/main.cpp); each goes to the session host's LatencyMeter (host/clock/latency.py) as an "esp"
sample, and a ping `send` wrote, answered by a pong, as a ping (the downlink: absolute latencies).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import math

from host.link import wire
from host.link.linkio import LinkBusy, LinkClosed, LinkError

if TYPE_CHECKING:
    from host.link.linkcore import LinkCore

QUIET = 0.05  # s of silence after a line that ends an answer (the ESP's one-line answer is back within ~1 ms at 1 Mbaud)
WAIT_MAX = 5.0  # s an answer may be listened for (the verb's `wait`)


class Full(ValueError):
    """The G474's transmit buffer toward the ESP had no room for the line (a burst ahead of the UART): not sent; try again shortly."""


class NotSent(ValueError):
    """The link did not carry the line (lost, closed, busy): it may or may not have reached the G474."""


FULL = "transmit buffer is full"  # (the G474's refusal: firmware/g474/core/fw_app.c aux_send)


def put(link: LinkCore, text: str) -> None:
    """`text` (a valid line body: wire.aux_body_ok) to the ESP, returned once the G474 has queued it (its REPLY). Full: no room now;
    ValueError: refused (no ESP link here), or a link that did not take it."""
    seq = link._next()
    link._mark_waiting(seq)
    try:
        link.write(wire.AuxCmd(seq, text))
        rep = link._await_reply(seq)
    except (LinkBusy, LinkClosed, LinkError) as e:
        link._unmark_waiting(seq)
        raise NotSent(f"esp: not sent ({e})") from e
    if not rep.ok:
        raise (Full if FULL in rep.text else ValueError)(f"esp: {rep.text}")


def send(link: LinkCore, text: str, wait: float) -> dict:
    """`text` to the ESP, then its lines for up to `wait` s: {sent, lines: [{t, seq, text}], lost}. `t` is s after our write (the lines
    are taken from then: the reader may file the ESP's answer before this thread has woken from the REPLY).
    ValueError: a bad line, a refusal (no ESP link, its buffer full: the G474's words), or a link that did not take it."""
    if not 0 <= wait <= WAIT_MAX:
        raise ValueError(f"esp: wait {wait!r} s: 0 <= wait <= {WAIT_MAX}")
    if not wire.aux_body_ok(text):
        raise ValueError(f"esp: {text!r}: 1-{wire.AUX_TEXT} printable ASCII characters, no $ or *")
    lost0 = link.stats.get("aux_lost", 0)
    t0 = link.clock.now()
    try:
        put(link, text)
    except ValueError as e:
        link.log.add("esp", text=text, ok=False, why=str(e))
        raise
    link.log.add("esp", text=text, ok=True)
    got = _listen(link, t0, wait)
    if text == "ping" and isinstance(hear := link.on_aux, Heard):
        hear.pong(t0, got)
    return {"sent": text, "lines": _rows(got, t0), "lost": link.stats.get("aux_lost", 0) - lost0}


def listen(link: LinkCore, t0: float, wait: float) -> list[dict]:
    """The ESP's lines that came at or after link time `t0` (our write), until `wait` s after it or QUIET s after the last line."""
    return _rows(_listen(link, t0, wait), t0)


def _rows(got: list, t0: float) -> list[dict]:
    return [{"t": round(t - t0, 4), "seq": m.seq, "text": m.text} for t, m in got]


def _listen(link: LinkCore, t0: float, wait: float) -> list:
    """(link time, AuxLine) of `listen`."""
    end = t0 + wait
    with link.cond:
        while True:
            got = []
            for t, m in reversed(link.aux_rx):  # (newest first, only back to t0: the buffer holds AUX_KEEP lines)
                if t < t0:
                    break
                got.append((t, m))
            got.reverse()
            now = link.clock.now()
            stop = end if not got else min(end, got[-1][0] + QUIET)
            if now >= stop:
                return got
            link.cond.wait(link.clock.wall(min(stop - now, 0.05)))


def recent(link: LinkCore, n: int) -> list[dict]:
    """The last `n` lines the ESP sent (any time), oldest first: {age, seq, text}, `age` s before now."""
    now = link.clock.now()
    with link.cond:
        tail = list(link.aux_rx)[-n:] if n > 0 else []
    return [{"age": round(now - t, 3), "seq": m.seq, "text": m.text} for t, m in tail]


class Heard:
    """The ESP's stamped lines into a LatencyMeter, as the link's reader files them (`on_aux`). An `imu` line's stamp is micros() mod 1 s:
    unwrapped to the ESP's seconds near the last stamp, carried by the host time since (its lines come ms apart; a gap of UNWRAP s or
    more is unwrapped by the ESP's clock map instead). A `pong`'s millis() places it whole (its micros() for the fraction)."""

    UNWRAP = 0.4  # s: a host gap under which the stamp is placed from the last one (under half the 1 s wrap, with room for jitter)

    def __init__(self, meter):
        self.meter = meter
        self.last: tuple[float, float] | None = None  # (host s, ESP s) of the last stamped line

    def __call__(self, now: float, m, lost: int) -> None:
        f = m.text.split() or [""]
        if f[0] == "imu" and len(f) == 9:
            esp = self._unwrap(now, _us(f[8]))
            stream = "imu"
        elif f[0] == "pong" and len(f) == 3:
            esp = _whole(f[1], f[2])
            stream = "pong"
        else:
            return
        if math.isnan(esp):
            return
        self.last = (now, esp)
        self.meter.heard(stream, "esp", esp, now, lost=lost)

    def _unwrap(self, now: float, frac: float) -> float:
        if math.isnan(frac):
            return math.nan
        if self.last is not None and now - self.last[0] < self.UNWRAP:
            near = self.last[1] + (now - self.last[0])
        else:
            m = self.meter.model("esp")
            if math.isnan(m.up):
                return frac  # (no map yet: this line begins the ESP's seconds; a pong's whole time moves the least at once)
            near = m.local(now)
        return frac + round(near - frac)

    def pong(self, sent: float, got: list) -> None:
        """A ping written at `sent` and the lines after it: the first pong is its answer (one ping is answered at once)."""
        for t, m in got:
            f = m.text.split() or [""]
            if f[0] == "pong" and len(f) == 3:
                if not math.isnan(esp := _whole(f[1], f[2])):
                    self.meter.ping("esp", sent, esp, t)
                return


def _us(text: str) -> float:
    """micros() mod 1 s as the line prints it (6 digits): s, NaN if not a number below 10⁶."""
    return int(text) * 1e-6 if text.isdigit() and int(text) < 1_000_000 else math.nan


def _whole(ms: str, us: str) -> float:
    """The ESP's s from millis() (whole) and micros() mod 1 s (the fraction), read a few µs apart: the second the millis put it in."""
    frac = _us(us)
    if math.isnan(frac) or not ms.isdigit():
        return math.nan
    return frac + round(int(ms) * 1e-3 - frac)
