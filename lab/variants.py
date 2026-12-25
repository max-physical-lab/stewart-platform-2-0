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

# every number that is new in the law or the filter, at half and at double (lab/sweep.py)
_K = {"SLOW": 8.0, "DRAG_MAX": 1000.0, "GAIN_MAX": 0.3, "LEVEL_WALK": 20.0, "DRAG_WALK": 10.0, "ODD_SD": 5.0, "BESIDE": 15.0, "STILL_S": 0.1, "STILL_V": 8.0, "FAINT": 50.0, "UNSURE_V": 3.0, "STOPS_V": 25.0,
      "SAYS": 0.8, "SAYS_MIN": 5.0, "OFF_MM": 0.8, "OFF_S": 0.05, "CREEP_S": 0.25, "CREEP_V": 3.0, "CREEP_SAYS": 0.4}
_E = {"meas_mm": 0.3, "accel": 30.0, "uneven": 350.0, "uneven_mm": 2.5, "v0": 300.0, "level0": 240.0, "drag0": 120.0, "drag_sd": 250.0, "gain_sd": 0.1, "adapt_scale": 1.5}
_B = {"NEAR_MM": 9.5, "STOP_MM": 5.0, "STOP_V": 50.0, "PUSH": 4000.0, "PAST_MM": 25.0, "BLIND_S": 0.1}
SWEEP = {}


def _end(file, name, f):
    """(the numbers are put over at the end of their part of the file: whatever their lines look like)"""
    at = {K: "\n\n@numba.njit(cache=True)\ndef ahead(", B: "\n\n@dataclass(frozen=True)\nclass ControlSpec"}[file]
    return [(file, at, f"\n{name} = {name} * {f}" + at)]


for _f, _n in ((0.5, "half"), (2.0, "double")):
    for _x in _K:
        SWEEP[f"{_x}.{_n}"] = _end(K, _x, _f)
    for _x in _B:
        SWEEP[f"{_x}.{_n}"] = _end(B, _x, _f)
    SWEEP[f"BEHIND_MM.{_n}"] = [(B, "BEHIND_MM = (5.0, 15.0)", f"BEHIND_MM = ({5.0 * _f}, {15.0 * _f})")]
    for _x, _v in _E.items():
        SWEEP[f"{_x}.{_n}"] = [(E, f"    {_x}: float = {_v}", f"    {_x}: float = {_v * _f}")]
del SWEEP["NEAR_MM.double"]  # (a test asks for 10 mm)
VARIANTS |= SWEEP
# the drag of the way is known ahead, as its acceleration is
VARIANTS["ahead"] = [
    (B, "        r, rd, _ = way.at(tau)\n        return r, goes * rd, *(goes * goes * way.at(tau + self.lag + n / self.omega)[2] for n in range(3))",
     "        r, rd, _ = way.at(tau)\n        out = [r, goes * rd]\n        for n in range(3):\n            _, v, a = way.at(tau + self.lag + n / self.omega)\n            out.append(goes * goes * a + est['drag'] * v / math.hypot(v[0], v[1], 8.0))\n        return tuple(out)"),
    (B, "        e, b, K = est[\"pos\"] - r, est[\"bias\"], self.K\n", "        e, b, K = est[\"pos\"] - r, est[\"bias\"], self.K\n        if self.way is not None:\n            v = self.way.at(t - self.way_t0)[1]\n            b = b + est['drag'] * v / math.hypot(v[0], v[1], 8.0)\n"),
]
LED = "        r, rd, _ = way.at(tau)\n        return r, goes * rd, *(goes * goes * way.at(tau + self.lag + n / self.omega)[2] for n in range(3))"
LED1 = """        r, rd, _ = way.at(tau)
        out = [r, goes * rd]
        for n in range(3):
            _, v, a = way.at(tau + self.lag + n / self.omega)
            out.append(goes * goes * a + est["drag"] * v / math.hypot(v[0], v[1], 8.0))
        return tuple(out)"""
WANT = '        e, b, K = est["pos"] - r, est["bias"], self.K\n'
VARIANTS["way1"] = [(B, LED, LED1), (B, WANT, '        e, b, K = est["pos"] - r, est["bias"] if self.way is None else est["pull"], self.K\n')]
VARIANTS["way2"] = [(B, LED, LED1), (B, WANT, '        e, b, K = est["pos"] - r, est["pull"], self.K\n')]
VARIANTS["way3"] = [(B, LED, LED1.replace("(tau + self.lag + n / self.omega)", "(tau)", 0)), (B, WANT, '        e, b, K = est["pos"] - r, est["bias"], self.K\n        if self.way is not None:\n            vs = est["vel"] - rd\n            b = est["pull"]\n')]
VARIANTS["pull"] = [(B, WANT, '        e, b, K = est["pos"] - r, est["pull"], self.K\n')]
VARIANTS["pullpath"] = [(B, WANT, '        e, b, K = est["pos"] - r, est["pull" if isinstance(self.way, Path) else "bias"], self.K\n')]
_all = sorted(SWEEP)
LINES = {f"S{i}": "base " * (i == 0) + " ".join(_all[6 * i : 6 * i + 6]) for i in range((len(_all) + 5) // 6)}
LATE = "late, lo, hi = age + self.lag + 2 / self.omega"
VARIANTS["nodrag"] = [(B, 'return est["drag"] + lo', "return lo")]
VARIANTS["seen"] = [(B, LATE, LATE.replace("age", "age + 0.05"))]
VARIANTS["nodragseen"] = VARIANTS["nodrag"] + VARIANTS["seen"]
VARIANTS["nearpoint"] = [(B, 'far = d if isinstance(self.way, Path) else math.dist(est["pos"], self.r)', "far = d")]
VARIANTS["before"] = [(B, "        late += math.sqrt(2 * OFF_MM / a)\n", "")]
_REF = "            x[4], x[5] = x[6], x[7]\n            return\n"
VARIANTS["forget"] = [(K, _REF, "            x[4], x[5] = x[6], x[7]\n            P[8] = 0.0\n            P[:, 8] = 0.0\n            x[8], P[8, 8] = s.drag0, s.drag_sd * s.drag_sd\n            return\n")]
VARIANTS["sure"] = [(B, 'return est["drag"] + lo', 'return est["sure"] + lo'), (E, '            "holds": bool(', '            "sure": max(float(x[8]) - math.sqrt(self.P[8, 8]), 0.0),\n            "holds": bool(')]
VARIANTS["nodrag"] = [(B, 'return est["drag"] + lo', "return lo")]
_P0 = "        late += math.sqrt(2 * OFF_MM / a)\n"
VARIANTS["pathbefore"] = [(B, _P0, "        late += 0.0 if isinstance(self.way, Path) else math.sqrt(2 * OFF_MM / a)\n")]
# on a path: past where the path will be by the time the ball stands again
VARIANTS["then"] = [
    (B, "        return v * late / 2 + (v + (a / 2 - w * s / 6) * s) * s\n", "        return v * late / 2 + (v + (a / 2 - w * s / 6) * s) * s, late + s\n"),
    (B, "def _most(self, d: float, age: float, est: dict)", "def _most(self, e, rd, age: float, est: dict)"),
    (B, "            lo, hi = (mid, hi) if self._past(mid, late) < d + PAST_MM else (lo, mid)\n",
     "            mm, s = self._past(mid, late)\n            lo, hi = (mid, hi) if mm < math.hypot(e[0] - rd[0] * s, e[1] - rd[1] * s) + PAST_MM else (lo, mid)\n"),
    (B, 'far = d if isinstance(self.way, Path) else math.dist(est["pos"], self.r)', 'far = (e, rd) if isinstance(self.way, Path) else (est["pos"] - self.r, np.zeros(2))'),
    (B, "self._most(far, age, est)", "self._most(*far, age, est)"),
]

_all = sorted(SWEEP)
LINES3 = {f"T{i}": "base " * (i % 6 == 0) + " ".join(_all[3 * i : 3 * i + 3]) for i in range((len(_all) + 2) // 3)}
# one thing at a time, for a ball of little drag (lab/slowd.py)
_BIAS = '"bias": x[4:6] - x[8] * x[2:4] / math.hypot(x[2], x[3], kfkernel.SLOW),'
VARIANTS["d_nocomp"] = [(E, _BIAS, '"bias": x[4:6].copy(),')]
VARIANTS["d_halfcomp"] = [(E, _BIAS, _BIAS.replace("x[8]", "0.5 * x[8]"))]
VARIANTS["d_55"] = [(E, _BIAS, _BIAS.replace("x[8]", "55.0"))]
VARIANTS["d_nopull"] = [(E, _BIAS, '"bias": x[6:8] - x[8] * x[2:4] / math.hypot(x[2], x[3], kfkernel.SLOW),')]
VARIANTS["d_holds"] = [(K, "    return x[8] - math.sqrt(P[8, 8]) >= FAINT", "    return x[8] >= 20.0")]
VARIANTS["d_nostays"] = [(B, "        if not est[\"holds\"]:\n            return False\n        if est[\"lies\"]:", "        if est[\"lies\"]:")]
VARIANTS["d_noway"] = [(B, "    plan: float = 0.5", "    plan: float = 0.0")]
