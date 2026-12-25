"""The emulated board as a machine of its own: it outlives the hub, as the real G474 does, and writes down what it is told.

`board.py relay SOCK LOG FLAGS…` stands in the emulator child's place (host.py puts it there): it starts the board when none is up, tells
it this hub's clock file, and carries the hub's stdin/stdout lines to it. It ends with its hub; the board does not.
`board.py board SOCK LOG FLAGS…` is host.emu.emulator itself (same C firmware, same plant) with its stdin/stdout on SOCK and every frame
that reaches the firmware (AppC.rx) read a second time here: LOG gets one line for each TARGET that differs from the last line's by more
than STEP rad on any leg, one for every other frame (power, motion, config…) and its reply, and ten times a second where the plant's cranks are and what the firmware says of its state,
the legs with an angle (qok) and the drives that answer (back).
Nothing of the host's own counting is used.
Run from the checkout under test (its folder first on the path)."""

import json
import os
import socket
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.getcwd())
STEP = 1e-5  # rad


def relay(sock: str, log: str, flags: list[str]) -> int:
    def dial():
        c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            c.connect(sock)
            return c
        except OSError:
            c.close()
            return None

    c = dial()
    if c is None:
        with open(f"{log}.err", "a") as err:
            subprocess.Popen(
                [sys.executable, os.path.abspath(__file__), "board", sock, log, *flags],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err, start_new_session=True,
            )
        end = time.monotonic() + 240
        while (c := dial()) is None:
            if time.monotonic() > end:
                return 3
            time.sleep(0.1)
    c.sendall(f"__clock {flags[flags.index('--clock') + 1]}\n".encode())

    def down() -> None:
        while data := os.read(0, 65536):
            c.sendall(data)
        os._exit(0)  # the hub is gone

    threading.Thread(target=down, daemon=True).start()
    while data := c.recv(65536):
        os.write(1, data)
    return 0


class Lines:
    """The board's stdin (lines from whichever hub is connected, no end when one leaves) and stdout (to that hub, or dropped)."""

    def __init__(self, sock: str) -> None:
        import queue

        self.q, self.conn, self.next, self.head, self.part = queue.SimpleQueue(), None, None, [], ""
        if os.path.exists(sock):
            os.unlink(sock)
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(sock)
        self.srv.listen(4)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            c, _ = self.srv.accept()
            threading.Thread(target=self._read, args=(c,), daemon=True).start()

    def _read(self, c) -> None:
        try:
            for line in c.makefile("r"):
                if line.startswith("__clock "):  # (a hub, not a hand that sends one line)
                    self.next = c  # (its lines begin at its clock, in the serving thread: board `applied`)
                self.q.put(line)
        except OSError:
            pass

    def __iter__(self):
        while True:
            yield self.q.get()

    def write(self, s: str) -> int:
        *lines, self.part = (self.part + s).split("\n")  # (print writes a line and its end apart)
        for line in (x + "\n" for x in lines):
            if line.startswith(("EMU_DEVICE=", "EMU_CALIB=")):
                self.head.append(line)  # (said to each hub after its clock is taken)
            else:
                self.say(line)
        return len(s)

    def say(self, line: str) -> None:
        try:
            if self.conn is not None:
                self.conn.sendall(line.encode())
        except OSError:
            self.conn = None

    def flush(self) -> None:
        pass


def board(sock: str, log: str, flags: list[str]) -> None:
    import host.emu.applib as A
    import host.emu.emulator as E
    from host.base.clock import Clock
    from host.link import wire

    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    dec, last = wire.Decoder(), [None]

    def row(**kw) -> None:
        os.write(fd, (json.dumps(kw) + "\n").encode())

    rx = A.AppC.rx

    def heard(self, now, data):
        rx(self, now, data)
        for m in dec.feed(data):
            if isinstance(m, wire.Target):
                q = [float(x) for x in m.q]
                if last[0] is None or max(abs(a - b) for a, b in zip(q, last[0])) > STEP:
                    last[0] = q
                    row(k="target", t=round(float(now), 5), w=round(time.time(), 3), q=q)
            else:
                row(k=type(m).__name__, t=round(float(now), 5), w=round(time.time(), 3), what=str(m)[:160])

    A.AppC.rx = heard
    up, back = A.AppC.up_bytes, wire.Decoder()

    def answered(self):
        out = up(self)
        for f in out.split(b"\0"):
            if len(f) > 1 and f[0] > 1 and f[1] == wire.T_REPLY:  # (COBS: the kind is the byte after the first count)
                for m in back.feed(f + b"\0"):
                    row(k="Reply", w=round(time.time(), 3), seq=m.seq, ok=m.ok, text=m.text)
        return out

    A.AppC.up_bytes = answered
    lines = Lines(sock)
    apply = E.Emulator._apply

    def applied(self, line):
        if line.startswith("__clock "):
            self.clock = Clock(path=line.split()[1])
            self.base, self.c0 = self.board.world.p.t, self.clock.linear()
            self.publish()
            row(k="hub", t=round(float(self.board.world.p.t), 5), w=round(time.time(), 3))
            lines.conn = lines.next
            for h in lines.head:
                lines.say(h)
        else:
            apply(self, line)

    E.Emulator._apply = applied
    publish, told = E.Emulator.publish, [-1.0]

    def published(self):
        publish(self)
        if (t := float(self.board.world.p.t)) - told[0] >= 0.1:  # where the cranks are, ten times a second
            told[0] = t
            st = self.board.world.fw.status(t)
            row(k="at", t=round(t, 3), w=round(time.time(), 3), q=[round(float(x), 5) for x in self.board.world.p.cranks()],
                state=wire.STATES[st["state"]], qok=st["qok"], back=st["back"])  # fmt: skip

    E.Emulator.publish = published
    sys.stdin, sys.stdout = lines, lines
    E.main(flags)


if __name__ == "__main__":
    mode, sock, log, *flags = sys.argv[1:]
    sys.exit(relay(sock, log, flags) if mode == "relay" else board(sock, log, flags))
