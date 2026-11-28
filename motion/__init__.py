"""Any motion of the legs as one θ trajectory (N × 6, deg, every DT s), whose only limit is a crank speed cap (VMAX, adjustable).

Sources (motion/sources.py) make continuous motion (waves, Brownian, chirps, a file) or discrete waypoints, in platform pose
(x, y, z mm, roll, pitch, yaw deg) or in θ; motion/pose.py turns poses into θ through the platform's IK; motion/shape.py joins
waypoints, slows a path down to the cap and leads in from where the legs are; motion/send.py runs it on the machine.

    uv run python -m motion wave --amp 0,0,10,3,3,0 --hz 0.3 --T 30 --dry
    uv run python -m motion points 16 40 16 --space theta
"""
