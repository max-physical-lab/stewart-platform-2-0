"""LAB. What the detector said of every ball frame: python lab/detkit.py -o DIR TAPE_OR_PATTERN...   DIR/NAME.npz: t (exposure s), px (n, 2), det (the columns of host.tapes.columns)."""
import argparse, glob, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
from bench import inputs
from bench.ballrun import read_ball
from hw.ball import BALLS

ap = argparse.ArgumentParser()
ap.add_argument("tape", nargs="+")
ap.add_argument("-o", required=True, type=Path)
a = ap.parse_args()
a.o.mkdir(parents=True, exist_ok=True)
for name in sorted(x for p in a.tape for x in (glob.glob(p) or [p])):
    file, rig, cam = inputs.of(name)
    r = read_ball(str(file), cam, np.asarray(rig["platform"]["center"], float), BALLS["tennis"].radius * 1000)
    px = np.array([[np.nan, np.nan] if r.run.frame_px[i] is None else np.asarray(r.run.frame_px[i][0], float) for i in r.keep])
    np.savez_compressed(a.o / f"{file.name.split('.')[0]}.npz", t=r.t, px=px, det=np.asarray(r.run.frame_det, float)[r.keep])
    print(file.name, flush=True)
