import hashlib, os, sys
sys.path.insert(0, os.getcwd())
import numpy as np
from plant.plant import Plant
p = Plant("tennis", fast=False)
p.place_ball((0, 0), 0.0, (80.0, 20.0, 0))
p.advance(3.0)
p.m.opt.gravity[:] = [9.81 * 0.05, 0, -9.81]
p.advance(5.0)
h = hashlib.sha256()
for a in (p.d.qpos.copy(), p.d.qvel.copy(), p.hits.copy()):
 h.update(np.ascontiguousarray(a).tobytes())
print("digest", h.hexdigest())
print(p.ball_state())
