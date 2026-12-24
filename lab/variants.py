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


FAINT = "    if x[8] < FAINT:"
VARIANTS |= {f"faint{n}": [(K, FAINT, f"    if x[8] < {n}.0:")] for n in (0, 30, 80, 999)}
Z0 = [(K, "        if not math.sqrt(on[2] * on[2] + on[3] * on[3]) < slow + 1.5 * on[4] * sig < math.inf:", "        if not math.sqrt(on[2] * on[2] + on[3] * on[3]) < slow < math.inf or not on[4] < math.inf:"),
      (K, "    yes = math.sqrt(on[2] * on[2] + on[3] * on[3]) < slow + 1.5 * on[4] * sig < math.inf", "    yes = math.sqrt(on[2] * on[2] + on[3] * on[3]) < slow + (0.0 if x[8] < FAINT else 1.5) * on[4] * sig and on[4] < math.inf")]
UNSURE = "    if x[8] - math.sqrt(P[8, 8]) < FAINT:"
WITHP = [(K, "def _stands(x, m, Z, t):", "def _stands(P, x, m, Z, t):"), (K, "_stands(x, m, Z, t)\n    if yes", "_stands(P, x, m, Z, t)\n    if yes")]
VARIANTS |= {"z0": Z0, "unsure": [*WITHP, (K, FAINT, UNSURE)], "z0unsure": [*WITHP, (K, FAINT, UNSURE), Z0[0], (K, Z0[1][1], Z0[1][2].replace("x[8] < FAINT", "x[8] - math.sqrt(P[8, 8]) < FAINT"))],
             "never": [(K, FAINT, FAINT + "\n        return False, 0.0, 0.0\n    if x[8] < FAINT:")], "neverunsure": [*WITHP, (K, FAINT, UNSURE + "\n        return False, 0.0, 0.0\n    if x[8] < FAINT:")]}
VARIANTS |= {
    "sv5": [c("STILL_S, STILL_V", "0.1, 8.0", "0.1, 5.0")],
    "sv12": [c("STILL_S, STILL_V", "0.1, 8.0", "0.1, 12.0")],
    "ss15": [c("STILL_S, STILL_V", "0.1, 8.0", "0.15, 8.0")],
    "ss15v5": [c("STILL_S, STILL_V", "0.1, 8.0", "0.15, 5.0")],
    "ss07": [c("STILL_S, STILL_V", "0.1, 8.0", "0.07, 8.0")],
    "z05": [(K, "    yes = math.sqrt(on[2] * on[2] + on[3] * on[3]) < slow + 1.5 *", "    yes = math.sqrt(on[2] * on[2] + on[3] * on[3]) < slow + 0.5 *")],
    "nosays": [c("SAYS", "0.8  #", "9.0  #"), c("CREEP_SAYS", "0.4  #", "9.0  #")],
    "says5": [c("SAYS", "0.8  #", "0.5  #")],
    "nocreep": [c("CREEP_S, CREEP_V", "0.25, 3.0", "99.0, 3.0")],
    "nowait": [(B, "        if not isinstance(way, Path):\n            r, rd", "        if False:\n            r, rd")],
    "nomost": [(B, 'return est["drag"] + (1.5', 'return 9e9 + est["drag"] + (1.5')],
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
VARIANTS |= {a + "+" + b: VARIANTS[a] + VARIANTS[b] for a in ("z0unsure", "neverunsure", "ss15") for b in ("e3",)}
LINES = {
    "L0": "base",
    "L1": "e3",
    "L2": "z0unsure",
    "L3": "neverunsure",
    "L4": "z0unsure+e3",
    "L5": "neverunsure+e3",
    "L6": "ss15",
    "L7": "ss15+e3",
    "cdiv=1": "base oracle z0 unsure z0unsure never",
    "near=5": "neverunsure faint0 faint30 faint80 faint999 sv5",
    "sg=250": "nosays nocreep nowait nomost nogain nostop",
    "out=.5": "near7 near5 push2 push8 off5 off12",
    "sf=100": "slow4 slow15 un250 un500 mm18 mm35",
    "e=3": "ac60 ad1 ad2 lw0 e3 e5",
    "sg=350": "v70 v140 sv12 ss15 ss07 stops15 stops50",
}
