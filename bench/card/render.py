"""The card as text: per ball and source one table (axes down, variants across; the best of a row marked), then the front and the SIM-vs-REAL gap."""

from __future__ import annotations

import math
from typing import Any

from bench.card.axes import AXES
from bench.card.card import aa_check, across, censored, front, gap


def _num(x: float | None) -> str:
    return "-" if x is None else "inf" if math.isinf(x) else f"{x:.3g}"


def table(cells: dict[str, Any]) -> list[str]:
    """One (ball, source)'s axes down and variants across: `value [lo, hi]`, `*` on the value no other is clearly worse than (the best, or tied)."""
    names, cut = list(cells), censored(cells)
    head = [
        f"{n} (n={cells[n]['trials']}/{cells[n]['steps']}{f', lost {cells[n]["lost"]}' if cells[n].get('lost') else ''})"
        for n in names
    ]
    rows = ["| axis | " + " | ".join(head) + " |", "|---|" + "---|" * len(names)]
    for a in AXES:
        vals = [cells[n]["axes"].get(a.name) for n in names]
        if not any(vals):
            continue
        good = [v["value"] * a.better for v in vals if v is not None]
        best = max(good) if good else None
        out = []
        for n, v in zip(names, vals, strict=True):
            if v is None:
                out.append("-")
                continue
            mark = ("*" if v["value"] * a.better == best else "") + ("†" if a.censorable and n in cut else "")
            out.append(f"{_num(v['value'])}{mark} [{_num(v['lo'])}, {_num(v['hi'])}]")
        rows.append(f"| {a.name} ({a.unit}){'' if a.front else ' ·'} | " + " | ".join(out) + " |")
    return rows


def _aa_lines(check: dict[str, Any]) -> list[str]:
    out = []
    for p in check["pairs"]:
        out.append(
            f"A/A {p['a']} vs {p['b']}: "
            + (
                f"SEPARATED on {', '.join(p['separated'])}"
                if p["separated"]
                else "no axis separates (the noise is inside the intervals)"
            )
        )
    if check["valid"] is False:
        out.append(
            "A/A FAILED: this session's noise is larger than the intervals say; what follows about the other arms is INVALID"
        )
    return out


def _across_lines(card: dict[str, Any], source: str, names: list[str] | None) -> list[str]:
    got = across(card, source, names)
    if len(next(iter(card.values()))) == 0 or len([g for g, by in card.items() if source in by]) < 2:
        return []
    out = [f"### every ball (no averaging) · {source}", ""]
    for v, d in got.items():
        bits = [f"on the front of {len(d['front'])} balls"]
        bits += [f"beaten on {g} by {', '.join(w)}" for g, w in d["beaten"].items()]
        bits += [f"no data on {g}" for g in d["missing"]]
        out.append(f"- {v}: " + ("holds on every ball" if d["holds"] else "; ".join(bits)))
    return [*out, ""]


def report(card: dict[str, Any], names: list[str] | None = None, same: list[tuple[str, str]] | None = None) -> str:
    """The whole card: for each ball and source its table, A/A check and front; the verdict over every ball of each source; the gap where both machines
    ran a variant. `·` marks an axis outside the front, `†` a number read from the easy trials of a variant that lost the ball clearly more often than another."""
    out: list[str] = []
    sources: list[str] = []
    for group, by_source in card.items():
        for source, cells in by_source.items():
            sources += [source] if source not in sources else []
            f, check = front(cells, names), aa_check(cells, same)
            tag = " (INVALID: A/A failed)" if check["valid"] is False else ""
            out += [
                f"### ball {group} · {source}",
                "",
                *table(cells),
                "",
                *_aa_lines(check),
                f"Pareto front{tag}: {', '.join(f['front'])}",
            ]
            for v, who in f["beaten_by"].items():
                out.append(f"- {v} is beaten by " + "; ".join(f"{w} on {', '.join(ax)}" for w, ax in who.items()))
            out.append("")
        g = gap(by_source)
        if g:
            out += [f"### ball {group} · REAL over SIM (ratio)", ""]
            for v, row in g.items():
                out.append(
                    f"- {v}: " + ", ".join(f"{k} {_num(x['ratio'])}" for k, x in row.items() if x["ratio"] is not None)
                )
            out.append("")
    for source in sources:
        out += _across_lines(card, source, names)
    return "\n".join(out)
