"""The first call of every kernel on the host's tick is a tick like the rest: cold-first-call checks, each in a fresh process.

An earlier test in this process may have loaded the kernels (numba's cache loads at a function's first call, per process), and the test would
pass for nothing; host/perfmodes.py WARM starts warm, so it cannot see this. Unwarmed (oscar, a warm numba cache): FilteredCatch's first pose()
38-120 ms (Shield.project1, slew.guarded), the flight filter's first frame 2.8 ms and first prediction 7.4 ms (host/flightkernel.py), against the
tick's 1.25 ms; Balance's first frame 14-60 ms and pose 5-8 ms; the rally lift's first prediction 1.7-2.2 ms. The bounds sit between the unwarmed and the warmed calls (0.02-0.3 ms): a structural margin, not a speed claim.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BOUND_MS = 2.5  # (the first pose(): unwarmed 38-120 ms)
TICK_MS = 1.25  # (the kernels alone: unwarmed 1.7-31 ms, warmed 0.02-0.13)

POSE = """
import json, sys, time
from balance.camera import Camera
from catching.filtered import FilteredCatch
from catching.tickwarm import warm
from rl import law as L
from rl.catchplan import build

if sys.argv[1] == "skip_tick":
    FilteredCatch.warm_tick = lambda self: None
rig = json.loads((L.ASSETS / "rig.json").read_text())
catch, host = build("golf", rig, Camera(rig).plate_top, kind=FilteredCatch)
warm(catch, host)
host.t = 0.01
t0 = time.perf_counter()
catch.pose(0.01, host)
print(json.dumps({"pose": (time.perf_counter() - t0) * 1e3}))
"""

SERVER = """
import json, sys, time
import numpy as np
from balance.ball import BALLS
from balance.camera import Camera
from balance.sensor import Frame
from balance.wall import Wall
from catching.machine import assets, wait_z
from catching.shield import Shield
from catching.shieldkern import work as shield_work
from catching.slew import frozen, guarded, work as slew_work
from catching.tickwarm import _Plan
from host.machine import RPM_MAX
from host import report
from host.flight import Flight, PlanSurface
from host.wallflight import WallFlight
from rl import law as L

rig = json.loads((L.ASSETS / "rig.json").read_text())
if sys.argv[1] == "warm":
    report.warm_tick(rig)  # the live server's build (host/report.py warm), the tick kernels' part
cam, ball, R = Camera(rig), BALLS["golf"], np.eye(3)
plan = _Plan()
def wall_flight(lift):
    f = WallFlight(cam, ball, lambda t: (-np.inf, 0.0), wall=Wall(distance=0.3, azimuth=270.0), center=cam.center)
    f.lift, f.spin = lift, np.array([0.0, 40.0, 20.0])  # (the strike's hint spin and its Magnus lift: host/wallkernel.py)
    return f


mk = {"plan": lambda: Flight(cam, ball, PlanSurface(plan, plain=_Plan._surface)),
      "wall": lambda: wall_flight(False), "lift": lambda: wall_flight(True)}
out = {}
for name, make in mk.items():
    f, top = make(), np.asarray(cam.center, float) + [0.0, 0.0, cam.plate_top + ball.radius * 1e3]
    for k in range(6):  # (the second frame on is the filter's update; the first its start: the slowest of the six calls is kept)
        p = top + [0.0, 0.0, 200.0 - 40.0 * k]
        px = cam.project(p, R)
        fr = Frame(0.01 * k, 0.01 * k, px, np.zeros(2), d_px=cam.diameter(p, R, ball.radius * 1e3, px))
        t0 = time.perf_counter()
        f.frame(fr, R)
        dt = time.perf_counter() - t0
        out[name + " frame"] = max(out.get(name + " frame", 0.0), dt * 1e3)
        t0 = time.perf_counter()
        f.at(0.01 * k + 0.01)
        out[name + " at"] = max(out.get(name + " at", 0.0), (time.perf_counter() - t0) * 1e3)
from catching.tickwarm import balance_for
bal, bhost = balance_for("golf", rig, cam)  # (the mode a Catch or the live host has: Balance's filter, controller and camera kernels)
bal.log = False
bR, _ = bhost.belief(bhost.t)
top = np.asarray(cam.center, float) + [0.0, 0.0, cam.plate_top + ball.radius * 1e3]
bal.take(0.0, bhost, {"pos": top, "vel": np.zeros(3), "seen": 0.0})
for k in range(4):
    px = cam.project(top, bR)
    fr = Frame(0.01 * k, 0.01 * k, px, np.zeros(2), d_px=cam.diameter(top, bR, ball.radius * 1e3, px))
    t0 = time.perf_counter()
    bal.frame(fr, bhost)
    d1 = time.perf_counter() - t0
    t0 = time.perf_counter()
    bal.pose(0.01 * k, bhost)
    out["balance frame"] = max(out.get("balance frame", 0.0), d1 * 1e3)
    out["balance pose"] = max(out.get("balance pose", 0.0), (time.perf_counter() - t0) * 1e3)
base = np.asarray(assets()[1]["home"]["pose"], float).copy()
base[2] = wait_z()
sh = Shield(base)
t0 = time.perf_counter()
sh.project1(base)
out["project1"] = (time.perf_counter() - t0) * 1e3
t0 = time.perf_counter()
sh.cap_any(base[None])
out["cap_any"] = (time.perf_counter() - t0) * 1e3
w, a = frozen(RPM_MAX)
t0 = time.perf_counter()
guarded(base + 0.5, base.copy(), np.zeros(6), 1 / 800, w, a, *sh.args(), shield_work(), slew_work(), np.empty(7))
out["guarded"] = (time.perf_counter() - t0) * 1e3
print(json.dumps(out))
"""


def run(script: str, mode: str) -> dict:
    out = subprocess.run([sys.executable, "-c", script, mode], cwd=ROOT, capture_output=True, text=True, timeout=900)
    assert out.returncode == 0, out.stderr[-4000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.timing  # wall time: a loaded box stretches it (only oscar's clock counts: tools/rtf.sh)
def test_the_first_pose_after_the_trial_warm_is_a_tick_like_the_rest():
    got = run(POSE, "warm")
    assert got["pose"] < BOUND_MS, f"first pose() {got['pose']:.1f} ms after tickwarm.warm (the tick's budget is 1.25 ms)"


@pytest.mark.timing
def test_the_first_flight_frame_prediction_shield_and_filter_after_the_servers_warm_are_ticks_like_the_rest():
    got = run(SERVER, "warm")
    assert len(got) == 11 and all(v < TICK_MS for v in got.values()), got
