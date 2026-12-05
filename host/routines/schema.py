"""A generator's parameters, described once: the kinds (a closed set), their units and limits, and the one check that every parameter set
goes through (`validate`). Nothing is clamped or guessed: an unknown key, a wrong kind or a number out of its range is a ValueError that
names the parameter. `describe` is the same schema as plain JSON, which is what a page builds its form from.

  num      a finite number in [lo, hi]            int     an integer in [lo, hi]
  enum     one of `choices`                       vec6    one number or six (x y z mm, roll pitch yaw deg), each in [lo, hi]; normalized to six
  table    rows of `columns` (each a num, int or enum), min_rows..max_rows of them; a missing field of a row takes its column's default"""

from __future__ import annotations

import math
from dataclasses import dataclass

KINDS = ("num", "int", "enum", "vec6", "table")
SCALAR_KINDS = ("num", "int", "enum")


@dataclass(frozen=True)
class Param:
    key: str
    kind: str
    default: object
    unit: str = ""
    lo: float | None = None
    hi: float | None = None
    doc: str = ""
    choices: tuple[str, ...] = ()
    columns: tuple["Param", ...] = ()  # a table's row fields
    min_rows: int = 1
    max_rows: int = 64

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f"parameter {self.key!r}: kind {self.kind!r}, want one of {KINDS}")
        if self.kind in ("num", "int", "vec6") and (self.lo is None or self.hi is None):
            raise ValueError(f"parameter {self.key!r}: a {self.kind} has its limits lo and hi")
        if self.kind == "enum" and not self.choices:
            raise ValueError(f"parameter {self.key!r}: an enum has its choices")
        if self.kind == "table" and (not self.columns or any(c.kind not in SCALAR_KINDS for c in self.columns)):
            raise ValueError(f"parameter {self.key!r}: a table has columns, each a num, int or enum")


def _number(path: str, v) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{path}: want a finite number, not {v!r}")
    try:
        x = float(v)  # (an int past the float range raises here)
    except OverflowError:
        raise ValueError(f"{path}: want a finite number, not a number of {len(str(abs(v)))} digits") from None
    if not math.isfinite(x):
        raise ValueError(f"{path}: want a finite number, not {v!r}")
    return x


def _in_range(path: str, p: Param, v: float) -> float:
    assert p.lo is not None and p.hi is not None  # (a num, int and vec6 have their limits: Param.__post_init__)
    if not p.lo <= v <= p.hi:
        raise ValueError(f"{path}: {v:g}{(' ' + p.unit) if p.unit else ''} is outside {p.lo:g} … {p.hi:g}")
    return v


def _scalar(path: str, p: Param, v):
    if p.kind == "num":
        return _in_range(path, p, _number(path, v))
    if p.kind == "int":
        x = _number(path, v)
        if x != int(x):
            raise ValueError(f"{path}: want an integer, not {v!r}")
        return int(_in_range(path, p, x))
    if v not in p.choices or not isinstance(v, str):
        raise ValueError(f"{path}: {v!r} is not one of {list(p.choices)}")
    return v


def _value(path: str, p: Param, v):
    if p.kind in SCALAR_KINDS:
        return _scalar(path, p, v)
    if p.kind == "vec6":
        items = list(v) if isinstance(v, (list, tuple)) else [v] * 6
        if len(items) != 6:
            raise ValueError(f"{path}: want one number or six (x y z roll pitch yaw), not {len(items)}")
        return [_in_range(f"{path}[{i}]", p, _number(f"{path}[{i}]", x)) for i, x in enumerate(items)]
    if not isinstance(v, (list, tuple)):
        raise ValueError(f"{path}: want a list of rows")
    if not p.min_rows <= len(v) <= p.max_rows:
        raise ValueError(f"{path}: {len(v)} rows, want {p.min_rows} … {p.max_rows}")
    return [_row(f"{path}[{i}]", p.columns, r) for i, r in enumerate(v)]


def _row(path: str, columns: tuple[Param, ...], row) -> dict:
    if not isinstance(row, dict):
        raise ValueError(f"{path}: want an object with {[c.key for c in columns]}")
    unknown = set(row) - {c.key for c in columns}
    if unknown:
        raise ValueError(f"{path}: unknown {sorted(unknown)}, the fields are {[c.key for c in columns]}")
    return {c.key: _scalar(f"{path}.{c.key}", c, row.get(c.key, c.default)) for c in columns}


def validate(schema: tuple[Param, ...], params: dict) -> dict:
    """`params` checked against `schema`: a dict of exactly the schema's keys (a missing one takes its default), normalized (vec6 as six floats,
    an int as an int). ValueError naming the parameter: an unknown key, a wrong kind, out of range."""
    if not isinstance(params, dict):
        raise ValueError(f"params: want an object, not {type(params).__name__}")
    unknown = set(params) - {p.key for p in schema}
    if unknown:
        raise ValueError(f"params: unknown {sorted(unknown)}, the parameters are {[p.key for p in schema]}")
    return {p.key: _value(p.key, p, params.get(p.key, p.default)) for p in schema}


def defaults(schema: tuple[Param, ...]) -> dict:
    return validate(schema, {})


def describe(schema: tuple[Param, ...]) -> list[dict]:
    """The schema as plain JSON (what a page builds its form from): per parameter its key, kind, default, unit, limits, doc and, for an
    enum its choices, for a table its columns (described the same way)."""
    out = []
    for p in schema:
        d = {"key": p.key, "kind": p.kind, "default": _value(p.key, p, p.default), "unit": p.unit, "doc": p.doc}
        if p.kind in ("num", "int", "vec6"):
            d.update(lo=p.lo, hi=p.hi)
        if p.kind == "enum":
            d["choices"] = list(p.choices)
        if p.kind == "table":
            d.update(columns=describe(p.columns), min_rows=p.min_rows, max_rows=p.max_rows)
        out.append(d)
    return out
