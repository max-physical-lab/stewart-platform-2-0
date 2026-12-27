"""When a camera's frames would have reached the host if the wire were even.

A camera exposes by its own crystal, one frame every 1 / fps. The host sees only when each has come in, and USB brings them in transfers: a frame that is
ready waits for the end of the one under way (WIRE_S on macOS: 64 packets of 125 us). So arrivals 8.33 ms apart are read as 23 of 8.0 ms and one of 16.3,
five times a second: a ball that rolls evenly is seen to run ahead of its time by up to 8 ms and to be thrown back, and the law tilts the plate for it (REAL,
12-26: a line at 5 Hz and its multiples in the tilt asked for, a third of all the tilt that did no work).

The period is known, so only the phase is to be found: the mean lateness of the last second's frames against an even count, over which the wire's rounding
is the same for every one of them. The mean is kept, so a delay measured on plain arrivals stays right."""

from __future__ import annotations

from collections import deque

WIRE_S = 0.008  # s: one USB transfer of the ball's stream on macOS (#1999: read in the driver's own log)
PAUSE_S = 0.1  # s without a frame: another stream, or one read only now and then (camd at idle), counted anew
LOST = 0.8  # periods off the mean: the wire makes a frame late or early by half a transfer (0.48 at 120 a second), and the machine takes up to 2.7 ms more
# to hand it over. (At 0.6 the frames after each long wait of the wire were taken for a loss 2.5 times a second: REAL, 12-27, #2149)
FAR = 1.5  # periods off the mean: told as if that many were lost, though not yet counted so
SURE = 3  # frames off in a row, and staying so, are a loss. A machine that stood still hands over all it kept at once: each is a period less late than the last


class Beat:
    def __init__(self, fps: float) -> None:
        self.period = 1.0 / fps
        self.late: deque[float] = deque(
            maxlen=max(round(fps), 1)
        )  # s: each frame's arrival less its place in the count
        self.first = self.last = self.out = 0.0
        self.n = 0
        self.off: list[float] = []  # periods off the mean, of the last frames in a row that were too far off it

    def __call__(self, t: float) -> float:
        """The even arrival of the frame that came in at `t` s (in order), never before that of the frame before it. A frame lost on the way moves all that
        follow and is counted in at the third of them; one or two that are late move nothing."""
        if not self.late or t - self.last > PAUSE_S:
            self.late.clear()
            self.late.append(0.0)
            self.first = self.last = self.out = t
            self.n, self.off = 0, []
            return t
        self.last, self.n = t, self.n + 1
        mean = sum(self.late) / len(self.late)
        x = t - self.first - self.n * self.period
        off = (x - mean) / self.period
        known = 4 * len(self.late) >= (self.late.maxlen or 0)  # (sooner the mean itself is not known so well)
        if abs(off) > (LOST if known else FAR):
            self.off.append(off)
        else:
            self.off.clear()
            self.late.append(x)
            mean = sum(self.late) / len(self.late)
        ahead = round(off) if abs(off) > FAR else 0
        last = self.off[-SURE:]
        if len(last) == SURE and abs(last[0] - last[-1]) < 1:
            self.n, ahead = self.n + round(min(last, key=abs)), 0
            self.off.clear()
        self.out = max(self.out, self.first + (self.n + ahead) * self.period + mean)
        return self.out
