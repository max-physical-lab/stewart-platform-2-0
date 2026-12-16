"""The card: records grouped by ball and variant, each axis with its interval; the Pareto front of the variants; the SIM-vs-REAL gap.

Records are only comparable on one ball (`ball_group`): a variant is read against the others on the same ball, never across balls. No weights and
no single score: `front` keeps the variants nothing else beats on every front axis, and says which ones beat the rest and on what. Two values count as
different only when their intervals are apart (the larger half-width of the pair is the axis's tolerance), so a difference inside the noise is
a tie, not a win.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from bench.card.axes import AXES, BY_NAME, Axis, Records, interval

BREAKAWAY_EDGES = (3.0, 4.5)  # deg: the strata of the robustness spread


def ball_group(meta: dict[str, Any]) -> str:
    """The ball a record is of: `group` when set (a randomized bench: 'rand'), else the identified ball (`ball`: radius_mm, roll_mm_s2), else '?'."""
    if meta.get("group"):
        return str(meta["group"])
    b = meta.get("ball") or {}
    if "radius_mm" not in b:
        return "?"
    roll = f" roll {round(b['roll_mm_s2'] / 20) * 20:g}" if "roll_mm_s2" in b else ""
    return f"r{round(b['radius_mm'] / 2) * 2:g}mm{roll}"


def _fmt(x: float | None) -> float | None:
    return None if x is None else (x if math.isinf(x) else round(x, 3))


def stratum(meta: dict[str, Any]) -> str | None:
    """The record's breakaway-angle stratum (None: not known)."""
    a = (meta.get("ball") or {}).get("breakaway_deg")
    if a is None:
        return None
    return (
        f"<{BREAKAWAY_EDGES[0]:g}°"
        if a < BREAKAWAY_EDGES[0]
        else f"{BREAKAWAY_EDGES[0]:g}–{BREAKAWAY_EDGES[1]:g}°"
        if a < BREAKAWAY_EDGES[1]
        else f">{BREAKAWAY_EDGES[1]:g}°"
    )


def _robust(recs: Records) -> dict[str, Any]:
    """Each front axis's value per breakaway stratum and the spread across them (empty: fewer than two strata)."""
    by: dict[str, Records] = defaultdict(list)
    for r in recs:
        if (s := stratum(r["meta"])) is not None:
            by[s].append(r)
    out: dict[str, Any] = {}
    for a in AXES if len(by) > 1 else ():
        vals = {s: a.value(rs) for s, rs in sorted(by.items())} if a.front else {}
        got = [x for x in vals.values() if x is not None and math.isfinite(x)]
        if got:
            out[a.name] = {"by": {s: _fmt(x) for s, x in vals.items()}, "spread": _fmt(max(got) - min(got))}
    return out


def _axis(a: Axis, recs: Records) -> dict[str, Any] | None:
    v = a.value(recs)
    if v is None:
        return None
    ci = interval(a, recs)
    n = sum(a.value([r]) is not None for r in recs)  # (the trials the value is read from)
    return {"value": _fmt(v), "lo": _fmt(ci[0]) if ci else None, "hi": _fmt(ci[1]) if ci else None, "n": n}


def cell(recs: Records) -> dict[str, Any]:
    """One (ball, variant, source)'s card: n, every axis's value and interval, and each front axis's value by breakaway stratum with its spread."""
    axes = {a.name: got for a in AXES if (got := _axis(a, recs)) is not None}
    ctl = sorted({str(r["meta"].get("ctl") or "") for r in recs})
    return {
        "trials": len(recs),
        "steps": sum(len(r["steps"]) for r in recs),
        "lost": sum(bool(r["tracking_lost"]) for r in recs),
        "ctl": ctl[0] if len(ctl) == 1 else "",
        "axes": axes,
        "robust": _robust(recs),
    }


def build(records: Records) -> dict[str, Any]:
    """{ball group: {source: {variant: cell}}} of all the records."""
    pool: dict[tuple[str, str, str], Records] = defaultdict(list)
    for r in records:
        m = r["meta"]
        pool[(ball_group(m), str(m.get("source", "?")), str(m.get("variant", "default")))].append(r)
    out: dict[str, Any] = {}
    for (g, s, v), recs in sorted(pool.items()):
        out.setdefault(g, {}).setdefault(s, {})[v] = cell(recs)
    return out


def _tol(a: dict[str, Any], b: dict[str, Any], floor: float) -> float:
    """The tolerance of two values of one axis: the larger half-width of their intervals, and no less than the axis's resolution."""

    def half(x: dict[str, Any]) -> float:
        lo, hi = x.get("lo"), x.get("hi")
        return 0.0 if lo is None or hi is None or not (math.isfinite(lo) and math.isfinite(hi)) else (hi - lo) / 2

    return max(half(a), half(b), floor)


def _loses_more(a: dict[str, Any], b: dict[str, Any]) -> int:
    """+1 if cell `a` lost the ball clearly more often than `b` (the same separated-interval standard as every axis), -1 if `b` did, else 0."""
    x, y = a["axes"].get("tracking_lost_rate"), b["axes"].get("tracking_lost_rate")
    if x is None or y is None or x["lo"] is None or y["lo"] is None:
        return 0
    d, t = x["value"] - y["value"], _tol(x, y, BY_NAME["tracking_lost_rate"].floor)
    return 1 if d > t else -1 if d < -t else 0


def censored(cells: dict[str, Any]) -> set[str]:
    """The variants whose step and push numbers are of their easy trials only: some other variant of the cells lost the ball clearly less often."""
    return {v for v, c in cells.items() if any(_loses_more(c, d) > 0 for w, d in cells.items() if w != v)}


def beats(a: dict[str, Any], b: dict[str, Any], axes: tuple[Axis, ...]) -> list[str] | None:
    """The front axes on which cell `a` is clearly better than `b`, if `a` is nowhere clearly worse (else None; an empty list is no better anywhere).
    A cell that lost the ball clearly more often is censored: its wins on the axes that read kept trials do not count (survivorship), its losses do."""
    better: list[str] = []
    more = _loses_more(a, b)
    for ax in axes:
        x, y = a["axes"].get(ax.name), b["axes"].get(ax.name)
        if (
            x is None or y is None or x["lo"] is None or y["lo"] is None
        ):  # (an axis too few trials give: no claim either way)
            continue
        d = (
            0.0 if x["value"] == y["value"] else (x["value"] - y["value"]) * ax.better
        )  # (> 0: a is better; inf - inf is no difference)
        t = _tol(x, y, ax.floor)
        if d < -t and not (ax.censorable and more < 0):
            return None
        if d > t and not (ax.censorable and more > 0):
            better.append(ax.name)
    return better


def front(cells: dict[str, Any], names: list[str] | None = None) -> dict[str, Any]:
    """The Pareto front of one (ball, source)'s variants over the front axes (`names`: a chosen set): `front` the variants that no other beats,
    `beaten_by` for each of the rest the variants that beat it and on which axes."""
    axes = tuple(BY_NAME[n] for n in names) if names else tuple(a for a in AXES if a.front)
    beaten: dict[str, dict[str, list[str]]] = {}
    for v, c in cells.items():
        for w, d in cells.items():
            if v != w and (won := beats(d, c, axes)):
                beaten.setdefault(v, {})[w] = won
    return {"front": [v for v in cells if v not in beaten], "beaten_by": beaten}


def gap(by_source: dict[str, Any]) -> dict[str, Any]:
    """Per variant on one ball, each axis's SIM value, REAL value and their ratio (REAL over SIM; both finite and SIM > 0 only)."""
    out: dict[str, Any] = {}
    sim, real = by_source.get("sim", {}), by_source.get("real", {})
    for v in sorted(set(sim) & set(real)):
        row = {}
        for a in AXES:
            s, r = sim[v]["axes"].get(a.name), real[v]["axes"].get(a.name)
            if s is not None and r is not None:
                row[a.name] = {
                    "sim": s["value"],
                    "real": r["value"],
                    "ratio": _fmt(r["value"] / s["value"]) if s["value"] and math.isfinite(r["value"]) else None,
                }
        out[v] = row
    return out


def _aa_pairs(cells: dict[str, Any], same: list[tuple[str, str]] | None) -> list[tuple[str, str]]:
    """The A/A pairs of the cells: those `same` names, and any two variants that recorded the same (non-empty) ctl under two names."""
    pairs = [(v, w) for v, w in same or () if v in cells and w in cells]
    names = list(cells)
    for i, v in enumerate(names):
        for w in names[i + 1 :]:
            if (
                cells[v].get("ctl")
                and cells[v].get("ctl") == cells[w].get("ctl")
                and (v, w) not in pairs
                and (w, v) not in pairs
            ):
                pairs.append((v, w))
    return pairs


def _separated(a: dict[str, Any], b: dict[str, Any]) -> list[str]:
    """The axes on which two cells differ by more than the card's own standard (the larger half-width of the two intervals, and the resolution)."""
    out = []
    for ax in AXES:
        x, y = a["axes"].get(ax.name), b["axes"].get(ax.name)
        if x is None or y is None or x["lo"] is None or y["lo"] is None:
            continue
        if x["value"] != y["value"] and abs(x["value"] - y["value"]) > _tol(x, y, ax.floor):
            out.append(ax.name)
    return out


def aa_check(cells: dict[str, Any], same: list[tuple[str, str]] | None = None) -> dict[str, Any]:
    """The A/A check of one (ball, source)'s variants: two arms of the same config (named as `same`, or the same recorded `ctl` under two names) must
    not separate on any axis, by the card's own standard. `pairs`: each pair with the axes it separated on; `valid`: False when any did (this
    session's noise is larger than the card's intervals say: what it says of the other arms is not to be used), None with no pair."""
    out = [{"a": v, "b": w, "separated": _separated(cells[v], cells[w])} for v, w in _aa_pairs(cells, same)]
    return {"pairs": out, "valid": None if not out else not any(p["separated"] for p in out)}


def across(card: dict[str, Any], source: str, names: list[str] | None = None) -> dict[str, Any]:
    """Per variant over every ball of `source` (no averaging: each ball is its own judgment): `front` the balls it is on the front of, `beaten` the
    balls it is beaten on (and by whom), `missing` the balls it has no cell for; `holds` is True when it is on the front of every ball."""
    balls = [g for g, by in card.items() if source in by]
    judged = {g: front(card[g][source], names) for g in balls}
    out: dict[str, Any] = {}
    for v in sorted({v for g in balls for v in card[g][source]}):
        out[v] = {
            "front": [g for g in balls if v in card[g][source] and v in judged[g]["front"]],
            "beaten": {g: sorted(judged[g]["beaten_by"][v]) for g in balls if v in judged[g]["beaten_by"]},
            "missing": [g for g in balls if v not in card[g][source]],
        }
        out[v]["holds"] = len(out[v]["front"]) == len(balls)
    return out
