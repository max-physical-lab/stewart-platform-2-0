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
LOST = 0.6  # periods off the mean: more than the wire can make a frame late or early (half a transfer: 0.48 at 120 a second)
FAR = 1.5  # periods off the mean that need no second frame to be believed


class Beat:
    def __init__(self, fps: float) -> None:
        self.period = 1.0 / fps
        self.late: deque[float] = deque(
            maxlen=max(round(fps), 1)
        )  # s: each frame's arrival less its place in the count
        self.first = self.last = self.out = 0.0
        self.n, self.doubt = 0, False

    def __call__(self, t: float) -> float:
        """The even arrival of the frame that came in at `t` s (in order), never before that of the frame before it. A frame lost on the way moves all that
        follow and is counted in at the second of them; one that alone is late moves nothing."""
        if not self.late or t - self.last > PAUSE_S:
            self.late.clear()
            self.late.append(0.0)
            self.first = self.last = self.out = t
            self.n, self.doubt = 0, False
            return t
        self.last, self.n = t, self.n + 1
        mean = sum(self.late) / len(self.late)
        x = t - self.first - self.n * self.period
        off = (x - mean) / self.period
        far = abs(off) > FAR
        doubt = abs(off) > LOST and 4 * len(self.late) >= (
            self.late.maxlen or 0
        )  # (sooner the mean itself is not known so well)
        if far or (doubt and self.doubt):
            self.n += round(off)
            x -= round(off) * self.period
            doubt = False
        if not doubt:
            self.late.append(x)
            mean = sum(self.late) / len(self.late)
        self.doubt = doubt
        self.out = max(self.out, self.first + self.n * self.period + mean)
        return self.out
