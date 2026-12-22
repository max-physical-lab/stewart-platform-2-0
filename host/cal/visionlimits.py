"""The vision judgement's two limits: the crank error that counts as a crank moved against its motor (LIMIT), and the still's rms above
which a still is not judged at all (TRUST_PX). And the pose box the camera model is identified over (BOX_LO, BOX_HI)."""

import numpy as np

LIMIT = 0.6  # deg: a crank moved against its motor (one still's worst on the baseline recordings: 0.53°)
TRUST_PX = 2.0  # a still whose rms is above this is not judged (the board moved on the plate, glare, a hand in view)
BOX_LO = np.array(
    [-40.0, -40.0, 0.0, -15.0, -15.0, -30.0]
)  # mm, deg: the pose box sampled (the motion space certifies)
BOX_HI = np.array([40.0, 40.0, 80.0, 15.0, 15.0, 30.0])
