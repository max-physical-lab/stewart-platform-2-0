"""The law with parts of it gone: {name: [(file, text, new text)]}. A cut that changes nothing takes its numbers out of the law; a `tie` keeps the part and reads its number off others.
CUT_NUMBERS: the numbers each takes away."""
from table import B, E, K, P

INF = "math.inf"


def const(file, old, new):
    return (file, old, new)


CUTS = {
    # --- ties: a number read off others, the behaviour as good as the same
    "tie_speeds": [  # every speed limit of a ball that lies is the least way the camera tells (OFF_MM) over the time it is watched: 8.0, 3.2 and 16 mm/s instead of 8.0, 3.0 and 15
        (K, "yes = v < STILL_V + 1.5", "yes = v < OFF_MM / STILL_S + 1.5"),
        (K, "if v > CREEP_V + 3 *", "if v > OFF_MM / CREEP_S + 3 *"),
        (K, "max(15.0, 2 * on[4] * sig)", "max(OFF_MM / OFF_S, 2 * on[4] * sig)"),
        (K, "_rolls(x, P, m, on, R, 5.0)", "_rolls(x, P, m, on, R, OFF_MM / CREEP_S)"),
        (K, "v < UNSURE_V and", "v < OFF_MM / CREEP_S and"),
    ],
    "tie_sigmas": [  # one number of σ for `not by chance`: 3
        (K, "STILL_V + 1.5 * on[4]", "STILL_V + 3 * on[4]"),
        (K, "max(OFF_MM, 4 * math.sqrt(", "max(OFF_MM, 3 * math.sqrt("),
        (K, "2 * on[4] * sig)", "3 * on[4] * sig)"),
        (K, "> ODD_SD * ODD_SD\n", "> 9.0\n"),
        (K, "if miss <= ODD_SD * ODD_SD *", "if miss <= 9.0 *"),
        (K, "<= ODD_SD * ODD_SD * R", "<= 9.0 * R"),
    ],
    "tie_says": [(K, "max(CREEP_SAYS * x[8]", "max(SAYS * x[8]")],
    "tie_near": [(B, "BEHIND_MM = (5.0, 15.0)", "BEHIND_MM = (NEAR_MM / 2, 1.5 * NEAR_MM)"), (B, "STOP_MM, STOP_V = 5.0, 50.0", "STOP_MM, STOP_V = 4.75, 50.0"),
                 (B, "NEAR_MM = 9.5  # mm: a ball that lies this near its target has arrived (a test asks for 10, control/balltests.py)\n", ""), (B, "BEHIND_MM =", "NEAR_MM = 9.5\nBEHIND_MM =")],
    # --- cuts
    "plan_v": [(B, "    plan_v: float = 1000.0", "    plan_v: float = 1e6")],
    "on_way": [(B, "on is not None and math.dist(est[\"pos\"], on.at(tau)[0]) > ON_WAY_MM", "False")],
    "blind": [(B, " or (held and age > BLIND_S)", "")],
    "stops": [(B, 'if est["lies"]:\n            return math.hypot(e[0], e[1]) <= NEAR_MM', 'if est["lies"] or True:\n            return est["lies"] and math.hypot(e[0], e[1]) <= NEAR_MM')],
    "stop_v": [(B, "return speed < STOP_V and", "return")],
    "ramp": [(B, "PUSH * _between(d, *BEHIND_MM) * dt", "PUSH * dt")],
    "waits": [(B, "goes = _goes(way.at(t - self.way_t0), est[\"pos\"])", "goes = 1.0")],
    "gain": [(E, "gain_sd: float = 0.1", "gain_sd: float = 1e-9")],
    "drag": [(E, "drag_sd: float = 250.0", "drag_sd: float = 1e-6"), (K, "LEVEL_WALK, DRAG_WALK = 20.0, 10.0", "LEVEL_WALK, DRAG_WALK = 20.0, 0.0")],
    "walks": [(K, "LEVEL_WALK, DRAG_WALK = 20.0, 10.0", "LEVEL_WALK, DRAG_WALK = 0.0, 0.0")],
    "clips": [(K, "min(max(x[8], 0.0), DRAG_MAX)", "max(x[8], 0.0)"), (K, "min(max(x[9], -GAIN_MAX), GAIN_MAX)", "x[9]")],
    "creep": [(K, "if t - m[SINCE] >= CREEP_S - STILL_S:", "if False:")],
    "unsure": [(K, "yes = x[8] >= FAINT and v < UNSURE_V and", "yes = False and")],
    "faint": [(K, ">= FAINT\n", ">= 0.0\n"), (K, "yes = x[8] >= FAINT and v < UNSURE_V and", "yes = v < UNSURE_V and")],
    "stops_v": [(K, "    if x[2] * x[2] + x[3] * x[3] >= STOPS_V * STOPS_V:\n        return\n", "")],
    "says_min": [(K, "max(SAYS * x[8], SAYS_MIN)", "SAYS * x[8] + 1e-3"), (K, "max(CREEP_SAYS * x[8], SAYS_MIN)", "CREEP_SAYS * x[8] + 1e-3")],
    "off_twice": [(K, " and dx * dx + dy * dy > 0.49 * far * far and lx * lx + ly * ly > far * far / 9:", ":")],
    "off_last": [(K, " and lx * lx + ly * ly > far * far / 9:", ":")],
    "off_line": [(K, " and dx * dx + dy * dy > 0.49 * far * far", "")],
    "off_v_sd": [(K, "max(15.0, 2 * on[4] * sig)", "15.0")],
    "creep_sd": [(K, "CREEP_V + 3 * on[4] * sig", "CREEP_V")],
    "still_sd": [(K, "STILL_V + 1.5 * on[4] * math.sqrt(m[NOISE]) < math.inf", "STILL_V + 0 * on[4] < math.inf")],
    "beside": [(K, "        if off < BESIDE * BESIDE:\n            m[NOISE] *= 2\n", "")],
    "miss": [(K, "miss <= ODD_SD * ODD_SD * (1.0 if m[LIES] > 0 else m[MISS])", "miss <= ODD_SD * ODD_SD")],
    "noise": [(K, "    _noise(m, Z, t, z0, z1, s)  #", "    #")],  # the frames' noise is meas_mm's, for good
    "hand": [(K, "    if _not_its_own(x, a0, a1, was, s):", "    if False:")],
    "slopes": [(E, "    uneven_mm: float = 2.5", "    uneven_mm: float = 2.5")],
    # --- what the machine fixes, told as it is
    "lag26": [(B, "        self.k, self.spec, self.lag, self.cone = k, spec, float(lag), float(cone)", "        self.k, self.spec, self.lag, self.cone = k, spec, float(lag) + 0.0205, float(cone)")],
}
del CUTS["slopes"]
CUT_NUMBERS = {"tie_speeds": 5, "tie_sigmas": 4, "tie_says": 1, "tie_near": 2, "plan_v": 1, "on_way": 1, "blind": 1, "stops": 2, "stop_v": 1, "waits": 0, "ramp": 0, "gain": 2, "drag": 3, "walks": 2, "clips": 2, "creep": 5, "unsure": 2,
               "faint": 1, "stops_v": 1, "says_min": 1, "off_twice": 2, "off_last": 1, "off_line": 1, "off_v_sd": 1, "creep_sd": 1, "still_sd": 1, "beside": 2, "miss": 1, "noise": 3, "hand": 1}
