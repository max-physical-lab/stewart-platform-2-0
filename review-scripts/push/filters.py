"""Prototype filters (numpy, slow): one class, its forces chosen by a spec string 'key=value,...'.
  acc, bw     white acceleration and the bias walk (KFSpec's when absent)
  sig, tau    a short force: first-order Gauss-Markov acceleration of 1 sigma `sig` mm/s2 and time constant `tau` s (Singer); the law does not read it
  roll, v0    the ball's rolling resistance `roll` mm/s2 against its speed, v/sqrt(v2 + v0^2), in the input model
  still, vs   'does not obey the plate': below `vs` mm/s under a pull of more than `still` mm/s2 the bias does not walk (scaled by speed/vs)
  nis, up     a frame whose innovation is past `nis` sigma^2: speed variance + up^2, the bias kept out of that update
  lim         the bias itself (the state) is cut at `lim`; with `up` and no `nis` the speed variance grows by up^2 at each cut
  hold, vs    below `vs` mm/s under a plate that pulls more than `hold` mm/s2 a frame does not touch the bias
  rbw, vs, lean, hand   the walk of the bias while a ball stays put under a leaning plate
  react, vs   the bias the law reads of a ball at rest: what cancels the pull (at most `react`), gone as it moves
  cap         the bias the law reads is cut at `cap`
"""
import math
import numpy as np
from collections import deque
from control.estimator import BallKF, KFSpec, HISTORY
def make(text, law):
    o = {k: float(v) for k, v in (x.split("=") for x in text.split(","))}
    class F(GKF): opt = o
    return F
class GKF(BallKF):
    opt = {}
    def __init__(s, k, spec=KFSpec()):
        super().__init__(k, spec); o = s.opt; s.acc, s.bw = o.get("acc", spec.accel), o.get("bw", spec.bias_walk); s.sing = "sig" in o; s.n = 4 if s.sing else 3; s.cool = -1.
    def mats(s, dt):
        n = s.n; F = np.eye(n); h = dt * dt / 2; F[0, 1] = dt; F[0, 2] = h; F[1, 2] = dt; Q = np.zeros((n, n)); a2 = s.acc**2; Q[0, 0], Q[0, 1], Q[1, 0], Q[1, 1] = a2 * h * h / dt, a2 * h, a2 * h, a2 * dt; Q[2, 2] = s.bw**2 * dt
        if s.sing: f = math.exp(-dt / s.opt["tau"]); F[0, 3], F[1, 3], F[3, 3] = h, dt, f; Q[3, 3] = s.opt["sig"]**2 * (1 - f * f)
        return F, Q
    def stepn(s, x, P, a, dt):
        F, Q = s.mats(dt); o = s.opt; v = x[:, 1]; a0 = a
        if "roll" in o: a = a - o["roll"] * v / math.sqrt(v @ v + o.get("v0", 15.)**2)
        if "still" in o:
            pull = a + x[:, 2]; g = min(1., math.hypot(*v) / o.get("vs", 15.)) if math.hypot(*a) > o["still"] else 1.; Q[2, 2] *= g
        if "rbw" in o:  # a ball that a leaning plate does not move: what holds it is unknown, so the bias may be anything (up to `hand` of pull: past it a hand holds it)
            g = max(0., 1. - math.hypot(*v) / o.get("vs", 15.)); m = math.hypot(*a0); g *= min(1., max(0., 2 * m / o.get("lean", 120.) - 1.)) if o.get("lean", 120.) > 0 else 1.
            if m > o.get("hand", 1e9): g = 0.
            Q[2, 2] = (s.bw**2 + g * (o["rbw"]**2 - s.bw**2)) * dt
        x = x @ F.T; x[:, 0] += a * dt * dt / 2; x[:, 1] += a * dt; return x, F @ P @ F.T + Q
    def predict(s, t, a):
        if t < s.t - 1e-12: raise ValueError
        if t > s.t:
            s.hist.append((s.t, None if s.x is None else s.x, None if s.x is None else s.P, a.copy()))
            if s.x is not None: s.x, s.P = s.stepn(s.x, s.P, a, t - s.t)
            while s.hist and s.hist[0][0] < t - HISTORY: s.hist.popleft()
        s.t = t
    def _correct(s, tm, xy):
        sp, n, o = s.spec, s.n, s.opt; hist = list(s.hist); i = None
        for j in range(len(hist) - 1, -1, -1):
            if hist[j][0] <= tm: i = j; break
        if i is None and s.x is not None: return
        s.seen = max(s.seen, tm)
        if sp.adapt > 0: s._noise(tm, xy)
        a = hist[i][3] if i is not None else np.zeros(2)
        if s.x is None or i is None or hist[i][1] is None:
            x = np.zeros((2, n)); x[:, 0] = xy; d = [sp.meas_mm**2, sp.v0**2, sp.b0**2] + ([o["sig"]**2] if s.sing else []); P = np.diag(d)
        else:
            t0, x, P, _ = hist[i]
            if tm > t0: x, P = s.stepn(x, P, a, tm - t0)
            R = s._noise_var(); S = P[0, 0] + R; nu = xy - x[:, 0]
            if "nis" in o and (nu @ nu) / S > o["nis"]:
                P = P.copy(); P[1, 1] += o["up"]**2; K = P[:, 0] / S; K2 = K.copy(); K2[2] = 0.; Pn = P - np.outer(K, P[0, :]) - np.outer(P[:, 0], K) + S * np.outer(K, K)
                A = np.eye(n) - np.outer(K2, np.eye(n)[0]); Pn = A @ P @ A.T + R * np.outer(K2, K2); x = x + np.outer(nu, K2); P = Pn
            elif "hold" in o and math.hypot(*a) > o["hold"] and math.hypot(*x[:, 1]) < o.get("vs", 15.):
                K2 = P[:, 0] / S; K2[2] = 0.; A = np.eye(n) - np.outer(K2, np.eye(n)[0]); x = x + np.outer(nu, K2); P = A @ P @ A.T + R * np.outer(K2, K2)
            else: K = P[:, 0] / S; x = x + np.outer(nu, K); P = P - np.outer(K, P[0, :])
            if "lim" in o:
                m = math.hypot(*x[:, 2])
                if m > o["lim"]:
                    x[:, 2] *= o["lim"] / m
                    if "up" in o and "nis" not in o: P = P.copy(); P[1, 1] += o["up"]**2
        later = hist[i + 1:] if i is not None else hist; new = hist[:i + 1] if i is not None else []; ts = [tm, *(h[0] for h in later), s.t]; aa = [a, *(h[3] for h in later)]
        for j in range(len(aa)):
            new.append((ts[j], x, P, aa[j]))
            if ts[j + 1] > ts[j]: x, P = s.stepn(x, P, aa[j], ts[j + 1] - ts[j])
        s.x, s.P, s.hist = x, P, deque(new)
    def state(s):
        if s.x is None: return {"ok": False}
        b = s.x[:, 2].copy()
        if "react" in s.opt and s.hist:  # at rest the force on the ball is what cancels the plate's pull
            v = s.x[:, 1]; g = max(0., 1. - math.hypot(*v) / s.opt.get("vs", 15.)); h = s.hist[-1][3] + b; m = math.hypot(*h); h = h * min(1., s.opt["react"] / max(m, 1e-9)); b = b - g * h
        if "cap" in s.opt: m = math.hypot(*b); b = b if m <= s.opt["cap"] else b * s.opt["cap"] / m
        if "mix" in s.opt and s.sing: b = b + s.opt["mix"] * s.x[:, 3]
        return {"ok": True, "pos": s.x[:, 0].copy(), "vel": s.x[:, 1].copy(), "bias": b, "sigma": float(np.sqrt(s.P[0, 0])), "seen": s.seen}
from control.balancer import Balancer
class WithC:
    """a way or path whose acceleration carries what the resistance `c` takes along its speed"""
    def __init__(s, w, c, v0): s.w, s.c, s.v0 = w, c, v0; s.duration, s.target = getattr(w, "duration", 0.), getattr(w, "target", None)
    def at(s, tau): o = s.w.at(tau); v = o[1]; return (o[0], v, o[2] + s.c * v / math.sqrt(v @ v + s.v0**2), *o[3:])
class Law(Balancer):
    """the shipped law, the resistance `ff` in the feedforward of a way and of a path"""
    ff, v0 = 0., 15.
    def _want(s, t, est):
        if not s.ff: return super()._want(t, est)
        if s.ref is None: s._way(t, est)
        w, r = s.way, s.ref; s.way = w and WithC(w, s.ff, s.v0); s.ref = r and WithC(r, s.ff, s.v0)
        try: return super()._want(t, est)
        finally: s.way, s.ref = w, r
