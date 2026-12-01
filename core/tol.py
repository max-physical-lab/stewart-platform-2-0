"""Closure tolerances shared by the IK kernels (space/ik.py), the reach residuals (space/reach.py) and the home pose
(twin/home.py). In core because twin may not import space: one value each, read by every closure test."""

POS_TOL = 1e-6  # mm: a mount's position closure
ROT_TOL = 1e-5  # rad: a mount's rotation closure (PK2 near a lock leaves ~3e-6 rad)
G2_TOL = 1e-9  # PK2's discriminant g2 must be ≥ −G2_TOL for its subproblem to have a solution
