"""What a hand may do to the ball, per ball (the gestures' caps, host/primitive.py, are the other targets').

A force on the ball is a wind: the machine holds the ball against it by tilting the plate, so the largest wind it
can hold is the plate's own: the rolling acceleration g·sin(tilt)/(1 + k) (balance/control.py a_cap), i.e. a force
m·(1 + k)·a = m·g·sin(tilt), a fraction of the ball's weight, whatever its k. The wind ladder's limit (the limits study, pruned 11-29;
golf, default control, rolling m/s²: 0.476 = 36 % of that cap, 1.13 with the integral gate on) is below the plate's
cap, so the hand's cap is WIND of it (0.3 → 0.4 m/s² on golf): a fixed force in newtons would be 18 m/s² on a 2.7 g
ping-pong ball. A tap is a kick: its speed is the ball's, so its impulse is the speed × the mass (the kick ladder:
673 mm/s on golf, the plate's rim at the end of its run). Whether both balls survive their own caps:
host/capcheck.py."""

from __future__ import annotations

import math

from .units import G_M as G  # m/s² (the name tests/test_host_primitive.py imports)
WIND = 0.3  # of the plate's holding limit: below the wind ladder's 0.36 (golf, default control)
KICK = 0.5  # m/s: a tap's speed at its cap (the kick ladder's limit: 0.673)


def stream_cap(ball, tilt_deg: float) -> float:
    """N: the largest held or streamed force on `ball` (balance/ball.py Ball), the plate's cone `tilt_deg` wide."""
    return WIND * ball.mass * G * math.sin(math.radians(tilt_deg))


def hit_cap(ball) -> float:
    """N·s: the largest tap on `ball`."""
    return KICK * ball.mass


def gesture_caps(stream: dict, hit: dict, ball, tilt_deg: float) -> dict:
    """hello's `gesture` caps: the table's, with `ball`'s (None: a machine without one) in place of the ball entries."""
    if ball is None:
        return {"stream": dict(stream), "hit": dict(hit)}
    return {"stream": {**stream, "ball": stream_cap(ball, tilt_deg)}, "hit": {**hit, "ball": hit_cap(ball)}}
