import numpy as np
from host.session import machsel
from host.served.realsession import Session
from tests.emufix import SCALE, powered
s = Session.open(machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}))
try:
    pose = np.array([2.305, -5.582, -27.835, 1.189, -0.971, -0.728])
    q, ok = s.host.ik.reach(pose)
    print("ok", ok, "q deg", np.degrees(q).round(2))
    print("vision read_deg (bench)  [13.16 -8.20 9.93 -16.88 15.68 -7.82]")
finally:
    s.close()
