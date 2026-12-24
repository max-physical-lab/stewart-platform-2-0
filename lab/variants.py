K = "control/kfkernel.py"
E = "control/estimator.py"
B = "control/balancer.py"


def c(name, old, new, file=K):
    return (file, f"{name} = {old}", f"{name} = {new}")


CALL = '    yes, px, py = _stands(x, m, Z, t)\n'
# what the ball does in truth (lab/fast.py puts its speed into m[7]: 1 when it has lain for 30 ms)
ORACLE = [(K, "ODD, M = 0, 1, 3, 4, 5, 6, 7", "ODD, M = 0, 1, 3, 4, 5, 6, 8"), (K, CALL, CALL + "    yes = m[7] > 0\n    if yes:\n        px, py = x[0], x[1]\n        g = line(Z, int(m[COUNT]), t - 0.03, t)\n        if g[4] < math.inf:\n            px, py = g[0] - g[2] * 0.015, g[1] - g[3] * 0.015\n"),
          (K, "    if x[2] * x[2] + x[3] * x[3] >= STOPS_V * STOPS_V:\n        return\n", "")]
VARIANTS = {"base": [], "oracle": ORACLE}


def k(field, old, new):
    return (E, f"{field}: float = {old}", f"{field}: float = {new}")


VARIANTS |= {
    "sure": [(K, "        yes = v < UNSURE_V and max(", "        yes = False and max(")],
    "past15": [c("PAST_MM", "25.0", "15.0", B)],
    "past40": [c("PAST_MM", "25.0", "40.0", B)],
    "faint30": [c("FAINT", "50.0", "30.0")],
    "faint80": [c("FAINT", "50.0", "80.0")],
    "e35": [(B, "    e: float = 4.0", "    e: float = 3.5")],
    "e3": [(B, "    e: float = 4.0", "    e: float = 3.0")],
}
VARIANTS |= {
    "sv5": [c("STILL_S, STILL_V", "0.1, 8.0", "0.1, 5.0")],
    "sv12": [c("STILL_S, STILL_V", "0.1, 8.0", "0.1, 12.0")],
    "ss15": [c("STILL_S, STILL_V", "0.1, 8.0", "0.15, 8.0")],
    "ss15v5": [c("STILL_S, STILL_V", "0.1, 8.0", "0.15, 5.0")],
    "ss07": [c("STILL_S, STILL_V", "0.1, 8.0", "0.07, 8.0")],
    "nosays": [c("SAYS", "0.8  #", "9.0  #"), c("CREEP_SAYS", "0.4  #", "9.0  #")],
    "says5": [c("SAYS", "0.8  #", "0.5  #")],
    "nocreep": [c("CREEP_S, CREEP_V", "0.25, 3.0", "99.0, 3.0")],
    "near7": [c("NEAR_MM", "9.5", "7.0", B)],
    "near5": [c("NEAR_MM", "9.5", "5.0", B)],
    "push2": [c("PUSH", "4000.0", "2000.0", B)],
    "push8": [c("PUSH", "4000.0", "8000.0", B)],
    "off5": [c("OFF_MM, OFF_S", "0.8, 0.05", "0.5, 0.05")],
    "off12": [c("OFF_MM, OFF_S", "0.8, 0.05", "1.2, 0.05")],
    "slow4": [c("SLOW", "8.0", "4.0")],
    "slow15": [c("SLOW", "8.0", "15.0")],
    "un250": [k("uneven", "350.0", "250.0")],
    "un500": [k("uneven", "350.0", "500.0")],
    "mm18": [k("uneven_mm", "2.5", "1.8")],
    "mm35": [k("uneven_mm", "2.5", "3.5")],
    "ac60": [k("accel", "30.0", "60.0")],
    "ad1": [k("adapt_scale", "1.5", "1.0")],
    "ad2": [k("adapt_scale", "1.5", "2.0")],
    "nogain": [k("gain_sd", "0.1", "1e-6")],
    "nostop": [c("STOP_MM, STOP_V", "5.0, 50.0", "5.0, 0.0", B)],
    "stops50": [c("STOPS_V", "25.0", "50.0")],
    "stops15": [c("STOPS_V", "25.0", "15.0")],
    "lw0": [c("LEVEL_WALK, DRAG_WALK", "20.0, 10.0", "2.0, 2.0")],
    "e3": [(B, "    e: float = 4.0", "    e: float = 3.0")],
    "e5": [(B, "    e: float = 4.0", "    e: float = 5.0")],
    "v70": [(B, "    v: float = 100.0", "    v: float = 70.0")],
    "v140": [(B, "    v: float = 100.0", "    v: float = 140.0")],
}
VARIANTS |= {a + "+" + b: VARIANTS[a] + VARIANTS[b] for a in ("ss15", "past40") for b in ("e3",)}
LINES = {"L0": "base", "L1": "e3", "L2": "sure", "L3": "e35", "L4": "past15", "L5": "past40", "L6": "ss15", "L7": "ss15+e3", "L8": "faint30", "L9": "faint80"}
