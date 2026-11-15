"""Analytic references in output degrees; cubic ramp matches host.scripts.smoothstep."""
import math


def ramp(t, duration):
    if duration <= 0 or t >= duration:
        return 1.0, 0.0, 0.0
    if t <= 0:
        return 0.0, 0.0, 0.0
    u = t / duration
    return u * u * (3 - 2 * u), 6 * u * (1 - u) / duration, 6 * (1 - 2 * u) / duration**2


def reference(t, cfg):
    """Position, velocity and acceleration for step, sine or linear-frequency sweep."""
    duration = cfg["duration"]
    a, da, dda = ramp(t, cfg.get("rise", 0))
    b, db, ddb = ramp(duration - t, cfg.get("fall", 0))
    db = -db
    env, denv, ddenv = a * b, da * b + a * db, dda * b + 2 * da * db + a * ddb
    kind = cfg.get("profile", "sine")
    if kind == "step":
        wave, dwave, ddwave = 1.0, 0.0, 0.0
    else:
        omega = cfg["omega"]
        slope = (cfg.get("omega_end", omega) - omega) / duration if kind == "sweep" else 0
        phase = omega * t + slope * t * t / 2 + cfg.get("phase", 0.0)  # a start phase shifts the wave only, never the rise/fall envelope
        velocity = omega + slope * t
        wave = math.sin(phase)
        dwave = math.cos(phase) * velocity
        ddwave = math.cos(phase) * slope - wave * velocity**2
    amp = cfg["amplitude"]
    return (cfg["center"] + amp * env * wave,
            amp * (denv * wave + env * dwave),
            amp * (ddenv * wave + 2 * denv * dwave + env * ddwave))
