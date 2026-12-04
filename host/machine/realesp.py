"""The ESP32-C3 behind the G474 (firmware/g474/core/fw_aux.h): one line to it and the lines it answers (RealMachine.esp, the `esp` verb).

The G474 is a tunnel here: it sends our line on (AUX, answered by a REPLY once queued) and passes up every line the ESP sends that is
not its heartbeat (AUXLINE), unread. What the lines mean is the ESP's (firmware/esp32c3-link/src/main.cpp lists its commands). So an
answer is "the lines that came after ours": `wait` bounds how long we listen, and the listening ends QUIET s after the last line once one
has come (a command answers with one line at once; a stream keeps coming until `wait`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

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
    lines = _listen(link, t0, wait)
    return {"sent": text, "lines": lines, "lost": link.stats.get("aux_lost", 0) - lost0}


def _listen(link: LinkCore, t0: float, wait: float) -> list[dict]:
    """The ESP's lines that came at or after link time `t0` (our write), until `wait` s after it or QUIET s after the last line."""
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
                return [{"t": round(t - t0, 4), "seq": m.seq, "text": m.text} for t, m in got]
            link.cond.wait(link.clock.wall(min(stop - now, 0.05)))


def recent(link: LinkCore, n: int) -> list[dict]:
    """The last `n` lines the ESP sent (any time), oldest first: {age, seq, text}, `age` s before now."""
    now = link.clock.now()
    with link.cond:
        tail = list(link.aux_rx)[-n:] if n > 0 else []
    return [{"age": round(now - t, 3), "seq": m.seq, "text": m.text} for t, m in tail]
