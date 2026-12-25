"""Cloud experiment on a private emulated hub. No deployed machine or recorded data is used."""

from __future__ import annotations

import json
import os
import random
import sys
import time
from collections import deque
from dataclasses import replace
from pathlib import Path

import numpy as np

from evals import simgap
from hw.ball import BALLS
from hw.camera import ball_stream

# Leave one wire transfer for the frame to arrive before moving a pass earlier.
BUFFER = 0.008
FPS = 120
ARMS = (
    "even",
    "fast",
    "small",
    "jitter",
    "burst",
    "late",
    "lost",
    "pixel",
    "wire",
    "timeout",
    "poll",
    "evenlate",
    "wirebuf",
    "wirelimit",
    "wirejitter",
    "steps",
)


def camera(arm, scale):
    """Run the agentbench emulator with a camera that can signal when to take a pass."""
    from evals.agentbench import hub
    from host.emu import emucam
    from host.session import heard

    latency = ball_stream(FPS).latency
    batch = (0, 0.0, 0.0, 0.0)

    class Source(emucam.EmuCam):
        phase = "live"
        open_error = None

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.came = self
            self.pending = deque()
            self.delay = deque()
            self.grid = None
            self.due = None
            self.n = 0
            self.jitter = random.Random(49)
            self.drop = random.Random(27)

        def acquire(self):
            return None

        def release(self):
            return None

        def wait(self, timeout):
            # The private hub runs slower than wall time. Deadlines are on its link clock.
            now = self.now()
            if arm == "fast":
                if self.grid is None or self.grid < now - 0.010:
                    self.grid = now
                self.grid += 1 / 200
                if (left := self.grid - now) > 0:
                    time.sleep(left / scale)
                return
            deadline = now + (timeout if arm in ("timeout", "wirelimit", "wirejitter") else 0.050)
            while not self.pending:
                self.pending.extend(super().update())
                if self.pending or self.now() >= deadline:
                    break
                time.sleep(0.0003)
            if not self.pending or arm in ("wire", "timeout"):
                return
            f = self.pending[0]
            due = f.t + latency + BUFFER
            if arm == "wirebuf":
                due = f.ready + BUFFER
            if arm in ("wirelimit", "wirejitter"):
                if self.due is None:
                    self.due = f.ready + BUFFER
                    if arm == "wirejitter":
                        self.due += self.jitter.uniform(-0.002, 0.002)
                due = min(deadline, self.due)
            if arm in ("jitter", "small"):
                due += self.jitter.uniform(-1, 1) * (0.003 if arm == "jitter" else 0.001)
            if arm == "evenlate":
                due += 0.5 / FPS
            if (left := due - self.now()) > 0:
                time.sleep(left / scale)

        def update(self):
            nonlocal batch
            now = self.now()
            self.pending.extend(super().update())
            got = []
            if arm in ("wire", "timeout"):
                got = list(self.pending)
                self.pending.clear()
            elif arm in ("wirelimit", "wirejitter") and self.due is not None and now < self.due:
                got = []
            elif self.pending and (
                arm != "fast" or self.grid is None or self.pending[0].t + latency + BUFFER - 0.0025 <= now
            ):
                self.due = None
                f = self.pending.popleft()
                self.n += 1
                if arm == "lost" and self.drop.random() < 0.2:
                    f = replace(f, px=None, d_px=None)
                if arm == "pixel" and f.px is not None:
                    f = replace(f, px=np.rint(f.px))
                self.delay.append(f)
                if arm == "late":
                    if len(self.delay) > 1:
                        got = [self.delay.popleft()]
                elif arm != "burst" or self.n % 2 == 0:
                    got = list(self.delay)
                    self.delay.clear()
                got = [replace(row, ready=now) for row in got]
            batch = (len(got), now, got[-1].t if got else -1, sum(f.px is not None for f in got))
            return got

    if arm != "poll":
        emucam.EmuCam = Source
    ask = heard.ask
    with (Path(os.environ["SP2_STATE_DIR"]) / "asks").open("w", buffering=1) as log:

        def observe(asked, t, pose):
            ask(asked, t, pose)
            print(t, *pose[3:5], *batch, file=log)

        heard.ask = observe
        hub.main()


def bands(t, x, rate=800):
    g = np.arange(t[0], t[-1], 1 / rate)
    y = np.column_stack([np.interp(g, t, col) for col in x.T])
    f, p = simgap._spectrum(y, 1 / rate)
    return [
        round(1000 * float(np.sqrt(p[(f >= a) & (f < b)].sum())), 4)
        for a, b in ((6, 15), (25, 40), (40, 58), (142, 160))
    ]


def pct(x):
    return np.round(np.percentile(x, [0, 5, 50, 95, 100]), 4).tolist()


def linear(t, u):
    y = np.empty_like(u)
    y[0] = u[0]
    v = np.zeros(2)
    for i, h in enumerate(np.diff(t), 1):
        w = v + h * (135**2 * (u[i] - y[i - 1]) - 270 * v)
        y[i] = y[i - 1] + 0.5 * h * (v + w)
        v = w
    return y


def sample(file, asks, out):
    from bench import inputs
    from host.tapes.runlog import RunLog
    from kin.crank import CrankIK

    run, doc = RunLog.read_tape(file)
    test, tr = simgap.recorded(str(file), BALLS["tennis"].radius_mm)
    t, y = tr.tick, tr.tilt
    win = (run.tick_t >= t[0]) & (run.tick_t <= t[-1])
    age = run.aim_age_ms[win]
    a = np.loadtxt(asks)
    on = a[(a[:, 0] >= t[0]) & (a[:, 0] <= t[-1])]
    stamps = np.diff(t) * 1e3
    loop = doc.end["loop"]
    k = np.flatnonzero(age == 0)
    z = dict(
        test=test,
        n=len(t),
        tick=pct(stamps),
        late=int((stamps > 1.875).sum()),
        loop=loop,
        law=doc.header["meta"].get("law"),
        signature=simgap.signature(tr),
        hz=round(len(on) / (t[-1] - t[0]), 3),
        passes=pct(np.diff(on[:, 0]) * 1000),
        got=pct(np.diff(t[k]) * 1000),
        age=pct(age),
        batches=np.bincount(on[:, 3].astype(int)).tolist(),
        seen=int(on[:, 6].sum()),
        y200=bands(t, y, 200),
        y800=bands(t, y),
    )
    seen = on[:, 5] > 0
    if seen.any():
        z["latency"] = pct((on[seen, 4] - on[seen, 5]) * 1000)
    np.savez_compressed(
        out / "trace.npz",
        tick=t,
        tilt=y,
        age=age,
        asks=a,
        sent=run.sent[win],
        read=run.read_q[win],
        stamp=run.stamp[win],
        theta=run.theta[win],
        exp=run.frame_truth_t,
        ready=run.frame_t,
        xy=tr.xy,
        sight=tr.t,
    )
    print("tape", json.dumps(z), flush=True)
    # One target per receipt when the passes are farther apart than a tick.
    first = np.searchsorted(a[:, 0], t[k[0]] - 0.00062)
    first = min((first - 1, first), key=lambda i: abs(t[k[0]] - a[i, 0] - 0.00062))
    idx = first + np.arange(len(k))
    if idx[-1] < len(a):
        z["wait"] = pct((t[k] - a[idx, 0]) * 1000)
    if idx[-1] >= len(a) or np.max(np.abs(t[k] - a[idx, 0] - 0.00062)) > 0.0015:
        idx = np.searchsorted(a[:, 0], t[k] + 0.00006, side="right") - 1
        z["unmatched"] = int(np.sum(np.diff(idx) != 1))
    held = a[idx[np.maximum(0, np.searchsorted(k, np.arange(len(t)), side="right") - 1)], 1:3]
    interp = np.column_stack([np.interp(t, a[:, 0], col) for col in a[:, 1:3].T])
    pred = linear(t, held)
    z.update(
        held=bands(t, held),
        smooth=bands(t, interp),
        stair=bands(t, held - interp),
        pd=bands(t, pred),
        residue=bands(t, y - pred),
        step=pct(np.linalg.norm(np.diff(on[:, 1:3], axis=0), axis=1) * 1000),
    )
    _, rig, _ = inputs.of(str(file))
    ik = CrankIK(rig)
    fk = np.array([ik.forward(q, p) for q, p in zip(run.sent[win], run.setpoint[win], strict=True)])[:, 3:5]
    z.update(fk=bands(t, fk), fkdiff=bands(t, fk - y))
    return z


def trial(arm, test, scale):
    from evals.agentbench.hub import Hub, free_port
    from evals.servedbalance import build_daemon
    from host.base.rigdata import PARK_POSE
    from host.served.runbundle import tape_file

    assert arm in ARMS and test in ("F1", "G1", "F6", "G4")
    build_daemon()
    out = Path(os.environ["OUT"]).resolve()
    hub = Hub(free_port(), scale, ("--machine", "emu", "--truth-ball", "tennis"))
    assert hub.argv[2] == "evals.agentbench.hub"
    hub.argv[2:3] = ["evals.finesway", "camera", arm, str(scale)]
    name = "sway" + test
    with hub:
        hub.do("power", "enable")
        hub.do("move", "--target", ",".join(f"{v:g}" for v in PARK_POSE))
        time.sleep(0.5 / scale)
        hub.do("sim", "place", "xy=0,0")
        ctl = ("--ctl", "plan=0") if arm == "steps" else ()
        result = hub.cli("mode", "balance", "--test", test, "--seed", "0", "--record", name, *ctl, timeout=250)
        file = tape_file(name, hub.state_dir / "tapes")
        if not file.is_file():
            raise RuntimeError(result.get("error"))
        z = sample(file, hub.state_dir / "asks", out)
    print(json.dumps(dict(arm=arm, scale=scale, **z)), flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "camera":
        _, _, arm, scale, *args = sys.argv
        assert "--machine" in args and args[args.index("--machine") + 1] == "emu" and args.count("--machine") == 1
        sys.argv[1:] = args
        camera(arm, float(scale))
    else:
        trial(sys.argv[1], sys.argv[2], float(sys.argv[3]))
