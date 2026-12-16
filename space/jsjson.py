"""JSON.stringify, character for character: the stored signatures (motion_space JSON,
joint_limits JSON, clearance.npz, the design studies' spec hashes) hash its text
(fnv), so its byte format is frozen — the JS that once shared those files is
gone, but a change here re-signs every asset (npm run space). It also writes
the assets' JSON. Numbers print as JS's Number.prototype.toString: the shortest
round-trip digits (Python's repr has the same digits), placed by ECMA-262's
rules — plain from 1e-6 up to 1e21, else d.ddde±n — integral values without a
fraction, −0 as 0.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal

import numpy as np


def number(x) -> str:
    if isinstance(x, np.generic):
        x = x.item()
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, int):
        if abs(x) < 2**53:
            return str(x)
        x = float(x)  # a JS number: rounded to a double
    if not math.isfinite(x):
        return "null"
    if x == 0:
        return "0"
    sign, x = ("-", -x) if x < 0 else ("", x)
    mant, _, exp = repr(x).partition("e")
    whole, _, frac = mant.partition(".")
    digits = (whole + frac).lstrip("0")
    n = len(whole.lstrip("0")) + (int(exp) if exp else 0)  # the decimal point after digit n
    if not whole.lstrip("0"):  # 0.000ddd
        n = -(len(frac) - len(frac.lstrip("0"))) + (int(exp) if exp else 0)
    digits = digits.rstrip("0") or "0"
    k = len(digits)
    if k <= n <= 21:
        s = digits + "0" * (n - k)
    elif 0 < n <= 21:
        s = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        s = "0." + "0" * -n + digits
    else:
        e = n - 1
        s = digits[0] + ("." + digits[1:] if k > 1 else "") + "e" + ("+" if e >= 0 else "-") + str(abs(e))
    return sign + s


def stringify(x) -> str:
    """JSON.stringify(x) (no indentation; string keys, in insertion order)."""
    if x is None:
        return "null"
    if isinstance(x, np.generic):
        x = x.item()
    if isinstance(x, (bool, int, float)):
        return number(x)
    if isinstance(x, str):
        return json.dumps(x, ensure_ascii=False)
    if isinstance(x, Mapping):
        return "{" + ",".join(f"{json.dumps(k, ensure_ascii=False)}:{stringify(v)}" for k, v in x.items()) + "}"
    if isinstance(x, (list, tuple)):
        return "[" + ",".join(stringify(v) for v in x) + "]"
    if isinstance(x, np.ndarray):
        return stringify(x.tolist())
    raise TypeError(f"stringify: {type(x).__name__}")


def pretty(x, indent: int = 1, at: int = 0) -> str:
    """JSON.stringify(x, null, indent) (string keys, in insertion order)."""
    pad, inner = " " * (indent * at), " " * (indent * (at + 1))
    if isinstance(x, Mapping):
        if not x:
            return "{}"
        body = ",\n".join(
            f"{inner}{json.dumps(k, ensure_ascii=False)}: {pretty(v, indent, at + 1)}" for k, v in x.items()
        )
        return "{\n" + body + "\n" + pad + "}"
    if isinstance(x, (list, tuple, np.ndarray)):
        x = x.tolist() if isinstance(x, np.ndarray) else x
        if not x:
            return "[]"
        return "[\n" + ",\n".join(inner + pretty(v, indent, at + 1) for v in x) + "\n" + pad + "]"
    return stringify(x)


def fixed(x: float, d: int) -> str:
    """Number.prototype.toFixed(d): the exact binary value rounded half away
    from zero (Python's format rounds half to even); −0 prints as 0."""
    if x == 0:
        return f"{0:.{d}f}"
    return f"{Decimal(float(x)).quantize(Decimal(1).scaleb(-d), rounding=ROUND_HALF_UP):f}"


def hypot(*xs) -> float:
    """Math.hypot as V8 computes it (scaled by the largest, Kahan-summed): C's
    hypot can differ in the last bits, and a built value printed
    before (a study's spec, its hash) must come out the same."""
    a = [abs(float(x)) for x in xs]
    if any(math.isinf(x) for x in a):  # V8's order: an infinity wins over a NaN
        return math.inf
    if any(math.isnan(x) for x in a):
        return math.nan
    m = max(a, default=0.0)
    if m == 0:
        return 0.0
    s = c = 0.0
    for x in a:
        n = x / m
        y = n * n - c
        t = s + y
        c = (t - s) - y
        s = t
    return math.sqrt(s) * m
