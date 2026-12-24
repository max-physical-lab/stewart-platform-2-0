"""camd's real ball head and HTTP on a drawn picture (a ball resting at the middle of the level plate), 100 frames/s. Needs SP2_STATE_DIR."""

import threading, time
import numpy as np
from core import paths
from core.rig import rig_of
from hw.ball import BALLS, BENCH
from hw.camera import Camera
from tests.test_sense_ball import Still
from vision import camd, camd_uds, synth
from vision.target import Target

cam = Camera(rig_of())
x = np.asarray(rig_of()["platform"]["center"], float)
radius = float(BALLS[BENCH].radius) * (1e3 if BALLS[BENCH].radius < 1 else 1)
picture = synth.render(
    cam,
    np.eye(3),
    x,
    x + np.array([0.0, 0.0, cam.plate_top + radius]),
    radius,
    synth.Imaging(),
    np.random.default_rng(1),
)
(paths.run_dir()).mkdir(parents=True, exist_ok=True)
d = camd.Camd(lambda _p: Still(picture), Target())
threading.Thread(target=camd_uds.UdsServer(d, str(paths.run_dir() / "camd.sock")).serve, daemon=True).start()
print("up", radius, flush=True)
from vision.camd_http import serve

serve(d, "127.0.0.1", paths.port("camd"))
