"""A light closed loop for the ball filter and the plate pose it is read on: the host's own Balance, law, filter, gate and camera model in passes
120 times a second, the daemon's own engine (rtbridge) at 800 Hz between them and the plate, telemetry (every 16th tick) and tape (every tick) on their
way back, and a ball that the plate's surface holds elastically: `els`, springs side by side, each (pull 1/s^2, mm at which it slips); loss `c` 1/s;
inertia `k`, radius `r` mm; `R` mm/s^2 of rolling resistance that grips at once, `stick` deg of breakaway; `uneven` deg: the lean a ball that is not round
pulls like, a force of its place on the ball that changes over some 7 mm."""
import argparse, json, math, os, subprocess, sys, time
from collections import deque
from dataclasses import replace
from pathlib import Path
import numba, numpy as np
HERE = Path(__file__).resolve().parent
from control.balancer import Balancer, ControlSpec
from control.estimator import HISTORY, KFSpec, ball_accel
from core.units import G_MM
from host.rules.dynamics import model_for
from host.safety.accel import A_PLAN
from host.session.host import LAG
from host.session import modes
from host.session.modes import Balance
from hw.ball import BALLS
from hw.ballsample import resolve
from hw.camera import Camera, CameraSpec, Frame
from kin.crank import CrankIK, pose_rotation
from kin.tilt import TiltCone
from plant import rolling
from plant.ballbody import pivot
from plant.plant import Plant
try:
    from host.session import heard
except ImportError:
    heard = None  # the host before #1936: one setpoint in 16, the telemetry's
H, TAU, PLAG = 1 / 800, 0.0054, 0.0066
GOLD = 137.508
if told := getattr(modes, "_told", None):  # `input_late` s: the filter's input as of that long before
    modes._told = lambda host, t: told(host, t - host.input_late)


class Engine:
    def __init__(self, home, piv, cap, name="rtbridge"):
        exe = str(HERE / name / "target/release/rtbridge")
        self.p = subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.say([*home[:3], *piv, cap])

    def say(self, x):
        self.p.stdin.write(" ".join(repr(float(v)) for v in x) + "\n")
        self.p.stdin.flush()

    def step(self, tgt, fresh):
        self.say([1.0 if fresh else 0.0, *tgt, H])
        out = self.p.stdout.readline().split()
        return np.array([float(x) for x in out[:6]])

    def close(self):
        self.p.stdin.close()
        self.p.wait()


class HostStub:
    """What Balance asks of the host, by the host's own history of the ticks. `mute`: a stream that says nothing (tape, telemetry)."""

    def __init__(self, home, center, mute, pose_late=0.0, input_late=0.0):
        self.pose_late, self.input_late = pose_late, input_late  # s: tried on the new host only
        home = np.asarray(home, float).copy()
        self.setpoint, self.center, self.mute, self.unposed, self.rate, self.asked = home, center, mute, 0, 1 / H, deque()
        self.ticks = deque([(-1.0, home.copy())] if heard is None else ())

    def hear(self, snaps, tape):
        if heard is None:
            for t, x in snaps:
                self.ticks.append((t, x))
                self.setpoint = x.copy()
            while len(self.ticks) > 1 and self.ticks[1][0] < self.ticks[-1][0] - HISTORY:
                self.ticks.popleft()
            return
        if snaps and self.mute != "telemetry":
            self.setpoint = snaps[-1][1].copy()
            heard.hear(self.ticks, snaps, H)
        if self.mute != "tape":
            heard.hear(self.ticks, tape, H)

    def pose_at(self, t):
        return next((x for ti, x in reversed(self.ticks) if ti <= t - LAG - 1e-12), self.ticks[0][1])

    def belief(self, t):
        if heard is None:
            p = self.pose_at(t)
            return pose_rotation(*p[3:]), self.center + p[:3]
        p = heard.at(self.ticks, self.asked, t - LAG - self.pose_late - 1e-12, H)
        return None if p is None else (pose_rotation(*p[0][3:]), self.center + p[0][:3], p[1])


@numba.njit(cache=True)
def roll(x, v, e, a0, a1, th2, k, els, R, c, D, push, stick, still, tab, m, waves):
    """One tick of the ball: a0, a1 the plate's pull at its two ends (mm/s2), th2 the pull's second derivative; e the stretch of the hold."""
    n, h = 4, H / 4
    for i in range(n):
        a = a0 + (a1 - a0) * (i + 0.5) / n - D / 9810.0 * th2 + push
        for q in waves:  # (the slope of a landscape: it gives back what it takes)
            a = a - q[:2] * q[2] * math.cos(q[0] * x[0] + q[1] * x[1] + q[3])
        s = math.hypot(v[0], v[1])
        if tab.shape[1]:  # the hold and the loss read off a table by the size of the ball's swing (running, 0.4 s) about its slow mean (1.5 s)
            m[:2] = m[:2] + (x - m[:2]) * h / 1.5
            q = x - m[:2]
            m[2] = m[2] + (2 * (q @ q) - m[2]) * h / 0.4
            z = max(math.sqrt(max(m[2], 0.0)), tab[0, 0])
            v = v + (a - np.interp(z, tab[0], tab[1]) * q - np.interp(z, tab[0], tab[2]) * v) * h
            x = x + v * h
        elif len(els):
            for j in range(len(els)):
                e[j] = e[j] + v * h
                z = math.hypot(e[j, 0], e[j, 1])
                if z > els[j, 1]:
                    e[j] = e[j] * els[j, 1] / z
                a = a - els[j, 0] * e[j]
            v = v + (a - c * v) * h
            x = x + v * h
        else:
            if still and math.hypot(a[0], a[1]) > stick:
                still = False
            if not still:
                d = v / s if s > 1e-6 else a / max(math.hypot(a[0], a[1]), 1e-9)
                w = v + (a - R * d - c * v) * h
                if s < 10.0 and (w @ v < 0 or math.hypot(w[0], w[1]) < s) and math.hypot(a[0], a[1]) < stick:
                    v, still = np.zeros(2), True
                else:
                    x, v = x + (v + w) / 2 * h, w
    return x, v, e, still


@numba.njit(cache=True)
def roll_on(x, v, hits, B, waves, a0, a1, th2, D):
    """One tick of a ball that the plate holds as the plant's own law says (plant/rolling.py `_give`, `_hold`; its relief over the flat way it rolled): lengths in m
    within, so x, v, D and the pulls (mm) are turned at its two ends."""
    n, h = 4, H / 4
    x, v, N = x / 1e3, v / 1e3, B[rolling.MASS] * 9.80665
    M = B[rolling.MASS] * (1 + B[rolling.KI])
    for i in range(n):
        a = (a0 + (a1 - a0) * (i + 0.5) / n - D / 9810.0 * th2) / 1e3
        fx, fy, given = rolling._give(hits, B, N, x[0], x[1])
        hx, hy = rolling._hold(hits, B, N, given, x[0], x[1], v[0], v[1], h)
        for q in waves:
            c = N * q[3] * math.sin(q[0] * x[0] + q[1] * x[1] + q[2])
            fx, fy = fx + c * q[0], fy + c * q[1]
        v = v + (a + np.array([fx + hx, fy + hy]) / M) * h
        x = x + v * h
    return x * 1e3, v * 1e3


def held(spec):
    """(the plant's slots of the ball `spec` (hw/ballsample.py), its relief seen flat: waves (kx, ky, phase, height), the state of one laid at 0, 0)"""
    ball = resolve(spec)
    B = np.zeros(rolling.FS)
    B[rolling.MASS], B[rolling.KI] = ball.mass, ball.k
    B = np.concatenate([B, rolling.constants(ball)])
    w = B[rolling.RELIEF :].reshape(-1, rolling.ROW)
    hits = np.zeros(rolling.NH)
    hits[rolling.STATE], hits[rolling.AGE] = 1.0, rolling.LAID
    return ball, B, np.column_stack([w[:, 0], w[:, 1], w[:, 3] - w[:, 2] * ball.radius, w[:, 4]]), hits


def stand():
    p = Plant("tennis")
    return p.home, pivot(p), p.tilt_cap


class Sim:
    def __init__(self, job):
        from host.machine.balllag import ball_lag  # noqa: F401 — the build product's; TAU is its value
        seed = job.get("seed", 0)
        self.rng = np.random.default_rng(seed)
        self.job, b = job, {"k": 0.55, "r": 33.5, "els": [(80.0, 1.0), (30.0, 3.0)], "R": 0.0, "c": 1.0, "stick": 0.0, "uneven": 0.0} | job.get("ball", {})
        self.held = None
        if spec := b.get("truth"):
            ball, *self.held = held(spec.format(seed=seed))
            b = b | {"k": ball.k, "r": ball.radius_mm, "uneven": 0.0}
        self.ball, nom = b, BALLS["tennis"]
        home, piv, cap = stand()
        self.home, self.piv, self.cap = np.asarray(home, float), np.asarray(piv, float), cap
        level = np.array([0, 0, 0, *job.get("level", (0.0, 0.0)), 0.0])
        self.level = level
        rig = Plant("tennis").rig
        self.cam, self.spec = Camera(rig), CameraSpec(fps=124.0, latency=job.get("lat", 0.0246), noise_px=job.get("px", 0.3))
        self.center = np.asarray(rig["platform"]["center"], float)
        law = Balancer(nom.k, self.piv, 0.92 * cap, replace(ControlSpec(), **job.get("ctl", {})), lag=TAU)
        law.bound(CrankIK(rig), self.home, A_PLAN, model_for(rig).balance_speed_max)
        self.law = law
        self.host = HostStub(self.home, self.center, job.get("mute"), job.get("pose_late", 0.0), job.get("input_late", 0.0))
        self.mode = Balance(law, nom.k, nom.radius_mm, self.cam, replace(KFSpec(), **job.get("kf", {})), TAU, log=False, base=self.home, cone=TiltCone(self.home, self.piv, cap))
        self.eng = Engine(self.home, self.piv, cap, job.get("eng", "rtbridge")) if job.get("late") is None else None
        n = 1 if self.eng else int(round(job["late"] / H)) + 1
        self.pipe = deque([self.home.copy()] * n, maxlen=n)
        self.els = np.array(b["els"], float).reshape(-1, 2)
        self.i, self.x, self.v, self.e, self.still = 0, np.zeros(2), np.zeros(2), np.zeros((len(self.els), 2)), True
        self.actual, self.told, self.target = self.home.copy(), self.home.copy(), self.home.copy()
        self.a_told = self.a_act = ball_accel(self.home + level, b["k"])
        self.push, self.grip = np.zeros(2), False
        self.frames, self.next_f, self.next_p = deque(), self.rng.uniform(0, 1 / 124), self.rng.uniform(0, 1 / 120)
        self.snaps, self.tape, self.phase, self.ipc = deque(), deque(), int(self.rng.integers(16)), self.rng.uniform(0, 0.002)
        self.D = (1 + nom.k) * nom.radius_mm - (1 + b["k"]) * b["r"]
        self.events = []
        self.tab, self.slow = np.load(b["tab"]) if b.get("tab") else np.zeros((3, 0)), np.zeros(3)
        n, w = 24, np.random.default_rng([seed, 9])  # each wave (kx, ky, height, phase): a force of `uneven` deg rms on each axis
        kk, turn = w.normal(1 / 7.0, 0.03, n), w.uniform(0, 2 * math.pi, n)
        g = G_MM / (1 + b["k"]) * math.radians(b["uneven"])
        self.waves = np.stack([kk * np.cos(turn), kk * np.sin(turn), g * 2 / math.sqrt(n) / kk, w.uniform(0, 2 * math.pi, n)], 1)[: n if b["uneven"] else 0]

    @property
    def t(self):
        return self.i * H

    def at(self, t, fn):
        self.events.append((t, fn))
        self.events.sort(key=lambda e: e[0])

    def _host_pass(self, t):
        due = lambda q: [q.popleft()[1:] for _ in range(sum(1 for a in q if a[0] <= t))]
        self.host.hear(due(self.snaps), due(self.tape))
        while self.frames and self.frames[0].ready <= t:
            self.mode.frame(self.frames.popleft(), self.host)
        pose = np.asarray(self.mode.pose(t, self.host), float)
        if heard is not None:
            heard.ask(self.host.asked, t, pose)
        return pose

    def advance(self, dur):
        rows, b = [], self.ball
        for _ in range(round(dur / H)):
            t = self.t
            while self.events and self.events[0][0] <= t + 1e-9:
                self.events.pop(0)[1](self)
            if t >= self.next_f:
                self.next_f += 1 / 124
                if self.rng.random() > 0.04:
                    pose = self.actual + self.level
                    R = pose_rotation(*pose[3:])
                    c = self.center + pose[:3] + R @ np.array([*self.x, self.cam.plate_top + b["r"]])
                    px = self.cam.project(c, R)
                    d = self.cam.diameter(c, R, b["r"], px) + self.rng.normal(0, self.spec.noise_d_px)
                    self.frames.append(Frame(t, t + self.spec.latency, px + self.rng.normal(0, self.spec.noise_px, 2), self.x.copy(), d_px=d))
            fresh = t >= self.next_p
            if fresh:
                self.next_p += 1 / 120 * self.rng.uniform(0.85, 1.15)
                self.target = self._host_pass(t)
            told = self.eng.step(self.target, fresh) if self.eng else self.pipe[0]
            if not self.eng:
                self.pipe.append(self.target.copy())
            heard = (math.floor((t - self.ipc) / 0.002) + 1) * 0.002 + self.ipc + 0.0003
            self.tape.append((heard, t, told))
            if self.i % 16 == self.phase:
                self.snaps.append((heard, t, told))
            a_told = ball_accel(told + self.level, b["k"])
            self.actual = self.actual + (told - self.actual) * (1 - math.exp(-H / PLAG))
            a_act = ball_accel(self.actual + self.level, b["k"])
            th2 = ((a_told - self.a_told) / H - (a_told - a_act) / PLAG) / PLAG
            if self.grip:
                self.v, self.e, self.still = np.zeros(2), np.zeros_like(self.e), True
            else:
                stick = G_MM / (1 + b["k"]) * math.tan(math.radians(b["stick"]))
                if self.held:
                    self.x, self.v = roll_on(self.x, self.v, self.held[2], *self.held[:2], self.a_act + self.push, a_act + self.push, th2, self.D)
                else:
                    self.x, self.v, self.e, self.still = roll(self.x, self.v, self.e, self.a_act, a_act, th2, b["k"], self.els, float(b["R"]), float(b["c"]), self.D, self.push, max(stick, b["R"]), self.still, self.tab, self.slow, self.waves)
                r = math.hypot(*self.x)
                if r > 130 and self.v @ self.x > 0:
                    u = self.x / r
                    self.v = self.v - 1.5 * (self.v @ u) * u
            self.a_told, self.a_act = a_told, a_act
            self.i += 1
            if self.i % 4 == 0:
                e = self.mode.est.state()
                rows.append((t, *self.x, *self.v, *(self.actual[3:5] + 0), *(e["bias"] if e["ok"] else (np.nan, np.nan)), *self.target[3:5]))
        z = np.array(rows)
        return dict(t=z[:, 0], pos=z[:, 1:3], vel=z[:, 3:5], tilt=z[:, 5:7], bias=z[:, 7:9], cmd=z[:, 9:11])


def cat(logs):
    return {k: np.concatenate([q[k] for q in logs]) for k in logs[0]}


def seconds(tilt):
    """deg: the plate's swing (rms about its mean, both axes) in each whole second."""
    return [float(np.sqrt(((s - s.mean(0)) ** 2).sum(1).mean())) for s in np.split(tilt[: len(tilt) // 200 * 200], len(tilt) // 200)]


def push(s, when, deg, dv, hold=0.1):
    F = dv / hold * np.array([math.cos(math.radians(deg)), math.sin(math.radians(deg))])
    s.at(when, lambda q: setattr(q, "push", F))
    s.at(when + hold, lambda q: setattr(q, "push", np.zeros(2)))


def last_beyond(t, d, mm):
    k = np.flatnonzero(d > mm)
    return 0.0 if not len(k) else None if k[-1] == len(t) - 1 else round(float(t[k[-1]]), 3)


def run(job):
    t0 = time.time()
    s, case, seed, out = Sim(job), job["case"], job.get("seed", 0), dict(job)
    if case == "hold":  # at rest in the middle, a push after 1 s, left alone
        push(s, 1.0, seed * GOLD, 180.0)
        L = s.advance(job.get("T", 18.0))
        q = np.array(seconds(L["tilt"]))[4:]
        out.update(large=round(float((q > 1.5).mean()), 3), usual=round(float(np.median(q)), 3), most=round(float(q.max()), 3), sec=[round(float(x), 2) for x in q], ball=round(float(np.median(np.hypot(*L["pos"][800:].T))), 2))
    elif case == "sway":  # the ball shaken at 2 Hz for 4 s, then left alone: how fast the swing dies (1/s, over the first second and a half)
        s.advance(1.0)
        T, amp = s.t, job.get("shake", 260.0)
        u = np.array([math.cos(seed * 2.4), math.sin(seed * 2.4)])
        for i in range(int(4 / H)):
            s.at(T + i * H, lambda q, i=i: setattr(q, "push", amp * math.sin(2 * math.pi * 2 * i * H) * u))
        s.at(T + 4, lambda q: setattr(q, "push", np.zeros(2)))
        a, L = s.advance(4.0), s.advance(6.0)
        w = lambda z, i, n=100: float(np.sqrt(((z[i : i + n] - z[i : i + n].mean(0)) ** 2).sum(1).mean()))
        q = [w(L["tilt"], i) for i in range(0, 1100, 50)]
        out.update(start=round(w(a["tilt"], len(a["tilt"]) - 100), 2), half=[round(x, 2) for x in q], rate=round(float(np.polyfit(np.arange(5) * 0.25, np.log(np.maximum(q[:5], 1e-3)), 1)[0]), 2))
    elif case == "push":  # at rest in the middle, a push of dv mm/s in 0.1 s
        s.advance(1.5)
        T = s.t
        push(s, T, seed * GOLD, job["dv"])
        L = s.advance(4.0)
        d = np.hypot(*L["pos"].T)
        out.update(far=round(float(d.max()), 1), rail=bool(d.max() >= 120), back=last_beyond(L["t"] - T, d, 20.0), end=round(float(np.median(d[-100:])), 2))
    elif case == "steps":  # to four points in turn, 4 s each: where the ball ends
        far, ends, sett = 0.0, [], []
        s.advance(1.5)
        for i in range(4):
            a, r = math.radians((4 * seed + i) * GOLD), 25.0 + 35.0 * ((4 * seed + i) * 0.6180339887 % 1)
            x = np.array([r * math.cos(a), r * math.sin(a)])
            s.law.set_target(x)
            t = s.t
            L = s.advance(4.0)
            d = np.hypot(*(L["pos"] - x).T)
            ends.append(round(float(np.median(d[-100:])), 2))
            sett.append(last_beyond(L["t"] - t, d, 10.0))
            far = max(far, float(np.hypot(*L["pos"].T).max()))
        out.update(ends=ends, settles=sett, far=round(far, 1))
    elif case == "lean":  # the base leans `lean` deg more from one tick to the next while the ball rests
        s.advance(2.0)
        a = math.radians(seed * GOLD)
        s.level = s.level + np.array([0, 0, 0, job["lean"] * math.cos(a), job["lean"] * math.sin(a), 0])
        t = s.t
        L = s.advance(6.0)
        d = np.hypot(*L["pos"].T)
        out.update(far=round(float(d.max()), 1), back=last_beyond(L["t"] - t, d, 10.0), end=round(float(np.median(d[-100:])), 2))
    elif case == "path":  # a circle
        from control import reference
        path = reference.path(job.get("shape", "circle"), job["rad"], job["per"], job["per"], 4 * job["per"], job.get("drawn", 0))
        s.advance(1.0)
        T = s.t
        s.law.set_path(path, T)
        L = s.advance(3 * job["per"])
        t = L["t"] - T
        z = t >= job["per"]
        e = L["pos"][z] - np.array([path.at(float(q))[0] for q in t[z]])
        out.update(rms=round(float(np.sqrt((e**2).sum(1).mean())), 2), most=round(float(np.hypot(*e.T).max()), 1))
    if s.eng:
        s.eng.close()
    out["wall"] = round(time.time() - t0, 1)
    if job.get("keep"):
        np.savez_compressed(job["keep"], **L)
    return out


def table(jobs, procs):
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context
    with ProcessPoolExecutor(procs, mp_context=get_context("spawn")) as ex:
        yield from ex.map(run, jobs, chunksize=1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("jobs")
    ap.add_argument("-j", type=int, default=4)
    ap.add_argument("-o", required=True)
    a = ap.parse_args()
    jobs, t0 = json.loads(Path(a.jobs).read_text()), time.time()
    with open(a.o, "w") as f:
        for r in table(jobs, a.j):
            f.write(json.dumps(r) + "\n")
            f.flush()
    print(len(jobs), "runs", round(time.time() - t0), "s")
