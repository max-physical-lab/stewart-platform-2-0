"""The law with the feedback on a path limited to fac x (what the rate leaves)/sqrt K0, at least floor mm/s2."""
import math
import control.balancer as B
from control.estimator import resistance
def want(fac, floor):
    def f(self, t, est, rate):
        r, rd, f0, f1, f2 = self.r, 0.0, 0.0, 0.0, 0.0
        self._way(t, est); b, roll, answer = est.get("led") or (est["bias"], 0.0, 1.0)
        if (way := self.way) is not None:
            tau = t - self.way_t0; r, rd = way.at(tau)[:2]
            f0, f1, f2 = (at[2] - resistance(at[1], roll) for at in (way.at(tau + self.lag + n / self.omega) for n in range(3)))
        K_ = self.K; e = est["pos"] - r
        if way is None: e = B.at_rest(e, est["vel"], self.a, self.spec)
        x1, a = self.x1 * answer, self.a * answer
        fb = K_[0] * e + K_[1] * (est["vel"] - rd) + K_[2] * (x1 + b - f1) + K_[3] * (a + b - f0)
        if isinstance(way, B.Path): fb = B._clip(fb, max(fac * (rate * answer - math.dist(f0, f2) * self.omega / 2) / K_[0] ** 0.5, floor))
        return B._clip((f2 - b - fb) / answer, self.a_cap)
    return f
