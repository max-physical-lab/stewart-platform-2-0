"""The ladder of the ball tests (control/balltests.py): each mode climbed level by level until one fails, on the simulated machine or on a hub.

    uv run python -m evals.balltests [G …] [--from 1] [--to 6] [--runs N] [-j N] [--truth SPEC|rand] [--ctl k=v,…] [--kf k=v,…] [-o DIR]
    uv run python -m evals.balltests G --hub real [--record bal-1224] [--from 3]
    uv run python -m evals.balltests G4 --seeds 0-4 [-j N] > g4-0-4.jsonl
    uv run python -m evals.balltests G1 G2 H1 --seeds 0-4 --hub real [--record bal-1224]

Simulated: 20 runs a level, seeds 0 to 19, each on a machine of its own, drawn from its seed out of what was measured on REAL: its lean and its camera
(MACHINE), how it is built (BUILD: how the plate sways on its legs, its drives; wider than measured) and how uneven its ball is (hw/ballsample.py
OWN). A run also has to be steady: tilt travelled for nothing fails it (host/base/steady.py). A level is passed when every run passed. The ladder is climbed twice: with the ball the host
believes in, which says what the machine may be given, and with a different unknown ball each seed (`rand`: "swap the ball, calibrate nothing"), which says
whether that holds for any ball and stops nothing. `--truth` climbs it once, with that ball (`tennis`, `rand`, or any spec of hw/ballsample.py;
`tennis:relief=0` is even). A hub (`--hub sim|real|URL`): one run, through `host.client mode balance --test`, each recorded as
RECORD-<test>-<seed>; with `--runs` more, the level ends at its first failure. A void run (host/base/balljudge.py) is neither: it is run again, counted, and VOIDS_MAX of them in
a level end the ladder. On the real machine the camera looks at the legs before and after each run (evals/legs.py): a leg that has come loose voids the run
and ends every ladder there and then, with exit code 1.

Chosen runs (`G4 --seeds 0-4`: a level in parts for several machines, or the runs of an earlier round again on a hub): those and no others, whatever comes
of them, each as one line of json on stdout when it is over (the verdict; `ok` passed, `void` no verdict, `truth` the ball on a simulated plate).

The result is one line a ball, `G4` (the highest level passed), and the first failure in words. The json in DIR keeps every verdict and the commit that made
them: the same seeds there run the same balls again."""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from concurrent.futures import Executor
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np

from control import balltests
from control.balancer import ControlSpec, overrides
from control.estimator import KFSpec
from core import paths, procpool
from evals import legs
from evals.perturb import Perturb
from evals.scenarios import run
from host.base.balljudge import judge, said
from host.base.ballmarks import precision, precision_said
from host.base.steady import travel
from host.base.tracking import path_totals, rail_score, step_totals
from hw.ball import BALLS, BENCH, Ball
from hw.ballsample import RAND, Range, is_unknown, of_run, resolve
from hw.beat import WIRE_S
from hw.camera import CameraSpec
from source.provenance import commit
from space.cores import count, workers

# the machine a simulated run stands in for: a run draws its own from these. A measurement on REAL says where a range lies; how the machine is built and ages
# (springs, drives) is drawn far wider than it was measured, so that a law is judged on machines it was not tuned on
MACHINE = {
    "roll_deg": Range(
        1.1,
        2.1,
        "MEASURED, REAL: the lean the plate settled at under a ball at rest, 17 runs of 12-25, 76 rests: roll -1.1 to -2.1, the run's mean",
    ),
    "pitch_deg": Range(-0.9, 0.6, "MEASURED with roll_deg: pitch 0.9 to -0.6"),
    "latency_ms": Range(
        24.0,
        26.0,
        "MEASURED, REAL: exposure to the host, 24.6 to 25.1 the median of each of 20 runs of 12-25, 95 % of the frames under 26.3 at the most",
    ),
    "noise_px": Range(
        0.04,
        0.15,
        "MEASURED, REAL: the sightings of a ball at rest scatter by 0.014 to 0.046 mm in 39 of the 40 axes of 20 runs of 12-25, 0.089 in the last (0.33 mm a px)",
    ),
}
BUILD = {  # x the simulated machine's own (evals/perturb.py)
    "side": Range(
        0.4,
        2.5,
        "MEASURED x 1: the plate rings sideways at 13.5 Hz (plant/sway.py). ASSUMED: 0.63 to 1.6 of that frequency",
        log=True,
    ),
    "tilt": Range(0.4, 2.5, "MEASURED x 1: it rings in tilt near 20 Hz. ASSUMED: as side", log=True),
    "ring": Range(0.5, 2.0, "MEASURED: 0.07 of critical along x, 0.21 along y, x 1 between them", log=True),
    "kp": Range(
        0.4,
        1.2,
        "MEASURED, REAL 12-25: asked for 0.2 mm at 12 Hz the encoders follow 45 deg late, the fitted servo (x 1) 17: x 0.4",
        log=True,
    ),
    "kv": Range(0.8, 1.25, "ASSUMED", log=True),
    "td": Range(0.5, 2.0, "ASSUMED", log=True),
    "j0": Range(0.8, 1.25, "ASSUMED", log=True),
}
VOIDS_MAX = 3  # void runs in one level: the camera, not the law, is what has to be looked at
LEVEL = 1.5  # deg: a simulated run's hidden level error, each of roll and pitch within ±
LATENCY_MS, NOISE_PX = (10.0, 40.0), (0.2, 1.0)  # the range of a simulated run's camera

Verdict = dict[str, Any]
Runs = Callable[[str, list[int], int], Iterable[Verdict]]  # (test, seeds, attempt) -> a verdict a seed, in order


def draw(seed: int, attempt: int = 0) -> tuple[list[float], CameraSpec, Perturb]:
    """A simulated run's hidden level error (deg), camera (MACHINE) and build (BUILD), from its seed alone (a shard or a rerun draws the same)."""
    rng = np.random.default_rng([seed, 1, attempt])
    m = {name: r.draw(rng) for name, r in MACHINE.items()}
    level = [round(m["roll_deg"], 3), round(m["pitch_deg"], 3)]
    return (
        level,
        CameraSpec(latency=m["latency_ms"] / 1000, noise_px=m["noise_px"], wire=WIRE_S),
        Perturb(**{name: round(r.draw(rng), 3) for name, r in BUILD.items()}),
    )


def describe(b: Ball) -> dict[str, float]:
    """The ball's numbers a failure is read against."""
    return {
        "radius_mm": round(b.radius_mm, 1),
        "mass_g": round(b.mass * 1e3, 1),
        "k": round(b.k, 3),
        "breakaway_deg": round(math.degrees(math.atan(b.breakaway / b.radius)), 2),
        "uneven_deg": round(math.degrees(math.atan(b.relief)), 2),
        "steep_deg": round(math.degrees(math.atan(b.steep)), 1),
        "mu": round(b.mu, 2),
    }


@dataclass(frozen=True)
class Machine:
    """The simulated machine of a ladder: the `ball` the host believes in, the one on the plate (`truth`: a spec of hw/ballsample.py, or `rand`:
    one a seed), and the law's and the filter's settings."""

    ball: str
    truth: str
    ctl: str
    kf: str

    def spec(self, seed: int) -> str:
        return of_run(self.truth, seed)

    def runs(self, ex: Executor) -> Runs:
        return lambda test, some, attempt: ex.map(partial(self.run, test, attempt), some)

    def play(
        self, test: str, seed: int, attempt: int = 0, orders: int | None = None
    ) -> tuple[balltests.Program, dict[str, Any], dict[str, Any]]:
        """One run: its program, its log (evals/scenarios.py run) and the machine it was on. `orders`: the seed of the program, where it is another than
        that of the machine and its ball."""
        level, camera, build = draw(seed, attempt)
        p = balltests.program(test, seed if orders is None else orders)
        control, truth = replace(ControlSpec(), **overrides(self.ctl)), resolve(self.spec(seed))
        _, log = run(
            {"kind": "test", "program": p, "level": level},
            self.ball,
            camera=camera,
            kf=replace(KFSpec(), **overrides(self.kf)),
            control=control,
            seed=seed + 1000 * attempt,
            perturb=build,
            truth=truth,
        )
        how = {
            "truth": self.spec(seed),
            "level_deg": level,
            "build": {k: getattr(build, k) for k in BUILD},
            "ball": describe(truth),
        }
        return p, log, how

    def run(self, test: str, attempt: int, seed: int) -> Verdict:
        """One run, played and judged as a hub's is, from the camera's sightings."""
        p, log, how = self.play(test, seed, attempt)
        return {**verdict(p, log), **how}


def verdict(p: balltests.Program, log: dict[str, Any]) -> Verdict:
    """The verdict on a simulated run's log (evals/scenarios.py run). The plant knows more than the camera: a ball that was at the rail unseen has failed,
    and `end` says where the run left the ball (`level_s`: s from the program's end until the plate was level; still_s of rest on it follow)."""
    t0 = log["began"]
    base = 0.0 if t0 is None else t0
    seen = [(f.t - log["t0"] - base, *f.xy) for f in log["frames"] if f.xy is not None]
    t, cmd, pose = log["t"] - base, log["cmd"], log["pose"]
    played = (t >= 0) & (t <= p.secs)
    asked, home = cmd[played, 3:5], cmd[0, 3:5]
    plate = np.column_stack([t[played], np.hypot(*(asked - home).T), np.hypot(*(asked - pose[played, 3:5]).T)])
    pushed = [(at - base, vx, vy) for at, vx, vy in log["pushed"]]
    how: dict[str, Any] = {
        "started": t0 is not None,
        "pushed": pushed,
        "plate": plate,
        "cap_deg": round(log["cone"], 1),
        "tilt": np.column_stack([t[played], asked]),
    }
    secs = p.secs if t0 is not None else balltests.START_S
    v = judge(p, seen, secs, **how)
    true = np.column_stack([t[played], log["pos"][played]])
    if t0 is not None and v["void"] is not None and rail_score(true[:, 0], true[:, 1:])["contacts"]:
        v = judge(p, true, secs, **how)
    r, speed = np.hypot(*log["pos"][-1]), np.hypot(*log["vel"][-1])
    level_s = None if log["level"] is None else round(log["level"] - base - p.secs, 2)
    ways = {"asked": travel(t[played], asked), "plate": travel(t[played], pose[played, 3:5])}
    return {
        **v,
        "spare_deg_s": {k: None if w is None else round(w.spare, 2) for k, w in ways.items()},
        "end": {"r_mm": round(float(r), 1), "mm_s": round(float(speed), 1), "level_s": level_s},
    }


def on_hub(hub: str, place: bool, record: str, ctl: str) -> Runs:
    """The runs of a level on a hub, one `host.client` command each (the one way a trial is run there). `place`: a simulated hub, whose ball is put on
    the plate first and whose legs no camera sees; the real one's ball is there, and each of its verdicts has `legs`: the looks at them `before` and `after`.
    One with a leg loose is void whatever it was, and `stop` says why no run is to follow."""

    def client(*words: str) -> dict[str, Any]:
        out = subprocess.run(
            [sys.executable, "-m", "host.client", "--hub", hub, *words], stdout=subprocess.PIPE, text=True
        )
        doc = json.loads(out.stdout) if out.stdout.strip() else {}
        return {"ok": out.returncode == 0, "result": doc.get("result") or {}, "error": doc.get("error") or {}}

    looks: list[legs.Look] = []  # of the round

    def look() -> legs.Look:
        looks.append(legs.look(hub))
        return looks[-1]

    def runs(test: str, seeds: list[int], attempt: int) -> Iterable[Verdict]:
        for seed in seeds:
            # (the look after a run is the one before the next)
            before = None if place else looks[-1] if looks and looks[-1]["judged"] else look()
            if before is not None and (why := legs.loose(before, looks)) is not None:
                yield {**_loose(test, seed, why), "legs": {"before": before, "after": None}, "run": None}
                return
            if place and not (put := client("sim", "place", "xy=0,0"))["ok"]:
                raise SystemExit(f"{test} seed {seed}: {put['error'].get('message')}")
            name = f"{record}-{test}-{seed}" + (f"-v{attempt}" if attempt else "")
            words = [
                "mode",
                "balance",
                "--test",
                test,
                "--seed",
                str(seed),
                "--record",
                name,
                *(["--ctl", ctl] if ctl else []),
            ]
            doc = client(*words)
            if (trial := doc["result"].get("trial")) is None:  # refused, or the hub went away: no run was made
                raise SystemExit(f"{test} seed {seed}: {doc['error'].get('message', 'no answer from host.client')}")
            v = {**trial["test"], "checks": trial["checks"], "run": name}
            if before is not None:
                after = look()
                v["legs"] = {"before": before, "after": after}
                if (why := legs.loose(after, looks)) is not None:
                    yield {**v, **_loose(test, seed, why), "otherwise": said(v)}
                    return
            yield v

    return runs


def _loose(test: str, seed: int, why: str) -> Verdict:
    """What a loose leg makes of a run, one made or one not made for it."""
    return {"test": test, "seed": seed, "ok": False, "void": why, "stop": why}


def climb(
    mode: str, first: int, last: int, n: int, runs: Runs, *, stop_early: bool, say: Callable[[str], None] = print
) -> dict[str, Any]:
    """The levels `first` to `last` of `mode`, `n` runs each, until one fails: {mode, passed (the highest level passed; `first` - 1: none), voids, levels,
    failure (the first, None), why (the ladder was ended by void runs, or by the machine), stop (by the machine: no other ladder is to be climbed on it),
    precision (F's: host/base/ballmarks.py)}. `stop_early`: a level's other runs are not made once one has failed."""
    out: dict[str, Any] = {"mode": mode, "passed": first - 1, "voids": 0, "levels": [], "failure": None, "why": None}
    out["stop"] = False
    for level in range(first, last + 1):
        test = f"{mode}{level}"
        got, voids = _level(test, n, runs, stop_early, say)
        failed = [v for v in got if not v["ok"]]
        out["voids"] += len(voids)
        row = _row(test, got, voids)
        out["levels"].append(row)
        off = f", {_off(row['path'])}" if row["path"] else ""
        off += f"; {row['legs']}" if row["legs"] else ""
        say(f"{test}  {row['passed']}/{row['runs']} passed, {row['voids']} void{off}")
        if voids and (why := voids[-1].get("stop")) is not None:
            out |= {"why": f"{test}: {why}", "stop": True}
            break
        if failed:
            out["failure"] = failed[0]
            break
        if len(got) < n:
            out["why"] = f"{test}: {len(voids)} void runs, the last: {voids[-1]['void']}"
            break
        out["passed"] = level
    out["precision"] = precision([v for row in out["levels"] for v in row["verdicts"]])
    return out


def _row(test: str, got: list[Verdict], voids: list[Verdict]) -> dict[str, Any]:
    """One level's runs as one: how many, how many passed, and what they did together (`steps` None on a hub, whose verdicts have only their own totals)."""
    each = [e for v in got for e in v.get("steps", {}).get("each", [])]
    kept = [v["path"] for v in got if "path" in v]
    looks = [v["legs"]["after"] or v["legs"]["before"] for v in got + voids if "legs" in v]
    return {
        "test": test,
        "runs": len(got),
        "passed": sum(v["ok"] for v in got),
        "voids": len(voids),
        "steps": step_totals(each) if each else None,
        "path": path_totals(kept) if kept else None,
        "legs": legs.farthest(looks),
        "verdicts": got + voids,
    }


def _off(off: dict[str, Any]) -> str:
    """A level's path_totals in words: the median run's and the worst's."""
    said = [
        f"{name} {x['median']:g} (worst {x['max']:g}) {unit}"
        for key, name, unit in (
            ("rms_mm", "rms off the path", "mm"),
            ("max_mm", "at most", "mm"),
            ("lag_ms", "behind", "ms"),
        )
        if (x := off[key]) is not None
    ]
    return ", ".join(said)


def _level(
    test: str, n: int, runs: Runs, stop_early: bool, say: Callable[[str], None]
) -> tuple[list[Verdict], list[Verdict]]:
    """(the verdicts, by seed; the void runs) of one level: a void seed is run again, until VOIDS_MAX of them or one that says `stop`."""
    got: dict[int, Verdict] = {}
    voids: list[Verdict] = []
    attempt = 0
    while len(got) < n and len(voids) < VOIDS_MAX:
        for v in runs(test, [s for s in range(n) if s not in got], attempt):
            if not v["ok"]:
                say(f"  {_said(v)}")
            if v["void"] is not None:
                voids.append(v)
            else:
                got[v["seed"]] = v
            if "stop" in v or len(voids) >= VOIDS_MAX or (stop_early and v["void"] is None and not v["ok"]):
                return [got[s] for s in sorted(got)], voids
        attempt += 1
    return [got[s] for s in sorted(got)], voids


def _said(v: dict[str, Any]) -> str:
    """`said` of a verdict, with the numbers of the ball where it was one the host did not know."""
    truth = v.get("truth")
    if truth is None or not is_unknown(truth):
        return said(v)
    return f"{said(v)}, with {truth}: " + ", ".join(f"{k} {x:g}" for k, x in v["ball"].items())


def line(ladders: list[dict[str, Any]], first: int) -> str:
    """For each ball there was: `G4 H3 F2` (0: not the first level; `from`: the levels below were not run), then each mode's first failure and how precise F was."""
    out: list[str] = []
    for truth in dict.fromkeys(x.get("truth") for x in ladders):
        these = [x for x in ladders if x.get("truth") == truth]
        best = " ".join(f"{x['mode']}{x['passed']}" for x in these) + (f"  (from level {first})" if first > 1 else "")
        out.append(best + ("" if truth is None else f"  with {_name(truth)}"))
        out += [
            f"{x['mode']}: {x['why'] or 'first failure: ' + _said(x['failure'])}"
            for x in these
            if x["why"] or x["failure"]
        ]
        out += [f"{x['mode']}: {precision_said(x['precision'])}" for x in these if x["precision"]]
    return "\n".join(out)


def _name(truth: str) -> str:
    return "an unknown ball each run (any ball; no gate)" if truth == RAND else f"the ball {truth}"


def seeds(text: str) -> range:
    """`0-4` (both ends run) or `3`, as an argument."""
    first, _, last = text.partition("-")
    if not (first.isdecimal() and (last or first).isdecimal() and int(first) <= int(last or first)):
        raise argparse.ArgumentTypeError(f"{text!r}: want seeds as 0-4, or one")
    return range(int(first), int(last or first) + 1)


def part(tests: list[str], some: range, runs: Runs) -> bool:
    """The runs of `tests` with the seeds `some`: a line of json each. False: the machine ended them (`stop`)."""
    for test in tests:
        for v in runs(test, list(some), 0):
            print(json.dumps(v), flush=True)
            if "stop" in v:
                return False
    return True


def _simulators(a: argparse.Namespace) -> str | None:
    """The first word given that a hub would not hear of (None: there is none)."""
    given = {"--kf": a.kf != "", "--truth": a.truth is not None, "--ball": a.ball != BENCH}
    name = next((k for k, is_given in given.items() if is_given), None)
    return name and f"{name} is for the simulator: a hub has its own ball, and takes the filter's settings in --ctl"


def _refusal(a: argparse.Namespace) -> str | None:
    """Why the words ask for no ladder that can be run, or for something it would leave out without a word (None: they do not)."""
    known = list(balltests.LEVELS) if a.seeds is None else list(balltests.TESTS)
    if bad := [m for m in a.modes if m not in known]:
        return f"no {', '.join(bad)}{'' if a.seeds is None else ' to run with --seeds'}: one of {', '.join(known)}"
    if a.seeds is not None:
        return None if a.hub is None else _simulators(a)
    if a.last is not None and a.first > a.last:
        return f"--from {a.first} is after --to {a.last}: no level to run"
    if short := next((m for m in a.modes if a.first > len(balltests.LEVELS[m])), None):
        return f"--from {a.first}: {short} has levels 1 to {len(balltests.LEVELS[short])}"
    return None if a.hub is None else _simulators(a)


def _args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="evals.balltests", description=(__doc__ or "").splitlines()[0])
    ap.add_argument(
        "modes",
        nargs="*",
        default=list(balltests.LEVELS),
        metavar="MODE",
        help=f"{', '.join(balltests.LEVELS)} (with --seeds a level: G4)",
    )
    ap.add_argument("--from", dest="first", type=count, default=1)
    ap.add_argument("--to", dest="last", type=count, default=None, help="default: the last level of the mode")
    ap.add_argument("--runs", type=count, default=None, help="runs a level (default: 20 simulated, 1 on a hub)")
    ap.add_argument("--seeds", type=seeds, default=None, help="only these runs (0-4) of the levels named")
    ap.add_argument("-j", "--workers", dest="j", type=count, default=None, help="worker processes (simulated)")
    ap.add_argument(
        "--hub", default=None, help="run on this hub (sim, real or a URL) instead of the simulator in this process"
    )
    ap.add_argument(
        "--record", default=None, help="the recordings' name before -<test>-<seed> (a hub; default: test-<date>-<time>)"
    )
    ap.add_argument("--ball", default=BENCH, choices=sorted(BALLS), help="simulated: the ball the host believes in")
    ap.add_argument(
        "--truth",
        default=None,
        help="simulated: only this ball on the plate, a spec of hw/ballsample.py, or rand: an unknown one each run (default: --ball, then rand)",
    )
    ap.add_argument("--ctl", default="", help="ControlSpec overrides, k=v,k=v (on a hub also KFSpec's)")
    ap.add_argument("--kf", default="", help="simulated: KFSpec overrides, k=v,k=v")
    ap.add_argument("-o", "--out", type=Path, default=paths.out_dir("balltests"))
    a = ap.parse_args(argv)
    if why := _refusal(a):
        ap.error(why)
    return a


def _climbed(a: argparse.Namespace, runs: Runs, n: int, stop_early: bool) -> list[dict[str, Any]]:
    """The ladders asked for, `n` runs a level unless `--runs` says otherwise, up to one the machine ended."""
    out: list[dict[str, Any]] = []
    for mode in a.modes:
        last = min(a.last or 99, len(balltests.LEVELS[mode]))
        out.append(climb(mode, a.first, last, a.runs or n, runs, stop_early=stop_early))
        if out[-1]["stop"]:
            break
    return out


def _at_hub(a: argparse.Namespace) -> list[dict[str, Any]]:
    """The ladders on the hub of `--hub`. Chosen runs (`--seeds`) end the program, their lines printed: 1 when the machine ended them."""
    runs = on_hub(a.hub, a.hub != "real", a.record or time.strftime("test-%m%d-%H%M"), a.ctl)
    if a.seeds is not None:
        sys.exit(0 if part(a.modes, a.seeds, runs) else 1)
    return _climbed(a, runs, 1, True)


def _simulated(a: argparse.Namespace) -> list[dict[str, Any]]:
    """The ladders in the simulator, one of each ball. Chosen runs: none, their lines printed."""
    ladders = []
    sims = [Machine(a.ball, b, a.ctl, a.kf) for b in ([a.ball, RAND] if a.truth is None else [a.truth])]
    with procpool.pool(a.j or workers()) as ex:
        for sim in sims:
            if a.seeds is not None:
                part(a.modes, a.seeds, sim.runs(ex))
                continue
            print(f"with {_name(sim.truth)}:")
            ladders += [{**x, "truth": sim.truth} for x in _climbed(a, sim.runs(ex), 20, False)]
    return ladders


def main(argv: list[str] | None = None) -> None:
    a = _args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    ladders = _simulated(a) if a.hub is None else _at_hub(a)
    if not ladders:
        return
    opts = {k: v for k, v in vars(a).items() if k != "out"}
    (a.out / "balltests.json").write_text(json.dumps({**opts, "commit": commit(), "ladders": ladders}, indent=1) + "\n")
    print(line(ladders, a.first))
    if any(x["stop"] for x in ladders):
        sys.exit(1)


if __name__ == "__main__":
    main()
