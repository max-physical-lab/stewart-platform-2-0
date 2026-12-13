"""The vision judgement's two limits: the crank error that counts as a crank moved against its motor (LIMIT), and the still's rms above
which a still is not judged at all (TRUST_PX). They were the skip rule's (host/cal/skiprule.py); the vision modules own them now."""

LIMIT = 0.6  # deg: a crank moved against its motor (one still's worst on the baseline recordings: 0.53°)
TRUST_PX = 2.0  # a still whose rms is above this is not judged (the board moved on the plate, glare, a hand in view)
