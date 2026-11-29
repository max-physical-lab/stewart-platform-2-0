"""Steps 3-4: which leg a CAN address drives and which way +q turns it (the detector: the mapping is the user's call), and the
homing: the motor turn each crank is on after a boot, from the blocks (A) cross-checked by the camera (C)
(docs/bringup.md §1, §1.1; ident/legmap.py, ident/turns.py).
"""

from __future__ import annotations

import json
import numpy as np

from .calfile import Outcome
from .calibrate import HOME
from .ctx import Ctx

STEP_DEG = 3.0  # deg of crank: the legmap step (others held, <= 1 A on the real drive)
COS_MIN, GAP_MIN, CONFUSABLE_MIN = 0.97, 0.15, 20.0  # a leg's column explains the step; its runner-up is this far below; legs this far apart (deg)
SIZE = (0.6, 1.4)  # the plate's response against the model's for 3 deg: a drive that did not move is not a mapping
TURN_WARN = 0.16  # of a turn: bringup.md §1.1's measured reach with the unknown zero error (refuse at turns.AMBIGUOUS)
RECIPE_LEG = ("Marker camera on, plate at home (after h5), drives enabled. For each CAN address a = 0..5 in turn: hold the others, move\n"
              "address a by +3 deg then back, then by -3 deg then back (<= 1 A, abort on any drive state != on); hold each of the four\n"
              "poses 1 s and average the marker pixels over the last 0.5 s. Write <dir>/runs/legmap.npz with px (6, 4, 88, 2) = address,\n"
              "[home, +3, home, -3], ChArUco corner id (NaN: not seen), (x, y) and step_deg = 3.")
RECIPE_HOME = ("Boot from the blocks (the plate where H5 left it), drives off, marker camera on. Write <dir>/runs/homing.json =\n"
               "{\"q_read_rad\": [6 cranks the boot resolved from 0x35 + the stored landing], \"px\": [[x, y] x 88 ChArUco corners, NaN where not seen, the mean of >= 20 frames]}")


def leg_job(a):
    """One address stepped +-3 deg with the plate watched: (4, k, 2) mean pixels at [home, +, home, -]. The wiring is the
    machine's: address `addr` turns leg perm[addr] by sign[addr] times the step, the others hold (the host never sees it)."""
    from . import sim
    w, perm, sign, addr = a
    ik = _ik(w)
    q0 = ik.solve(HOME, np.zeros(6))
    leg = np.radians(STEP_DEG) * sign[addr] * np.eye(6)[perm[addr]]
    plus, minus = q0 + leg, q0 - leg
    sps = [HOME, ik.forward(plus, HOME), HOME, ik.forward(minus, HOME)]
    obs, _, _ = sim.hold_markers(w, sps, hold=1.0, move=0.6)
    return np.array([px for _, px in obs])


def _ik(w):
    import json as _json

    from balance.kin import CrankIK
    from balance.plant import ASSETS
    return CrankIK(_json.loads((ASSETS / "rig.json").read_text()))


def record_legmap(ctx: Ctx) -> None:
    t = ctx.truth
    assert t is not None
    px = np.array(list(ctx.pool.map(leg_job, [(ctx.world, list(t.perm), list(t.sign), a) for a in range(6)])))
    np.savez_compressed(ctx.path("legmap.npz"), px=px, step_deg=STEP_DEG)


PROBE_RECIPE = ("Platform rig: marker camera on, plate at home, drives enabled. Write <dir>/runs/legmap_probe.npz with poses (2, 6) = home and the "
                "probe pose (ident/legmap_pose.py probe_pose), px (2, 88, 2) = the board's corners in each pose (NaN where not seen).")


def analyse_legmap_probe(ctx: Ctx, path) -> Outcome:
    """The platform rig's legmap from one pose move (ident/legmap_pose.py): the commanded crank changes per index and the camera's
    physical ones, matched by assignment; the margin says whether the match is separated."""
    from balance.camera import Camera

    from . import legmap_pose as LP
    from .marker import pose_from_pixels
    d = np.load(path)
    poses, px = d["poses"], d["px"]
    ik, cam = ctx.ik, Camera(ctx.rig)
    o = Outcome(runs=["runs/legmap_probe.npz"])
    seen = np.isfinite(px).sum(axis=(1, 2)) >= 6
    o.check("board in view at both poses", int(seen.sum()), "== 2", bool(seen.all()), note="the board must be in view at home and at the probe")
    if not seen.all():
        return o
    home = pose_from_pixels(px[0], cam, None, poses[0])[0]
    probe = pose_from_pixels(px[1], cam, None, poses[1])[0]
    dq_cmd, dq_obs = LP.dq_of(ik, poses[1], poses[0]), LP.dq_of(ik, probe, home)
    try:
        perm, margin = LP.assign(dq_cmd, dq_obs, LP.SIGMA_RAD)
    except ValueError as e:
        o.check("the probe separates the six legs", 0, f">= {LP.MARGIN_MIN}", False, note=str(e))
        return o
    o.check("the probe separates the six legs (margin)", round(margin, 3), f">= {LP.MARGIN_MIN}", margin >= LP.MARGIN_MIN)
    resid = float(np.abs(dq_cmd - dq_obs[perm]).max() / LP.SIGMA_RAD)
    o.check("each command matches its leg's camera change (sigma)", round(resid, 2), "<= 6", resid <= 6)
    signs = [int(np.sign(dq_cmd[i]) == np.sign(dq_obs[perm[i]])) * 2 - 1 for i in range(6)]
    legs = [int(p) for p in perm]
    ok_user = bool(ctx.opts.get("confirm"))
    o.check("user sign-off of the table against the wiring", "yes" if ok_user else "pending", "--confirm", ok_user, warn=not ok_user,
            note="the mapping and sign are the user's call (CLAUDE.md, docs/bringup.md §8 #1)")
    o.values = {"leg_of_address": legs, "sign_of_address": signs, "margin": margin}
    o.sections = {"leg_map": {"leg_of_address": legs, "sign_of_address": signs, "confirmed": ok_user, "method": "pose-probe"}}
    o.next = ([] if ok_user else ["USER: check the table against the wiring (index -> leg, +q direction), then `legmap --confirm`."])
    return o


def analyse_legmap(ctx: Ctx) -> Outcome:
    if ctx.path("legmap_probe.npz").exists():  # the platform rig's legmap: one pose move (ident/legmap_pose.py), no per-leg move
        return analyse_legmap_probe(ctx, ctx.path("legmap_probe.npz"))
    from balance.camera import Camera

    from . import legmap
    from .marker import pose_from_pixels
    d = np.load(ctx.need("legmap.npz", RECIPE_LEG))
    px, step = d["px"], float(d["step_deg"])
    ik, cam = ctx.ik, Camera(ctx.rig)
    cols = legmap.columns(ik, HOME)
    o = Outcome(runs=["runs/legmap.npz"])
    legs, signs, worst = [], [], {"cos": 1.0, "gap": 1.0, "size": 9.0}
    agree = True
    for a in range(6):
        poses = [pose_from_pixels(px[a, j], cam, None, HOME)[0] for j in range(4)]
        m1, m2 = legmap.match(ik, HOME, poses[1] - poses[0]), legmap.match(ik, HOME, poses[3] - poses[2])
        s1, s2 = m1["sign"], -m2["sign"]  # (a reverse step shows the opposite way round)
        agree &= m1["leg"] == m2["leg"] and s1 == s2
        legs.append(m1["leg"])
        signs.append(s1)
        for m in (m1, m2):
            worst["cos"] = min(worst["cos"], m["cos"])
            worst["gap"] = min(worst["gap"], m["cos"] - m["runner_up"])
        got = np.linalg.norm(legmap.SCALE * (poses[1] - poses[0]))
        worst["size"] = min(worst["size"], got / (np.linalg.norm(cols[:, m1["leg"]]) * np.radians(step)))
    o.check("each address: + and - steps name the same leg and sign", int(agree), "== 1", agree)
    o.check("six addresses name six distinct legs", len(set(legs)), "== 6", len(set(legs)) == 6)
    o.check("weakest match cos", worst["cos"], f">= {COS_MIN}", worst["cos"] >= COS_MIN)
    o.check("runner-up gap", worst["gap"], f">= {GAP_MIN}", worst["gap"] >= GAP_MIN)
    o.check("response size vs model (smallest)", worst["size"], f">= {SIZE[0]}", worst["size"] >= SIZE[0])
    conf = legmap.confusable(ik, HOME)
    o.check("closest two legs' columns (deg)", conf, f">= {CONFUSABLE_MIN}", conf >= CONFUSABLE_MIN)
    ok_user = bool(ctx.opts.get("confirm"))
    o.check("user sign-off of the table against the wiring", "yes" if ok_user else "pending", "--confirm", ok_user, warn=not ok_user,
            note="the mapping and sign are the user's call (CLAUDE.md, docs/bringup.md §8 #1)")
    o.values = {"leg_of_address": legs, "sign_of_address": signs, **worst}
    o.sections = {"leg_map": {"leg_of_address": legs, "sign_of_address": signs, "confirmed": ok_user, "step_deg": step}}
    o.next = ([] if ok_user else ["USER: check the table against the wiring (address -> leg, +q direction), then `legmap --confirm`."]) + \
        (["USER, in a terminal (agents do not sign): `uv run python -m host.calcli signoff --by <you> --basis legmap-step`."] if ok_user else []) + \
        ["Next: homing (boot from the blocks; the camera cross-checks the turn counts)."]
    return o


def record_homing(ctx: Ctx) -> None:
    from balance.sensor import CameraSpec

    from .extrinsics import moved
    from .log import Recorder
    from .marker import MarkerSensor, mean_seen
    from .step_can import cold
    w = ctx.world
    p, host, run, _ = cold(w.zero, w.ball)
    while run.machine.fw.state == "booting":
        run.step()
    sensor = MarkerSensor(p, spec=CameraSpec(latency=w.camera.latency, noise_px=w.camera.noise_px), seed=w.seed)
    if w.cam is not None:
        sensor.cam = moved(sensor.cam, w.cam)
    run.sensor = sensor
    rec = Recorder().attach(host, run.machine)
    run.advance(p.t + 1.0)
    r = rec.run()
    px = [f for f in r.frame_px if f is not None]
    ctx.path("homing.json").write_text(json.dumps({"q_read_rad": run.machine.status().q.tolist(),
                                                   "px": mean_seen(px[len(px) // 3:]).tolist() if px else None, "frames": len(px)}))


def analyse_homing(ctx: Ctx) -> Outcome:
    from balance.camera import Camera

    from . import turns
    d = json.loads(ctx.need("homing.json", RECIPE_HOME).read_text())
    o = Outcome(runs=["runs/homing.json"])
    ik, cam = ctx.ik, Camera(ctx.rig)
    ratio = float(ctx.rig["gearbox"]["ratio"])
    turn = 2 * np.pi / ratio
    q = np.array(d["q_read_rad"])
    old = ctx.cal.get("homing", {})
    o.check("board corners in view at the landing pose", "yes" if d.get("px") else "no", "some", d.get("px") is not None,
            note="no corner in view: option C is unusable here -> D or E (the user's call, H4)")
    if d.get("px") is None:
        return o
    px = np.array(d["px"])
    k_a = np.floor(q / turn).astype(int)
    try:
        guess = ik.forward(q, np.zeros(6))
    except (ValueError, RuntimeError):
        guess = np.zeros(6)
    from .marker import pose_from_pixels
    pose = pose_from_pixels(px, cam, None, guess)[0]
    k_c, margin = turns.turn_counts(ik, ratio, q - k_a * turn, pose)
    o.check("A (blocks) and C (camera) agree on all six turn counts", int((k_c == k_a).sum()), "== 6", bool((k_c == k_a).all()),
            note="a disagreement: refuse to enable and say which leg")
    o.under("turn margin, worst leg (of a turn)", float(margin.max()), TURN_WARN, warn_at=turns.AMBIGUOUS - 1e-9,
            note=f"refused at {turns.AMBIGUOUS}")
    if "landing_deg" in old:
        off = float(np.abs(np.degrees(q) - np.array(old["landing_deg"])).max())
        o.under("boot cranks vs H5's landing (deg)", off, 0.5 * 11.25, warn_at=11.25, note="A's window is +-11.25 deg")
    o.values = {"k": k_c.tolist(), "margin": margin.tolist(), "q_deg": np.degrees(q).tolist()}
    o.sections = {"homing": {**old, "option": "A+C", "turns": k_a.tolist(), "turn_margin": margin.tolist(), "landing_cranks_rad": q.tolist(),
                             "turn_rad": turn}}
    o.next = ["Next: level (coarse, 7 Balance holds with a ball at the centre of the plate; ~2 min). Camera first if C was marginal."]
    return o
