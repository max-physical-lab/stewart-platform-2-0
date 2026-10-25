"""catching/filtered.py: the live Catch behind the shield and the drives' feasibility filter keeps the F5 crank speed at the host's real tick
intervals (a late tick then its catch-up 0.1 ms behind it is 8× the speed of a fixed-step setpoint: catching/trial.py limits reads rpm per tick pair)."""

import json
from pathlib import Path

import numpy as np

from balance.camera import Camera
from host.machine import RPM_MAX
from rl import law as L
from catching.filtered import FilteredCatch, violates
from rl.catchplan import build


class Bang(FilteredCatch):
    """The planner's pose plus a square wave in x, z and pitch: the filter has to move it."""

    def want(self, p, t, host):
        q = p.copy()
        q[0] += 30.0 * (int(t / 0.047) % 2) - 15.0
        q[2] += 12.0 * (int(t / 0.031) % 2)
        q[4] += 5.0 * (int(t / 0.053) % 2)
        return q


def test_the_filtered_setpoint_holds_the_crank_speed_at_jittered_ticks():
    rig = json.loads((L.ASSETS / "rig.json").read_text())
    catch, host = build("golf", rig, Camera(rig).plate_top, kind=Bang)
    rng = np.random.default_rng(0)
    t, q, rows = -0.5, host.q.copy(), []
    for dt in rng.choice([1.25e-3, 1.25e-3, 1.25e-3, 2.4e-3, 1e-4, 6e-4], 1600):  # a late tick then its catch-up, as the plant's clocks draw
        t += dt
        host.t = t
        pose = np.asarray(catch.pose(t, host), float)
        host.setpoint = pose.copy()
        host._keep(t)
        assert not violates(pose, catch.shield)  # pyright: ignore[reportAttributeAccessIssue] -- build() is typed SteerCatch; kind=Bang is a FilteredCatch
        q, ok = host.ik.reach(pose, q)
        assert ok.all()
        rows.append((t, q.copy()))
    ts, Q = np.array([r[0] for r in rows]), np.array([r[1] for r in rows])
    rpm = (np.abs(np.diff(Q, axis=0)) / np.diff(ts)[:, None]).max() * rig["gearbox"]["ratio"] * 60 / (2 * np.pi)
    assert catch.stats["rl_slew_ticks"] > 200  # (the filter worked)
    assert rpm <= RPM_MAX, f"{rpm:.0f} rpm past the F5 cap {RPM_MAX}"


def test_the_default_and_the_live_catch_are_the_filtered_one():
    from catching.variants import VARIANTS
    from host.automodes import LiveCatch

    assert issubclass(VARIANTS["default"]().catch, FilteredCatch) and issubclass(LiveCatch, FilteredCatch)
    assert not issubclass(VARIANTS["raw"]().catch, FilteredCatch)


def test_the_frozen_limits_are_the_derived_ones():
    """catching/slew.py frozen: the live host's constants against the law's derivation, and the gear ratio against the rig.
    The fitted law (design/out/rl/law.json, when it is there) gives the frozen A to 1e-4 (measured: 1.4e-5). The checked-in fixture's older fit
    (tests/rl_law.json) gives a 9.7 % lower A: the frozen one is the generous fit, on purpose (the fixture's is the stricter drive; the
    shield and the F5 speed cap guard what A does not, catching/slew.py A_CRANK), so that gap is pinned to its measured 9.7 % ± 0.7: a
    different gap means the law or the constants moved and the choice is to be made again."""
    from catching.slew import GEAR, frozen
    from rl.slewlaw import limits

    rig = json.loads((L.ASSETS / "rig.json").read_text())
    assert rig["gearbox"]["ratio"] == GEAR
    w, a = frozen(RPM_MAX)
    w2, a2 = limits(json.loads((Path(__file__).parent / "rl_law.json").read_text()), RPM_MAX)
    assert w == w2 and 0.09 < a / a2 - 1 < 0.104, (a, a2)
    if L.LAW.exists():
        w3, a3 = limits(L.load(check=False), RPM_MAX)
        assert w == w3 and abs(a - a3) < 1e-4 * a3, (a, a3)


def test_the_default_catch_never_commands_past_the_f5_field():
    """A throw whose planner alone asks 4.2 krpm of a 2.5 krpm field (vh 1000 inbound, h 100: a draw of the sweep's base rows,
    docs/catching-frontier.md §2): the default Catch's commands stay within it (catching/trial.py limits: no `speed`)."""
    from dataclasses import replace

    from balance.ball import BALLS
    from balance.sensor import CameraSpec
    from catching.frontier import release
    from catching.trial import run
    from catching.variants import VARIANTS
    from host.catchspec import CatchSpec

    c = {"ball": "golf", "h": 100.0, "r": 40.0, "phi": 30.0, "seed": 826304655, "de": -0.04953833026931303, "mu": 1.300959899333172,
         "cd": 1.0316643155917526, "latency": 0.012431488394286618, "noise_px": 0.6503122753791547, "level": [0.0671628, -0.0347931],
         "vh": 1000.0, "psi": 180.0}
    b = BALLS["golf"]
    truth = replace(b, restitution=b.restitution + c["de"], mu=b.mu * c["mu"], cd=b.cd * c["cd"])
    cam = CameraSpec(latency=c["latency"], noise_px=c["noise_px"], noise_d_px=c["noise_px"])
    got = {}
    for name in ("default", "raw"):
        m, _ = run(release(c), "golf", truth, cam, spec=CatchSpec(), seed=c["seed"], level=tuple(c["level"]), duration=2.0,
                   catch=VARIANTS[name]().catch)
        got[name] = m["rpm_max"]
    assert got["default"] <= RPM_MAX, got
    assert got["raw"] > RPM_MAX, got  # (the case is one the planner alone breaks)
