"""JSON with ±∞ and NaN (design/method/json.mjs): written as the strings
"Infinity", "-Infinity", "NaN" (result.json, log.jsonl; design/plot_method.py
decode reads them back), numbers as JS prints them (space/jsjson.py)."""

from __future__ import annotations

import math
from collections.abc import Mapping

from space import jsjson


def _strings(x):
    if isinstance(x, float) and not math.isfinite(x):
        return "NaN" if math.isnan(x) else ("Infinity" if x > 0 else "-Infinity")
    if isinstance(x, Mapping):
        return {k: _strings(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_strings(v) for v in x]
    return x



def stringify(x, indent: int | None = None) -> str:
    y = _strings(x)
    return jsjson.stringify(y) if indent is None else jsjson.pretty(y, indent)
