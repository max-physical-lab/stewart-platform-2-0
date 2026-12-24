"""How late the daemon follows a recorded balance, per budget arm and tick spacing, and how near its cranks come to the guard: the two REAL streams of
rtcore/testdata/balance_stream.json, open loop.

    uv run python -m exp1906.stream [ARM,...] [SPACING,...] [FASTER,...]

SPACING: steady (1.25 ms), jitter (0.6–4 ms at random), stall (steady, 25 ms every 0.25 s), swing (0.624 and 25 ms in turn).
FASTER: the stream played k times as fast (its acceleration k² as large). As recorded they ask 700–830 deg/s² of tilt at p95; the balances that lost
their ball on 12-24 asked 850–1500 at p99, so x2 is past what a balance asks.
Per line: how late the pose follows, as the pure delay that fits best in windows of 0.6 s, p50/p95; the most it stands off the stream; the greatest
guard reading; and counts: `cut`, steps the crank check shortened; `failed`, steps that broke it (none may); `exits` from the tube; `past`, ticks an axis
went past its target."""

import sys

import numpy as np

from exp1906.daemon import ARMS, DOC, HOME, PIVOT, Daemon
from host.safety.accel import A_PLAN
from kin.tilt import TiltCone

HZ = 800.0
WINDOW = 0.6  # s


def spacings(name: str, secs: float) -> np.ndarray:
    rng, n = np.random.default_rng(0), int(secs * 1700) + 2
    if name == "steady":
        dt = np.full(n, 1 / HZ)
    elif name == "jitter":
        dt = rng.uniform(0.6e-3, 4e-3, n)
    elif name == "stall":
        dt = np.where(np.arange(n) % 200 == 199, 25e-3, 1 / HZ)
    else:
        dt = np.where(np.arange(n) % 2 == 0, 0.624e-3, 25e-3)
    return dt[: int(np.searchsorted(np.cumsum(dt), secs))]


def late(ts, ys, st, a: float) -> float:
    """The pure delay (ms) of `ys` behind the stream `st` (rows t, roll, pitch) in the WINDOW s from `a`."""
    m = (ts >= a) & (ts < a + WINDOW)

    def off(d: float) -> float:
        return float(
            np.mean((ys[m] - np.column_stack([np.interp(ts[m] - d, st[:, 0], st[:, k]) for k in (1, 2)])) ** 2)
        )

    grid = np.arange(0, 0.3, 0.001)
    return 1e3 * float(grid[int(np.argmin([off(d) for d in grid]))])


def main(arms, names, faster) -> None:
    cone = TiltCone(HOME, PIVOT, DOC["cap_deg"])
    for k in map(int, faster):
        for stream in "ab":
            st = np.array(DOC[stream], float)[::k] / [k, 1, 1]
            poses = [cone.place(HOME + [0, 0, 0, r, p, 0]) for _, r, p in st]
            for name in names:
                dts = spacings(name, float(st[-1, 0]))
                for arm in arms:
                    d, t, j, top, rows = Daemon(arm, poses[0]), 0.0, 0, 0.0, []
                    for dt in dts:
                        t += dt
                        while j + 1 < len(st) and st[j + 1, 0] <= t:
                            j += 1
                        x = d.step(poses[j], dt)
                        top = max(top, d.reading)
                        rows.append((t, x[3], x[4]))
                    R, n = np.array(rows), d.counts()
                    d.close()
                    behind = [late(R[:, 0], R[:, 1:], st, a) for a in np.arange(0.3, st[-1, 0] - WINDOW, WINDOW / 2)]
                    off = R[:, 1:] - np.column_stack([np.interp(R[:, 0], st[:, 0], st[:, c]) for c in (1, 2)])
                    print(
                        f"x{k} {stream} {name:7}{arm:7} late {np.percentile(behind, 50):4.0f}/{np.percentile(behind, 95):3.0f} ms"
                        f"  off {np.hypot(*off.T).max():5.2f} deg  reading {top:5.0f} of {A_PLAN:.0f}{' OVER' if top > A_PLAN else ''}  {n}",
                        flush=True,
                    )


if __name__ == "__main__":
    a = [x.split(",") for x in sys.argv[1:]]
    main(
        a[0] if a else list(ARMS),
        a[1] if len(a) > 1 else ["steady", "jitter", "stall", "swing"],
        a[2] if len(a) > 2 else ["1", "2", "3"],
    )
