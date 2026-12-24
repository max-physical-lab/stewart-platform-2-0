"""LAB. A recorded ball test as arrays: python lab/realkit.py -o DIR TAPE_OR_PATTERN...   DIR/NAME.npz: ball (exposure s, arrival s, x, y; NaN unseen), plate (s, the
setpoint's roll and pitch, deg, every fourth tick), meas (s, the encoders' roll and pitch, deg), marks (s, x, y), pushes (s), t0, end, seed, test, law."""
import argparse, glob, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
from bench import inputs
from bench.ballrun import pushed, read_ball
from host.session.host import Host
from host.tapes import tape
from hw.ball import BALLS

ap = argparse.ArgumentParser()
ap.add_argument("tape", nargs="+")
ap.add_argument("-o", required=True, type=Path)
a = ap.parse_args()
a.o.mkdir(parents=True, exist_ok=True)
for name in sorted(x for p in a.tape for x in (glob.glob(p) or [p])):
    file, rig, cam = inputs.of(name)
    r = read_ball(str(file), cam, np.asarray(rig["platform"]["center"], float), BALLS["tennis"].radius * 1000)
    meta = tape.run_meta(r.document.header)
    kept = meta.get("test") or {}
    run, host = r.run, Host(rig)
    pt = np.asarray(run.tick_t, float)[::8]
    q = np.column_stack([np.interp(pt, *run.reads(leg)) for leg in range(6)]) + np.asarray((r.document.end or {}).get("trim") or np.zeros(6), float)
    meas = np.array([host.fk(x)[3:5] for x in q])
    np.savez_compressed(a.o / f"{file.name.split('.')[0]}.npz", ball=np.column_stack([r.t, np.asarray(run.frame_t, float)[r.keep], r.xy]), plate=np.column_stack([np.asarray(run.tick_t, float)[::4], np.asarray(run.setpoint, float)[::4, 3:5]]),
                        meas=np.column_stack([pt, meas]), marks=np.array(r.marks, float).reshape(-1, 3), pushes=np.array([p[0] for p in pushed(r.document.events)]), t0=kept.get("t0") or r.t[0], end=r.end if r.end is not None else r.t[-1],
                        test=kept["program"]["test"] if kept else "", seed=kept["program"]["seed"] if kept else -1, law=json.dumps(meta.get("law")))
    print(file.name, flush=True)
