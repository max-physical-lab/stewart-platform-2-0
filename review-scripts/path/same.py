"""Modes G and H and the pushed, lost and re-told ball through the whole simulated machine, under the law before and after: the logs bit for bit."""

import hashlib
from concurrent.futures import ProcessPoolExecutor
import numpy as np
import oldbal
from control.balancer import Balancer
from control.balltests import program
from evals.balltests import draw
from evals.scenarios import NAMED, TRANSITIONS, run
from host.session.simtrial import lag
from plant.ballbody import pivot

oldbal.Balancer.check_path = oldbal.Balancer.set_path = (
    None  # (the simulator asks that a law has them; no case here has a path)
)
CASES = ["G1", "G4", "G6", "H1", "H3", "H6", "lost", "again", "flick", "push"]
KEYS = ("t", "pos", "vel", "cmd", "pose", "crank_q", "est_pos")


def one(job):
    name, old = job
    level, camera = draw(0)[:2]
    case = (
        {"kind": "test", "program": program(name, 0), "level": level}
        if name[0] in "GH"
        else {**TRANSITIONS, **NAMED}[name]
    )
    law = oldbal.Balancer if old else Balancer
    log = run(
        case,
        "tennis",
        camera=camera,
        seed=0,
        policy=lambda n, p, c, cone: law(n.k, pivot(p), cone, c, lag=lag("tennis")),
    )[1]
    h = hashlib.sha256()
    for key in KEYS:
        h.update(np.ascontiguousarray(log[key]).tobytes())
    return h.hexdigest()[:16], len(log["t"])


if __name__ == "__main__":
    jobs = [(name, old) for name in CASES for old in (True, False)]
    with ProcessPoolExecutor(4) as pool:
        got = dict(zip(jobs, pool.map(one, jobs)))
    for name in CASES:
        a, b = got[name, True], got[name, False]
        print(name, a, b, "SAME" if a == b else "DIFFER", flush=True)
    raise SystemExit(any(got[name, True] != got[name, False] for name in CASES))
