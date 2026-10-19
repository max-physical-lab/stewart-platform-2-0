"""Command-line value sets shared by the design tools (design/cli.mjs): `v`,
`v0:v1:dv` or a list `a,b,c` (decimal numbers; empty parts and repeats refused)."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

from space.jsjson import fixed, stringify

OUT = Path(__file__).resolve().parent / "out"  # the design tools' results
_NUM = re.compile(r"^\s*[-+]?(\d+\.?\d*|\.\d+)\s*$")


def _num(part: str, text: str, name: str) -> float:
    if not _NUM.match(part):
        raise ValueError(f'--{name} {text}: "{part}" is not a number')
    v = float(part)
    return int(v) if v.is_integer() else v  # a JS number: 5, not 5.0, in keys and output


def value_range(text, name: str) -> list:
    t = str(text)
    if "," in t:
        v = [_num(p, t, name) for p in t.split(",")]
        if len(set(v)) != len(v):
            raise ValueError(f"--{name} {t}: repeated value")
        return v
    v = [_num(p, t, name) for p in t.split(":")]
    if len(v) not in (1, 3):
        raise ValueError(f"--{name} {t}: want v, v0:v1:dv or a,b,c")
    if len(v) == 1:
        return v
    x0, x1, dx = v
    if not dx > 0 or x1 < x0:
        raise ValueError(f"--{name} {t}: need dv > 0 and v1 >= v0")
    out, x = [], x0
    while x <= x1 + 1e-9:  # accumulated as the JS's, then +x.toFixed(4)
        out.append(_num(fixed(x, 4), t, name))
        x += dx
    return out


def read_results(path) -> list:
    """A study's results: .jsonl (one per line) or .json (a list)."""
    text = Path(path).read_text(encoding="utf-8")
    return [json.loads(x) for x in text.split("\n") if x] if str(path).endswith(".jsonl") else json.loads(text)


def _finite(x) -> bool:
    """Number.isFinite: a finite number (not a bool, NaN or ±inf)."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def design_key(d: dict) -> str:
    """A study design's key (study.mjs designKey): r/beta/e[/radius] at 3 decimals."""
    if not all(_finite(d.get(k)) for k in ("r", "beta", "e")):
        raise ValueError(f"design without r, beta, e: {stringify(d)}")
    return "/".join(fixed(v, 3) for v in [d["r"], d["beta"], d["e"], *([d["radius"]] if "radius" in d else [])])
