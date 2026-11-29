"""The bring-up orchestrator: first power-on to Rally / Catch, one step at a time (docs/bringup.md "Runbook").

    uv run python -m ident.bringup <step> [--sim | --real] [--json] [--dir D]
    uv run python -m ident.bringup status | next | runbook | apply [--sim | --real]
    sh tools/run.sh -m 2 4 uv run python -m ident.bringup all --sim          # every step, on a machine with a hidden truth

steps (in order): can h5 legmap homing level servo latency camera level-final ball rally validate. A step reads recorded runs (`runs/`:
the files a `Recorder` leaves on the host, ident/log.py) with the existing estimator, checks its gate, and writes its result with its
provenance into calibration.json (ident/calfile.py); a failed gate stores the failure and no numbers. `--sim` first records the
simulated machine whose hidden truth (`truth.json`) the steps are not told; `--real` analyses what the human recorded and says what
to record when a file is missing. One calibration.json never mixes the two (`--dir` defaults keep them apart).
Exit status: 0 gate passed, 1 gate failed, 2 not runnable (a step before it is not done, bad usage), 3 a recording is missing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from host.calsign import geom_of
from host.calstore import Conflict

from host.refused import Refused  # the one refusal (host/refused.py)

from .calfile import DEPENDS, CalFile, NeedsData, Outcome
from .calfile import STEPS as ORDER
from .ctx import Ctx
from .step_drive import DRY
from .steps import BY_ID, STEPS, hooks, next_info, runbook_md

SIM_DIR = Path("design/out/bringup/sim")


def _paths(mode: str, d: Path | None) -> tuple[Path, Path]:
    """(the calibration file, the directory whose runs/ holds the recordings). `--dir D`: both in D. Without it: --sim keeps
    to design/out/bringup/sim; --real writes the file the HOST reads (host.calib.default_path(): SP2_CALIBRATION, else
    design/out/calibration.json), its recordings in design/out/bringup/runs."""
    if d is not None:
        return d / "calibration.json", d
    if mode == "sim":
        return SIM_DIR / "calibration.json", SIM_DIR
    from host import calib
    f = calib.default_path()
    return f, f.parent / "bringup"


def _mode(a) -> str:
    """--sim / --real, else the kind of the calibration.json that is there (--dir, else the real one first)."""
    if a.real or a.sim:
        return "real" if a.real else "sim"
    for k in ((None,) if a.dir else ("real", "sim")):
        f = _paths(k or "sim", a.dir)[0]
        if f.exists():
            return k or json.loads(f.read_text())["kind"]
    raise SystemExit("give --sim (the simulated machine) or --real (the machine's recordings): no calibration.json yet")


def status(f: CalFile, as_json: bool) -> int:
    rows = []
    for i, s in enumerate(STEPS, 1):
        st = f.status(s.id)
        rec = f.data["steps"].get(s.id)
        rows.append({"n": i, "step": s.id, "status": st, "at": rec and rec["at"], "mode": rec and rec["mode"],
                     "failed": [c["name"] for c in rec["gate"]["checks"] if not c["ok"]] if rec and st == "failed" else []})
    nxt = f.next_step()
    if as_json:
        print(json.dumps({"kind": f.data["kind"], "steps": rows, "next": nxt, "host_calib": _host_says(f)}, indent=1))
        return 0
    print(f"calibration.json ({f.data['kind']}): {f.path}")
    for r in rows:
        mark = {"done": "ok  ", "stale": "STALE", "failed": "FAIL", "todo": "    "}[r["status"]]
        extra = f"   {r['at'] or ''}" + (f"   gate: {'; '.join(r['failed'])}" if r["failed"] else "")
        print(f" {r['n']:2d} {mark:5s} {r['step']:12s}{extra}")
    print(f"host/calib.py: {_host_says(f)}")
    print(f"next: {nxt}" if nxt else "all steps done: `apply` shows what the host and the sim now use")
    return 0


def _host_says(f: CalFile) -> str:
    """What host.calib makes of this file: the host starts the real machine only when this says valid."""
    from host import calib
    try:
        c = calib.require_signed(calib.load(f.path))
        return f"valid and signed off ({c.gate['code']}): the host can start the real machine with this file"
    except calib.CalibrationError as e:
        return str(e).splitlines()[0].replace(str(f.path) + ": ", "") + " (the host refuses the real machine until it validates)"


def show(step: str, out: Outcome, mode: str, as_json: bool, note: str = "") -> None:
    s = BY_ID[step]
    if as_json:
        print(json.dumps({"step": step, "ok": out.ok, "checks": [vars(c) for c in out.checks], "values": out.values, "next": out.next,
                          "open": s.open, "mode": mode}, indent=1, default=float))
        return
    print(f"== {step}: {s.title} ({s.doc}) -> {'PASS' if out.ok else 'FAIL'}{note}")
    for c in out.checks:
        tag = "ok  " if c.ok and not c.warn else "warn" if c.warn and c.ok else "FAIL"
        v = f"{c.value:.4g}" if isinstance(c.value, float) else c.value
        print(f"  [{tag}] {c.name}: {v}   (gate {c.limit}){'   ' + c.note if c.note and tag != 'ok  ' else ''}")
    for line in out.next:
        print(f"  {line}")
    if s.open:
        print(f"  [open] {s.open}")


def _need(f: CalFile, step: str) -> list[str]:
    return [d for d in DEPENDS[step] if f.status(d) != "done"]


def _changed(e: Conflict, f: CalFile) -> str:
    """Only a changed rev is cured by running the step again; a foreign file or a pending operation needs the store's own remedy, and a busy lock a retry."""
    if e.kind == "rev":
        return f"calibration changed by {e.by} at rev {e.have_rev} since this step read rev {f.rev}: rerun"
    if e.kind == "locked":
        return f"{e}: retry"
    return str(e)


def run_step(ctx: Ctx, step: str, as_json: bool, force: bool = False) -> int:
    f = ctx.cal
    if not force and (missing := _need(f, step)):
        print(f"{step}: needs {', '.join(missing)} done first (`status`); --force to run it anyway", file=sys.stderr)
        return 2
    record, analyse = hooks(step)
    try:
        if ctx.mode == "sim":
            if step == "servo":  # the operator's ladder on the simulated machine: dry runs first, as the real one is run
                for s in DRY:
                    dry_step(ctx, s, as_json)
            record(ctx)
        out = analyse(ctx)
    except NeedsData as e:
        print(f"{step}: a recording is missing.\n{e}", file=sys.stderr)
        return 3
    except Refused as e:  # the host's own gate: the flow does not get around it
        print(f"{step}: {e}", file=sys.stderr)
        return 2
    try:
        # the real file is stamped with the geometry the numbers were measured on (host/calsign.py); the sim's is not stamped
        f.record(step, out, ctx.mode, geom=geom_of(ctx.rig) if ctx.mode == "real" else None)
    except Conflict as e:  # the host wrote a field this step is about to write (a rezero, a trim): its numbers were made for the old one
        print(f"{step}: {_changed(e, f)}", file=sys.stderr)
        return 2
    show(step, out, ctx.mode, as_json)
    return 0 if out.ok else 1


def dry_step(ctx: Ctx, scale: float, as_json: bool) -> int:
    from .step_drive import analyse_servo_dry, record_servo_dry
    f = ctx.cal
    done = dict(f.data.get("servo_dry", {}))
    prev = DRY[DRY.index(scale) - 1] if scale != DRY[0] else None
    if prev is not None and not done.get(str(prev), {}).get("ok"):
        print(f"servo --scale {scale}: the dry run at {prev} has not passed", file=sys.stderr)
        return 2
    try:
        if ctx.mode == "sim":
            record_servo_dry(ctx, scale)
        out = analyse_servo_dry(ctx, scale)
    except NeedsData as e:
        print(f"servo --scale {scale}: a recording is missing.\n{e}", file=sys.stderr)
        return 3
    done[str(scale)] = {"ok": out.ok, "peak_rpm": out.values["peak_rpm"], "mode": ctx.mode}
    f.set_section("servo_dry", done, "servo-dry")
    if not as_json:
        print(f"== servo --scale {scale}: dry run -> {'PASS' if out.ok else 'FAIL'}: peak {out.values['peak_rpm']:.0f} RPM")
        for line in out.next:
            print(f"  {line}")
    return 0 if out.ok else 1


def plan(step: str) -> int:
    from . import calibrate as C
    poses = {"level": C.BASES, "level-final": C.PLAN, "camera": C.CAM_POSES}.get(step)
    if poses is None:
        print(f"{step} has no pose plan", file=sys.stderr)
        return 2
    print(f"{step}: {len(poses)} poses (x, y, z mm; roll, pitch, yaw deg), in order")
    for k, p in enumerate(poses):
        print(f"  {k:2d}  " + " ".join(f"{x:8.2f}" for x in p))
    return 0


def next_step(f: CalFile, as_json: bool) -> int:
    info = next_info(f)  # the same answer cal.next gives the playground (steps.next_info)
    if info is None:
        print("all steps are done and current." if not as_json else json.dumps({"next": None}))
        return 0
    n = info["step"]
    s, last = BY_ID[n], f.data["steps"].get(ORDER[ORDER.index(n) - 1] if ORDER.index(n) else "", {})
    if as_json:
        print(json.dumps({"next": n, "title": info["title"], "gate": info["gate"], "human": info["human"], "open": s.open}, indent=1))
        return 0
    print(f"next: {n} - {info['title']} ({s.doc})\n  human: {info['human']}\n  gate:  {info['gate']}" + (f"\n  [open] {s.open}" if s.open else ""))
    st = f.status(n)
    if st in ("stale", "failed"):
        print(f"  ({n} is {st}: it is run again)")
    if last:
        print(f"  command: uv run python -m ident.bringup {n} --{f.data['kind']}" + (" --confirm" if n == "legmap" else ""))
    return 0


def apply_cmd(f: CalFile, as_json: bool) -> int:
    from host.applied import Applied
    ap = Applied.load(f)
    ph = ap.placeholders()
    if as_json:
        print(json.dumps({"done": ap.done, "placeholders": ph}, indent=1))
        return 0
    print(ap.describe())
    print(f"steps applied: {', '.join(ap.done) or 'none'}\nplaceholders still in force ({len(ph)}):")
    for k, v in ph.items():
        print(f"  - {k}: {v}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ident.bringup", description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("step", choices=[*ORDER, "status", "next", "runbook", "apply", "all"])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--sim", action="store_true", help="record the simulated machine (a hidden truth), then analyse")
    g.add_argument("--real", action="store_true", help="analyse the recordings in <dir>/runs")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--dir", type=Path, default=None, help="calibration.json + runs/ (default: --sim design/out/bringup/sim; --real the host's own file, host/calib.py)")
    ap.add_argument("--seed", type=int, default=0, help="--sim: the hidden truth's seed")
    ap.add_argument("--case", default="mix", help="--sim: validate.CASES, the hidden drive")
    ap.add_argument("--confirm", action="store_true", help="legmap: you checked the table against the wiring")
    ap.add_argument("--scale", type=float, default=None, help="servo: a dry run at this scale (0.25, 0.4) instead of the full stream")
    ap.add_argument("--wall-distance", type=float, default=None, help="rally: tape, plate centre to the wall face, m")
    ap.add_argument("--wall-azimuth", type=float, default=None, help="rally: the wall's azimuth from the camera +x, deg")
    ap.add_argument("--plan", action="store_true", help="level, level-final, camera: list the poses and stop")
    ap.add_argument("--upto", choices=ORDER, default=ORDER[-1], help="all: stop after this step")
    ap.add_argument("--redo", action="store_true", help="all: run the steps that are done already again")
    ap.add_argument("--force", action="store_true", help="run a step whose predecessors are not done")
    a = ap.parse_args(argv)
    if a.step == "runbook":
        print(runbook_md())
        return 0
    if a.plan:
        return plan(a.step)
    mode = _mode(a)
    path, d = _paths(mode, a.dir)
    f = CalFile(path, mode)
    if a.step == "status":
        return status(f, a.json)
    if a.step == "next":
        return next_step(f, a.json)
    if a.step == "apply":
        return apply_cmd(f, a.json)
    truth = None
    if mode == "sim":
        from .truth import Truth, draw
        tf = d / "truth.json"
        truth = Truth.load(tf) if tf.exists() else draw(a.seed, a.case)
        d.mkdir(parents=True, exist_ok=True)
        truth.save(tf)
    ctx = Ctx(d, mode, f, truth, {"confirm": a.confirm, "wall_distance": a.wall_distance, "wall_azimuth": a.wall_azimuth})
    try:
        if a.step == "all":
            if mode != "sim":
                print("all: only --sim runs every step; on the real machine you record and run them one at a time", file=sys.stderr)
                return 2
            ctx.opts["confirm"] = True  # (the simulated machine's table is checked against its truth by ident.dryrun)
            for s in ORDER[:ORDER.index(a.upto) + 1]:
                if f.status(s) == "done" and not a.redo:
                    print(f"== {s}: done already ({f.data['steps'][s]['at']}); --redo runs it again")
                    continue
                if (r := run_step(ctx, s, a.json)) != 0:
                    return r
            return 0
        if a.step == "servo" and a.scale is not None:
            return dry_step(ctx, a.scale, a.json)
        return run_step(ctx, a.step, a.json, a.force)
    finally:
        ctx.close()


if __name__ == "__main__":
    raise SystemExit(main())
