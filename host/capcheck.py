"""Does the machine survive every gesture at its own cap? (host/primitive.py STREAM, HIT; the ball's: host/ballcaps.py)

The hand gestures of the control page are capped, per target, "under the verified margins": a cap is a promise that the
machine keeps its ball and its pose whatever the hand does up to it. This runs each gesture AT its cap, through the same
host path the page uses (host/disturb.py `start`, the caps read from the Disturber, not copied), per machine sample
(a seed: drive clocks, USB, G474 phase, camera phase), direction and ball:

  ball wind        a force on the ball held at its cap for HOLD_S                       (Balance)
  ball kick        a tap at its cap (the kick's impulse)                                (Balance)
  plate push       a force held at its cap, at the center and at 110 mm                 (Balance, Stream)
  plate twist      a torque held at its cap, both ways                                  (Balance, Stream)
  plate tap        an impulse at its cap: down on the center / the rim, sideways        (Balance, Stream)
  twist tap, table tap                                                                  (Balance, Stream)
  table shake, plate sine, twist sine: a loop (the page's L) at the cap's level, 0.5–4 Hz, HOLD_S   (Balance, Stream)
  table slide: the table's level held 0.5 / 1 s (a drag that stays)                       (Balance, Stream)

A trial passes when, REC_S after the load ended, in Balance the ball is at rest within SETTLE_MM of its target on the
plate (the last second), in Stream the pose is back within STREAM_MM of home, and in both nothing tripped and the ball
never left the plate. Also reported: the worst ball error and, for a hold, whether the ball was in the band while the
load acted (a wind that stays needs the integral). `--ctl i_band=40,i_speed=60` prices the gate.

    uv run python -m host.capcheck [--seeds 8] [--balls golf,pingpong] [--modes balance,stream] [--quick] [-j N] [-o DIR]
    sh tools/lane.sh 16 uv run python -m host.capcheck --seeds 16 -j 16 -o design/out/capcheck/base
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from balance.scenarios import LANDED_MM, SETTLE_MM
from space.cores import count, workers

from . import trial as T, world
from .limits import DIRS, _init, _unit
from .tape import REPLAY_DT
from .live import Live

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "design" / "out" / "capcheck"
HOLD_S, REC_S = 4.0, 4.0
STREAM_MM = 1.0  # mm: Stream's pose, back at home


def _session(mode: str, seed: int, ball: str) -> Any:
    """`mode` at home with the ball placed at the center (Balance), run to T.T_D, as host/trial.py does."""
    s: Any = Live(T._rig(), lambda m: None, ball=ball, powered=True, seed=seed)
    if mode == "balance":
        s._apply({"type": "mode", "mode": "balance"})
        T._run(s, 1.2)
        s._apply({"type": "sim", "action": "place"})
    else:
        s._apply({"type": "mode", "mode": "stream"})
        s._apply({"type": "stream", "target": s.plant.home.tolist()})
    T._run(s, T.T_D - s.plant.t)
    return s


def _msg(target: str, kind: str, profile: str, **kw) -> dict:
    return {"target": target, "kind": kind, "profile": profile, **kw}


def cases(dirs: list[str]) -> list[tuple]:
    """(name, modes, kind of cap, msg without its size, the cap's target) per gesture; the size is the host's cap."""
    both, bal = ("balance", "stream"), ("balance",)
    out: list[tuple] = []
    for d in dirs:
        u = [*_unit(DIRS[d]), 0.0]
        out += [(f"ball wind {d}", bal, "stream", _msg("ball", "force", "hold", T=HOLD_S, dir=u), "ball"),
                (f"ball kick {d}", bal, "hit", _msg("ball", "force", "impulse", dir=u), "ball"),
                (f"plate push, center {d}", both, "stream", _msg("plate", "force", "hold", T=HOLD_S, point=[0, 0], dir=u), "force"),
                (f"plate push, 110 mm {d}", both, "stream", _msg("plate", "force", "hold", T=HOLD_S, point=[110, 0], dir=u), "force"),
                (f"plate tap, side {d}", both, "hit", _msg("plate", "force", "impulse", point=[0, 0], dir=u), "force"),
                (f"table tap {d}", both, "hit", _msg("base", "accel", "impulse", dir=u), "base")]
        out += [(f"table shake {f:g} Hz {d}", both, "stream", _msg("base", "accel", "periodic", T=HOLD_S, f=f, dir=u), "base")
                for f in (0.5, 1, 1.5, 2, 3, 4)]
        out += [(f"table slide {t:g} s {d}", both, "stream", _msg("base", "accel", "hold", T=t, dir=u), "base") for t in (0.5, 1.0)]
        out += [(f"plate sine {f:g} Hz {d}", both, "stream", _msg("plate", "force", "periodic", T=HOLD_S, f=f, point=[0, 0], dir=u), "force")
                for f in (2, 4)]
    out += [("plate tap, down center", both, "hit", _msg("plate", "force", "impulse", point=[0, 0], dir=[0, 0, -1]), "force"),
            ("plate tap, down rim", both, "hit", _msg("plate", "force", "impulse", point=[110, 0], dir=[0, 0, -1]), "force")]
    out += [(f"twist sine {f:g} Hz", both, "stream", _msg("plate", "torque", "periodic", T=HOLD_S, f=f, dir=[0, 0, 1]), "torque")
            for f in (2, 4)]
    for axis, v in (("", [0, 0, 1]), ("roll ", [1, 0, 0]), ("pitch ", [0, 1, 0])):  # about z (yaw), x, y: roll's trip is the lowest
        for sign, w in ((1, "+"), (-1, "-")):
            u = [sign * x for x in v]
            out += [(f"plate {axis}twist {w}", both, "stream", _msg("plate", "torque", "hold", T=HOLD_S, dir=u), "torque"),
                    (f"{axis}twist tap {w}", both, "hit", _msg("plate", "torque", "impulse", dir=u), "torque")]
    return out


def trial(job) -> dict:
    """One gesture at its cap on one machine sample: -> {name, mode, ball, seed, survived, max_mm, held, fault, fell, size}."""
    name, mode, ball, seed, kind, msg, cap = job
    s = _session(mode, seed, ball)
    from . import disturb  # after the session: its Disturber
    d = disturb.of(s, space=False)
    size = d.hit_cap(cap) if kind == "hit" else d.stream_cap(cap)
    p, t0 = s.plant, s.plant.t
    target = np.array(s.spec.target)
    ev = d.start({"type": "sim", "action": "disturb", **msg, "size": size}, s.rng, None)
    ts, err, gap, dev, fault, fell = [], [], [], [], None, False
    home = p.home
    while p.t < t0 + HOLD_S + REC_S:
        T._run(s, REPLAY_DT)
        b = p.ball_state()
        ts.append(p.t - t0)
        err.append(float(np.hypot(*(b["pos"][:2] - target))) if p.placed else 0.0)
        gap.append(float(b["pos"][2]) if p.placed else 0.0)
        dev.append(float(np.abs(p.pose()[:3] - home[:3]).max()))
        fault = fault or s.runner.machine.status().fault
        if world.fell(p) or (p.placed and np.hypot(*b["pos"][:2]) > 160):
            fell = True
            break
    s.stop()
    ts, err, gap, dev = np.array(ts), np.array(err), np.array(gap), np.array(dev)
    last = ts >= ts[-1] - 1.0
    during = (ts >= HOLD_S - 1.0) & (ts <= HOLD_S) if "T" in msg else np.zeros(len(ts), bool)  # the load's last second
    inside = (err < SETTLE_MM) & (gap < LANDED_MM)
    rest = bool(inside[last].all()) if mode == "balance" else bool(dev[last].max() < STREAM_MM)
    return {"name": name, "mode": mode, "ball": ball, "seed": seed, "size": size, "unit": ev["unit"],
            "survived": bool(rest and not fell and not fault), "fell": fell, "fault": fault, "max_mm": float(err.max()),
            "held": bool(inside[during].all()) if during.any() and mode == "balance" else None, "dev_mm": float(dev[last].max())}


def _report(rep: dict) -> str:
    rows: dict = {}
    for r in rep["trials"]:
        base = r["name"].rsplit(" ", 1)[0] if r["name"].split()[-1] in DIRS else r["name"]
        rows.setdefault((base, r["mode"], r["ball"]), []).append(r)
    lines = [f"# Gesture caps, ctl '{rep['ctl']}' ({rep['n']} trials, {rep['wall_s'] / 60:.1f} min)", "",
             "A gesture at its own cap, per machine sample and direction: survived = at rest again REC_S after it ended, nothing tripped.", "",
             "| gesture | mode | ball | cap | survived | lost | held in band | worst ball error mm |", "|---|---|---|---|---|---|---|---|"]
    for (name, mode, ball), rs in sorted(rows.items()):
        held = [r["held"] for r in rs if r["held"] is not None]
        lines.append(f"| {name} | {mode} | {ball} | {rs[0]['size']:.4g} {rs[0]['unit']} | {sum(r['survived'] for r in rs)}/{len(rs)} | "
                     f"{sum(r['fell'] for r in rs)} | {f'{sum(held)}/{len(held)}' if held else '–'} | {max(r['max_mm'] for r in rs):.1f} |")
    bad = [r for r in rep["trials"] if not r["survived"]]
    lines += ["", f"{len(rep['trials']) - len(bad)}/{len(rep['trials'])} survived."]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--ctl", default="", help="ControlSpec fields, e.g. i_band=40,i_speed=60 (balance/control.py)")
    ap.add_argument("--kf", default="", help="KFSpec fields (balance/estimator.py)")
    ap.add_argument("--seeds", type=int, default=8)
    ap.add_argument("--balls", default="golf,pingpong")
    ap.add_argument("--modes", default="balance,stream")
    ap.add_argument("--dirs", default=None, help="directions, ,-separated (default: +x,+y,-x,-y)")
    ap.add_argument("--only", default=None, help="gesture names containing any of these, |-separated")
    ap.add_argument("--quick", action="store_true", help="+x only, one seed, golf, Balance")
    ap.add_argument("-j", type=count, default=None)
    ap.add_argument("-o", "--out", type=Path, default=OUT)
    a = ap.parse_args()
    seeds = [1] if a.quick else list(range(1, a.seeds + 1))
    balls, modes = (["golf"], ["balance"]) if a.quick else (a.balls.split(","), a.modes.split(","))
    dirs = a.dirs.split(",") if a.dirs else ["+x"] if a.quick else list(DIRS)
    jobs = []
    for name, ms, kind, msg, cap in cases(dirs):
        if a.only and not any(x in name for x in a.only.split("|")):
            continue
        for mode in (m for m in ms if m in modes):
            for ball in balls if mode == "balance" else balls[:1]:  # Stream has no ball on the plate: once
                jobs += [(name, mode, ball, s, kind, msg, cap) for s in seeds]
    w0, n = time.perf_counter(), a.j or workers()
    out = []
    with ProcessPoolExecutor(n, initializer=_init, initargs=({}, a.ctl, a.kf)) as ex:
        for r in ex.map(trial, jobs):
            out.append(r)
            if not r["survived"]:
                print(f"LOST {r['name']:28} {r['mode']:7} {r['ball']:8} seed {r['seed']}: {r['size']:.4g} {r['unit']} "
                      f"(fell {r['fell']}, fault {r['fault']}, max {r['max_mm']:.0f} mm)", flush=True)
    a.out.mkdir(parents=True, exist_ok=True)
    rep = {"ctl": a.ctl, "kf": a.kf, "seeds": seeds, "n": len(out), "trials": out, "wall_s": time.perf_counter() - w0}
    (a.out / "capcheck.json").write_text(json.dumps(rep, indent=1))
    (a.out / "capcheck.md").write_text(_report(rep))
    print(f"-> {a.out} ({rep['wall_s']:.0f} s, {sum(r['survived'] for r in out)}/{len(out)} survived)")


if __name__ == "__main__":
    main()
