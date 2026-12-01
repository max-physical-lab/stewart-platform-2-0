"""The names of the world's hand and its disturbances: the emulator's `sim` actions and the verb table's rows (host/contract/verbtable.py).

A pure name table, with no simulator: the real path names these verbs too, and host/world/world.py (which loads the simulated machine's
space) validates its actions against them.
"""

BALL_ACTIONS = ("place", "drop", "throw", "flick", "push", "remove")  # the world's hand: the emulator's `sim` actions (the verb table reads it)
DISTURB_ACTIONS = ("disturb", "undisturb", "stream")  # the world's disturbances (host/world/disturb.py)
