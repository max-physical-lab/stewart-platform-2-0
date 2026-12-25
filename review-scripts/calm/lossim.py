"""calmsim's loop with the daemon's two streams cut or held up on their way to the host, and the ways a host can take a frame whose plate pose is not known yet:
python lossim.py N OUT.jsonl NAME [CASE;CASE..]: the host of the checkout it runs in, under the name NAME (the other ways tried: the commit before this one)"""
import json, random, sys, time
from collections import deque

import calmsim

CASES = {
    "whole": {},
    "tape cut": dict(tape=1.0),
    "tape cut, telemetry 30 % lost": dict(tape=1.0, telem=0.3),
    "tape cut, telemetry 50 % lost": dict(tape=1.0, telem=0.5),
    "tape cut, telemetry 70 % lost": dict(tape=1.0, telem=0.7),
    "tape cut, telemetry 90 % lost": dict(tape=1.0, telem=0.9),
    "both 0-60 ms late": dict(late=0.06),
    "both held 150 ms twice a second": dict(held=0.15),
    "tape cut, telemetry held 150 ms": dict(tape=1.0, held=0.15),
}


class Stream(deque):
    """(when heard, tick, setpoint): some of it lost, the rest late but in order."""

    def __init__(self, rnd, lost=0.0, late=0.0, held=0.0):
        super().__init__()
        self.rnd, self.lost, self.late, self.held, self.last = rnd, lost, late, held, 0.0

    def append(self, x):
        if self.rnd.random() < self.lost:
            return
        at = x[0] + (self.rnd.uniform(0, self.late) if self.late else 0.0)
        if self.held and (at % 0.5) < self.held:
            at += self.held - at % 0.5
        self.last = max(self.last, at)
        super().append((self.last, *x[1:]))


def run(job):
    made = calmsim.Sim.__init__

    def init(s, j):
        made(s, j)
        of, seed = CASES[j["loss"]], j["seed"]
        s.snaps = Stream(random.Random(seed), of.get("telem", 0.0), of.get("late", 0.0), of.get("held", 0.0))
        s.tape = Stream(random.Random(seed + 99), of.get("tape", 0.0), of.get("late", 0.0), of.get("held", 0.0))
        keep.append(s)

    keep, calmsim.Sim.__init__ = [], init
    try:
        out = calmsim.run(job)
    finally:
        calmsim.Sim.__init__ = made
    return out | dict(unposed=keep[0].host.unposed)


if __name__ == "__main__":
    n, path, hows = int(sys.argv[1]), sys.argv[2], sys.argv[3].split(",")
    only = sys.argv[4].split(";") if len(sys.argv) > 4 else list(CASES)
    felt = dict(truth="tennis:relief_seed={seed}")  # the plant's own ball, another one each seed
    jobs = [
        dict(c, loss=loss, how=how, seed=i, px=0.45, ball=felt)
        for loss in only
        for how in hows
        for i in range(n)
        for c in (dict(case="hold", T=12.0), dict(case="steps"), dict(case="push", dv=300.0))
    ]
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context

    t0 = time.time()
    with open(path, "w") as f, ProcessPoolExecutor(4, mp_context=get_context("spawn")) as ex:
        for r in ex.map(run, jobs, chunksize=1):
            f.write(json.dumps(r) + "\n")
            f.flush()
    print(len(jobs), "runs", round(time.time() - t0), "s")
