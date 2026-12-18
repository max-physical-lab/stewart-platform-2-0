"""What a routine's tracking error will be: its table on the simulated machine (host/session/simulate.py OnMachine: the plant, the G474's C
firmware, the USB and the host) scored as a recorded run is (host/base/tracking.score: the plate's pose from the encoders' reads against the
setpoint), whole and segment by segment. One twin, one score: nothing here models the lag.

  POST /api/simulate {predict: {gen, params}}   -> predict() in the simulator's child process (SIM_RUNS)

Every hub serves it, the real machine's too: the child assembles its own simulated machine, holds no device and cannot move the plate."""

from __future__ import annotations

import numpy as np

from host.base import tracking
from host.base.refused import Refused
from host.base.worker import UTILITY
from host.routines import generators
from host.session import simulate

SIM_RUNS = (
    "host.routines.predict:Runs"  # the simulator's child, when it predicts too (host/server.py hands it to the mount)
)
REAL_RUNS = "host.routines.predict:RealRuns"  # the real hub's: the same run, with what its recordings read above it
IDLE_S = 120.0  # s the real hub's child is kept after its last prediction: its memory is back between a compile session's and the next
# mm a recorded real move's worst has read above this prediction, 95th percentile: 112 moves of 40 recordings (all but two of a calibration fault;
# 0.34 without the moves whose reads stalled, #788). Added, not a factor: much of it is the error the plate already stands at. Provisional, over
# several builds; the model's own gap (the real drives' play and delay) is #1029.
REAL_ALLOW_MM = 0.41


def simulator(real: bool) -> simulate.Simulator:
    """The hub's simulator. A simulated hub's plays scenarios and predicts. The real machine's predicts only, in a child at the utility class
    (so the 800 Hz tick keeps the fast cores: #807, #945) that ends when idle."""
    if not real:
        return simulate.Simulator(runs=SIM_RUNS)
    return simulate.Simulator(runs=REAL_RUNS, qos=UTILITY, idle=IDLE_S, plays=False)


class Runs(simulate.Runs):
    def predict(self, call, gen: str, params: dict) -> dict:
        return predict(gen, params, self.spaces)


class RealRuns(Runs):
    def predict(self, call, gen: str, params: dict) -> dict:
        return {**predict(gen, params, self.spaces), "allow_mm": REAL_ALLOW_MM}


def post(simulator: simulate.Simulator, body: dict) -> dict:
    """/api/simulate's POST: a scenario's run, or `predict`: {gen, params}."""
    if "predict" not in body:
        return simulator.run(body.get("scenario"))
    asked = body["predict"]
    gen, params = (asked.get("gen"), asked.get("params")) if isinstance(asked, dict) else (None, None)
    if not isinstance(gen, str) or not isinstance(params, dict):
        raise Refused(f"predict {asked!r}: want {{gen: a generator's name, params: an object}}")
    return simulator.ask("predict", gen, params)


def predict(gen: str, params: dict, spaces: dict | None = None) -> dict:
    """{track_mm: {max, rms, at_s}, track_deg: {max, rms}, segments: [{n, s: [start, end], track_mm_max, track_deg_max}], duration_s, k}: s from
    the script's start, `k` the slow-down of the speed cap. `segments`: the generator's (generators.segments), else the whole path."""
    from host.routines.compile import compile_routine  # lazy: scipy
    from host.session.host import Host  # lazy: numba
    from host.session.hostframe import NO_SILENCE, block  # lazy: numba

    try:
        made = compile_routine(gen, params)
    except ValueError as e:
        raise Refused(str(e)) from None
    # (one name: the same parameters give the same prediction)
    on = simulate.OnMachine("predict", made.routine.script(f"routine {gen}"), spaces)
    sim = on.sim
    encoders = Host(sim.plant.rig)  # the FK of the reads: the plate's pose as a recorded run has it
    t, setpoint, pose = [], [], []
    for elapsed in on.steps():
        if elapsed >= 0:
            h = block(sim.host, sim.machine.status(), sim.machine.hold_enable, silence=NO_SILENCE)
            t.append(elapsed)
            setpoint.append(np.array(h["setpoint"], float))
            pose.append(encoders.fk(np.array(h["q"], float)))

    def score(start: float, end: float) -> dict:
        return tracking.score(t, pose, setpoint, start=start, end=end)

    whole = score(0.0, on.T)
    own = generators.GENERATORS[gen]
    spans = own.segments(made.recipe["params"]) if hasattr(own, "segments") else [(0.0, on.T / on.k)]
    segments = []
    for n, (a, b) in enumerate(spans, 1):
        got = score(a * on.k, b * on.k)
        if "track_mm" in got:  # (a segment shorter than two samples has no score)
            most = {"track_mm_max": got["track_mm"]["max"], "track_deg_max": got["track_deg"]["max"]}
            segments.append({"n": n, "s": [round(a * on.k, 3), round(b * on.k, 3)], **most})
    return {
        "duration_s": round(on.T, 3),
        "k": on.k,
        "track_mm": whole["track_mm"],
        "track_deg": whole["track_deg"],
        "segments": segments,
    }
