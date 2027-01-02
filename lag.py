"""The emulator's drive on pan's load alone: following error against time at a held speed, one variable at a time."""
import math, sys
from hwc.motor.emu.drive import Drive
from hwc.motor.emu.plants import servo_params

RATIO, J_OUT, FRIC, DAMP = 6.0, 0.012 + 0.001 + 4.608e-4, 0.131, 0.0036
DT, TICK, ACCEL, RPM = 1e-4, 1e-3, math.radians(1200), 2 * math.pi / 60


def run(v_deg, vdc, cap_rpm=1500, T=16.0, load=True):
    p, fixed = servo_params(vdc)
    d = Drive(p)
    d.found_enabled(0.0)
    J = J_OUT / RATIO**2 if load else fixed["j0"]
    v = math.radians(v_deg) * RATIO  # motor rad/s
    a = ACCEL * RATIO
    th = om = t = 0.0
    next_cmd, out, ta = 0.0, {}, v / a
    marks = [0.5, 1, 2, 4, 8, 16]
    while t < T:
        if t >= next_cmd:
            x = 0.5 * a * t * t if t < ta else 0.5 * a * ta * ta + v * (t - ta)
            d.f5(t, x, cap_rpm, 0)
            next_cmd += TICK
        alpha = d.step(t, th, om)
        tau = fixed["j0"] * alpha - DAMP / RATIO**2 * om
        fr = FRIC / RATIO
        tau -= math.copysign(fr, om) if abs(om) > 1e-3 else max(-fr, min(fr, tau))
        om += tau / J * DT
        th += om * DT
        t += DT
        if marks and t >= marks[0]:
            x = 0.5 * a * t * t if t < ta else 0.5 * a * ta * ta + v * (t - ta)
            # what the load takes at this speed, against what the drive has there
            need = (FRIC / RATIO + DAMP / RATIO**2 * om) / fixed["j0"]
            w = abs(om) / p["dq"][0]
            have = min(p["amax"], p["dq"][1][int(w)])
            out[marks.pop(0)] = (round(math.degrees(x - th)), round(om / RPM), round(1 - need / have, 2))
    return out


print("vdc deg/s -> t: (error motor deg, shaft rpm, torque margin at steady speed); stall trip over 129 deg")
for vdc in (19.6, 24.0):
    for v in (900, 1100, 1300, 1500):
        print(vdc, v, run(v, vdc))
print("one variable: drive speed field 1600 rpm (command still 1500 deg/s)")
for vdc in (19.6, 24.0):
    print(vdc, 1500, run(1500, vdc, cap_rpm=1600))
