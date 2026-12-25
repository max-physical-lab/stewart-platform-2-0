"""A stand-in on the wire between the emulated G474 (the C firmware on a pty) and the host's daemon: it reads what the board sends as a
PC would, notes every frame with its time (the truth at the board's end of the cable), and hands the frames on late, twice, in another
order, or not at all, as a case's rule says. Linux only: a closed port is seen as POLLHUP on the pty's master.

While the host has the port closed, frames are kept as the G474's USB queue keeps them (firmware/g474/src/usb_cdc.c): the first frame in
flight, then at most one waiting STATUS within 512 bytes, everything else in order until 2047 bytes are full. They come first at the next open."""

from __future__ import annotations

import heapq
import os
import select
import threading
import time
import tty

from host.link import wire

RING, CHUNK = 2047, 512


class StandIn:
    def __init__(self, board_device: str) -> None:
        self.bfd = os.open(board_device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        self.m, s = os.openpty()
        tty.setraw(s)
        self.device = os.ttyname(s)
        os.close(s)
        os.set_blocking(self.m, False)
        self.up: list[tuple[float, object]] = []  # every frame the board sent: (s, message)
        self.down: list[tuple[float, object, bool]] = []  # every frame the host sent: (s, message, passed on to the board)
        self.opens: list[float] = []
        self.first: list[object] = []  # the frames handed over first at the last open
        self.up_rule = None  # (message, raw, s) -> [(delay s, raw), ...]; None: pass
        self.down_rule = None
        self.after_down = None  # (message, s): called once the frame is on its way to the board
        self.old_first: list[bytes] | None = None  # at the next open: these in place of the kept ones
        self.keeps = True  # False: nothing is kept over a closed port
        self.frozen = False  # the board's bytes stop on their way (every one kept, in order)
        self.blocked = False  # the PC takes nothing: the board's queue keeps what it can (until the next open, or set back)
        self.state = self.supply = self.cfg = self.q = self.now = None
        self.raw_status = None
        self.is_open = False
        self.at: list[tuple[float, object]] = []  # (s, action) run by this thread
        self._heap: list = []
        self._n = 0
        self._out = bytearray()
        self._jam: list[bytes] = []
        self._ring: list[tuple[bytes, bool]] = []
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, name="stand-in", daemon=True)
        self._t.start()

    def close(self) -> None:
        self._stop.set()
        self._t.join(2.0)
        os.close(self.bfd), os.close(self.m)

    def later(self, s: float, fn) -> None:
        self.at.append((time.monotonic() + s, fn))

    def thaw(self) -> None:
        self.frozen = False

    # -- the board's bytes ----------------------------------------------------
    def _keep(self, raw: bytes, status: bool) -> None:
        used = sum(len(r) for r, _ in self._ring[1:])  # (the first is in flight: its bytes have left the ring)
        if not self._ring:
            self._ring.append((raw, status))
        elif status:
            if used + len(raw) <= CHUNK and not any(s for _, s in self._ring[1:]):
                self._ring.append((raw, True))
        elif used + len(raw) <= RING:
            self._ring.append((raw, False))

    def _hand(self, raw: bytes) -> None:
        if self.frozen:
            self._jam.append(raw)
            return
        self._out += raw

    def _from_board(self, buf: bytearray, t: float) -> None:
        while (i := buf.find(0)) >= 0:
            raw = bytes(buf[: i + 1])
            del buf[: i + 1]
            try:
                msg = wire.decode(raw[:-1]) if len(raw) > 1 else None
            except wire.WireError:
                msg = None
            if msg is not None:
                self.up.append((t, msg))
                if isinstance(msg, wire.StatusMsg):
                    s = msg.status
                    self.state, self.cfg, self.q, self.now, self.raw_status = s.state, msg.cfg, s.q, s.now, raw
                elif isinstance(msg, wire.MpwrState):
                    self.supply = "on" if msg.on else "off"
                elif isinstance(msg, wire.HealthMsg) and msg.mpwr is not None:
                    self.supply = "on" if msg.mpwr.on else "off"
            for delay, b in [(0.0, raw)] if self.up_rule is None or msg is None else self.up_rule(msg, raw, t):
                self._push(t + delay, 1, b, msg)

    def _push(self, t: float, way: int, raw: bytes, msg) -> None:
        self._n += 1
        heapq.heappush(self._heap, (t, self._n, way, raw, msg))

    def _from_host(self, buf: bytearray, t: float) -> None:
        while (i := buf.find(0)) >= 0:
            raw = bytes(buf[: i + 1])
            del buf[: i + 1]
            if len(raw) == 1:  # (the resync zero before a Stop)
                self._push(t, 0, raw, None)
                continue
            try:
                msg = wire.decode(raw[:-1])
            except wire.WireError:
                msg = None
            go = [(0.0, raw)] if self.down_rule is None or msg is None else self.down_rule(msg, raw, t)
            if msg is not None:
                self.down.append((t, msg, bool(go)))
            for delay, b in go:
                self._push(t + delay, 0, b, msg)

    def _run(self) -> None:
        board, host = bytearray(), bytearray()
        pb, pm = select.poll(), select.poll()
        pb.register(self.bfd, select.POLLIN)
        pm.register(self.m, select.POLLIN)
        while not self._stop.is_set():
            pb.poll(1)
            t = time.monotonic()
            try:
                board += os.read(self.bfd, 65536)
            except (BlockingIOError, OSError):
                pass
            ev = pm.poll(0)
            hup = bool(ev and ev[0][1] & select.POLLHUP)
            if self.is_open and hup:
                self.is_open = False
                self._out.clear(), host.clear()
            elif not self.is_open and not hup:
                self.is_open = True
                self.opens.append(t)
                old = self.old_first if self.old_first is not None else [r for r, _ in self._ring] if self.keeps else []
                self.old_first, self._ring, self.blocked = None, [], False
                self.first = [wire.decode(r[:-1]) for r in old]
                for r in old:
                    self._hand(r)
            if self.is_open:
                try:
                    host += os.read(self.m, 65536)
                except (BlockingIOError, OSError):
                    pass
            if (i := host.find(b"LOG!\n")) >= 0:  # (the console word is no frame)
                head = bytearray(host[:i])
                self._from_host(head, t)
                self._push(t, 0, b"LOG!\n", None)
                self.down.append((t, "LOG!", True))
                del host[: i + 5]
            self._from_board(board, t)
            self._from_host(host, t)
            for x in [a for a in self.at if a[0] <= t]:
                self.at.remove(x)
                x[1]()
            if self._ring and self.is_open and not self.blocked:  # (the PC reads again on the same open port)
                for r, _ in self._ring:
                    self._hand(r)
                self._ring = []
            if self._jam and not self.frozen:
                jam, self._jam = self._jam, []
                for r in jam:
                    if self.is_open:
                        self._out += r
            while self._heap and self._heap[0][0] <= t:
                _, _, way, raw, msg = heapq.heappop(self._heap)
                if way:
                    if self.is_open and not self.blocked:
                        self._hand(raw)
                    else:
                        self._keep(raw, isinstance(msg, wire.StatusMsg))
                    continue
                at = 0
                while at < len(raw):
                    try:
                        at += os.write(self.bfd, raw[at:])
                    except BlockingIOError:
                        time.sleep(0.0002)
                if self.after_down is not None and msg is not None:
                    self.after_down(msg, t)
            if self.is_open and self._out:
                try:
                    del self._out[: os.write(self.m, self._out[:4096])]
                except (BlockingIOError, OSError):
                    pass
