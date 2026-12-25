"""REAL, after a repair (#1660): is each leg tight between its motor's encoder and the plate?

    TAKE THE BALL OFF THE PLATE FIRST. The zeros must be verified first (`cal recalibrate`): a repaired leg stands elsewhere than before.
    jobdesk real --why "after the repair: is every leg tight (#1660)" --expect 300 -- uv run python real-legcheck.py      from a checkout of the deployed version; about 4 minutes
    jobdesk run --why W -- sh -c 'SP2_STATE_DIR=~/sp2-state uv run python real-legcheck.py --tapes NAME NAME ...'      moves nothing: the slide between recordings already made

Home, slowly. The camera's reading of each crank against its encoder. Then twice --secs of shaking about home: every crank swings +-2 deg, each at a frequency of its
own (5.0 to 6.0 Hz), which loads the legs as the hardest ball tests did (speed up to about 75 deg/s, acceleration up to about 2,800 deg/s2). The path is compiled and
certified by the hub and run by the daemon, so a late host cannot disturb it. Then the camera again.

Two things are read from the plate's IMU against the encoders, and one from the camera. Each has one bar:
  slide   how far the plate's mean tilt moved against the encoders over the shaking, as degrees of one crank: 0.30 and more is loose. (80 sound trials: at most 0.16)
  spring  how much more the plate swings than the encoder at that leg's own frequency, over the middle of the other five legs: 1.08 and more is loose.
          (Six springs under the plate, computed: a leg at half its stiffness gives 1.11, and only that leg's own line rises.)
  camera  how far the crank moved against its encoder between the two camera readings: 1.0 deg and more is loose.
Legs lie in pairs that tilt the plate along nearly one line, so a small slide says "leg 2 or 3"; the camera then says which.
The last line is PASS, or FAIL with the leg and why. After a FAIL the drives are released. After a PASS the machine holds at home (`jobdesk real` then parks it).
PASS says: no leg slid or was soft under this much shaking. It does not say that a clamp will never slip."""

import argparse, json, os, sys, time

import numpy as np

sys.path.insert(0, os.getcwd())
if "--hub" not in sys.argv:  # (REAL's recordings; before core.paths is read)
    os.environ.setdefault("SP2_STATE_DIR", os.path.expanduser("~/sp2-state"))
from bench import inputs
from core import paths
from host.cal import imucal, imudyn
from host.tapes import imutape
from host.tapes.runlog import RunLog
from kin.crank import CrankIK
from space.scene import home_pose

SLIDE, SPRING, CAMERA = 0.30, 1.08, 1.0
ALIKE = 0.07  # deg of tilt: legs whose explanations of a slide differ by less are not told apart (the 0.16 deg of crank a sound machine shows)
SWING = 2.0  # deg of each crank
HZ = np.array([5.0, 5.2, 5.4, 5.6, 5.8, 6.0])  # leg 0 to 5: a line each, 0.2 Hz apart (90 s part them 20 times over)
F_TILT = 20.0  # Hz: the plate's own tilt resonance on six sound legs (measured 12-25), which lifts the lines by 1/(1-(f/F)^2)
AXES = ("x", "y", "z", "roll", "pitch", "yaw")
KG = np.array([0.9384891096549328, 1.008030720844494, 1.005374504976311])  # the gyro's scales and bias (deg/s), and its place on the plate
BIAS = np.radians([5.158536314555346, 1.2270409223870355, -1.4102007118109905])
MOUNT = np.array([[0, -0.5, 3**0.5 / 2], [0, -(3**0.5) / 2, -0.5], [1, 0, 0]]) / KG
IMU_LATE = 0.0085  # s: the IMU's filter behind the encoders


def per_crank(ik, pose):
    """(6, 6): the pose's change (mm, deg) a degree of each crank, about `pose`."""
    q = ik.solve(pose)
    return np.array([ik.forward(q + np.eye(6)[i] * np.radians(1.0), pose) - pose for i in range(6)])


def shaking(ik, secs):
    """The sweep routine's parameters: every crank on a line of its own. 32 rows at most: what moves the plate least of all is left out."""
    rows = [
        {"axis": a, "amp": float(abs(d)) * SWING, "f0": float(HZ[i]), "f1": float(HZ[i]), "law": "linear", "phase": (0.0 if d > 0 else 180.0) + 60.0 * i}
        for i, D in enumerate(per_crank(ik, np.asarray(home_pose(), float)))
        for a, d in zip(AXES, D)
    ]
    rows = sorted(rows, key=lambda r: -r["amp"])[:32]
    for r in rows:
        r["phase"] = r["phase"] if r["phase"] <= 360.0 else r["phase"] - 360.0
    return {"components": rows, "secs": float(secs), "ramp": 2.0}


def compare(file, pretend=None):
    """(t s, the plate's tilt by the IMU less by the encoders (n, 2) deg, its swing a sample by the encoders, by the IMU and as asked (n-1, 2) deg, tilt a degree of each
    crank (6, 2))."""
    file, rig, _ = inputs.of(str(file))
    ik = CrankIK(rig)
    run, rec = RunLog.read_tape(file, frames=False)
    cal = imucal.of(inputs.Record.of(file, rec.header).calibration() or {}, rig)
    im = imutape.of(rec)
    if len(im) < 1000:
        raise ValueError(f"{len(im)} IMU samples in the recording: the plate's IMU did not run")
    t = imudyn.host_times(im.stamp, im.t)
    k = (t > run.tick_t[0] + 0.05) & (t < run.tick_t[-1])
    t, f, w = t[k], im.f[k], im.w[k]
    trim = np.zeros(6) if run.trim is None else np.asarray(run.trim)
    q = np.column_stack([np.interp(t - IMU_LATE, *run.reads(i)) for i in range(6)]) + trim
    pose, g = np.empty((len(t), 6)), np.array([np.interp(t[0], run.tick_t, run.setpoint[:, j]) for j in range(6)])
    for n in range(len(t)):
        g = pose[n] = ik.forward(q[n], g)
    J = per_crank(ik, np.median(pose, 0))[:, 3:5]
    R = imudyn.rotations(pose)
    rate, dt = (w - BIAS) @ MOUNT.T, np.diff(t)

    def swing(R):
        E = np.einsum("nji,njk->nik", R[:-1], R[1:])
        return np.degrees(np.stack([E[:, 2, 1] - E[:, 1, 2], E[:, 0, 2] - E[:, 2, 0]], 1) / 2)

    enc = swing(R)
    ask = swing(imudyn.rotations(np.column_stack([np.interp(t - IMU_LATE, run.tick_t, run.setpoint[:, j]) for j in range(6)])))
    plate = ((rate[:-1] + rate[1:]) / 2 * dt[:, None])[:, :2]
    from scipy.signal import butter, sosfiltfilt

    p = pose[:, :3] / 1000 + np.einsum("nij,j->ni", R, np.zeros(3) if cal.r_mm is None else cal.r_mm / 1000)
    p = sosfiltfilt(butter(2, 12, fs=1 / np.median(dt), output="sos"), p, axis=0)
    want = np.einsum("nji,nj->ni", R, cal.up + np.gradient(np.gradient(p, t, axis=0), t, axis=0) / 9.80665)
    d = cal.specific_force(f) @ cal.A.T - want
    tilt, enc, plate, t = np.degrees(np.column_stack([d[:, 1], -d[:, 0]])), enc, np.degrees(plate), t - t[0]
    if pretend:  # (a test of this script: leg L slides from A to B deg through the recording and its line is G times as large)
        L, a, b, G = pretend
        tilt = tilt + np.outer(a + (b - a) * t / t[-1], J[L])
        x = np.exp(2j * np.pi * HZ[L] * t[1:])
        own = 2 * (enc * x[:, None]).mean(0)
        plate = plate + (G - 1) * (own[None] * x.conj()[:, None]).real
    return t, tilt, enc, plate, ask, J


def slide_of(change, J, cam=None):
    """(deg of one crank, the legs that may have slid): those that explain the change of tilt as well as the best one does; of them the one the camera saw move too."""
    a = np.array([change @ j / (j @ j) for j in J])
    left = np.array([np.linalg.norm(change - x * j) for x, j in zip(a, J)])
    legs = [int(i) for i in np.flatnonzero(left <= left.min() + ALIKE)]
    seen = [i for i in legs if cam is not None and abs(cam[i]) > abs(a[i]) / 2]
    return float(np.linalg.norm(change) / np.linalg.norm(J, axis=1).mean()), seen or legs


def springs(t, enc, plate, ask, a, b):
    """Each leg's line: the plate's swing over the encoders', the resonance of a sound plate taken out; the encoders' over the asked (1: it swung as asked); the asked,
    largest 1."""
    m = (t[1:] > a) & (t[1:] < b)
    tm, win = (t[1:] + t[:-1])[m] / 2, np.hanning(m.sum())[:, None]
    X = np.column_stack([fn(2 * np.pi * f * tm) for f in HZ for fn in (np.cos, np.sin)] + [np.ones(len(tm))])
    c = [np.linalg.lstsq(X * win, y[m] * win, rcond=None)[0] for y in (enc, plate, ask)]
    e, p, q = (np.array([x[2 * i] - 1j * x[2 * i + 1] for i in range(6)]) for x in c)
    g = np.array([np.vdot(e[i], p[i]) / np.vdot(e[i], e[i]) for i in range(6)])
    size = np.linalg.norm(q, axis=1)
    return np.abs(g) * (1 - (HZ / F_TILT) ** 2), np.linalg.norm(e, axis=1) / size, size / size.max()


def tapes(files):
    """Recordings already made, in order: the slide of each against the first."""
    first = None
    for f in files:
        try:
            t, tilt, *_, J = compare(f)
        except ValueError as e:
            print(f"{os.path.basename(f)[:48]:48s} {e}", flush=True)
            continue
        y = tilt[t > 1.0].mean(0)
        first = y if first is None else first
        s, legs = slide_of(y - first, J)
        print(f"{os.path.basename(f)[:48]:48s} slide {s:5.2f} deg of crank" + (f", leg {' or '.join(map(str, legs))}" if s > SLIDE else ""), flush=True)


def camera(c, n=5):
    """The median of n camera readings: each crank against its encoder (deg)."""
    from host.base.refused import Refused

    look = lambda **k: c.ask({"type": "cal", "action": "vision", **k})
    rows, end = [], time.monotonic() + 45.0
    while len(rows) < n and time.monotonic() < end:
        since = (look()["last"] or {}).get("at", 0.0)
        try:
            c.ask({"type": "cal", "action": "vision.measure"})
        except Refused as e:  # (the hub's own zero check has the camera: asked again)
            if "busy" not in str(e):
                raise
        while time.monotonic() < end:
            time.sleep(0.2)
            if not (s := look(since=since))["busy"]:
                rows += [r["e_deg"] for r in s["rows"] if r.get("ok") and r.get("e_deg") is not None]
                break
    if len(rows) < 3:
        raise RuntimeError(f"the camera read the cranks {len(rows)} times in 45 s, 3 wanted (stickers in view? light?)")
    return np.median(np.array(rows, float), 0)


def main():
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--hub", default="real")
    ap.add_argument("--secs", type=float, default=90.0, help="each of the two shakings")
    ap.add_argument("--tapes", nargs="+")
    ap.add_argument("--no-camera", action="store_true", help="the emulated machine has no camera")
    ap.add_argument("--pretend", help="LEG,DEG,GAIN: a test of this script, never of a machine: that leg slides DEG and its line is GAIN times as large")
    A = ap.parse_args()
    if A.tapes:
        return tapes(A.tapes)
    from host.analysis import recdrive
    from host.client.api import Client
    from host.client.cli import hub_url
    from host.served import runbundle

    fake = None if not A.pretend else (int(A.pretend.split(",")[0]), *map(float, A.pretend.split(",")[1:]))
    home, t0, why, tag = np.asarray(home_pose(), float), time.monotonic(), [], time.strftime("legcheck-%m%d-%H%M%S")
    say = lambda s: print(f"{time.monotonic() - t0:4.0f} s  {s}", flush=True)
    c, held = Client(hub_url(A.hub), who="after the repair: is every leg tight (#1660)"), False
    try:
        c.claim()
        if recdrive.state(c) != "on":
            c.power("enable", timeout=20)
        recdrive.go(c, home, 0.2)
        say("at home")
        c.ask({"type": "esp", "action": "hold"}, timeout=10.0)
        held = True
        before = None if A.no_camera else camera(c)
        if before is not None:
            say(f"camera, crank less encoder: {np.round(before, 2).tolist()} deg")
            if np.abs(before).max() > 3.0:
                raise RuntimeError(f"leg {int(np.abs(before).argmax())} stands {np.abs(before).max():.1f} deg from its encoder before any shaking: run `cal recalibrate`, then this again")
        ik = CrankIK(json.loads((paths.ASSETS / "rig.json").read_text()))
        name = c.save_routine("legcheck", "sweep", shaking(ik, A.secs))
        files = []
        for k in range(2):
            c.record(f"{tag}-{k}", "routine", routine=name)
            if not c.wait_for(lambda f: f["host"]["script"] is None, timeout=A.secs * 3 + 60):
                raise TimeoutError("the shaking did not end")
            c.wait_recorded(f"{tag}-{k}", timeout=120.0)
            if recdrive.state(c) != "on":
                raise RuntimeError(f"the machine did not stay on: {recdrive.power_block(c)}")
            files.append(runbundle.tape_file(f"{tag}-{k}"))
            say(f"shaking {k + 1} of 2 done, recorded as {tag}-{k}")
        after = None if A.no_camera else camera(c)
        if after is not None:
            say(f"camera again: {np.round(after, 2).tolist()} deg")

        got = [compare(f, None if fake is None else (fake[0], fake[1] * k / 2, fake[1] * (k + 1) / 2, fake[2])) for k, f in enumerate(files)]
        first = got[0][1][(got[0][0] > 3) & (got[0][0] < 13)].mean(0)
        last = got[1][1][got[1][0] > got[1][0][-1] - 13][: 200 * 10].mean(0)
        cam = None if before is None else after - before
        if cam is not None and fake:
            cam[fake[0]] += fake[1]
        s, slid = slide_of(last - first, got[0][-1], cam)
        slid = slid if s >= SLIDE else []
        g, size, asked = map(np.array, zip(*(springs(t, e, p, q, 3.0, t[-1] - 3.0) for t, _, e, p, q, _ in got)))
        g = g.max(0)
        rel = np.array([g[i] / np.median(np.delete(g, i)) for i in range(6)])
        print("leg  spring  camera   verdict")
        for i in range(6):
            bad = [x for x, b in (("spring", rel[i] >= SPRING), ("camera", cam is not None and abs(cam[i]) >= CAMERA)) if b]
            marks = bad + ["slide"] * (i in slid)
            print(f" {i}    {rel[i]:.3f}  {'  -  ' if cam is None else f'{cam[i]:+5.2f}'}    {'LOOSE (' + ', '.join(marks) + ')' if marks else 'tight'}")
            why += [f"leg {i} (drive {i + 1}) is loose: {', '.join(bad)}"] if bad else []
        if slid:
            why.append(f"leg {' or '.join(map(str, slid))} (drive {' or '.join(str(i + 1) for i in slid)}) is loose: slide {s:.2f} deg")
        print(f"slide by the IMU: {s:.2f} deg of crank (bar {SLIDE}); gains {np.round(g, 3).tolist()}; swung/asked {np.round(size, 2).tolist()}; asked {np.round(asked, 2).tolist()}")
        if size.min() < 0.8 or asked.min() < 0.2:
            why.append("a leg did not swing as asked: the spring reading is void")
    except BaseException as e:  # noqa: BLE001 (the last line says how it ended, whatever ended it)
        why.append(f"not finished: {type(e).__name__}: {e}")
    if held:
        try:
            c.ask({"type": "esp", "action": "release"}, timeout=10.0)
        except Exception as e:  # noqa: BLE001
            say(f"the IMU's stream was not given back: {e}")
    if any("loose" in w for w in why):
        try:
            c.power("release", timeout=10)
            say("drives released")
        except Exception as e:  # noqa: BLE001
            say(f"NOT released: {e}")
    c.close()
    word = "" if not fake else " (PRETENDED: a test of the script)"
    word += " (without the camera)" if A.no_camera else ""
    print(f"{'FAIL ' + '; '.join(why) if why else 'PASS every leg is tight'}{word}, {time.monotonic() - t0:.0f} s")
    sys.exit(1 if why else 0)


if __name__ == "__main__":
    main()
