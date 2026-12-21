"""A REAL run's own commands on the simulated machine, scored beside the run's own: does the SIM's plate follow them as the real one did?

    uv run python -m bench.simreplay TAPE... [--seed N]

The command is the tape's setpoint, tick by tick. The simulated machine (host/session/siminproc.py assemble: the G474's C firmware, the
simulated USB and drives, the MuJoCo plant) goes to the first one, then the host streams them at their own times (basicmodes.Follow) and
the same Recorder keeps the run. Both runs are scored by one function (host/served/tape_export.py script_document: the measured pose is
the encoders' FK in both) over the same stretch, and `apart_mm` / `apart_deg` say how far the two measured plates stood from each other
at the same moment of the command. One JSON line per tape on stdout."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np

from core.profile import smoothstep
from core.rig import rig_of
from host.base.rate import HOST_HZ
from host.served.tape_export import script_document
from host.session.basicmodes import Follow
from host.session.siminproc import assemble
from host.tapes.runlog import Recorder, RunLog
from bench.score_tapes import dynamics, kind_of

LEAD_S, REST_S = 1.5, 0.5  # s to the first setpoint, and at rest there, before the run that is scored
FIRST_POSE = np.zeros(6)  # the pose the simulated machine boots at


def command(real: RunLog):
    """The tape's setpoint at u s from its first tick, held from each tick to the next as the host held it. Looked up half a tick late:
    the simulated host's ticks and the tape's are not in phase, and a lookup at the edge would skip or repeat a tick's step."""
    t = real.tick_t - real.tick_t[0]
    return lambda u: real.setpoint[max(int(np.searchsorted(t, u + 0.5 / HOST_HZ, side="right")) - 1, 0)]


def replay(real: RunLog, seed: int = 0) -> tuple[RunLog, np.ndarray | None]:
    """The simulated machine's run of the tape's command, and its host's trim."""
    sim = assemble(np.random.default_rng(seed), eager=True)
    first = real.setpoint[0]
    sim.host.mode = Follow(lambda u: FIRST_POSE + (first - FIRST_POSE) * smoothstep(min(u / LEAD_S, 1.0)))
    sim.runner.advance(sim.plant.t + LEAD_S + REST_S)
    sim.host.mode = Follow(command(real))
    rec = Recorder().attach(sim.host, sim.machine)
    sim.runner.advance(sim.plant.t + float(real.tick_t[-1] - real.tick_t[0]))
    return rec.run(), sim.host.trim


def document(run: RunLog, trim, window: tuple[float, float] | None) -> dict:
    """The run's document as an export makes it; `window`: (s from the first tick, s) of the script's own stretch."""
    meta = {} if window is None else {"script_t0": float(run.tick_t[0]) + window[0], "script_T": window[1]}
    return script_document(rig_of(), run, trim, "replay", "replay", meta)


def apart(real: dict, sim: dict) -> dict:
    """{mm, deg}: {max, rms} of the difference of the two documents' measured poses at the same time of the command."""
    tr, ts = np.asarray(real["t"]), np.asarray(sim["t"])
    pr, ps = (np.array([b["pose"] for b in d["base"]], float) for d in (real, sim))
    at = np.stack([np.interp(tr, ts, ps[:, k]) for k in range(6)], axis=1)
    cr, cs = (np.array(d["extra"]["setpoint"], float) for d in (real, sim))
    cmd = np.abs(cr - np.stack([np.interp(tr, ts, cs[:, k]) for k in range(6)], axis=1)).max(axis=1)
    out: dict = {
        "cmd_rms": round(float(np.sqrt((cmd**2).mean())), 4)
    }  # (mm or deg: how far the two commands were; 0 = the same)
    for unit, d in (
        ("mm", np.linalg.norm(pr[:, :3] - at[:, :3], axis=1)),
        ("deg", np.abs(pr[:, 3:] - at[:, 3:]).max(axis=1)),
    ):
        out[unit] = {"max": round(float(d.max()), 3), "rms": round(float(np.sqrt((d**2).mean())), 3)}
    return out


def row(path: Path, seed: int) -> dict:
    real, rec = RunLog.read_tape(path, frames=False)
    h, meta = rec.header, rec.header.get("meta") or {}
    t0, T = meta.get("script_t0"), meta.get("script_T")
    window = None if t0 is None or T is None else (float(t0) - float(real.tick_t[0]), float(T))
    sim, trim = replay(real, seed)
    docs = {"real": document(real, (rec.end or {}).get("trim"), window), "sim": document(sim, trim, window)}
    out = {
        "name": h.get("name"),
        "kind": kind_of(h),
        "git": str(h.get("git")),
        "secs": round(float(real.tick_t[-1] - real.tick_t[0]), 1),
    }
    for side, doc in docs.items():
        out[side] = {"score": doc["meta"]["tracking"], "dynamics": dynamics(doc)}
    return {**out, "apart": apart(docs["real"], docs["sim"])}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m bench.simreplay", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("tapes", nargs="+", help="REAL tapes (*.tape.mcap, or *.tape.jsonl.gz from before MCAP)")
    ap.add_argument("--seed", type=int, default=0, help="the simulated machine's draws (magnets, clocks, USB)")
    a = ap.parse_args(argv)
    for name in a.tapes:
        print("ROW " + json.dumps(row(Path(os.path.expanduser(name)), a.seed), default=float), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
