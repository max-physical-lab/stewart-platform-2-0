"""The camera's ball position as REAL's is (2026-12-25, #2019): very quiet, but in some frames beside the ball and back in the next one or two."""
import math
import numpy as np

QUIET, SIZE, SPREAD, STAY = 0.020, 0.65, 0.17, 0.20  # mm per axis between hops; a hop's size and its sd, mm; the chance that the next frame is still there


class Hops:
    def __init__(self, seed, near=0.050, far=0.22, scale=1.0):
        """`near`, `far`: a frame's chance to begin a hop within 45 mm of the plate's centre and at 80 mm; `scale` 0: no hops."""
        self.rng, self.now, self.near, self.far, self.scale = np.random.default_rng([seed, 31]), None, near, far, scale

    def __call__(self, xy):
        """What the camera says of a ball at `xy` (mm)."""
        r = math.hypot(xy[0], xy[1])
        p = self.scale * float(np.interp(r, (45.0, 80.0), (self.near, self.far)))
        if self.now is not None and self.rng.random() >= STAY:
            self.now = None
        elif self.now is None and self.rng.random() < p:
            b = self.rng.uniform(0, 2 * math.pi)
            self.now = max(self.rng.normal(SIZE, SPREAD), 0.0) * np.array([math.cos(b), math.sin(b)])
        return np.asarray(xy, float) + self.rng.normal(0, QUIET, 2) + (0.0 if self.now is None else self.now)


if __name__ == "__main__":  # the same measures as of the recordings
    for r, real in ((20, "5 to 6"), (52, "9"), (67, "16"), (82, "21")):
        h = Hops(1)
        x = np.array([h((r, 0.0)) for _ in range(20000)])
        u = np.arange(-3, 4.0)
        k = u != 0
        W = np.lib.stride_tricks.sliding_window_view(x, 7, axis=0)  # n, 2, 7
        off = np.hypot(*(W[:, :, 3] - W[:, :, k].mean(2)).T)
        d = np.hypot(*((x[3:] - 3 * x[2:-1] + 3 * x[1:-2] - x[:-3]) / math.sqrt(20)).T)
        print(f"r {r}: off the line by > 0.35 mm {100 * (off > 0.35).mean():.1f} % (REAL {real}); third differences: rms {math.sqrt((d**2).mean() / 2):.3f} median {np.median(d):.3f}, over 0.1 0.2 0.3 0.5 mm", [round(100 * float((d > q).mean()), 1) for q in (0.1, 0.2, 0.3, 0.5)])
    print("REAL, all places: rms 0.13 median 0.03, over [27.7, 17.3, 12.0, 4.1]")
