"""Scripted runs on the rigid model (mech/rigid.py), for plate designs that have
no machine yet (was design/sim.mjs):

    uv run python -m mech.sim --rigid [--design r,beta[,e[,radius]]] [scenario[:key=value,…] …]

--design simulates a plate design variant (design/variant.py) at the built
twin's home (its own motion space is not computed: same command, another
mechanism); without it, the built twin on the same model, so designs compare
like for like (mech.plots --compare). Keys, web/sim's: rate (host Hz, default
400), speed (F5 RPM, default 3000), acc (F5 0–255); J0 (rotor inertia, g·cm²:
the torque and power ceilings stay in N·m, W), fill (printed parts' effective
fill, 0–1), skew (seed: per-leg command delay drawn over the drive's tick
phase, td − 0.09 … td + 0.90 ms, a bus pair's second 0.24 ms later:
balance/drive.py BENCH_SERVE, servo42d-model.md K7; default the fit's td).
The drives' ceiling is the dq motor's at the machine's supply (balance/servo.py
with_vdc, MACHINE_VDC), as the plant's; vdc=None runs the bench's fitted
P/|ω| (the recorded JS's).
-> design/out/sim_<scenario>[_<key><value>…][_r<r>_b<beta>_e<e>[_R<radius>]]_rigid.json:
{simulator: mech.rigid, design, home, log, ratio, q0, saturation, stats}.
"""

from __future__ import annotations

import json
import math
import time

from balance.drive import BENCH_SERVE, TICK
from balance.servo import MACHINE_VDC, at_j0, load, with_vdc
from design.ops import materialize
from design.variant import built_extension, current_design, design_scene
from host.scripts import SCRIPTS
from space.jsjson import number
from space.platform import Platform
from space.scene import ASSETS, load_scene

from .model import ASSUMED, mech_model
from .rigid import simulate
from .simsummary import summary

SIMULATOR = "mech.rigid"
FRAME = 0.244e-3  # s, one F5 frame on the 500 kbps wire (balance/can.py)


def leg_delays(td: float, seed: float, n: int = 6) -> list:
    """Per-leg command delays (s), seeded (the JS's generator): the fit's td is the
    bench's tick phase (an F5 served BENCH_SERVE after its send); a leg's own phase
    puts its F5 on the wire (one frame, the second of a bus pair waits another)
    and then up to one TICK before it is served."""
    x = max(1, int(math.floor(seed + 0.5)))
    out = []
    for i in range(n):
        x = (x * 16807) % 2147483647
        out.append(td - BENCH_SERVE + FRAME * (1 + i % 2) + TICK * (x / 2147483647))
    return out


def design_of(arg: str, rig: dict) -> tuple[dict, str]:
    """'r,beta[,e[,radius]]' -> (design, file label), e defaulting to the built extension."""
    try:
        v = [float(x) for x in arg.split(",")]
    except ValueError:
        v = []
    if not 2 <= len(v) <= 4 or not all(map(math.isfinite, v)) or (len(v) == 4 and not v[3] > 0):
        raise SystemExit("--design r,beta[,e[,radius]]")
    r, beta = v[:2]
    e = v[2] if len(v) > 2 else built_extension(rig)
    radius = v[3] if len(v) > 3 else None
    label = f"_r{number(r)}_b{number(beta)}_e{number(e)}" + ("" if radius is None else f"_R{number(radius)}")
    return {"r": r, "beta": beta, "e": e, "radius": radius}, label


def scene_of(design: dict | None, scene=None):
    """(meshes, catalog, rig) of the built twin or of a design variant (rest moves applied)."""
    scene = scene or load_scene(meshes="render")  # the rigid model's masses: the render meshes (main's traces)
    if design is None:
        return scene.meshes, scene.catalog, scene.rig
    d = design_scene(scene, design)
    if d is None:
        raise SystemExit(f"design {design}: a leg cannot close at home")
    return materialize(d), d.catalog, d.rig


def run(meshes: dict, catalog: dict, rig: dict, home: list, name: str, opts: dict,
        vdc: float | None = MACHINE_VDC, delays=None) -> dict:
    """One scenario -> the sim file's content (without design), plus tdMs and ms;
    delays(td, seed) -> per-leg delays in place of leg_delays."""
    params, fixed = load()
    j0 = opts["J0"] * 1e-7 if "J0" in opts else None
    mech = mech_model(meshes, catalog, rig, ASSUMED.with_(j0=j0, fill=opts.get("fill")))
    servo = params if vdc is None else with_vdc(params, fixed, vdc)
    servo = servo if j0 is None else at_j0(servo, fixed, j0)
    sc = SCRIPTS[name]
    kw = {k: opts[k] for k in ("rate", "speed") if k in opts}
    if "acc" in opts:
        kw["acc"] = int(opts["acc"])
    td = (delays or leg_delays)(params["td"], opts["skew"]) if "skew" in opts else None
    t0 = time.perf_counter()
    res = simulate(Platform(rig), mech, servo, home, sc.trajectory, sc.duration, push=sc.push, td=td, **kw)
    return {"simulator": SIMULATOR, "home": home, **res,
            "tdMs": None if td is None else [round(x * 1e3, 2) for x in td], "ms": round(1e3 * (time.perf_counter() - t0))}


def main(argv: list[str], parse, out) -> None:
    """argv without --rigid; parse: mech/sim.py's option parser; out: the output directory."""
    argv = list(argv)
    scene = load_scene(meshes="render")  # the rigid model's masses (scene_of)
    design, label = None, ""
    if "--design" in argv:
        at = argv.index("--design")
        if at + 1 >= len(argv):
            raise SystemExit("--design r,beta[,e[,radius]]")
        design, label = design_of(argv[at + 1], scene.rig)
        del argv[at:at + 2]
    runs = [parse(a, rigid=True) for a in (argv or list(SCRIPTS))]  # every argument checked before any run
    space = json.loads((ASSETS / "motion_space.json").read_text())
    if not space.get("home"):
        raise SystemExit("motion_space.json has no home: run `npm run space`")
    meshes, catalog, rig = scene_of(design, scene)
    rec = current_design(rig)  # recorded with every result
    out.mkdir(parents=True, exist_ok=True)
    for name, opts, tag in runs:
        res = run(meshes, catalog, rig, space["home"]["pose"], name, opts)
        td, ms = res.pop("tdMs"), res.pop("ms")
        (out / f"sim_{tag}{label}_rigid.json").write_text(json.dumps({"design": rec, **res}))
        print(json.dumps({**summary(tag + label, res), **({"tdMs": td} if td else {}), "ms": ms}), flush=True)

