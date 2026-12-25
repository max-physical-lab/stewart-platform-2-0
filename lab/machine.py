"""Once: what the fast simulator needs of the machine (crank limits, cone, pivot, lag, mm a pixel) -> lab/machine.pkl"""
import pickle, sys
from dataclasses import replace
import numpy as np
import evals.scenarios as sc
from control.balancer import Balancer, ControlSpec
from evals.perturb import tilt_cap
from host.session.simtrial import Trial
from hw.ball import BALLS
from hw.camera import Camera
from plant.ballbody import pivot
from plant.plant import Plant
b = BALLS["tennis"]
p = Plant(b); cone = tilt_cap(p, b); tau = 0.005410793666727478  # ball_lag.json: the same for every ball
law = Balancer(b.k, pivot(p), cone, ControlSpec(), lag=tau)
tr = Trial(p, law, base=tuple(p.home), host_ball=b, lag=tau)
R, x = p.plate_frame()
cam = Camera(p.rig)
R = np.asarray(R); 
c0 = np.array([0, 0, cam.plate_top + b.radius_mm])
from kin.crank import DEG
org = np.asarray(p.pose()[:3]) + 0
px = [cam.project(cam.center + np.array(p.home[:3]) + c0 + d, np.eye(3)) for d in (np.zeros(3), np.array([10., 0, 0]), np.array([0, 10., 0]), np.array([80., 0, 0]), np.array([90., 0, 0]))]
print("px/mm", [np.linalg.norm(px[i] - px[0]) / 10 for i in (1, 2)], np.linalg.norm(px[4] - px[3]) / 10)
print("cone", cone, "a_cap", law.a_cap, "omega", law.omega, "w_cap", law.w_cap, "lag", tau, "K", law.K, "c", law.c, "rate", law.limits.rate, "rho", law.limits.rho)
pickle.dump({"limits": law.limits, "cone": cone, "c": law.c, "lag": tau, "px_mm": float(np.linalg.norm(px[1] - px[0]) / 10), "home": p.home}, open(sys.argv[1], "wb"))
