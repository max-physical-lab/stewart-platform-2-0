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
from host.session.heard import STREAM_OMEGA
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
    "clocked",
    "woken",
    "wokenlate",
    "quiet",
)
SCHEDULED = ("clocked", "woken", "wokenlate", "quiet")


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

        def receive(self):
            for f in super().update():
                if not np.isfinite(f.t):
                    continue
                delay = BUFFER
                if arm != "quiet":
                    delay += self.jitter.uniform(-0.002, 0.002)
                if arm == "wokenlate":
                    delay += 0.5 / FPS
                self.pending.append(replace(f, ready=f.ready + delay))

        def wait(self, timeout):
            # The private hub runs slower than wall time. Deadlines are on its link clock.
            now = self.now()
            if arm in ("fast", "clocked"):
                if self.grid is None or self.grid < now - 0.010:
                    self.grid = now
                self.grid += 1 / (200 if arm == "fast" else FPS)
                if (left := self.grid - now) > 0:
                    time.sleep(left / scale)
                return
            if arm in SCHEDULED:
                deadline = now + timeout
                while not self.pending and self.now() < deadline:
                    self.receive()
                    if not self.pending:
                        time.sleep(0.0003)
                if self.pending and (left := min(deadline, self.pending[0].ready) - self.now()) > 0:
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
            got = []
            if arm in SCHEDULED:
                self.receive()
                while self.pending and self.pending[0].ready <= now:
                    got.append(self.pending.popleft())
                batch = (len(got), now, got[-1].t if got else -1, sum(f.px is not None for f in got))
                return got
            self.pending.extend(super().update())
            # The first exposures can precede the first clock fit, so their stamps are NaN.
            while self.pending and not np.isfinite(self.pending[0].t):
                self.pending.popleft()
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


def physical(run, doc, t, y, ik, win, out):
    from host.cal.imudyn import host_times
    from host.emu.espwire import gyro_fit
    from host.sense.imumount import sensor_axes
    from host.tapes.imutape import of

    imu = of(doc)
    if not imu.simulated:
        raise ValueError("this calibration applies to the emulator only")
    m = {"aux": len(imu)}
    reads = [run.host_reads(i) for i in range(6)]
    if min(len(tt) for tt, _ in reads) > 100:
        q = np.column_stack([np.interp(t, tt, qq) for tt, qq in reads])
        fk = np.array([ik.forward(qi, p) for qi, p in zip(q, run.setpoint[win], strict=True)])[:, 3:5]
        m["readFk"] = bands(t, fk)
        m["read_ms"] = [pct(np.diff(tt) * 1000) for tt, _ in reads]
    if len(imu) < 500:
        return m
    stamps = host_times(imu.stamp, imu.t)
    bias, gain = gyro_fit()
    w = np.degrees(((imu.w - bias) / gain) @ sensor_axes().T)[:, :2]
    np.savez_compressed(out / "measured.npz", stamps=stamps, gyro=w)
    use = (stamps >= t[0]) & (stamps <= t[-1])
    g = stamps[use]
    if len(g) < 500:
        return m
    m["imu_ms"] = pct(np.diff(g) * 1000)
    if m["imu_ms"][-1] > 12 or m["imu_ms"][0] <= 0 or m["imu_ms"][2] > 6:
        return m
    m["gyro"] = cross(t, y, g, w[use])
    return m


def cross(t, y, g, w):
    # Project the plate gyro onto the command rate. Shuffling windows keeps the same two power spectra.
    def fft(x, sec):
        return np.fft.rfft((x - x.mean(axis=1, keepdims=True)) * np.hanning(sec)[None, :, None], axis=1) / np.sqrt(
            sec * np.sum(np.hanning(sec) ** 2)
        )

    start = np.arange(max(t[0], g[0]), min(t[-1], g[-1]) - 1.0, 0.5)

    def segments(rows, times, rate):
        grid = start[:, None] + np.arange(rate)[None, :] / rate
        return fft(along(times, rows, grid.ravel()).reshape(len(start), rate, 2), rate)

    f = np.arange(101)
    u = segments(y, t, 800)[:, :101] * (2j * np.pi * f)[None, :, None]
    v = segments(w, g, 200)
    a = 2 * np.mean(np.sum(abs(u) ** 2, axis=2), axis=0)
    b = 2 * np.mean(np.sum(abs(v) ** 2, axis=2), axis=0)

    def projection(z):
        c = 2 * np.mean(np.sum(np.conjugate(u) * z, axis=2), axis=0)
        return abs(c) ** 2 / np.maximum(a, 1e-24)

    rng = np.random.default_rng(37)
    null = np.array([projection(rng.permutation(v, axis=0)) for _ in range(199)])
    p = projection(v)
    info = {}
    for low, high in ((25, 40), (40, 58)):
        i = slice(low, high)
        info[str(low)] = np.round(
            [
                np.sqrt(a[i].sum()),
                np.sqrt(b[i].sum()),
                np.sqrt(p[i].sum()),
                np.sqrt(np.percentile(null[:, i].sum(axis=1), 95)),
                1000 * np.sqrt((p[i] / (2 * np.pi * f[i]) ** 2).sum()),
            ],
            5,
        ).tolist()
    return info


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
    if idx[-1] >= len(a) or np.max(np.abs(t[k] - a[idx, 0] - 0.00062)) > 0.0015:
        idx = np.searchsorted(a[:, 0], t[k] + 0.00006, side="right") - 1
        z["unmatched"] = int(np.sum(np.diff(idx) != 1))
    z["wait"] = pct((t[k] - a[idx, 0]) * 1000)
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
    if not z["late"] and not loop["overruns"]:
        z["native"] = examine(file)
        z["physical"] = physical(run, doc, t, y, ik, win, out)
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


RATE = 800
BANDS = ((15, 40), (25, 40), (40, 58))


def along(t, x, at):
    return np.column_stack([np.interp(at, t, c) for c in x.T])


def rms(t, x, rate=RATE):
    g = np.arange(t[0], t[-1], 1 / rate)
    f, p = simgap._spectrum(along(t, x, g), 1 / rate)
    return np.array([1000 * np.sqrt(p[(f >= a) & (f < b)].sum()) for a, b in BANDS])


def gain(f):
    # modes.rs: PD on the old position and speed, then a trapezoidal position step.
    z = np.exp(-2j * np.pi * f / RATE)
    r = STREAM_OMEGA / RATE
    b = 0.5 * r * r * (1 + z)
    return b / ((1 - z) * (1 - (1 - 2 * r) * z) + z * b)


def equivalent(t, y):
    g = np.arange(t[0], t[-1], 1 / RATE)
    f, p = simgap._spectrum(along(t, y, g), 1 / RATE)
    p = p / abs(gain(f)) ** 2
    return np.array([1000 * np.sqrt(p[(f >= a) & (f < b)].sum()) for a, b in BANDS])


def low(t, y, age):
    g = np.arange(t[0], t[-1], 1 / RATE)
    x = along(t, y, g)
    pad = RATE
    x = np.pad(x, ((pad, pad), (0, 0)), mode="reflect", reflect_type="odd")
    line = np.linspace(x[0], x[-1], len(x))
    f = np.fft.rfftfreq(len(x), 1 / RATE)
    keep = f < 15
    # Infer only the slow component of the input from the slow component of the output.
    inv = np.zeros_like(f, dtype=complex)
    inv[keep] = np.exp(2j * np.pi * f[keep] * age.mean() / 1000) / gain(f[keep])
    est = np.fft.irfft(np.fft.rfft(x - line, axis=0) * inv[:, None], len(x), axis=0) + line
    return along(g, est[pad:-pad], t)


def infer(t, y, age):
    # Two consecutive trapezoidal position steps determine the held PD input if no limit intervenes.
    h = np.diff(t)[:, None]
    w = STREAM_OMEGA
    b = w**2 * h / (2 * (1 - w * h))
    v = np.diff(y, axis=0) / h
    right = v[1:] / (1 - w * h[1:]) + b[1:] * y[1:-1]
    left = (1 - 2 * w * h[:-1]) * v[:-1] / (1 - w * h[:-1]) - b[:-1] * y[:-2]
    u = (right - left) / (b[1:] + b[:-1])
    group = np.cumsum(age == 0)
    ok = group[1:-1] == group[2:]
    count = np.bincount(group[1:-1][ok], minlength=group[-1] + 1)
    yes = np.flatnonzero(count)
    total = np.stack([np.bincount(group[1:-1][ok], c[ok], minlength=len(count)) for c in u.T], axis=1)
    mid = total[yes] / count[yes, None]
    held = along(yes, mid, group)
    scatter = np.linalg.norm(held[1:-1][ok] - u[ok], axis=1)
    return held, np.percentile(scatter * 1000, [50, 90, 99]), (count == 0).sum()


def scan(t, y, age, ready, exp, a=None):
    k = np.flatnonzero(age == 0)
    n = np.maximum(0, np.searchsorted(k, np.arange(len(t)), side="right") - 1)
    slow = low(t, y, age)
    result = {
        "y": rms(t, y),
        "equiv": equivalent(t, y),
        "rate": len(k) / (t[-1] - t[0]),
        "gaps": np.percentile(np.diff(t[k]) * 1e3, [5, 50, 95, 99]),
        "sd": np.std(np.diff(t[k])) * 1000,
    }

    def compare(name, delta):
        pred = linear(t, delta)
        result[name] = rms(t, pred)
        result[name + "Err"] = rms(t, y - pred)
        result[name + "R2"] = 1 - (result[name + "Err"] / result["y"]) ** 2

    compare("rx", slow[k[n]] - slow)
    ready = np.sort(ready[(ready >= t[0] - 0.03) & (ready <= t[-1])])
    if len(ready) > 1:
        delay = t[k] - ready[np.maximum(0, np.searchsorted(ready, t[k], side="right") - 1)]
        result["delay"] = np.percentile(delay * 1000, [5, 50, 95])
        result["ready"] = np.percentile(np.diff(ready) * 1000, [5, 50, 95, 99])
        r = t[k] - np.where(delay < 0.003, delay, 0.000625)
        compare("readyHold", along(t, slow, r[n]) - slow)
    guess, spread, holes = infer(t, y, age)
    result["inv"] = rms(t, guess)
    result["invres"] = rms(t, y - linear(t, guess))
    result["spread"] = spread
    result["holes"] = holes
    if a is not None:
        j = np.searchsorted(a[:, 0], t[k] - 0.00062)
        j = np.where(
            (t[k] - a[j - 1, 0] - 0.00062) ** 2 < (a[np.minimum(j, len(a) - 1), 0] - t[k] + 0.00062) ** 2, j - 1, j
        )
        if np.any(np.diff(j) != 1):
            j = np.searchsorted(a[:, 0], t[k] + 0.00006, side="right") - 1
        result["skip"] = np.count_nonzero(np.diff(j) != 1)
        held = a[j[n], 1:3]
        smooth = along(a[:, 0], a[:, 1:3], t)
        result["invError"] = rms(t, guess - held)
        result["held"] = rms(t, held)
        result["smooth"] = rms(t, smooth)
        result["pdErr"] = rms(t, y - linear(t, held))
        compare("trueHold", held - smooth)
        compare("trueWhen", along(t, slow, a[j[n], 0]) - slow)
        uniform = np.arange(t[0], t[-1] + 1 / 120, 1 / 120)
        regular = along(a[:, 0], a[:, 1:3], uniform)
        at = np.maximum(0, np.searchsorted(uniform, t, side="right") - 1)
        result["regular"] = rms(t, linear(t, regular[at]))
    return {key: np.round(np.array(val, dtype=float), 4).tolist() for key, val in result.items()}


def check(t, y, a):
    out = {}
    for rate in (200, 800):
        h = 1 / rate
        grid = np.arange(t[0], t[-1], h)
        raw = along(t, y, grid)
        n = len(raw)
        w = np.hanning(n)[:, None]
        f = np.fft.fftfreq(n, h)
        for name, x in (("tilt", raw * 1000), ("sway", np.gradient(raw, h, axis=0))):
            fft = np.fft.fft(w * (x - x.mean(0)), axis=0)
            p = np.sum(abs(fft) ** 2, axis=1) / (n * np.sum(w**2))
            out[name + str(rate)] = [
                round(float(np.sqrt(p[(abs(f) >= lo) & (abs(f) < hi)].sum())), 6) for lo, hi in BANDS
            ]
    out["tick"] = np.round(np.percentile(np.diff(t) * 1000, [50, 95, 100]), 4).tolist()
    if a is not None:
        a = a[(a[:, 0] >= t[0]) & (a[:, 0] <= t[-1])]
        out["pass_ms"] = np.round(np.percentile(np.diff(a[:, 0]) * 1000, [5, 50, 95, 100]), 4).tolist()
        out["batch"] = np.bincount(a[:, 3].astype(int)).tolist()
    return out


def tape_data(path):
    from bench import ballrun
    from host.tapes.runlog import RunLog

    run, doc = RunLog.read_tape(path)
    test = doc.header["meta"]["test"]
    i = test["t0"]
    j = i + test["program"]["secs"]
    sel = (run.tick_t >= i) & (run.tick_t <= j)
    t, y = run.tick_t[sel], run.setpoint[sel, 3:5]
    if run.aim_age_ms is None:
        raise ValueError("no aim_age_ms on this tape")
    age = run.aim_age_ms[sel]
    if not np.isfinite(age).all():
        raise ValueError("the pose stream was interrupted")
    ix = ballrun.ball_frames(run, ballrun.camera_tau(doc.header))
    return t, y, age, run.frame_t[ix], run.frame_truth_t[ix], None


def examine(path):
    if path.suffix == ".npz":
        with np.load(path) as tr:
            data = tuple(tr[n] for n in ("tick", "tilt", "age", "ready", "exp", "asks"))
    else:
        data = tape_data(path)
    t, y, age, ready, exp, a = data
    if len(t) < 4000 or not np.all((np.diff(t) > 0) & (np.diff(t) <= 0.001875)):
        raise ValueError("short or late tick stream")
    if not (np.isfinite(age).all() and np.isfinite(y).all()):
        raise ValueError("interrupted stream")
    stats = check(t, y, a)
    flt = (ready >= t[0]) & (ready <= t[-1])
    stats["latency_ms"] = np.round(np.percentile((ready[flt] - exp[flt]) * 1000, [5, 50, 95]), 3).tolist()
    stats["exposure_ms"] = np.round(np.percentile(np.diff(exp[flt]) * 1000, [5, 50, 95]), 3).tolist()
    tap = np.round(np.percentile(np.diff(ready[flt]) * 1000, [5, 50, 95, 99]), 3)
    stats["receipt_ms"] = tap.tolist()
    stats["long_pct"] = round(float(100 * np.mean(np.diff(ready[flt]) > 0.011)), 2)
    k = np.flatnonzero(age == 0)
    stats["long_hold_pct"] = round(float(100 * np.mean(np.diff(t[k]) > 0.011)), 2)
    info = scan(*data)
    return {**stats, **info}


if __name__ == "__main__":
    if sys.argv[1] == "trace":
        for item in sys.argv[2:]:
            print(Path(item).stem, json.dumps(examine(Path(item)), allow_nan=False), flush=True)
    elif sys.argv[1] == "camera":
        _, _, arm, scale, *args = sys.argv
        assert "--machine" in args and args[args.index("--machine") + 1] == "emu" and args.count("--machine") == 1
        sys.argv[1:] = args
        camera(arm, float(scale))
    else:
        trial(sys.argv[1], sys.argv[2], float(sys.argv[3]))
