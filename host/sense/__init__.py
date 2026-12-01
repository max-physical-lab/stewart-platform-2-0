"""Sources of the plate's pose: each one a measurement with parameters of its own, plugged into the identification core
(host/cal/geomsolve.py) and into the live estimate (Follow, the skip watch) the same way.

A source owns: what it observes (`Obs`), its own parameter blocks (each with a prior and a finite-difference step), the
prediction of an observation from the plate's pose (`predict`), and the pose from one observation (`estimate`). The mechanism
(kin/mech.py) owns the cranks; a source never sees a crank angle.

    host/sense/lens.py    the camera's lens: K and distortion, raw pixel <-> the model camera's ideal pixel
    host/sense/board.py   VisionBoard: lens, camera mount (permanent), target definition, target map (per printed board), placement

To come with the hardware: plate IMUs (gravity direction: roll and pitch against level), manual references (a jig, a level).
"""
