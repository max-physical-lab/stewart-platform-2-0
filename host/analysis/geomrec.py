"""The geometric identification's stills, driven through the hub as a client (host/client): every move is the hub's certified Go
under this client's lease, every still the hub's `cal.vision.still` (camd's detections paired with the encoders at their exposures).

The poses (`design`): random in BOX (the pilot's pool, 12-01), kept when the stored vision model sees at least MIN_SEEN of the board's printed corners there
and every leg's load is clear of its side's change (|load| >= CLEAR_LOAD: kin/lash.py, where a drive's backlash rests is not repeatable
inside it); at least REVERSED_MIN of them with a leg's load on its other side than at home, for each leg (a backlash is told from a zero
only by stills on both of its sides). Taken in random order (a tour would correlate the poses with the path between them: the 12-01
repeatability test). A pose the hub does not certify is skipped. Each pose is approached from below: first the pose where every crank is
APPROACH_DEG lower (`approach`), then the pose: the same way into every still (where the backlash then rests is the load's: kin/lash.py). Every HOME_EVERY-th still is home
(drift and repeatability). Stills are tagged train or test (held out by the fit, host/cal/geomfit.py) to N_TEST of N_TRAIN + N_TEST.

A scan (`scan_line`, step `scan`): for each leg asked, SCAN_STEPS stills on a straight line through home along which that leg's load
runs from -SCAN_LOAD to +SCAN_LOAD, its backlash crossed. Random stills reverse a leg's load in a few of them only, where a backlash is
traded against a zero and the camera's turn (docs/geometric-identification.md §8); a scan measures the jump itself. Tagged scan (the fit
trains on them), each with its leg and its place on the line.

Out: <board dir>/geom/<name>/stills.jsonl, a header line {header: ...} (the store's rev and zero: the encoders' frame the stills are in)
then one line per still as it is taken, so the fit can run on what is in while the record goes on:

    uv run python -m host.analysis.geomrec record NAME [--hub real] [--train 40] [--test 16] [--seed 1] [--rho R] [--plan]
    uv run python -m host.analysis.geomrec scan NAME --legs 0,1,2 [--steps 13] [--seed 1] [--plan]
    uv run python -m host.cal.geomfit geom <board dir>/geom/NAME       (or calrun.fit geom geom/NAME through the hub)

Ends at home, then pose 0, then released; stopped early (a fault, a refusal that is not the space's), the legs are left as they are."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

from core import paths
from space.scene import home_pose  # (the motion space's home: rig-derived, not a number here)

from host.cal.geomsolve import BOX_HI, BOX_LO
from core.rig import rig_of
from host.cal import geomstore as GS
from host.calrun.calreads import store

MIN_SEEN = 0.8  # of the board's printed corners (70 of the paper board's 88, 110 of the plate's 137) in the image (20 px in from its edge) at the pose
APPROACH_DEG = 2.0  # deg every crank is below the pose before it
CLEAR_LOAD = 4.0  # load units (kin/lash.py): a pose with a leg's load nearer its side's change than this is not taken (2 BAND)
REVERSED_MIN = 6  # poses per leg with its load on the other side than at home (about 4 of them train: host/cal/geomfit.py LASH_SEEN_MIN)
HOME_EVERY = 8
NO_STILL_MAX = 3  # stills in a row that the camera does not give: the record stops (the board out of view, camd down)
SPEED, SETTLE, FRAMES = 0.5, 1.5, 24  # the moves' share of the fastest; s held before a still; frames a still is made of (~1.6 s)
N_TRAIN, N_TEST = 40, 16
SCAN_LOAD = 2.5 * CLEAR_LOAD  # load units: a scan's ends, past its leg's change on either side (each side's rest beyond REGION_LOAD 6)
SCAN_STEPS = 15
DIR = "geom"


def design(
    vb,
    values: dict,
    ik,
    n: int,
    seed: int = 1,
    min_corners: int | None = None,
    margin: float = 20.0,
    reversed_min: int = REVERSED_MIN,
    rho: float | None = None,
) -> np.ndarray:
    """(n, 6) poses in BOX (rho: a region's record, each pose at a uniform share of rho of the box's half widths from home, so that every
    region host/cal/geomfit.py judges within rho has its stills) that every leg reaches, the camera sees at least min_corners printed corners of (None: MIN_SEEN of the board's, `in_view`), and no leg's load is within CLEAR_LOAD
    of its side's change; among them `reversed_min` per leg with that leg's load on its other side than at home (as they come: one of
    those is kept first while a leg lacks them, the rest fill the others' places). In the order drawn."""
    from kin.lash import crank_ik, load  # lazy: defers numba

    geo = crank_ik(ik)
    L0 = load(geo, home_pose())
    if np.abs(L0).min() < CLEAR_LOAD:
        raise ValueError(f"design: a leg's load at home {np.round(L0, 1).tolist()} is within {CLEAR_LOAD} of its side's change")
    side0 = np.sign(L0)
    rng = np.random.default_rng(seed)
    out: list[np.ndarray] = []
    rev = np.zeros(6, int)
    for _ in range(2000 * n):
        if len(out) == n:
            break
        p = BOX_LO + (BOX_HI - BOX_LO) * rng.random(6) if rho is None else home_pose() + rng.uniform(0, rho) * (BOX_HI - BOX_LO) / 2 * rng.uniform(-1, 1, 6)
        if not ((p >= BOX_LO) & (p <= BOX_HI)).all():
            continue
        if not ik.reach(p)[1].all():
            continue
        L = load(geo, p)
        if np.abs(L).min() < CLEAR_LOAD:
            continue
        other = np.sign(L) != side0
        lacking = np.maximum(reversed_min - rev, 0)
        if not (other & (lacking > 0)).any() and len(out) + int(lacking.sum()) >= n:  # (the places left are the reversed ones')
            continue
        if in_view(vb, values, p, min_corners, margin):
            out.append(p)
            rev += other
    if len(out) < n:
        raise ValueError(
            f"design: {len(out)} of {n} poses found in the box with {'enough' if min_corners is None else min_corners} corners in view and the loads clear"
        )
    if (rev < reversed_min).any():
        raise ValueError(
            f"design: legs {np.flatnonzero(rev < reversed_min).tolist()} have fewer than {reversed_min} poses with the load on its other side (per leg {rev.tolist()})"
        )
    return np.array(out)[rng.permutation(len(out))]  # (the reversed ones come last as drawn: a record stopped early had none, geom-1201f)


def seen_corners(vb, values: dict, p, margin: float = 20.0) -> int:
    """How many of the board's printed corners the stored model puts in the image (`margin` px in from its edge) at pose `p`."""
    px = vb.predict(p, values, np.flatnonzero(vb.target.usable()))  # the printed corners only
    w, h = vb.cam0.w, vb.cam0.h
    return int(((px[:, 0] > margin) & (px[:, 0] < w - margin) & (px[:, 1] > margin) & (px[:, 1] < h - margin)).sum())


def in_view(vb, values: dict, p, min_corners: int | None, margin: float) -> bool:
    """`p` shows at least `min_corners` printed corners (None: MIN_SEEN of the board's)."""
    need = round(MIN_SEEN * int(vb.target.usable().sum())) if min_corners is None else min_corners
    return seen_corners(vb, values, p, margin) >= need


def scan_line(
    vb,
    values: dict,
    ik,
    leg: int,
    steps: int = SCAN_STEPS,
    seed: int = 1,
    tries: int = 400,
    samples: int = 41,
    min_corners: int | None = None,
    margin: float = 20.0,
) -> np.ndarray:
    """(steps, 6) poses evenly spaced on a straight line along which `leg`'s load runs from one side's SCAN_LOAD to the other's, every one
    in BOX, reached and seen; of `tries` random lines through home, the shortest such stretch (in the box's half widths: the least the
    other legs' loads and the camera's error change along it). ValueError: none found."""
    from kin.lash import crank_ik, load  # lazy: defers numba

    geo, home, half = crank_ik(ik), home_pose(), (BOX_HI - BOX_LO) / 2
    rng, s = np.random.default_rng(seed), np.linspace(-1.0, 1.0, samples)
    best, best_len = None, np.inf
    for _ in range(tries):
        u = rng.uniform(-1, 1, 6) * half
        P = home + s[:, None] * u
        ok = ((P >= BOX_LO) & (P <= BOX_HI)).all(1) & np.array([ik.reach(p)[1].all() for p in P])
        Li = np.array([load(geo, p)[leg] if k else np.nan for p, k in zip(P, ok, strict=True)])
        c = samples // 2  # (home: the run of reached poses through it)
        lo, hi = c, c
        while lo > 0 and ok[lo - 1]:
            lo -= 1
        while hi < samples - 1 and ok[hi + 1]:
            hi += 1
        far = np.flatnonzero(np.abs(Li[lo : hi + 1]) >= SCAN_LOAD) + lo  # (each side's rest; between two of opposite sign: the change)
        ends = [(a, b) for a, b in zip(far[:-1], far[1:], strict=True) if np.sign(Li[a]) != np.sign(Li[b])]
        if not ends:
            continue
        a, b = min(ends, key=lambda e: e[1] - e[0])
        length = (s[b] - s[a]) * float(np.max(np.abs(u) / half))
        if length >= best_len:
            continue
        line = home + np.linspace(s[a], s[b], steps)[:, None] * u
        if all(ik.reach(p)[1].all() and in_view(vb, values, p, min_corners, margin) for p in line):
            best, best_len = line, length
    if best is None:
        raise ValueError(f"scan_line: no line through home in the box takes leg {leg}'s load from -{SCAN_LOAD} to +{SCAN_LOAD} in view")
    return best


def approach(ik, pose, deg: float = APPROACH_DEG, samples: int = 11) -> np.ndarray:
    """The pose with every crank `deg` below `pose`'s (FK from the pose itself). The hub's move from it to `pose` is a straight line in
    pose space; every crank is checked to rise along it (sampled), else ValueError."""
    pose = np.asarray(pose, float)
    q, ok = ik.reach(pose)
    if not ok.all():
        raise ValueError(f"approach: a leg does not reach {np.round(pose, 2).tolist()}")
    pre = ik.forward(q - np.radians(deg), guess=pose)
    got = [ik.reach(pre + s * (pose - pre)) for s in np.linspace(0, 1, samples)]
    Q = np.array([g[0] for g in got])
    if not all(g[1].all() for g in got) or not (np.diff(Q, axis=0) > 0).all():
        raise ValueError(f"approach: a crank does not rise all the way into {np.round(pose, 2).tolist()}")
    return pre


def plan(vb, values: dict, ik, n_train: int = N_TRAIN, n_test: int = N_TEST, seed: int = 1, spare: float = 1.5, rho: float | None = None) -> list[dict]:
    """The rows to take: {target, pre}, home every HOME_EVERY-th; `spare` times the poses wanted (a refused one is skipped). rho: a
    region's record (`design`), no reversed loads asked (the backlash is the full box's records' to tell)."""
    want = REVERSED_MIN if rho is None else 0
    poses = design(vb, values, ik, int(np.ceil(spare * (n_train + n_test))), seed, reversed_min=want, rho=rho)
    home = home_pose()
    rows: list[dict] = []
    home_pre = approach(ik, home).tolist()
    for p in poses:
        try:
            pre = approach(ik, p).tolist()
        except ValueError:  # (a pose its approach does not rise into: dropped, the design has spares)
            continue
        if len(rows) % HOME_EVERY == 0:
            rows.append({"home": True, "target": home.tolist(), "pre": home_pre})
        rows.append({"home": False, "target": p.tolist(), "pre": pre})
    if (n := sum(not r["home"] for r in rows)) < n_train + n_test:
        raise ValueError(f"plan: {n} poses left of the {n_train + n_test} wanted (a larger spare, or another seed)")
    from kin.lash import crank_ik, load  # lazy: defers numba

    geo = crank_ik(ik)
    s0 = np.sign(load(geo, home))
    rev = np.sum([np.sign(load(geo, r["target"])) != s0 for r in rows if not r["home"]], axis=0)
    if (rev < want).any():  # (an approach dropped some: the design's count is the one kept)
        raise ValueError(
            f"plan: legs {np.flatnonzero(rev < want).tolist()} keep fewer than {want} poses with the load reversed (per leg {rev.tolist()}; another seed)"
        )
    return rows


def scan_plan(vb, values: dict, ik, legs: list[int], steps: int = SCAN_STEPS, seed: int = 1) -> list[dict]:
    """The rows of a scan record: for each leg, its line (`scan_line`) in order, each pose {target, pre, tag: scan, leg, s: its place on
    the line, 0 to 1}; home first and between legs (drift)."""
    home = home_pose()
    home_row = {"home": True, "target": home.tolist(), "pre": approach(ik, home).tolist()}
    rows: list[dict] = [home_row]
    for leg in legs:
        line = scan_line(vb, values, ik, leg, steps, seed)
        for k, p in enumerate(line):
            rows.append({"home": False, "tag": "scan", "leg": leg, "s": round(k / (len(line) - 1), 4), "target": p.tolist(), "pre": approach(ik, p).tolist()})
        rows.append(home_row)
    return rows


def tag(done: dict, n_train: int, n_test: int) -> str | None:
    """The next pose's tag (test to n_test of the whole, spread through the run), or None when both are full."""
    tr, te = done.get("train", 0), done.get("test", 0)
    if tr >= n_train and te >= n_test:
        return None
    if te < n_test and (tr >= n_train or (te + 1) * (n_train + n_test) <= (tr + te + 1) * n_test):
        return "test"
    return "train"


def out_dir(name: str) -> Path:
    return paths.board_dir() / DIR / name


def _space_refusal(e: Exception) -> bool:
    """The hub refused the move for the motion space (host/safety/guard.py: "... the motion space ..."), not for anything else."""
    from host.client.api import Refused  # lazy: defers aiohttp

    return isinstance(e, Refused) and "motion space" in str(e)


MOVE_TRIES = 3  # a move the hub refused for what happened while it was certified (a link loss re-aims the hold): asked again, 1 s apart


def _retryable(e: Exception) -> bool:
    """A refusal for the moment, not the move (host/served/reallive.py drive: the setpoint moved, or a Stop came, while it was certified:
    12-01, geom-1201e stopped at still 13 when a link loss on the loaded felix resynced the hold)."""
    from host.client.api import Refused  # lazy: defers aiohttp

    return isinstance(e, Refused) and "while it was certified" in str(e)


def _go(c, pose, speed: float = SPEED) -> None:
    """A certified move at `speed` (a share of the fastest), returned once the hub's Go is over (the frame's host.move gone: a next move sent
    at T would still find it). Refused for the moment (`_retryable`): asked again, up to MOVE_TRIES in all."""
    for k in range(MOVE_TRIES):
        try:
            plan_ = c.move([float(x) for x in pose], speed)
            break
        except Exception as e:
            if not _retryable(e) or k == MOVE_TRIES - 1:
                raise
            time.sleep(1.0)
    T = float(plan_.get("T", 3.0))
    time.sleep(T)
    end = time.monotonic() + 10.0
    while c.frame(fresh=True, timeout=10.0).get("host", {}).get("move") is not None:  # (a frame made after the call: never one from before the Go)
        if time.monotonic() > end:
            raise TimeoutError(f"the move to {np.round(pose, 2).tolist()} did not end within {T + 10.0:g} s")
        time.sleep(0.05)


BUSY_WAIT_S = 2 * 3 * (4.0 + 2.0)  # s: the hub's own zero check holds the vision thread for up to host/calrun/trusted.py TRIES stills of
# host/calrun/skipmonitor.py ACQUIRE_S each plus their judging (~2 s), doubled; a still asked meanwhile is refused "busy": asked again until then


def still(c, frames: int = FRAMES) -> dict:
    """The hub's `cal.vision.still`. Refused while the vision thread is busy with the hub's own job (the zero check every gate asks for while
    the zeros' accuracy flag holds, host/cal/zerogate.py kick; 12-05 c1205e stopped at its first hold on "busy (zerocheck)"): asked again,
    0.5 s apart, for up to BUSY_WAIT_S."""
    from host.client.api import Refused  # lazy: defers aiohttp

    end = time.monotonic() + BUSY_WAIT_S
    while True:
        try:
            return c.ask({"type": "cal", "action": "vision.still", "frames": frames}, timeout=15.0)
        except Refused as e:
            if not str(e).startswith("busy (") or time.monotonic() > end:
                raise
            time.sleep(0.5)


RELEASE_TRIES = 5  # a release the G474 refused for a leg whose last position read is past its 100 ms (a skipped read: leg 2 skips ~4/s on a
# loaded bus, 12-05 e5-1205 stopped at pose 0 on it): asked again, 0.2 s apart; the G474 itself asks again for unknown legs


def release(c) -> None:
    """`power release`, asked again while the refusal is only a leg's late position read (`not known to be at rest`)."""
    from host.client.api import Refused  # lazy: defers aiohttp

    for k in range(RELEASE_TRIES):
        try:
            c.power("release", timeout=20)
            return
        except Refused as e:
            if "not known to be at rest" not in str(e) or k == RELEASE_TRIES - 1:
                raise
            time.sleep(0.2)


def _power(c) -> dict:
    """The frame's power block (state, drives, fault, clearable): what a stop names in full."""
    return dict(c.frame(fresh=True).get("host", {}).get("power") or {})


def _state(c) -> str:
    return str(_power(c).get("state"))


def record(c, rows: list[dict], out: Path, n_train: int, n_test: int, log=print) -> str:
    """Take the stills (the client `c` holds the lease, the machine on). -> how it ended: done | short | stopped: <why>."""
    out.parent.mkdir(parents=True, exist_ok=True)
    done: dict = {}
    missed = 0
    with out.open("a") as fh:
        for k, r in enumerate(rows):
            t = "home" if r["home"] else r.get("tag") or tag(done, n_train, n_test)
            if t is None:
                return "done"
            t0 = time.time()
            try:
                _go(c, r["pre"])
                _go(c, r["target"])
            except Exception as e:  # noqa: BLE001 a pose the space does not certify is skipped; anything else ends the record
                if _space_refusal(e) and not r["home"]:
                    log(json.dumps({"k": k, "skip": f"{type(e).__name__}: {e}"[:200]}))
                    continue
                return f"stopped: {type(e).__name__}: {e}"
            time.sleep(SETTLE)
            st = still(c)
            if (pw := _power(c)).get("state") != "on":
                got = {k: st.get(k) for k in ("why", "frames", "mono")} if isinstance(st, dict) else st
                return f"stopped: power {json.dumps(pw)} after the still of row {k} ({json.dumps(got)})"
            if not isinstance(st, dict) or "q" not in st:
                log(json.dumps({"k": k, "no_still": st}))
                missed += 1
                if missed >= NO_STILL_MAX:
                    return f"stopped: {missed} stills in a row not taken ({st})"
                continue
            missed = 0
            done[t] = done.get(t, 0) + 1
            row = {
                "k": k,
                "tag": t,
                **{f: r[f] for f in ("leg", "s") if f in r},
                "target": r["target"],
                "pre": r["pre"],
                "at": time.strftime("%H:%M:%S"),
                "took": round(time.time() - t0, 2),
                **st,
            }
            fh.write(json.dumps(row) + "\n")
            fh.flush()
            log(json.dumps({"k": k, "tag": t, "corners": len(st["ids"]), "frames": st.get("frames"), "done": done}))
    return "done" if tag(done, n_train, n_test) is None else "short"


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("step", choices=("record", "scan"))
    ap.add_argument("name")
    ap.add_argument("--hub", default="real")
    ap.add_argument("--train", type=int, default=N_TRAIN)
    ap.add_argument("--test", type=int, default=N_TEST)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--rho", type=float, help="a region's record: poses within rho of the box's half widths from home (geomfit's regions)")
    ap.add_argument("--plan", action="store_true", help="the rows only (moves nothing)")
    ap.add_argument("--legs", help="scan: the legs whose backlash is crossed (comma-separated)")
    ap.add_argument("--steps", type=int, default=SCAN_STEPS, help="scan: stills per leg's line")
    a = ap.parse_args()
    if not os.environ.get("SP2_STATE_DIR"):
        raise SystemExit("geomrec: run with the hub's state, SP2_STATE_DIR=~/sp2-state (real) or ~/sp2-state/sim (sim): its store and board dir")
    from host.client.api import Client  # lazy: defers aiohttp
    from host.client.cli import hub_url  # lazy: defers aiohttp

    doc, rig = store().read(), rig_of()
    vb, values = GS.board(doc, rig, GS.tracked())  # (the board camd tracks: a new one is planned with the store's camera, its place unknown)
    ik = GS.ik(doc, rig)  # (the legs as the store has them, backlash included: the frame the encoders read)
    legs = None if a.legs is None else [int(x) for x in a.legs.split(",")]
    if a.step == "scan" and not legs:
        raise SystemExit("geomrec scan: --legs (comma-separated)")
    rows = scan_plan(vb, values, ik, legs, a.steps, a.seed) if a.step == "scan" and legs else plan(vb, values, ik, a.train, a.test, a.seed, rho=a.rho)
    n_train, n_test = (0, 0) if a.step == "scan" else (a.train, a.test)
    if a.plan:
        json.dump(rows, sys.stdout, indent=1)
        return
    d = out_dir(a.name)
    if d.exists():
        raise SystemExit(f"{d}: already recorded (a new name)")
    c = Client(hub_url(a.hub), who="geomrec")
    c.claim()  # (before the record's directory: a claim refused leaves no name taken)
    d.mkdir(parents=True)
    header = {
        "rev": doc.get("rev"),
        "zero": doc.get("zero"),
        "turns": doc.get("turns"),
        "seed": a.seed,
        "train": n_train,
        "test": n_test,
        "rho": a.rho,
        "scan": legs,
        "scan_load": SCAN_LOAD if legs else None,
        "approach_deg": APPROACH_DEG,
        "frames": FRAMES,
        "target": GS.target_json(vb.target),  # (the board the stills see: geomfit's)
        "hub": a.hub,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    (d / "stills.jsonl").write_text(json.dumps({"header": header}) + "\n")
    ended = "stopped: did not start"
    try:
        if _state(c) != "on":
            c.power("enable", timeout=20)
            time.sleep(1.0)
        ended = record(c, rows, d / "stills.jsonl", n_train, n_test, log=lambda s: print(s, flush=True))
        if not ended.startswith("stopped"):
            _go(c, home_pose())
            _go(c, np.zeros(6))
            time.sleep(1.0)
            release(c)
    except BaseException as e:  # (anything the record or the way home raised: the drives stopped and held, a person decides)
        ended = f"stopped: {type(e).__name__}: {e}"
        raise
    finally:
        if ended.startswith("stopped"):
            try:
                c.power("stop", timeout=10)
            except Exception as e:  # noqa: BLE001 a stop that fails is written into the record's end
                ended += f"; the stop not confirmed: {type(e).__name__}: {e}"
        (d / "link.json").write_text(json.dumps({"ended": ended, **header}, indent=1))
        print(json.dumps({"ended": ended, "dir": str(d)}), flush=True)


if __name__ == "__main__":
    main()
