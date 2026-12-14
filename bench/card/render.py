"""The card as text: per ball and source one table (axes down, variants across; the best of a row marked), then the front and the SIM-vs-REAL gap."""

from __future__ import annotations

import math
from typing import Any

from bench.card.axes import AXES
from bench.card.card import front, gap


def _num(x: float | None) -> str:
    return "-" if x is None else "inf" if math.isinf(x) else f"{x:.3g}"


def table(cells: dict[str, Any]) -> list[str]:
    """One (ball, source)'s axes down and variants across: `value [lo, hi]`, `*` on the value no other is clearly worse than (the best, or tied)."""
    names = list(cells)
    rows = ["| axis | " + " | ".join(f"{n} (n={cells[n]['trials']}/{cells[n]['steps']})" for n in names) + " |", "|---|" + "---|" * len(names)]
    for a in AXES:
        vals = [cells[n]["axes"].get(a.name) for n in names]
        if not any(vals):
            continue
        good = [v["value"] * a.better for v in vals if v is not None]
        best = max(good) if good else None
        out = []
        for v in vals:
            if v is None:
                out.append("-")
                continue
            mark = "*" if v["value"] * a.better == best else ""
            out.append(f"{_num(v['value'])}{mark} [{_num(v['lo'])}, {_num(v['hi'])}]")
        rows.append(f"| {a.name} ({a.unit}){'' if a.front else ' ·'} | " + " | ".join(out) + " |")
    return rows


def report(card: dict[str, Any], names: list[str] | None = None) -> str:
    """The whole card: for each ball and source its table and front; the gap where both machines ran a variant. `·` marks an axis outside the front."""
    out: list[str] = []
    for group, by_source in card.items():
        for source, cells in by_source.items():
            f = front(cells, names)
            out += [f"### ball {group} · {source}", "", *table(cells), "", f"Pareto front: {', '.join(f['front'])}"]
            for v, who in f["beaten_by"].items():
                out.append(f"- {v} is beaten by " + "; ".join(f"{w} on {', '.join(ax)}" for w, ax in who.items()))
            out.append("")
        g = gap(by_source)
        if g:
            out += [f"### ball {group} · REAL over SIM (ratio)", ""]
            for v, row in g.items():
                out.append(f"- {v}: " + ", ".join(f"{k} {_num(x['ratio'])}" for k, x in row.items() if x["ratio"] is not None))
            out.append("")
    return "\n".join(out)
