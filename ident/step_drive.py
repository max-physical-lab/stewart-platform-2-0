"""Steps 6-7: the drives' response (kp, kv, td from the `host.rules.excite` stream and the hammer tap; J0 is the bench's, not fitted,
#1293) and the camera's latency (the markers against the encoders, three shakes), with the H7 stop (docs/bringup.md §3, §4, §9 H7; ident/servo.py,
ident/tapfit.py, ident/latency.py).
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from host.rules import excite as stream

from . import latency, servo
from host.cal.calfile import Outcome
from .ctx import Ctx
from .dossier import Dossier

DRY = (
    0.25,
    0.4,
)  # the scales of the dry runs, in order, before the full stream (0.5 peaks at ~1600 RPM on the simulated drive: over its own gate)
RPM_DRY = 1500.0  # motor RPM: until the servo step clears it (K8 limit cycle), servo42d-model §6
RPM_FULL = 1.02 * servo.RPM_CAP  # the F5 speed field is the cap; a log above it is a drive that ignored it
KP_KV_RANGE = (
    0.5,
    2.0,
)  # × the fitted drive: what the mode sweeps tested; outside it nothing is validated; warn outside 0.7-1.4
RMS_MOTOR = 0.10  # rad of motor: the fit's residual (the sim's: 0.044-0.049)
MISFIT = (
    0.2  # the centre tap's six legs against the fitted drive's own waveform (bringup.md "the six legs ring together")
)
TD_MAX = 6e-3  # s: tolerated 2-4 ms extra (Balance), more is a different machine
H7 = 0.030  # s: Return needs the camera's exposure -> host latency under this
SPREAD_PASS, SPREAD_EARLY = (
    0.5e-3,
    3e-3,
)  # s: the repeats' sd the real camera shows (+-0.5 ms); above 3 ms use the early end
REPEATS = 3
RECIPE_DRY = (
    "Plate level (after level), hand on the supply, 0x9D at 129 deg motor: stream host.rules.excite.excite(t, {s}) from home for\n"
    "{T:.1f} s with the host's Recorder on and save the Run to <dir>/runs/servo_dry_{s}.npz. Then `servo --scale {s}`."
)
RECIPE_SERVO = (
    "After both dry runs passed: the full stream (scale 1) -> <dir>/runs/servo.npz; then the hammer tap straight down at the centre\n"
    "(soft mallet / fingertip, ~0.1-0.2 N.s, one hit, no follow-through; hold still >= 0.8 s before, record >= 1 s after) -> tap.npz\n"
    "(3 repeats; tap.npz is the best by SNR). Recorder.attach(host, machine) + RunLog.save; trim = the Cal in force."
)
RECIPE_LAT = (
    "Plate level, camera + marker pattern on: the host streams ident.latency.excite(t) for 5 s (multisine, 6 deg roll) with the\n"
    "Recorder on; RunLog.save to <dir>/runs/latency.npz, latency_2.npz, latency_3.npz (3 repeats: the real USB jitter is the spread)."
)


def peak_rpm(run, ratio: float, skip: float = 0.25) -> float:
    """Highest motor speed the encoders read in the log, RPM. The first `skip` s are left out: the stream starts at home, but
    the simulated plant starts at its model zero and snaps to it in the first few reads (a start-up, not the excitation)."""
    w = 0.0
    for i in range(run.sent.shape[1]):
        t, q = run.reads(i)
        k = t >= t[0] + skip
        w = max(w, float(np.abs(np.diff(q[k]) / np.diff(t[k])).max()))
    return w * ratio * 60 / (2 * np.pi)


def record_servo_dry(ctx: Ctx, scale: float) -> None:
    from . import sim  # lazy: defers coal/mujoco/numba/scipy

    run = sim.stream(ctx.world, lambda t: stream.excite(t, scale), stream.T_MULTI + 0.5, ctx.zero)
    run.save(ctx.path(f"servo_dry_{scale}.npz"))


def analyse_servo_dry(ctx: Ctx, scale: float) -> Outcome:
    from host.tapes.runlog import RunLog  # lazy: defers cv2/numba

    o = Outcome(runs=[f"runs/servo_dry_{scale}.npz"])
    run = RunLog.load(ctx.need(f"servo_dry_{scale}.npz", RECIPE_DRY.format(s=scale, T=stream.T_MULTI + 0.5)))
    rpm = peak_rpm(run, float(ctx.rig["gearbox"]["ratio"]))
    o.under(f"peak motor speed at scale {scale} (RPM)", rpm, RPM_DRY, note="over it: stop, do not go to the next scale")
    flags = ctx.path("servo_flags.json")
    if flags.exists():
        import json

        fl = json.loads(flags.read_text()).get("flags", [])
        o.check("0x9D / 0x3E flags", ",".join(map(str, fl)) or "none", "none", not fl)
    o.values = {"scale": scale, "peak_rpm": rpm}
    o.next = [
        f"Next: servo --scale {DRY[DRY.index(scale) + 1]}"
        if scale != DRY[-1]
        else "Next: the full stream (servo, scale 1), hand on the supply."
    ]
    return o


def record_servo(ctx: Ctx) -> None:
    from . import sim  # lazy: defers coal/mujoco/numba/scipy

    w, z = ctx.world, ctx.zero
    sim.stream(w, stream.excite, stream.T_MULTI + 0.5, z).save(ctx.path("servo.npz"))
    sim.tap(w, z).save(ctx.path("tap.npz"))


def analyse_servo(ctx: Ctx) -> Outcome:
    from .validate import analyse_servo as fit  # lazy: defers cv2/numba/scipy

    o = Outcome(runs=["runs/servo.npz", "runs/tap.npz"])
    dry = ctx.cal.get("servo_dry", {})
    for s in DRY:
        o.check(
            f"dry run at scale {s} passed first",
            "yes" if dry.get(str(s), {}).get("ok") else "no",
            "yes",
            bool(dry.get(str(s), {}).get("ok")),
        )
    if not o.ok:
        o.next = [f"Run the dry streams in order first: servo --scale {DRY[0]}, then --scale {DRY[1]}."]
        return o
    d = Dossier(ctx.runs)
    ctx.need("servo.npz", RECIPE_SERVO)
    ctx.need("tap.npz", RECIPE_SERVO)
    try:
        a = fit(d)
    except servo.NotConverged as e:  # a failed gate: the check names the next step, and no `servo` section is written
        o.check("indirect inference solved g = 0 within tol", "no", "yes", False, note=str(e))
        return o
    rpm = peak_rpm(d.run("servo"), float(ctx.rig["gearbox"]["ratio"]))
    kp_r, kv_r = a["kp"] / a["kp_nominal"], a["kv"] / a["kv_nominal"]
    for name, v in (("kp / fitted drive", kp_r), ("kv / fitted drive", kv_r)):
        ok = KP_KV_RANGE[0] <= v <= KP_KV_RANGE[1]
        o.check(
            name,
            v,
            f"in {KP_KV_RANGE}",
            ok,
            warn=ok and not 0.7 <= v <= 1.4,
            note="outside what the mode sweeps tested: stop and report",
        )
    o.check("indirect inference solved g = 0 within tol", "yes", "yes", True)
    o.under("td, leg mean (ms)", 1e3 * a["td_fit"], 4.0, warn_at=1e3 * TD_MAX, note="Balance tolerates 2-4 ms extra")
    o.under("fit residual (rad of motor)", a["rms_motor_rad"], RMS_MOTOR)
    o.under("peak motor speed, full stream (RPM)", rpm, RPM_FULL)
    mis = _tap_misfit(d, a)
    o.under("centre tap vs the fitted drive's own waveform (misfit)", mis, MISFIT)
    o.values = {**{k: v for k, v in a.items() if not isinstance(v, list)}, "tap_misfit": mis, "peak_rpm": rpm}
    o.sections = {
        "servo": {
            "kp": a["kp"],
            "kv": a["kv"],
            "td": a["td"],
            "td_fit": a["td_fit"],
            "td_legs": a["td_legs"],
            "j0": a["j0"],
            "rms_motor_rad": a["rms_motor_rad"],
            "tap_misfit": mis,
            "kp_nominal": a["kp_nominal"],
            "kv_nominal": a["kv_nominal"],
            "ratios": {"kp": kp_r, "kv": kv_r},
        }
    }
    o.next = [
        "Back-drive friction, belt compliance and the supply's sag are in this log but NOT extracted: they stay placeholders (bringup §3 'Real machine').",
        "Next: latency (the 5 s shake x3; H7: stop if the latency is over 30 ms).",
    ]
    return o


def _tap_misfit(d: Dossier, a: dict) -> float:
    from . import tapfit  # lazy: defers cv2/numba
    from .sim import World, tap_trace  # lazy: defers coal/mujoco/numba/scipy

    w = World(servo={"kp": a["kp"], "kv": a["kv"], "td": a["td"]}, j0=a["j0"], seed=1)
    return float(tapfit.mismatch(tapfit.window(d.run("tap"))[1], tap_trace(w))[0])


def record_latency(ctx: Ctx) -> None:
    from . import sim  # lazy: defers coal/mujoco/numba/scipy

    for k in range(REPEATS):
        run = sim.shake(replace(ctx.world, seed=ctx.world.seed + 7 * k), 5.0, None, ctx.zero)[0]
        run.save(ctx.path("latency.npz" if k == 0 else f"latency_{k + 1}.npz"))


def analyse_latency(ctx: Ctx) -> Outcome:
    from host.tapes.runlog import RunLog  # lazy: defers cv2/numba
    from host.sense.marker import local_of  # lazy: defers cv2/numba

    cam, ik = ctx.camera, ctx.ik
    local = local_of(cam)
    names = ["latency.npz"] + [f"latency_{k}.npz" for k in range(2, REPEATS + 1)]
    o = Outcome(runs=[f"runs/{n}" for n in names])
    runs = [RunLog.load(ctx.need(n, RECIPE_LAT)) for n in names]
    try:
        est = [latency.estimate(r, ik, cam, local, trim=ctx.zero) for r in runs]
    except latency.NoMinimum as e:  # a failed gate: no `latency` section is written
        o.check("latency found inside the scan", "none", "a minimum", False, note=str(e))
        return o
    taus = np.array([e["tau"] for e in est])
    tau, spread = float(taus.mean()), float(taus.std(ddof=1))
    use = float(taus.min() if spread > SPREAD_EARLY else tau)  # Balance wants the stamp early rather than late
    o.check(
        "H7: camera exposure -> host latency (ms)",
        1e3 * tau,
        "<= 30",
        tau <= H7,
        note="STOP and report; do not tune around it (no filter lead, no host-side compensation): the camera / mode is the user's call (H7)",
    )
    o.under(
        "repeat spread, sd (ms)",
        1e3 * spread,
        1e3 * SPREAD_PASS,
        warn_at=1e3 * SPREAD_EARLY,
        note="above 3 ms the early end is used",
    )
    o.under("residual (px rms)", max(e["rms_px"] for e in est), 1.0)
    o.values = {
        "tau_ms": 1e3 * tau,
        "spread_ms": 1e3 * spread,
        "tau_use_ms": 1e3 * use,
        "repeats_ms": (1e3 * taus).tolist(),
        "rms_px": [e["rms_px"] for e in est],
    }
    o.sections = {
        "latency": {
            "tau": tau,
            "tau_use": use,
            "spread": spread,
            "repeats": taus.tolist(),
            "sd": [e["sd"] for e in est],
        }
    }
    o.next = [
        "Next: camera (intrinsics + extrinsics from the marker pattern at the 24 poses; noise from a still plate)."
    ]
    return o
