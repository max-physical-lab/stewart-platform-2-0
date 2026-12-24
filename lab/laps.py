"""Laps: the real path law and filter round a repeated path on the quick ball (ballsim.py), with and without a correction learnt from lap to lap.

    python lab/laps.py JOBS.json [-j N] > runs.jsonl        JOBS: {"paths":[..],"seeds":[lo,hi],"truths":[..],"ways":{name:{..}},"laps":10,"delay":0.0206,...}

The lap memory: the path told to the law is the path asked + c(t), c a Fourier series of the same period (as the path itself is one), so its speed and
acceleration are exact and go through the law's own feed-forward, lead and limits. After Hehn & D'Andrea 2014 and Quan 2020 (frequency-domain ILC, the
correction on the reference of the closed loop)."""
import argparse, json, math, pickle, random, sys, time
from collections import deque
from dataclasses import replace
from pathlib import Path as File
sys.path.insert(0, str(File(__file__).resolve().parent.parent)); sys.path.insert(0, str(File(__file__).resolve().parent))
import numba
import numpy as np
from ballsim import G, params, start, step
from control import balltests
from control.balancer import Balancer, ControlSpec, _clip
from control.estimator import ROLLS, ROLL_S, BallKF, KFSpec, resistance
from control.reference import Path, path
from hw.ball import BALLS
from hw.ballsample import resolve, sample_ball

M = pickle.load(open(File(__file__).parent / "machine.pkl", "rb"))
B = BALLS["tennis"]
HZ, SUB = 800.0, 3
RAIL, RAMP, OFF = 120.0, 3.0, 25.0  # mm; s; mm: a ball this far off its path was pushed (the law's ON_WAY_MM)

# --- paths: (shape, size, lap, handling, s it takes, period) ------------------------------------------------------------------------------------
PATHS = {"F2": ("circle", 60.0, 4.0, "", 0.0), "F6": ("circle", 60.0, 1.8, "", 0.0), "F8": ("circle", 90.0, 1.9, "", 0.0),
         "F10": ("circle", 80.0, 2.5, "stop", 0.8), "F11": ("circle", 80.0, 3.0, "back", 0.8), "F3": ("figure8", 60.0, 4.0, "", 0.0), "F5": ("irregular", 80.0, 7.5, "", 0.0)}


def made(name: str, turn: float, laps: int, halt=None) -> tuple[Path, float]:
    """(the path with `laps` periods at full size, its period). `C60@1.4`: a circle of 60 mm in 1.4 s."""
    if name[0] == "C":
        r, _, T = name[1:].partition("@"); shape, size, lap, do, over = "circle", float(r), float(T), "", 0.0
    else:
        shape, size, lap, do, over = PATHS[name]
    period = {"": lap, "stop": 4.0, "back": 8.0}[do]
    dur = 2 * RAMP + laps * period + (halt[1] if halt else 0.0)
    p = path(shape, size, lap, RAMP, dur, 4 if shape == "irregular" else 0, turn)
    n = 0
    while do and RAMP + 4.0 * (n + 0.5) + 2.0 < dur - RAMP + 0.1:
        at = RAMP + 4.0 * (n + 0.5); n += 1
        p = p.back(at, over) if do == "back" else p.stop(at, at + 1.5, over)
    if halt:
        p = p.stop(halt[0], halt[0] + halt[1], 0.8)
    return p, period


# --- the correction ------------------------------------------------------------------------------------------------------------------------------
@numba.njit(cache=True)
def _s(x):
    if x <= 0: return 0.0, 0.0, 0.0
    if x >= 1: return 1.0, 0.0, 0.0
    y = 1 - x; x3 = x * x * x
    return x3 * x * (35 - 84 * x + 70 * x * x - 20 * x3), 140 * x3 * y * y * y, 420 * x * x * y * y * (1 - 2 * x)


@numba.njit(cache=True)
def _corr(w, old, new, at, over, seg, tau):
    """(z, z', z'') of the correction at tau: old -> new over `over` about `at`; seg rows: on, s, off, s, shift"""
    P = V = A = 0j
    for q in seg:
        on, don, ddon = _s((tau - q[0]) / q[1] + 0.5)
        of, dof, ddof = _s((tau - q[2]) / q[3] + 0.5)
        if on == 0.0 or of == 1.0: continue
        don, ddon, dof, ddof = don / q[1], ddon / q[1] ** 2, dof / q[3], ddof / q[3] ** 2
        e = on * (1 - of); de = don * (1 - of) - on * dof; dde = ddon * (1 - of) - 2 * don * dof - on * ddof
        t = tau - q[4]
        s, ds, dds = _s((tau - at) / over + 0.5)
        ds, dds = ds / over, dds / over**2
        p = v = a = 0j
        for i in range(len(w)):
            z = complex(math.cos(w[i] * t), math.sin(w[i] * t)); d = new[i] - old[i]; c = old[i] + s * d; iw = 1j * w[i]
            p += c * z; v += (c * iw + ds * d) * z; a += (c * iw * iw + 2 * ds * d * iw + dds * d) * z
        P += e * p; V += de * p + e * v; A += dde * p + 2 * de * v + e * a
    return P, V, A


class Corr:
    def __init__(self, period, H, dur, halt=None, fade=True):
        self.k = np.arange(-H, H + 1); self.w = 2 * math.pi * self.k / period
        self.old, self.new = np.zeros(2 * H + 1, complex), np.zeros(2 * H + 1, complex)
        self.sw, self.over = -9.0, 1.0
        end = (dur - RAMP / 2, RAMP)
        begin = (RAMP / 2, RAMP)  # (it grows and shrinks with the path)
        self.seg = np.array([[*begin, *end, 0.0]])  # (a memory that runs on the clock)
        if halt and fade:  # one that knows where on its path the ball is: gone while it stands, on from there after
            a, d = halt; self.seg = np.array([[*begin, a, 0.8, 0.0], [a + d, 0.8, *end, d]])

    def at(self, tau): return _corr(self.w, self.old, self.new, self.sw, self.over, self.seg, float(tau))

    def now(self, tau):  # the coefficients in force
        return self.old + _s((tau - self.sw) / self.over + 0.5)[0] * (self.new - self.old)


class Told(Path):
    """The path asked + the correction: what the law is told."""

    def at(self, tau, kicked=True):
        r, v, a = Path.at(self, tau, kicked)
        p, q, b = self.corr.at(tau)
        return r + (p.real, p.imag), v + (q.real, q.imag), a + (b.real, b.imag)


def told(p: Path, corr: Corr) -> Told:
    t = object.__new__(Told); t.__dict__.update(p.__dict__); t.__dict__["corr"] = corr
    return t


# --- the learners --------------------------------------------------------------------------------------------------------------------------------
class Lap:
    """Learns c from the camera's frames. kind `batch`: a whole period is read, then c goes over to c − γ·E; `cont`: every frame moves c by its share of γ·E."""

    def __init__(self, o, p: Path, period, law, halt=None, seed_c=None):
        self.o, self.p, self.T, self.law = o, p, period, law
        self.H = max(1, int(math.floor(o.get("fmax", 2.0) * period + 1e-9)))
        self.c = Corr(period, self.H, p.duration, halt, o.get("fade", True))
        if seed_c is not None:
            self.c.old = self.c.new = seed_c.copy()
        self.L = np.array([o.get("lead", 0.0) * w for w in self.c.w])
        self.halt, self.win, self.fr, self.n, self.last, self.log = halt, RAMP, [], 0, None, []
        self.bad, self.best, self.J0 = 0, None, None
        self.end = p.duration - RAMP
        t = np.linspace(RAMP, RAMP + period, 129); self.base = (t, *p.at(t)[1:]) if not halt else None
        self.cap = o.get("bound", 25.0)
        self.top, self.prev, self.turn = 0.0, math.inf, RAMP + period  # cont: the farthest off in this lap, in the one before, and when this one ends
        if o["kind"] == "probe": self.c.old[self.H + o["k"]] = 0; self.c.new[self.H + o["k"]] = o["amp"]; self.c.sw = RAMP + 1.0

    def shift(self, tau):  # (the memory's clock: s the path has stood, or None while it stands)
        if not self.halt or not self.o.get("fade", True) or tau < self.halt[0] - 0.5: return 0.0
        return self.halt[1] if tau > self.halt[0] + self.halt[1] + 1.0 else None

    def limited(self, c, was):
        """c bounded: its size, and the tilt and tilt rate of the lap it makes (less of the step where they do not fit)"""
        t = np.linspace(0, self.T, 65); Z = np.exp(1j * np.outer(t, self.c.w))
        most = np.abs(Z @ c).max()
        if most > self.cap: c = c * (self.cap / most)
        if self.base is None: return c
        tb, _, ab = self.base; Zb = np.exp(1j * np.outer(tb, self.c.w)); ab = ab[:, 0] + 1j * ab[:, 1]
        jb = np.gradient(ab, tb)
        for lam in (1.0, 0.75, 0.5, 0.25, 0.0):
            q = was + lam * (c - was)
            a = ab + Zb @ (q * (1j * self.c.w) ** 2); j = jb + Zb @ (q * (1j * self.c.w) ** 3)
            room = np.interp(np.abs(a), self.law.limits.rho[:-1], self.law.limits.rate[1:])
            if np.abs(a).max() <= 0.97 * self.law.a_cap and (np.abs(j) <= np.maximum(self.o.get("room", 1.0) * room, 1.001 * np.abs(jb))).all(): return q
        return was

    def frame(self, tau, now, xy):
        """A frame exposed at tau, read at `now` (both s of the path)"""
        if tau < RAMP or now > self.end: return
        sh = self.shift(tau)
        if sh is None: self.fr, self.win = [], None; return
        ph = tau - sh
        d = np.asarray(xy) - Path.at(self.p, tau)[0]; e = complex(*d)
        if self.o["kind"] == "probe": return
        if self.o["kind"] == "cont": return self._cont(tau, ph, e)
        if self.win is None: self.win = tau + 0.3
        if tau < self.win: return
        self.fr.append((ph, e, tau))
        if tau - self.win < self.T: return
        t, z = np.array([f[0] for f in self.fr]), np.array([f[1] for f in self.fr])
        Z = np.exp(1j * np.outer(t, self.c.w)); E = np.linalg.lstsq(Z, z, rcond=None)[0]
        J, top = math.sqrt(np.mean(np.abs(z) ** 2)), np.abs(z).max()
        self.log.append(round(J, 2)); self.fr = []
        c = self.c.now(now)
        if self.J0 is None: self.J0 = J
        g = self.o.get("g", [0.8, 0.5, 0.5, 0.3]); g = g[min(self.n, len(g) - 1)]
        if self.o.get("guard", True):
            off = top > OFF and top > 1.5 * (self.last or 1e9)  # (this lap is not like the one before)
            worse = self.best is not None and J > max(1.5 * self.best, self.best + 3.0)
            self.bad = self.bad + 1 if (off or worse) else 0
            if self.bad == 1: self.win = now; return  # one odd lap: kept as it is, not learnt from
            if self.bad >= 2:  # what is known no longer holds: away with it
                self.log.append("drop"); self.bad, self.best, self.n, self.last = 0, None, 0, None
                return self._go(np.zeros_like(c), c, now)
            self.best = J if self.best is None else min(self.best, J)
        self.last = top; self.n += 1
        self._go(self.limited(c - g * E * np.exp(1j * self.L), c), c, now)

    def _go(self, new, was, now):
        over = self.o.get("over", 1.0)
        self.c.old, self.c.new, self.c.sw, self.c.over = was, new, now + 0.02 + over / 2, over
        self.win = now + 0.02 + over + self.o.get("settle", 0.3)

    def _cont(self, tau, ph, e):
        dt = 0.0 if self.last is None else min(tau - self.last, 0.02); self.last = tau
        if tau > self.turn: self.prev, self.top, self.turn = max(self.top, 1.0), 0.0, tau + self.T
        if abs(e) > max(OFF, 1.5 * self.prev) and self.o.get("guard", True): self.win = tau + 0.7  # a push: not the lap's
        else: self.top = max(self.top, abs(e))
        if self.win is not None and tau < self.win: return
        g = self.o.get("g", 0.6)
        c = self.c.new - g * dt / self.T * e * np.exp(-1j * self.c.w * ph + 1j * self.L)
        t = np.linspace(0, self.T, 33)
        most = np.abs(np.exp(1j * np.outer(t, self.c.w)) @ c).max() if self.n % 20 == 0 else 0.0
        self.n += 1
        if most > self.cap: c = c * (self.cap / most)
        self.c.old = self.c.new = c


class Two:
    """The correction as two numbers instead of a memory (ILC with basis functions, van de Wijdeven & Bosgra 2010): the path is told `late` s ahead of time
    and `short` more of its bend: r(t + late) + short·r̈(t + late)/w². They fit any path, so nothing is dropped when it changes."""
    H = 1; h = 0.01

    def __init__(self, p, period): self.p, self.w2, self.new, self.k = p, (2 * math.pi / p.lap) ** 2, np.zeros(2), None

    def at(self, tau):
        late, short = self.new
        r0, v0, a0 = Path.at(self.p, tau); r, v, a = Path.at(self.p, tau + late); b, c = Path.at(self.p, tau + late - self.h)[2], Path.at(self.p, tau + late + self.h)[2]
        q = short / self.w2
        d = r + q * a - r0, v + q * (c - b) / 2 / self.h - v0, a + q * (c - 2 * a + b) / self.h**2 - a0
        return tuple(complex(*x) for x in d)


class Learn2:
    """Learns the two from every camera frame: each goes against the share of the error along its own direction, over `tau` s."""
    LATE, SHORT, MOST = (-0.03, 0.1), (-0.2, 0.2), 15.0  # s, 1, mm: the most one frame may say

    def __init__(self, o, p, period, law, halt=None, seed_c=None):
        self.o, self.p, self.c, self.log, self.last, self.H, self.k = o, p, Two(p, period), [], None, 1, None
        if seed_c is not None: self.c.new = seed_c.copy()
        self.m = np.array([1e4, 1e2])  # mm²/s², mm²: the size of the two directions, a running mean

    def frame(self, tau, now, xy):
        if tau < RAMP / 2 or now > self.p.duration - RAMP / 2: self.last = tau; return
        dt = min(tau - (self.last if self.last is not None else tau), 0.02); self.last = tau
        r, v, a = Path.at(self.p, tau); e = np.asarray(xy) - r; n = math.hypot(*e)
        if n > self.MOST: e = e * (self.MOST / n)
        b = a / self.c.w2; T = self.o.get("tau", 6.0)
        self.m += dt / 2.0 * (np.array([v @ v, b @ b]) - self.m)
        c = self.c.new - dt / T * np.array([e @ v, e @ b]) / np.maximum(self.m, (1e3, 1e2))
        self.c.new = np.array([min(max(c[0], self.LATE[0]), self.LATE[1]), min(max(c[1], self.SHORT[0]), self.SHORT[1])])


# --- the rival: two numbers of the ball, live: its resistance and how much it accelerates ---------------------------------------------------------
A0 = 500.0  # mm/s²: the scale of the regressor
GAIN = (1.55 / 2.13 - 1, 1.55 / 1.4 - 1)  # k of any ball (hw/ballsample.py RANGES) against the tennis ball's


class TwoKF(BallKF):
    """BallKF that also learns the gain: what the tilt does not explain = lean + roll·(against the motion) + gain·a."""

    def _forget_roll(self):
        super()._forget_roll(); self.gain, self.rolls = 0.0, False; self.S, self.y = np.zeros((4, 4)), np.zeros(4); self.a_in = np.zeros(2)

    def predict(self, t, a, rolls=False):
        self.a_in = np.asarray(a, float); self.rolls = rolls
        g = self.gain if rolls else 0.0
        super().predict(t, a * (1 + g), rolls)

    def _learn_roll(self, x, dt):
        vx, vy = float(x[0, 1]), float(x[1, 1]); s = math.hypot(vx, vy)
        if s < ROLLS or not self.rolls: return
        u = np.array([-vx / s, -vy / s]); a = self.a_in / A0
        m = x[:, 2] + self.told * u + self.gain * self.a_in
        X = np.array([[1, 0, u[0], a[0]], [0, 1, u[1], a[1]]])
        keep = math.exp(-dt / ROLL_S)
        self.S, self.y = keep * self.S + dt * X.T @ X, keep * self.y + dt * X.T @ m
        th = np.linalg.solve(self.S + np.diag([1e-6, 1e-6, 0.3, 0.3]), self.y)
        self.roll = min(max(th[2], 0.0), self.spec.roll_max); self.gain = min(max(th[3] / A0, GAIN[0]), GAIN[1])

    def state(self):
        st = super().state()
        if st["ok"]: st["gain"], st["free"] = (self.gain if self.rolls else 0.0), self.x[:, 2].copy()
        return st


class Known(TwoKF):
    """Told the ball's true resistance and gain: the most any estimate of them could give."""

    def __init__(self, k, ball):
        self.true = G / (1 + ball.k) * ball.roll / ball.radius, (1 + k) / (1 + ball.k) - 1
        super().__init__(k)

    def _forget_roll(self): super()._forget_roll(); self.roll, self.gain = self.true
    def _learn_roll(self, x, dt): pass


class GainLaw(Balancer):
    """The path law for a ball that accelerates (1 + gain) times as much as thought."""

    def _want(self, t, est):
        if self.path is None or not est.get("gain"): return super()._want(t, est)
        self._way(t, est); way = self.way
        if not isinstance(way, Path): return super()._want(t, est)
        g, b, tau, tld, K = 1 + est["gain"], est["free"], t - self.way_t0, est["told"], self.K
        r, rd = way.at(tau)[:2]
        f = [(at[2] - resistance(at[1], tld) - b) / g for at in (way.at(tau + self.lag + n / self.omega) for n in range(3))]
        return _clip(f[2] - ((K[0] * (est["pos"] - r) + K[1] * (est["vel"] - rd)) / g + K[2] * (self.x1 - f[1]) + K[3] * (self.a - f[0])), self.a_cap)


# --- one run -------------------------------------------------------------------------------------------------------------------------------------
def truth_of(spec: str, seed: int):
    if spec == "rand": return sample_ball(1000 + seed)
    if spec == "free": return replace(B, give=0.0, relief=0.0, prompt=0.0, roll=2e-5, roll_s=0.0)  # nothing that repeats
    if spec == "rough": return replace(B, give=0.0, relief=0.05, prompt=0.0, roll=2e-5, roll_s=0.0, relief_seed=float(seed))  # only what does not
    return replace(resolve(spec), relief_seed=float(seed))


def slope(seed: int, deg: float):
    """The plate's own unevenness: its slope by place, sd `deg` a axis, over 40 mm (ASSUMED: nothing of it is measured)"""
    if not deg: return None
    r = np.random.default_rng([seed, 78]); n, L = 12, 40.0
    K = r.normal(0, 1 / L, (n, 2)); f = r.uniform(0, 2 * math.pi, n); A = math.tan(math.radians(deg)) * L * math.sqrt(2 / n)
    return lambda x, y: (A * np.sin(K @ (x, y) + f)) @ K


def fly(j: dict) -> dict:
    seed, way = j["seed"], j["way"]
    rng0 = np.random.default_rng([seed, 1, 0])
    lev = rng0.uniform(-1.5, 1.5, 2) if j.get("level", True) else np.zeros(2)
    latency, noise = float(rng0.uniform(10, 40)) / 1000, float(rng0.uniform(0.2, 1.0)) / M["px_mm"]
    ball = truth_of(j["truth"], seed); Pm, waves = params(ball, 3e-4)
    est_kind = way.get("est", "law")
    kf = {"law": BallKF, "two": TwoKF, "none": lambda k: BallKF(k, KFSpec(roll_max=0.0)), "known": lambda k: Known(k, ball)}[est_kind]
    law = (GainLaw if est_kind in ("two", "known") else Balancer)(B.k, M["c"], M["cone"], ControlSpec(), lag=way.get("tell", M["lag"]))
    law.shape(M["limits"].omega, M["limits"].w_cap); law.limits = M["limits"]
    est = kf(B.k); trap, N = j.get("trap"), j["laps"]
    draw = random.Random(f"{j['path']}/{seed}"); turn = draw.uniform(0, 2 * math.pi); r2 = np.random.default_rng([seed, 31])
    halt = None
    if trap == "halt":
        period = made(j["path"], 0, 1)[1]; halt = (RAMP + (6 + float(r2.uniform(0, 1))) * period, 1.5)
    sets = [(turn, N, j["path"])]
    if trap == "place": sets.append((turn + float(r2.uniform(0.5, 2 * math.pi - 0.5)), 5, j["path"]))
    if trap == "then": sets.append((turn, 5, j["then"]))
    rng = np.random.default_rng([seed, 5]); s = start(0.0, 0.0, seed)
    n_lev = np.array([math.sin(math.radians(lev[1])), -math.sin(math.radians(lev[0]))])
    to_n, dt, lag, thought = (1 + B.k) / G, 1 / HZ, M["lag"], way.get("tell", M["lag"])
    dr = lambda b: ((1 + b.k) * b.radius - (1 + B.k) * B.radius) * 1e3 / (1 + b.k)
    piv, rough = dr(ball), slope(seed, j.get("plate", 0.0))
    a_exp, a_cmd, a_plate, w_plate = np.zeros(2), np.zeros(2), np.zeros(2), np.zeros(2)
    cmds, frames = deque([np.zeros(2)] * max(1, round(j.get("delay", 0.0206) * HZ))), deque()
    next_f, t, i = float(rng.uniform(0, 1 / 120)), 0.0, 0
    learner = p = t0 = since = None; waits = 0.0; keep_c = None; event = None; todo = list(sets); done = []; rows = []; trace = []
    out = {"path": j["path"], "seed": seed, "truth": j["truth"], "way": j["name"], "trap": f"then {j['then']}" if trap == "then" else trap, "k": round(ball.k, 2), "rho": round(G / (1 + ball.k) * ball.roll / ball.radius), "rail": None}
    while t < 400:
        cmds.append(a_cmd.copy()); u = cmds.popleft()
        a_new = a_plate + (u - a_plate) * (1 - math.exp(-dt / lag)); w_new = (a_new - a_plate) / dt
        nn = -piv * (w_new - w_plate) / dt * to_n; a_mid = (a_new + a_plate) / 2; a_plate, w_plate = a_new, w_new
        n = a_mid * to_n + n_lev
        if rough: n = n + rough(s[0], s[1])
        step(s, Pm, waves, n[0], n[1], nn[0], nn[1], dt / SUB, SUB)
        i += 1; t = i * dt
        while t >= next_f:
            frames.append((t, t + latency, s[:2] + rng.normal(0, noise, 2))); next_f += 1 / 120
        est.predict(t, a_exp, law.path is not None)
        a_exp = a_exp + (a_cmd - a_exp) * (1 - math.exp(-dt / thought))
        while frames and frames[0][1] <= t:
            f = frames.popleft(); est.correct(f[0], f[2])
            if learner and t0 is not None: learner.frame(f[0] - t0, t - t0, f[2])
        st = est.state()
        if t0 is None:  # at rest at the centre, then the path begins
            near = st["ok"] and math.hypot(*st["pos"]) <= 20
            since = (since or t) if near else None
            if near and t - since >= 0.5 + (0.5 if done else 0.0):
                tn, laps, which = todo.pop(0); p, T = made(which, tn, laps, halt); t0 = t
                if way.get("lap"):
                    c0 = None
                    if done and way["lap"].get("carry") and keep_c is not None:
                        c0 = turned(keep_c, learner.c.k, tn - sets[0][0]) if way["lap"]["carry"] == "place" and learner.c.k is not None else keep_c
                    learner = (Learn2 if way["lap"]["kind"] == "two" else Lap)(way["lap"], p, T, law, halt, c0); law.set_path(told(p, learner.c), t0)
                else: law.set_path(p, t0)
                if trap in ("swap", "push"): event = t0 + RAMP + (6 + float(r2.uniform(0, 1))) * T
            elif t - waits > 15: out["rail"] = "no start"; break
        if event is not None and t >= event:
            if trap == "swap": ball = sample_ball(5000 + seed); Pm, waves = params(ball, 3e-4); piv = dr(ball); out["k2"] = round(ball.k, 2)
            else: th = float(r2.uniform(0, 2 * math.pi)); s[2] += 150 * math.cos(th); s[3] += 150 * math.sin(th)
            event = None
        law(t, st); a_cmd = law.a
        r = math.hypot(s[0], s[1])
        if t0 is not None:
            tau = t - t0; an = math.hypot(*a_cmd); g = Path.at(p, tau)[0] if i % 4 == 0 else None
            if g is not None: rows.append((len(done), tau, s[0] - g[0], s[1] - g[1], r, an, math.hypot(*law.w), law.rate_at(an, dt)))
            if j.get("trace") and i % 32 == 0: trace.append([round(float(x), 1) for x in (tau * 10, *(s[:2] - Path.at(p, tau)[0]), r, an, math.hypot(*law.w) / law.rate_at(an, dt) * 100, est.roll, *(est.x[:, 2] if est.x is not None else (0, 0)))])
        if r >= RAIL: out["rail"] = round(t - (t0 if t0 is not None else 0.0), 2); break
        if t0 is not None and tau > p.duration + 0.2:
            if learner: keep_c = learner.c.new.copy()
            done.append(1); t0 = since = None; waits = t
            if not todo: break
    R = np.array(rows) if rows else np.zeros((0, 8)); T = made(j["path"], 0, 1)[1]
    out["sets"] = []
    for q, (_, laps, which) in enumerate(sets):
        w = R[R[:, 0] == q]; L = []; T = made(which, 0, 1)[1]
        for n in range(laps + (1 if halt else 0)):
            x = w[(w[:, 1] >= RAMP + n * T) & (w[:, 1] < RAMP + (n + 1) * T)]
            if len(x) < 0.98 * T * HZ / 4: L.append(None); continue
            e = np.hypot(x[:, 2], x[:, 3]); L.append((round(float(np.sqrt((e**2).mean())), 2), round(float(e.max()), 1)))
        out["sets"].append(L)
    T = made(j["path"], 0, 1)[1]; out["on"] = len(done); w = R[(R[:, 0] == 0) & (R[:, 1] < RAMP)]
    if len(w): out["ramp"] = [round(float(np.hypot(w[:, 2], w[:, 3]).max()), 1), round(float((w[:, 6] > 0.97 * w[:, 7]).mean()), 2)]
    w = R[(R[:, 0] == 0) & (R[:, 1] >= RAMP)]
    if len(w):
        to_deg = lambda a: math.degrees(math.asin(min(1.0, a * to_n)))
        out["tilt"] = round(to_deg(w[:, 5].max()), 1); out["rate"] = round(float(w[:, 6].max()) * to_n * 180 / math.pi); out["rate_use"] = round(float((w[:, 6] / w[:, 7]).max()), 2)
        out["at_limit"] = round(float((w[:, 6] > 0.97 * w[:, 7]).mean()), 3); out["out"] = round(float(w[:, 4].max()), 1)
        n0, n1 = max(3, N - 7), N; m = round(T * HZ / 4); a = np.searchsorted(w[:, 1], RAMP + n0 * T); E = w[a:, 2] + 1j * w[a:, 3]; c = min(len(E) // m, n1 - n0)
        if c >= 3 and not trap:
            E = E[: c * m].reshape(c, m); mean = E.mean(0); out["same"] = round(float(np.sqrt((np.abs(mean) ** 2).mean())), 2); out["other"] = round(float(np.sqrt((np.abs(E - mean) ** 2).mean() * c / (c - 1))), 2)
            F = np.fft.fft(mean) / m * np.exp(-2j * math.pi * np.fft.fftfreq(m, 1 / m) * (RAMP + n0 * T) / T); out["E"] = [[round(float(F[q].real), 3), round(float(F[q].imag), 3)] for q in range(-6, 7)]
    if trace: out["trace"] = trace[:: max(1, j["trace"])]
    out["roll"] = round(est.roll); out["gain"] = round(getattr(est, "gain", 0.0), 3)
    if learner and way["lap"]["kind"] == "two": out["learnt"], out["size"], out["c"] = [], round(float(max(abs(learner.c.at(RAMP + x)[0]) for x in np.linspace(0, T, 33))), 1), [round(1e3 * learner.c.new[0], 1), round(learner.c.new[1], 3)]
    elif learner: out["learnt"] = learner.log[:40]; out["size"] = round(float(np.abs(np.exp(1j * np.outer(np.linspace(0, T, 65), learner.c.w)) @ learner.c.new).max()), 1); out["c"] = [round(float(abs(z)), 1) for z in learner.c.new[learner.H - min(3, learner.H): learner.H + min(3, learner.H) + 1]]
    return out


def turned(c, k, by):
    """The correction of a circle for the same circle begun `by` rad further on: at each place the same shift. z(t) = R(place)·…: a circle begun `by` on is at t where the
    first is at t + by/ω, so c_k -> c_k·e^{ik·by}."""
    return c * np.exp(1j * k * by)


def jobs_of(J):
    lo, hi = J["seeds"]
    return [{**{k: J[k] for k in ("laps", "delay", "trap", "plate", "level", "then", "trace") if k in J}, "path": p, "truth": tr, "seed": s, "name": n, "way": w}
            for p in J["paths"] for tr in J["truths"] for s in range(lo, hi + 1) for n, w in J["ways"].items()]


def safe(j):
    if time.time() > j["till"]: return {"path": j["path"], "seed": j["seed"], "truth": j["truth"], "way": j["name"], "trap": j.get("trap"), "late": True}
    try: return fly(j)
    except Exception:
        import traceback
        return {"path": j["path"], "seed": j["seed"], "truth": j["truth"], "way": j["name"], "trap": j.get("trap"), "error": traceback.format_exc()[-600:]}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("jobs"); ap.add_argument("-j", type=int, default=4); ap.add_argument("-t", type=float, default=270, help="s: no more is begun after it"); a = ap.parse_args()
    J = json.loads(a.jobs) if a.jobs.lstrip().startswith(("{", "[")) else json.load(open(a.jobs)); J = J if isinstance(J, list) else [J]
    from multiprocessing import get_context
    t0 = time.time(); todo = [{**j, "till": t0 + a.t} for x in J for j in jobs_of(x)]
    with get_context("spawn").Pool(a.j) as ex:
        for r in ex.imap(safe, todo, chunksize=1): print(json.dumps(r), flush=True)
    print(json.dumps({"took": round(time.time() - t0), "runs": len(todo)}), flush=True)
