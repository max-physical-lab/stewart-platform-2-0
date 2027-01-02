"""The numba kernels a session calls with the drives on (the tick, the camera's frames, a mode's install), loaded before any session ticks.

A kernel first called on the tick is compiled there when the cache is cold: a fresh machine, or any machine after a change to the kernel's sources
(source/jitcache.py keys the cache by them). The compile is seconds in which no TARGET goes out, and the G474 holds after 250 ms (and lets go past T_release): a balance
trial's first camera frames on a cold cache held the tick 1.2 s and 2.5 s inside numba's compiler, and the trial was cut. Each kernel is run here
through the wrapper the tick uses, so it is loaded for the argument types the tick passes.

A mode's install is on the control path too, beside the tick with the drives on: the Balance kernel was first loaded there (from the disk
cache, or compiled for ~130 ms on a cold one, #945). tests/test_tickwarm.py: from the mode command on, a trial loads no kernel and imports no
module."""

from __future__ import annotations

import numpy as np

from core.rig import rig_of


def warm() -> None:
    """The ball's look (hw/camkernel.py), its filter (control/kfkernel.py) and the Balance law (control/ctlkernel.py, and the first solve of
    its gains), run once. Milliseconds once loaded; seconds on a cold cache."""
    from control.balancer import Balancer  # lazy: defers numba
    from control.ctlkernel import tilt_poses  # lazy: defers numba
    from control.estimator import BallKF
    from hwc.serve.machine.heard import HISTORY
    from hw.camera import Camera  # lazy: defers numba
    from kin.crank import CrankIK  # lazy: defers numba

    cam = Camera(rig_of())
    R = np.eye(3)  # C-ordered, as a plate pose's rotation is (the kernels are loaded per array layout)
    p = cam.center + np.array([0.0, 0.0, cam.plate_top + 10.0])  # a ball-sized point above the plate's middle
    px = cam.project(p, R)
    cam.diameter(p, R, 10.0, px)
    cam.backproject(px, R, cam.center, 10.0)
    cam.point(px, 20.0, 10.0, R)
    kf = BallKF(0.4)  # (any ball: only the calls matter)
    still = np.zeros(2)
    kf.predict(0.0, still)
    kf.correct(0.0, still.copy())  # the first frame
    kf.predict(0.01, still)  # a step with a ball
    kf.correct(0.005, still.copy())  # a late frame: the correction, and the inputs since it once more
    kf.state()
    kf.predict(0.01 + 2 * HISTORY, still)  # no frame for so long that a step is taken without one
    Balancer(0.4, np.zeros(3), 10.0).warm()  # (any ball, pivot and cone, as above)
    # what a Balance's install runs beside the tick (control/feasible.py crank_limits): the grid of the law's poses and the IK at each
    tilt_poses(np.zeros((1, 2)), 0.4, 5.0, np.zeros(3), np.empty((1, 6)))
    CrankIK(rig_of()).reach_many(np.zeros((1, 6)))
