"""What the ball does that the filter's model misses, split into what it depends on, learnt while it rolls (lab)."""
import math, numpy as np
from collections import deque
from control.estimator import BallKF, KFSpec
from control.balancer import Balancer, at_rest, _clip, ControlSpec

OPT = dict(on=("rho", "late", "gain"), T=8.0, prior=0.3, lo=30.0, hi=60.0, vs=15.0, rho_max=400.0, late_max=0.06, gain_max=0.35, fixed=None, filt=True, law=True, ramp="gate", vff=15.0)

def fade(s, o):
    if o["ramp"] == "gate": return min(1.0, max(0.0, (s - o["lo"]) / (o["hi"] - o["lo"])))
    return s / math.sqrt(s * s + o["vs"] ** 2)

def against(v, o):
    """the unit pull against v, faded out where the ball is slow"""
    s = math.hypot(v[0], v[1])
    return -v * (fade(s, o) / s) if s > 1e-9 else v * 0.0

def planned(v, o):
    return -v / math.sqrt(v[0] * v[0] + v[1] * v[1] + o["vff"] ** 2)

class RollKF(BallKF):
    opt = OPT
    def __init__(self, k, spec=KFSpec()):
        super().__init__(k, spec); self.th = np.zeros(3)  # rho mm/s², late s, gain
        self.A = np.zeros((5, 5)); self.y = np.zeros(5); self.ins = deque(); self.last = None
        o = self.opt; w = o["prior"]
        self.W = np.diag([0.1, 0.1, w, w * 3000.0**2, w * 1500.0**2]); self.told = np.zeros(2); self.n = 0
        if o["fixed"]: self.th[:] = o["fixed"]
    def model(self, t, a):
        """what the learnt terms add to the input a at t"""
        o = self.opt; rho, late, gain = self.th
        b = a
        if late > 0 and self.ins:
            q = self.ins; want = t - late
            for (t1, a1) in reversed(q):
                if t1 <= want: b = a1; break
            else: b = q[0][1]
        return b * (1 + gain) - a + (rho * against(self.x[:, 1], o) if self.x is not None else 0.0)
    def predict(self, t, a):
        o = self.opt; dt = t - self.t; self.ins.append((self.t, a.copy()))
        while self.ins and self.ins[0][0] < t - 0.15: self.ins.popleft()
        if self.x is None or not o["filt"]: self.told = np.zeros(2); super().predict(t, a); return
        self.told = np.asarray(self.model(self.t, a), float) + 0.0
        if dt > 0 and o["fixed"] is None: self.learn(a, dt)
        super().predict(t, a + self.told)
    def learn(self, a, dt):
        o = self.opt; v = self.x[:, 1]; s = math.hypot(*v)
        # the input's change over the last 25 ms
        q = self.ins; w = None
        for (t1, a1) in reversed(q):
            if self.t - t1 >= 0.02: w = (a - a1) / (self.t - t1); break
        if w is None or s < o["hi"]: return
        self.n += 1
        if self.n % 8: return
        dt = 8 * dt; B = self.x[:, 2] + self.told; f = math.exp(-dt / o["T"]); self.A *= f; self.y *= f
        for i in range(2):
            phi = np.zeros(5); phi[i] = 1; phi[2] = -v[i] / s; phi[3] = -w[i]; phi[4] = a[i]
            self.A += dt * np.outer(phi, phi); self.y += dt * phi * B[i]
        keep = [0, 1] + [i + 2 for i, n in enumerate(("rho", "late", "gain")) if n in o["on"]]
        M = (self.A + self.W)[np.ix_(keep, keep)]; x = np.zeros(5); x[keep] = np.linalg.solve(M, self.y[keep])
        self.th = np.array([min(max(x[2], 0.0), o["rho_max"]), min(max(x[3], 0.0), o["late_max"]), min(max(x[4], -o["gain_max"]), o["gain_max"])])
    def state(self):
        d = super().state()
        if d["ok"]: d["bias"] = d["bias"] + (self.told if self.opt["filt"] else 0.0); d["th"] = self.th; d["told"] = self.told
        return d
    def restart(self):
        super().restart()

class RollLaw(Balancer):
    opt = OPT
    def _want(self, t, est):
        o = self.opt; th = est.get("th")
        if th is None or not o["law"]: return super()._want(t, est)
        self._way(t, est); way = self.way
        if way is None: return super()._want(t, est)
        rho, late, gain = th; tau = t - self.way_t0; r, rd = way.at(tau)[:2]
        b = est["bias"] - est["told"]
        f = []
        for n in range(3):
            _, v, a = way.at(tau + self.lag + late + n / self.omega)[:3]
            f.append((a - rho * planned(v, o)) / (1 + gain))
        K = self.K; e = est["pos"] - r; b = b / (1 + gain)
        u = f[2] - b - (K[0] * e + K[1] * (est["vel"] - rd) + K[2] * (self.x1 + b - f[1]) + K[3] * (self.a + b - f[0]))
        return _clip(u, self.a_cap)
