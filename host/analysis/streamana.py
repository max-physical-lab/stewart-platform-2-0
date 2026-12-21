"""How a recorded Stream went, from its tape (#390): the page's targets as they arrived, the host's ticks, the commanded cranks' acceleration
ripple and jerk, and how the drives followed.

    uv run python -m host.analysis.streamana TAPE [TAPE …] [--plot PNG] [--leg N]

A tape is a session recording (`rec start|end`, host/served/realsessionrec.py) whose Stream targets are `stream_in` events
(host/served/realrecord.py arrived). Per tape, one JSON line:
  arrivals  n, the spacing (ms: median, p95, max), `ask_gaps` (commands the host never took: the inbox coalesced them
            away; a refused one arrived and is no gap; null: the targets carried no ask) and `omega`
            (the bandwidths the targets set, rad/s, in order; none: the hub's own)
  ticks     the host loop's spacing (ms: median, p99, max), how many came LATE (1.5) periods or more after the last, and `repeated` (a time not advanced:
            dropped from the rest)
  sent      the commanded cranks (deg): the acceleration's ripple (`ripple`), its jerk p99 and the largest acceleration, from SKIP s on
  follow    host/tapes/tapestat.py stat of the drives' reads against the commanded cranks (delay, rms)
`--plot` draws one leg's target-side and drive-side lines on one time axis (the page's target as the host held it, the filter's output,
the commanded crank, the encoder) in the academic figure style (host/base/plot_style.py). The camera is not here: host/analysis/camtrack.py
reads the same tape.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from host.tapes import tape as _tape
from host.tapes import tapestat
from host.tapes.runlog import RunLog

HP = (
    32  # ticks of the moving mean taken off the acceleration (40 ms at 800 Hz): what is left is the ripple above ~25 Hz
)
SKIP = 1.0  # s: the metrics start here (the stream is starting)
LATE = 1.5  # periods: a tick spaced this far from the last is late


def accel(q_deg: np.ndarray, t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(acceleration deg/s², jerk deg/s³) of crank angles at times t (s), by divided differences on the samples' own spacing (N−2 and
    N−3 rows): the acceleration is the runtime guard's reading (host/safety/accel.py guard_reading). A tape's ticks are jittered (0.4-2 ms
    on the emulator): read at the nominal rate instead, one 1.25 ms tick taken 0.4 ms after the last read 26,289 deg/s² where the guard
    read 2,097 (#390)."""
    t = np.asarray(t, float)
    dt = np.diff(t)
    v = np.diff(q_deg, axis=0) / dt[:, None]
    acc = np.diff(v, axis=0) / ((dt[1:] + dt[:-1]) / 2)[:, None]
    return acc, np.diff(acc, axis=0) / ((t[3:] - t[:-3]) / 3)[
        :, None
    ]  # (acc is 2·q[t0,t1,t2]: the jerk 6·q[t0..t3], exact on a cubic)


def ripple(acc: np.ndarray, start: int = 0) -> float:
    """The rms of `acc` less its HP-tick moving mean (per column), from row `start`: the acceleration above ~25 Hz at 800 Hz (77 % passes at
    25 Hz; a motion's own few-Hz acceleration leaks in a little, ~13 % at 7 Hz). Over samples, not time: a tape's jittered ticks shift
    those corners by their spread."""
    mean = np.apply_along_axis(lambda c: np.convolve(c, np.ones(HP) / HP, mode="same"), 0, acc)
    r = (acc - mean)[max(start, HP) : len(acc) - HP]
    return float(np.sqrt(np.mean(r**2))) if r.size else float("nan")


def arrivals(rec: _tape.TapeFile) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(link s, ask, target (N×6, mm and deg)) of the tape's stream_in events, in time order."""
    ev = sorted((e for e in rec.events if e.get("type") == "stream_in"), key=lambda e: e["t"])
    t = np.array([e["t"] for e in ev], float)
    ask = np.array([np.nan if e["ask"] is None else e["ask"] for e in ev], float)
    tgt = np.array([e["target"] for e in ev], float).reshape(-1, 6)
    return t, ask, tgt


def _spacing(t: np.ndarray, q: tuple[float, ...]) -> list[float | None]:
    d = np.diff(t) * 1e3
    return [round(float(np.percentile(d, x)), 3) if d.size else None for x in q]


def analyse(path: str | Path) -> dict:
    """The tape's numbers (module docstring)."""
    run, rec = RunLog.read_tape(path)  # (one pass over the tape: the run and its header, end line and events)
    # a tick whose time does not advance past the next one's is dropped (the guard reads nothing there and keeps the later angle,
    # host/safety/accel.py AccelGuard.push): on a loaded emulator 9 of 6,801 ticks repeated a time, and a zero spacing reads infinite
    keep = np.r_[np.diff(run.tick_t) > 0, True]
    t, sent_rad, read_rad = run.tick_t[keep], run.sent[keep], run.read_q[keep]
    hz = float(rec.header.get("hz") or round(1 / np.median(np.diff(t))))
    at, ask, _ = arrivals(rec)
    gaps = np.diff(ask[np.isfinite(ask)])
    k0 = int(np.searchsorted(t, t[0] + SKIP))
    sent = np.degrees(sent_rad)
    acc, jerk = accel(sent, t)
    dt = np.diff(t)
    return {
        "tape": Path(path).name,
        "secs": round(float(t[-1] - t[0]), 3),
        "arrivals": {
            "n": int(at.size),
            "ms_p50_p95_max": _spacing(at, (50, 95, 100)),
            "ask_gaps": int(np.clip(gaps - 1, 0, None).sum()) if np.isfinite(ask).any() else None,
            "omega": list(
                dict.fromkeys(
                    e["omega"] for e in rec.events if e.get("type") == "stream_in" and e.get("omega") is not None
                )
            ),
        },
        "ticks": {
            "ms_p50_p99_max": _spacing(t, (50, 99, 100)),
            "late": int((dt > LATE / hz).sum()),
            "repeated": int((~keep).sum()),
        },
        "sent": {
            "ripple": round(ripple(acc, k0), 2),
            "jerk_p99": round(float(np.percentile(np.abs(jerk[k0:]), 99)), 1) if jerk[k0:].size else None,
            "acc_max": round(float(np.abs(acc[k0:]).max()), 1) if acc[k0:].size else None,
        },
        "follow": tapestat.stat(t[k0:], sent[k0:], np.degrees(read_rad[k0:])),
    }


def plot(path: str | Path, out: str | Path, leg: int = 0) -> Path:
    """One leg's lines on one time axis (module docstring): the held target and the filter's output as that leg's crank (the platform's IK),
    the commanded crank, the encoder."""
    import matplotlib

    matplotlib.use("Agg")
    from host.base.plot_style import apply_common_style, create_figure, style_axes  # lazy: matplotlib (the plot only)
    from kin.crank import CrankIK  # lazy: numba (the plot only)
    from space.scene import ASSETS  # lazy: the scene's imports (the plot only)

    run, rec = RunLog.read_tape(path)  # (one pass over the tape: the run and its header, end line and events)
    ik = CrankIK(json.loads((ASSETS / "rig.json").read_text()))
    t = run.tick_t
    at, _, tgt = arrivals(rec)
    j = np.clip(np.searchsorted(at, t, side="right") - 1, 0, None)
    held = (
        tgt[j] if at.size else run.setpoint
    )  # the latest target that had arrived at each tick (before the first: the setpoint)

    def crank(poses: np.ndarray) -> np.ndarray:
        out, prev = np.empty(len(poses)), None
        for k, p in enumerate(poses):
            q, _ = ik.reach(p, prev=prev)
            out[k], prev = np.degrees(q[leg]), q
        return out

    apply_common_style()
    fig, ax, _ = create_figure()
    x = t - t[0]
    for y, label in (
        (crank(held), "page target (held)"),
        (crank(run.setpoint), "filter output"),
        (np.degrees(run.sent[:, leg]), "commanded"),
        (np.degrees(run.read_q[:, leg]), "encoder"),
    ):
        ax.plot(x, y, lw=0.8, label=label)
    style_axes(ax)
    ax.set_xlabel("time (s)")
    ax.set_ylabel(f"leg {leg} crank ($^{{\\circ}}$)")
    ax.legend(frameon=False)
    p = Path(out)
    fig.savefig(p, dpi=300)
    return p


def main() -> None:
    a = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    a.add_argument("tapes", nargs="+")
    a.add_argument("--plot", help="PNG of the first tape's --leg")
    a.add_argument("--leg", type=int, default=0)
    ns = a.parse_args()
    for p in ns.tapes:
        print(json.dumps(analyse(p), default=float))
    if ns.plot:
        print(f"wrote {plot(ns.tapes[0], ns.plot, ns.leg)}")


if __name__ == "__main__":
    main()
