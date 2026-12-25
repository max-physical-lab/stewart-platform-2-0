"""ident/bringup.py and its steps (docs/bringup.md "Runbook"): the calibration file's states, each gate on recorded files (no plant),
the H7 stop, the leg-table detector on a wired machine, what `Applied` turns the file into, and the CLI's exit status.
The whole sequence on a machine with a hidden truth is ident/dryrun.py (a lane job, not a test)."""

import json
from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest

from host.cal import bringup_steps
from ident import bringup, latency, steps
from host.cal import calibrate as C
from host.rules.applied import Applied
from ident.sim import world_of
from host.cal.calfile import STEPS, CalFile, Check, NeedsData, Outcome
from tests.calkit import ok
from ident.ctx import Ctx
from ident.truth import Truth
from host.tapes.runlog import Health, RunLog


def bad() -> Outcome:
    o = Outcome(sections={"never": 1})
    o.check("x", 2, "== 1", False)
    return o


def ctx_of(tmp_path, mode="real") -> Ctx:
    return Ctx(tmp_path, mode, CalFile(tmp_path / "calibration.json", mode))


def test_a_step_is_stale_when_what_it_was_fitted_on_is_redone(tmp_path):
    f = CalFile(tmp_path / "c.json", "sim")
    assert f.status("can") == "todo" and f.next_step() == "can"
    f.record("can", ok(sections={"can": {"a": 1}}), "sim")
    f.record("h5", ok(), "sim")
    assert f.status("h5") == "done" and f.get("can") == {"a": 1}
    f.record("can", ok(), "sim")  # redone after h5
    assert f.status("h5") == "stale" and f.next_step() == "h5"
    f.record("h5", bad(), "sim")
    assert f.status("h5") == "failed" and f.get("never") is None  # a failed gate stores the failure and no numbers
    assert CalFile(tmp_path / "c.json", "sim").status("h5") == "failed"  # (it is on disk)
    with pytest.raises(ValueError, match="never mixes"):
        CalFile(tmp_path / "c.json", "real")


def test_the_registry_is_the_order_of_the_file_and_every_step_has_its_functions():
    for s in bringup_steps.STEPS:
        rec, ana = steps.hooks(s.id)
        assert callable(rec) and callable(ana), s.id
        assert s.gate and s.human, s.id
    assert steps.runbook_md().count("\n") == len(STEPS) + 1  # header, rule, one row a step


def test_can_and_h5_gates_read_the_recordings(tmp_path):
    from ident.step_can import analyse_can, analyse_h5

    c = ctx_of(tmp_path)
    with pytest.raises(NeedsData, match="poll_can"):
        analyse_can(c)  # the recording is missing: it says how to make it
    poll = {"t": [0.1] * 6, "q": np.linspace(0, 1, 6).tolist(), "state": "off", "drives": ["off"] * 6, "fault": None}
    good = {"polls": [poll, poll], "tec": 0, "rec": 0, "addresses": [1, 2, 3, 4, 5, 6], "firmware": "x"}
    c.path("can.json").write_text(json.dumps(good))
    assert analyse_can(c).ok
    c.path("can.json").write_text(json.dumps({**good, "rec": 3}))
    assert not analyse_can(c).ok
    c.path("can.json").write_text(json.dumps({**good, "polls": [{**poll, "fault": "bus off"}]}))
    assert not analyse_can(c).ok
    c.path("can.json").write_text(json.dumps({**good, "tec": None, "rec": None}))
    o = analyse_can(c)
    assert o.ok and any(k.warn for k in o.checks)  # counters not reported: a warning, not a pass in silence
    rng = np.random.default_rng(0)
    home = rng.uniform(-20, 20, (10, 6))
    blocks = rng.uniform(15, 25, 6)  # where the plate comes to rest, whatever pose it fell from
    drop = lambda spread: blocks + rng.uniform(-spread, spread, (10, 6)) / 2
    for land, want in (
        (drop(0.4), True),
        (drop(8.0), False),
        (home + 0.3, False),
    ):  # tight blocks; loose blocks; it never fell
        c.path("h5.json").write_text(
            json.dumps({"home_deg": home.tolist(), "landing_deg": land.tolist(), "creep_deg_per_h": None})
        )
        assert analyse_h5(c).ok == want
    tight = drop(0.4)  # the landing H5 writes, in degrees: the mean of its repeats
    c.path("h5.json").write_text(
        json.dumps({"home_deg": home.tolist(), "landing_deg": tight.tolist(), "creep_deg_per_h": None})
    )
    assert np.allclose(analyse_h5(c).sections["homing"]["landing_deg"], tight.mean(0))


def test_the_simulated_h5_reads_home_at_home(tmp_path, monkeypatch):
    """Its move starts when the machine is on: one that came during the Enable's check stroke (#341) was dropped, and the parked cranks, 12 deg off, were written as home."""
    from host.cal.calibrate import HOME
    from ident import step_can

    monkeypatch.setattr(step_can, "H5_REPEATS", 1)
    c = ctx_of(tmp_path, "sim")
    c.truth = cast(Truth, SimpleNamespace(seed=0, world=SimpleNamespace(zero=None)))
    step_can.record_h5(c)
    home = json.loads(c.path("h5.json").read_text())["home_deg"]
    assert np.abs(home[0] - np.degrees(c.ik.solve(HOME, np.zeros(6)))).max() < 5.0  # (it goes to within 3 mm of home)


def test_the_homing_step_writes_no_second_landing(tmp_path, rig_json):
    from hw.camera import Camera
    from host.sense.marker import pixels
    from ident.step_homing import analyse_homing

    c = ctx_of(tmp_path)
    q = c.ik.solve(C.HOME, np.zeros(6))
    px = pixels(C.HOME, Camera(rig_json))
    c.path("homing.json").write_text(json.dumps({"q_read_rad": q.tolist(), "px": px.tolist(), "frames": 3}))
    o = analyse_homing(c)
    assert not [
        k for k in o.sections["homing"] if k.startswith("landing")
    ]  # H5 owns the landing (landing_deg); this step only reads it


def test_the_leg_table_comes_back_from_a_wired_machine_and_the_camera_checks_decide(tmp_path, rig_json):
    from hw.camera import Camera
    from host.sense.marker import pixels
    from ident.step_homing import STEP_DEG, analyse_legmap

    c = ctx_of(tmp_path)
    ik, cam = c.ik, Camera(rig_json)
    rng = np.random.default_rng(3)
    perm, sign = rng.permutation(6), rng.choice([-1, 1], 6)
    q0 = ik.solve(C.HOME, np.zeros(6))
    k = len(pixels(C.HOME, cam))  # the board's corners (the ChArUco board is the only marker target)
    px = np.zeros((6, 4, k, 2))
    for a in range(6):  # address a turns leg perm[a] by sign[a] * (what the host sent)
        poses = [C.HOME]
        for s in (1, -1):
            q = q0.copy()
            q[perm[a]] += sign[a] * s * np.radians(STEP_DEG)
            poses += [ik.forward(q, C.HOME), C.HOME][: 2 if s == 1 else 1]
        px[a] = [pixels(p, cam) + rng.normal(0, 0.03, (k, 2)) for p in poses]
    np.savez_compressed(c.path("legmap.npz"), px=px, step_deg=STEP_DEG)
    o = analyse_legmap(c)
    assert (
        o.ok
        and o.sections["leg_map"]["leg_of_address"] == perm.tolist()
        and o.sections["leg_map"]["sign_of_address"] == sign.tolist()
    )
    assert "confirmed" not in o.sections["leg_map"] and not any(
        k.warn for k in o.checks
    )  # no human sign-off: the camera checks decide
    px[1] = px[0]  # two addresses that move the same leg
    np.savez_compressed(c.path("legmap.npz"), px=px, step_deg=STEP_DEG)
    assert not analyse_legmap(c).ok


@pytest.mark.parametrize("tau, expect", [(0.025, True), (0.045, False)])
def test_h7_stops_a_camera_slower_than_30_ms_and_does_not_tune_around_it(tau, expect, tmp_path, monkeypatch, rig_json):
    from ident.step_drive import analyse_latency

    c = ctx_of(tmp_path)
    n = 5
    run = RunLog(
        np.arange(n) * 1e-3,
        np.zeros((n, 6)),
        np.zeros((n, 6)),
        np.ones((n, 6)),
        np.zeros(n),
        np.ones((n, 6)),
        np.arange(3) * 8e-3,
        [None] * 3,
        Health.absent(),
        frame_truth_t=np.zeros(3),
        meta={},
    )
    for name in ("latency.npz", "latency_2.npz", "latency_3.npz"):
        run.save(c.path(name))
    k = iter(range(10))
    monkeypatch.setattr(
        latency, "estimate", lambda *a, **kw: {"tau": tau + 1e-4 * next(k), "sd": 1e-5, "rms_px": 0.3, "frames": 400}
    )
    o = analyse_latency(c)
    assert o.ok == expect
    if not expect:
        h7 = next(x for x in o.checks if "H7" in x.name)
        assert not h7.ok and "do not tune around it" in h7.note


def test_an_unconverged_servo_fit_fails_its_gate_and_stores_no_servo_section(tmp_path, monkeypatch):
    """#1388: an unsolved indirect fit fails the servo step, names the next step, and writes no `servo` section."""
    from ident import servo, validate
    from ident.step_drive import DRY, analyse_servo

    c = ctx_of(tmp_path)
    c.cal.set_section("servo_dry", {str(s): {"ok": True, "peak_rpm": 1.0, "mode": "sim"} for s in DRY}, "servo-dry")
    c.runs.mkdir(parents=True, exist_ok=True)
    for name in ("servo.npz", "tap.npz"):
        c.path(name).touch()

    def unsolved(d):
        raise servo.NotConverged(
            "indirect inference did not solve g = 0 within tol 0.001 in 10 simulations. "
            "Raise the default `sims` in ident/servo.py (indirect), or check that the candidate world reproduces the run (#1388)."
        )

    monkeypatch.setattr(validate, "analyse_servo", unsolved)
    o = analyse_servo(c)
    gate = next(x for x in o.checks if x.name.startswith("indirect inference"))
    assert not o.ok and not gate.ok and "Raise the default" in gate.note
    assert o.sections == {}


def make_applied(tmp_path, upto: str | None = "camera") -> Applied:
    """A file whose steps up to `upto` passed in the run's order, with the sections of the ones that fit something."""
    f = CalFile(tmp_path / "a.json", "sim")
    sec = {
        "zero": {"zero": [0.01] * 6, "zero_cov": np.eye(6).tolist()},
        "camera": {"camera": {"delta": [1.0, 0, 0, 0, 0.5, 0, 0.001, 2.0, -1.0], "noise_px": 0.4}},
        "servo": {"servo": {"kp": 100.0, "kv": 2.0, "td": 0.004, "j0": 3e-5}},
        "latency": {"latency": {"tau": 0.024, "tau_use": 0.023}},
    }
    for s in STEPS[: STEPS.index(upto) + 1] if upto else ():
        f.record(s, ok(sections=sec.get(s, {})), "sim")
    return Applied.load(f)


def test_applied_gives_the_host_and_the_sim_only_what_was_fitted(tmp_path, rig_json):
    from hw.camera import Camera

    ap = make_applied(tmp_path)
    assert set(ap.done) == set(STEPS[:8])  # up to camera

    class H:
        cal = trim = None

    h = H()
    ap.trim(h)
    assert h.cal == pytest.approx(0.01) and h.trim == pytest.approx(0.01) and h.trim is not h.cal
    cam0 = Camera(rig_json)
    cam = ap.camera(cam0)
    assert cam.eye[0] == pytest.approx(cam0.eye[0] + 1.0) and cam is not cam0
    assert ap.stamp(0.025) == pytest.approx(
        0.025 - 0.023
    )  # what the host stamps frames with: the early end of the repeats
    w = world_of(ap)
    assert (
        w.servo == {"kp": 100.0, "kv": 2.0, "td": 0.004}
        and w.j0 == 3e-5
        and w.camera.latency == 0.023
        and w.camera.noise_px == 0.4
    )
    assert w.zero.sum() == 0 and w.cam is not None  # (the refit sim has no zero error: the host trims it away)
    ph = ap.placeholders()
    assert "drive kp, kv, td, J0, ceilings" not in ph and "camera latency" not in ph
    assert "rim cameras: mounts (jig fit)" in ph  # never built: flagged (the ball fits left with the ball modes)
    (tmp_path / "x").mkdir()
    empty = make_applied(tmp_path / "x", upto=None)
    assert (
        empty.zero is None
        and empty.camera(cam0) is cam0
        and empty.servo is None
        and "encoder zero error" in empty.placeholders()
    )


def test_the_cli_says_what_is_missing_and_what_cannot_run_yet(tmp_path, capsys):
    d = str(tmp_path)
    assert bringup.main(["can", "--real", "--dir", d]) == 3  # no recording: exit 3 and the recipe
    assert "poll_can" in capsys.readouterr().err
    assert bringup.main(["servo", "--real", "--dir", d]) == 2  # zero is not done
    assert "needs zero" in capsys.readouterr().err
    assert bringup.main(["status", "--real", "--dir", d]) == 0
    assert "next: can" in capsys.readouterr().out
    assert bringup.main(["next", "--real", "--dir", d, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["next"] == "can"
    assert bringup.main(["all", "--real", "--dir", d]) == 2  # only the simulated machine runs every step
    assert bringup.main(["camera", "--plan"]) == 0 and "24 poses" in capsys.readouterr().out


def test_a_check_prints_as_data():
    o = Outcome()
    o.under("x", 0.4, 0.3, warn_at=0.6)
    o.under("y", 0.7, 0.3, warn_at=0.6)
    assert [(c.ok, c.warn) for c in o.checks] == [(True, True), (False, False)] and not o.ok
    assert isinstance(o.checks[0], Check)


def test_zero_reads_two_stills_and_gates_on_what_they_leave(tmp_path, rig_json):
    """The vision zero's stills (host/camera/visionzero.py): two that agree give their mean as the zero; two that do not give nothing."""
    from ident.step_zero import analyse_zero

    c = ctx_of(tmp_path)
    z = np.random.default_rng(1).normal(0, 0.02, 6)
    np.savez_compressed(c.path("zero_stills.npz"), e_deg=np.degrees(np.stack([z + 0.001, z - 0.001])))
    o = analyse_zero(c)
    assert o.ok, [x for x in o.checks if not x.ok]
    assert np.degrees(np.abs(np.array(o.sections["zero"]) - z)).max() < 0.01 and set(o.sections) == {
        "zero",
        "zero_cov",
        "vision_zero",
    }
    np.savez_compressed(
        c.path("zero_stills.npz"), e_deg=np.degrees(np.stack([z, z + np.r_[0.03, np.zeros(5)]]))
    )  # a leg 1.7 deg apart: the plate moved
    bad = analyse_zero(c)
    assert not bad.ok and "agree" in bad.checks[1].name and not bad.sections
    np.savez_compressed(c.path("zero_stills.npz"), e_deg=np.degrees(z)[None])  # one still
    assert not analyse_zero(c).ok


def test_camera_is_resected_from_the_poses_and_the_noise_read_off_a_still_plate(tmp_path, rig_json):
    from host.cal import extrinsics as X
    from host.sense.marker import pixels
    from ident.step_camera import analyse_camera

    c = ctx_of(tmp_path)
    rng = np.random.default_rng(2)
    cam0 = c.camera
    d = np.r_[rng.normal(0, 1.7, 3), rng.normal(0, 0.6, 3), 0.002, 4.0, -3.0]
    truth = X.moved(cam0, d)
    poses = np.array(C.CAM_POSES)
    k = len(pixels(C.HOME, truth))  # the board's corners
    px = np.array(
        [
            pixels(p + np.r_[rng.normal(0, 0.05, 3), rng.normal(0, 0.005, 3)], truth) + rng.normal(0, 0.03, (k, 2))
            for p in poses
        ]
    )
    np.savez_compressed(c.path("camera_holds.npz"), poses=poses, px=px, frames=np.full(len(poses), 78))
    ft = np.arange(0.1, 3.0, 1 / 120)
    still = RunLog(
        np.arange(0, 3.0, 1e-3),
        np.zeros((3000, 6)),
        np.zeros((3000, 6)),
        np.ones((3000, 6)),
        np.zeros(3000),
        np.ones((3000, 6)),
        ft,
        [pixels(C.HOME, truth) + rng.normal(0, 0.45, (k, 2)) for _ in ft],
        Health.absent(),
        frame_truth_t=np.zeros(len(ft)),
        meta={},
    )
    still.save(c.path("camera_still.npz"))
    o = analyse_camera(c)
    assert o.ok, [x for x in o.checks if not x.ok]
    est = X.moved(cam0, np.array(o.sections["camera"]["delta"]))
    assert X.plate_error(truth, est)["rms"] < 0.3  # mm on the plate
    assert o.sections["camera"]["noise_px"] == pytest.approx(0.45, abs=0.07)
