"""catching/tickwarm.py warms FilteredCatch's tick kernels (Shield.project1, slew.guarded): the first pose() after it is a tick like the rest.

Unwarmed, their numba-cache loads fell on that pose: 38-120 ms against the host's 1.25 ms. Run in a fresh process (an earlier test in this one
may have loaded the kernels, and the test would pass for nothing); the bound sits between the two (an eighth of the unwarmed cost, 20x the warmed one), a structural margin, not a speed claim.
"""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BOUND_MS = 5.0  # unwarmed (FilteredCatch.warm_tick skipped): 38-41 ms (oscar, a warm numba cache); warmed: 0.2-0.25 ms

SCRIPT = """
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
print((time.perf_counter() - t0) * 1e3)
"""


def first_pose_ms(mode: str) -> float:
    out = subprocess.run([sys.executable, "-c", SCRIPT, mode], cwd=ROOT, capture_output=True, text=True, check=True, timeout=600)
    return float(out.stdout.strip().splitlines()[-1])


@pytest.mark.timing  # wall time: a loaded box stretches it (only oscar's clock counts: tools/rtf.sh)
def test_the_first_pose_after_the_warm_is_a_tick_like_the_rest():
    warmed = first_pose_ms("warm")
    assert warmed < BOUND_MS, f"first pose() {warmed:.1f} ms after tickwarm.warm (the tick's budget is 1.25 ms)"
