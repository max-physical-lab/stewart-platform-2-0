"""A plate that is `late` s behind the law, for the full simulator (evals.scenarios.run), which has no daemon.

    policy = lambda nominal, plant, control, cone: Late(Balancer(nominal.k, pivot(plant), cone, control, lag=lag(ball)), 0.035)
    metrics, log = run(case, ball, seed=seed, policy=policy)

The pose sent is the law's own at t - late, interpolated between the two ticks around it. Sending the newest whole pose instead is wrong: ticks
alternate 1.2 and 1.3 ms, so once the replay slips a tick the speed jumps every tick, and a smooth 400 deg/s2 is sent as 5000: the board's guard
trips and the ball rolls off a held plate (#1911 review, diag0.5 seed 0).

The host's filter reads the poses sent, so it knows of this lateness. A host that is not told its plate is late is not modelled here.
Reads and calls (`bound`, `set_target`, ...) go to the law; an attribute SET on the wrapper does not: set it on `.law`.
"""


class Late:
    def __init__(self, law, late: float):
        self.law, self.late, self.sent = law, late, []  # sent: [(t, pose)], the oldest at or before t - late

    def __getattr__(self, name):
        return getattr(self.__dict__["law"], name)

    def __call__(self, t: float, est: dict):
        self.sent.append((t, self.law(t, est)))
        u, q = t - self.late, self.sent
        while len(q) > 1 and q[1][0] <= u + 1e-9:
            q.pop(0)
        if len(q) < 2 or u <= q[0][0]:
            return q[0][1]
        (t0, p0), (t1, p1) = q[0], q[1]
        return p0 + (u - t0) / (t1 - t0) * (p1 - p0)
