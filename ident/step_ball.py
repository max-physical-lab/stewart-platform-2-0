"""Steps 10-11: the ball's contact law on the level held plate (golf, ping-pong) and the wall rally's tennis ball and wall
(docs/bringup.md §5, §5.2; ident/ball.py -> returning/fit.py). mu is not identifiable in the strike regime and stays the prior.
"""

from __future__ import annotations

import json
from dataclasses import replace

import numpy as np

from balance.ball import BALLS

from .ball import fit_law
from .calfile import Outcome
from .ctx import Ctx

BALL_STEP = ("golf", "pingpong")
THROWS, CELL_MIN = 72, 3  # >= 72 throws, >= 3 per (v_n, v_t) cell: e within 2 % at 12 mm/s arc noise (bringup §5)
V_RMS, V_RMS_WARN = 0.03, 0.02  # m/s: what the fitted law leaves of the outgoing velocity; above WARN take 168 throws (the arcs' noise)
ARC_NOISE = 0.012  # m/s per component: the sim's camera arcs (bringup §5: 12 mm/s)
VN, VT = (0.5, 1.0, 2.0, 3.0, 4.0, 6.0), (0.0, 0.3, 1.0, 2.0)
E_RANGE = (0.3, 1.0)
EW_RANGE, EW_SD, WALL_MM, N_EW = (0.5, 0.95), 0.06, 15.0, 20  # the wall's e; the per-bounce sd the host sees; the host's learned face offset from the tape; bounces to read
RECIPE_BALL = ("Level held plate (after level-final), {n} throws of the {b} ball, no spin: drops 2-50 cm and the pitcher's oblique throws (host/pitch.py),\n"
               ">= {c} per (v_n, v_t) cell; arcs by returning/restitution.py _arc from the camera. Write <dir>/runs/ball_{b}.npz with v_in, v_out\n"
               "(n x 3, m/s, plate frame, z the normal). One ball type at a time; a net so it does not leave.")
RECIPE_RALLY = ("The tennis ball first (`ball --ball tennis` files: drops 0.05-1 m, >= 72 throws -> ball_tennis.npz). Then the wall: tape from the\n"
                "plate's centre to the face (+-5 mm) and its azimuth from the camera's +x: pass --wall-distance M --wall-azimuth DEG. Then serve a\n"
                "rally of >= {n} bounces and save the host's log <dir>/runs/rally.json = {{\"ew_obs\": [...], \"ew_hat\": e, \"wall_hat\": offset_mm, \"hits\": n}}\n"
                "(the `ew_obs`, `ew_hat`, `wall_hat` of rally/trial.py's metrics).")


def true_law(name: str, truth):
    from returning.strike import Law
    from returning.strike import law as law_of
    nom = law_of(BALLS[name])
    t = truth.ball[name]
    return Law(nom.e_v, tuple(t["e"] * np.asarray(nom.e_val)), nom.lam, nom.mu * t["mu"], "hidden")


def throws(law, ball, sd: float, rng) -> tuple[np.ndarray, np.ndarray]:
    from returning.strike import strike
    v_in, v_out = [], []
    for vn in VN:
        for vt in VT:
            for _ in range(THROWS // (len(VN) * len(VT))):
                v = np.array([vt, 0.0, -vn]) + rng.normal(0, 0.01, 3) * (vt > 0)
                v_out.append(strike(v, np.zeros(3), np.array([0.0, 0.0, 1.0]), 0.0, law, ball)["v"] + rng.normal(0, sd, 3))
                v_in.append(v)
    return np.array(v_in), np.array(v_out)


def record_ball(ctx: Ctx, names=BALL_STEP) -> None:
    t = ctx.truth
    assert t is not None
    for i, n in enumerate(names):
        v_in, v_out = throws(true_law(n, t), BALLS[n], ARC_NOISE, np.random.default_rng([t.seed, 61, i]))
        np.savez_compressed(ctx.path(f"ball_{n}.npz"), v_in=v_in, v_out=v_out)


def fit_ball(ctx: Ctx, name: str, o: Outcome) -> dict:
    d = np.load(ctx.need(f"ball_{name}.npz", RECIPE_BALL.format(n=THROWS, b=name, c=CELL_MIN)))
    v_in, v_out = d["v_in"], d["v_out"]
    o.runs.append(f"runs/ball_{name}.npz")
    cells: dict = {}
    for a in v_in:
        k = (round(-a[2], 1), round(float(np.hypot(a[0], a[1])), 1))
        cells[k] = cells.get(k, 0) + 1
    o.check(f"{name}: throws", len(v_in), f">= {THROWS}", len(v_in) >= THROWS)
    o.check(f"{name}: thinnest (v_n, v_t) cell", min(cells.values()), f">= {CELL_MIN}", min(cells.values()) >= CELL_MIN)
    rec = fit_law(name, v_in, v_out)
    e = np.array(rec["e_val"])
    o.under(f"{name}: outgoing velocity the law leaves (m/s rms)", rec["fit"]["law"]["v_rms"], V_RMS, warn_at=None,
            note=f"above {V_RMS_WARN} the arcs are noisier than 15 mm/s: take 168 throws" if rec["fit"]["law"]["v_rms"] > V_RMS_WARN else "")
    o.check(f"{name}: e(v_n) in range", f"{e.min():.3f}..{e.max():.3f}", f"{E_RANGE}", bool(E_RANGE[0] < e.min() and e.max() < E_RANGE[1]))
    o.check(f"{name}: lambda in range", rec["lam"], "0..1.2", 0.0 <= rec["lam"] <= 1.2)
    o.check(f"{name}: mu", rec["mu"], "prior kept", True, warn=True, note="not identifiable in the strike regime (law.json slid 1/120): stays the prior")
    return rec


def analyse_ball(ctx: Ctx) -> Outcome:
    o = Outcome()
    recs = {n: fit_ball(ctx, n, o) for n in ctx.opts.get("balls", BALL_STEP)}
    o.values = {n: {"e_val": r["e_val"], "lam": r["lam"], "v_rms": r["fit"]["law"]["v_rms"]} for n, r in recs.items()}
    o.sections = {"ball": recs}
    o.next = ["Rolling dead band (level.FLOOR 0.03 deg) and mu / e_x (angled drops, bringup §5.1) are still the assumed values.",
              "Next: rally (the tennis ball and the wall: tape, then a rally of >= 20 bounces)."]
    return o


def record_rally(ctx: Ctx) -> None:
    from rally.orbit import Setup
    from rally.trial import run

    from host.applied import Applied
    from .sessions import hidden_for
    t = ctx.truth
    assert t is not None
    record_ball(ctx, ("tennis",))
    ap = Applied.load(ctx.cal)
    from balance.wall import Wall
    setup = Setup(Wall(distance=t.tape["distance"], azimuth=t.tape["azimuth"]), 0.80)
    truth_wall = replace(Wall(), distance=t.wall["distance"], azimuth=t.wall["azimuth"], e=t.wall["e"], mu=t.wall["mu"])
    truth_ball = replace(BALLS["tennis"], restitution=BALLS["tennis"].restitution * t.ball["tennis"]["e"], mu=BALLS["tennis"].mu * t.ball["tennis"]["mu"])
    m, _ = run(setup, truth=truth_ball, wall=truth_wall, camera=t.world.camera, seed=t.seed, max_hits=N_EW + 6, hidden=hidden_for(t.world, ap))
    ctx.path("rally.json").write_text(json.dumps({"ew_obs": m["ew_obs"], "ew_hat": m["ew_hat"], "wall_hat": m["wall_hat"], "hits": m["hits"],
                                                  "end": m["end"]}))


def analyse_rally(ctx: Ctx) -> Outcome:
    o = Outcome()
    rec = fit_ball(ctx, "tennis", o)
    d = json.loads(ctx.need("rally.json", RECIPE_RALLY.format(n=N_EW)).read_text())
    o.runs.append("runs/rally.json")
    dist, az = ctx.opts.get("wall_distance"), ctx.opts.get("wall_azimuth")
    if dist is None and ctx.truth is not None:
        dist, az = ctx.truth.tape["distance"], ctx.truth.tape["azimuth"]  # (--sim: the human's tape reading)
    have = dist is not None and az is not None
    o.check("wall tape distance and azimuth given", "yes" if have else "no", "--wall-distance M --wall-azimuth DEG", have)
    ew = np.asarray(d["ew_obs"], float)
    o.check("bounces read", len(ew), f">= {N_EW}", len(ew) >= N_EW)
    if dist is None or az is None or len(ew) < 3:
        return o
    sd = float(ew.std(ddof=1))
    wall_hat = d["wall_hat"]
    o.check("wall e_w in range", d["ew_hat"], f"{EW_RANGE}", EW_RANGE[0] < d["ew_hat"] < EW_RANGE[1])
    o.under("per-bounce sd of e_w", sd, EW_SD)
    if wall_hat is not None:
        o.under("the host's learned face offset from the tape (mm)", abs(wall_hat), WALL_MM, warn_at=3 * WALL_MM)
    o.values = {"ew_hat": d["ew_hat"], "ew_sd": sd, "wall_hat": wall_hat, "tape": dist, "hits": d["hits"],
                "tennis_e": rec["e_val"]}
    wall = {"distance": float(dist), "azimuth": float(az), "e": float(d["ew_hat"]), "mu": 0.6, "ex": 0.0, "distance_hat": float(dist) + 1e-3 * wall_hat}
    o.sections = {"rally": {"tennis": rec, "wall": wall}}
    o.next = ["Wall mu_w, e_x (oblique throws at the wall), tennis contact time and C_d are still literature values (§5.2).",
              "Next: validate (the sim-vs-real suite: scripts, Balance cases and the hold-out tap)."]
    return o
