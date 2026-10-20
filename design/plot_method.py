"""Design-method figures (academic style, bench/plot_style.py), from the
outputs of design.run (design/out/studies/<name>-<hash>/result.json,
log.jsonl).

    uv run python -m design.plot_method OUT_DIR --line DIR [--before DIR] [--funnel DIR]
        [--bound DIR [--bound-before DIR]] [--prefix N]

  method-<name>-q-vs-<x>.png
                         one free variable (fibonacci): Q along the boundary
                         vs the free variable — screened (open), certified
                         (filled), the certificate's upper bound of every
                         screened point, the tie band, the pick
  method-<name>-cost.png with --before: wall time per stage and CPU of two
                         runs of the same decision, labeled by their certify
                         ray method (design/studies/plate-e5-walk.json: walk
                         rays and the screen-only bound vs root rays and the
                         IK bound)
  funnel-<name>-trace.png
                         with --funnel: Q of every boundary design in
                         evaluation order, by level (proxy, screen, certify),
                         with the best certified Q so far
  funnel-<name>-proxy-vs-screen.png
                         with --funnel: proxy Q vs screen Q of the boundary
                         designs both levels scored (and how many of their
                         boundary values agree)
  cert-<name>-bound.png  with --bound (a run with the certificate, design/method/certify.py): per screened
                         point, its bound B* = max(B(β_k), B(β_k+1)) over
                         the drop threshold (1 - tie)·Qmax vs the certify
                         rays it ran; with --bound-before (a run of the
                         screen bound), that run's bound of each point it
                         certified
  cert-<name>-cost.png   with --bound-before: cost() of the two runs
--prefix N names the files N-…, N+1-… (docs/process numbering).
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

from matplotlib.ticker import NullLocator  # noqa: E402

from bench.plot_style import apply_common_style, create_figure, style_axes  # noqa: E402

C = matplotlib.colormaps["viridis"]
LEVEL = {"proxy": (C(0.85), "s", "proxy"), "screen": (C(0.45), "o", "screen"), "certify": (C(0.05), "D", "certify")}


# the runs write ±∞ and NaN as strings (JSON has none); older runs wrote null
_INF = {"Infinity": math.inf, "-Infinity": -math.inf, "NaN": math.nan}


def _num(v):
    if isinstance(v, str):
        return _INF.get(v, v)
    return [_num(x) for x in v] if isinstance(v, list) else v


def decode(text: str):
    return json.loads(text, object_hook=lambda o: {k: _num(v) for k, v in o.items()})


def load(d: Path) -> tuple[dict, dict]:
    return decode((d / "result.json").read_text()), json.loads((d / "spec.json").read_text())


def events(d: Path) -> list[dict]:
    return [decode(x) for x in (d / "log.jsonl").read_text().splitlines() if x]


def save(fig, ax, path: Path, xlabel: str, ylabel: str, xminor: bool = True, **leg) -> None:
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    style_axes(ax)
    if not xminor:  # categories (style_axes turns minor ticks on)
        ax.xaxis.set_minor_locator(NullLocator())
    ax.legend(frameon=False, **leg)
    fig.savefig(path, dpi=300)
    print(path)


def line_q(res: dict, spec: dict, path: Path) -> None:
    (f,) = spec["design"]["free"]
    tie = spec["decision"]["tie"]
    fig, ax, _ = create_figure()
    scr = [r for r in res["screen"] if not r.get("none")]
    cer = [r for r in res["certify"] if not r.get("none")]
    # the bound before any certify ray (certify.py: ub0, B* over β_k and β_k+1; the screen bound: ub)
    ub = [(r[f], r.get("ub0", r.get("ub"))) for r in scr]
    ub = [(x, b) for x, b in ub if b is not None and math.isfinite(b)]
    first = "$B^*$ before certify rays" if any("ub0" in r for r in scr) else "upper bound (certify)"
    ax.plot([x for x, _ in ub], [b for _, b in ub], "v", color="0.55", ms=6, label=first)
    # certify.py: after its certify rays (a point with no valid β has none: -∞, null in older runs)
    drop = [(r[f], r["bound"]) for r in res.get("pruned", []) if r.get("rays") and r.get("bound") is not None and math.isfinite(r["bound"])]
    if drop:
        # above the screen circles they often sit on
        ax.plot([x for x, _ in drop], [b for _, b in drop], "v", mfc="white", mec="0.2", mew=1.2, ms=7, zorder=5, label="$B^*$ when dropped")
    ax.plot([r[f] for r in scr], [r["Q"] for r in scr], "o", mfc="white", mec=LEVEL["screen"][0], mew=1.4, ms=7, label="screen")
    ax.plot([r[f] for r in cer], [r["Q"] for r in cer], "D", color=LEVEL["certify"][0], ms=6, label="certify")
    ax.axhline((1 - tie) * res["Qmax"], color="0.3", ls="--", lw=1.0, label=f"tie band ({tie:.0%} of best)")
    p = res["pick"]
    ax.plot([p["design"][f]], [p["Q"]], "o", mfc="none", mec="crimson", mew=1.8, ms=15, label="pick")
    q = [r["Q"] for r in scr] + [b for _, b in ub + drop]
    ax.set_ylim(min(q) - 0.45 * (max(q) - min(q)), max(q) + 0.05 * (max(q) - min(q)))  # room for the legend below
    sym, unit = {"gamma": (r"\gamma", "°"), "rho": (r"\rho", "mm"), "beta": (r"\beta", "°")}.get(f, (f, "mm" if f != "scale" else ""))
    save(fig, ax, path, f"${sym}$ ({unit})" if unit else f"${sym}$", r"$Q = J\,(s_{\min}/s_{\min,b})^2$",
         loc="lower center", fontsize=12, handletextpad=0.3, borderaxespad=0.3)


def cost(runs: list[tuple[str, dict]], path: Path) -> None:
    if len({"busyMs" in r for _, r in runs}) > 1:
        raise SystemExit("cost: one run has process CPU, the other worker busy time (older run.mjs): rerun both")
    fig, ax, _ = create_figure()
    stages = [s for s in ("calibrate", "proxy", "screen", "certify", "worst") if any(s in r["wall"] for _, r in runs)]
    for i, (_, r) in enumerate(runs):
        bottom = 0.0
        for k, s in enumerate(stages):
            v = r["wall"].get(s, 0) / 1000
            ax.bar(i, v, bottom=bottom, width=0.55, color=C(0.1 + 0.8 * k / max(1, len(stages) - 1)),
                   label=s if i == 0 else None, edgecolor="black", lw=0.6)
            bottom += v
        # results before run.mjs measured process CPU carry worker busy time in cpuMs
        cpu = f"CPU {r['cpuMs'] / 1000:.0f} s" if "busyMs" in r else f"busy {r['cpuMs'] / 1000:.0f} s"
        n = sum(not c.get("none") for c in r["certify"])
        ax.text(i, bottom * 1.02, f"{cpu}\n{n} certified", ha="center", va="bottom", fontsize=12)
    ax.set_xticks(range(len(runs)), [n for n, _ in runs])
    ax.set_xlim(-0.6, len(runs) - 0.4)
    ax.set_ylim(0, max(r["wall"]["total"] for _, r in runs) / 1000 * 1.3)
    save(fig, ax, path, "", "wall time (s)", xminor=False, loc="upper right")


def bound_trace(log: list[dict], res: dict, spec: dict, path: Path, before: dict | None):
    thr = (1 - spec["decision"]["tie"]) * res["Qmax"]
    lines: dict[str, list[tuple[int, float]]] = {}
    fate: dict[str, str] = {}  # certified: the line ends at its Q
    nb = lambda b: -math.inf if b is None else b  # noqa: E731  (B of no valid design: -∞, null in older runs)
    skip = {x["id"] for x in log if x.get("ev") == "nonmonotone" and x.get("tracked")}  # its B* went to ∞
    for x in log:  # certify.py events: B* after each step
        if x.get("ev") == "certify-add":
            if x["proof"] is None:
                skip.add(x["id"])
            if x["id"] not in skip:
                lines[x["id"]] = [(0, max(nb(x["B"]), nb(x["Bnext"])))]
        elif x.get("ev") == "certify-step" and x["id"] in lines:
            lines[x["id"]].append((x["rays"], max(nb(x["B"]), nb(x["Bnext"]))))
        elif x.get("ev") == "certified" and x["Q"] is not None and x["id"] in lines:
            fate[x["id"]] = "certified"
            lines[x["id"]].append((x["rays"], x["Q"]))
    if skip:  # B* infinite (no proof for β_k - 1, or nonmonotone): certified by boundary tracking
        print(f"bound: {len(skip)} point(s) went to boundary tracking, not drawn")
    drawn = {i: [(n, b) for n, b in pts if b > 0] for i, pts in lines.items()}
    drawn = {i: pts for i, pts in drawn.items() if pts}  # none: no valid β from the start (-∞ throughout)
    if not drawn:
        raise SystemExit("bound: no point with a finite bound to draw")
    fig, ax, _ = create_figure()
    lab = set()
    for i, pts in drawn.items():
        c = fate.get(i) == "certified"
        kw: dict[str, Any] = dict(color=LEVEL["certify"][0] if c else "0.6", lw=1.2 if c else 0.8, zorder=3 if c else 2)
        name = "certified" if c else "dropped"
        ax.plot([max(n, 0.7) for n, _ in pts], [b / thr for _, b in pts], "-", marker="o" if c else None, ms=2.5,
                label=None if name in lab else name, **kw)
        if not c:  # where it left (a point dropped before any certify ray is this marker alone)
            ax.plot([max(pts[-1][0], 0.7)], [pts[-1][1] / thr], "x", ms=4, mew=0.9, **kw)
        lab.add(name)
    if before:  # the screen bound of every point that run certified
        ub = [r["ub"] / thr for r in before["certify"] if not r.get("none")]
        ax.plot([0.7] * len(ub), ub, "v", mfc="white", mec="crimson", ms=6, zorder=4, label=f"screen bound ({len(ub)} certified)")
    ax.axhline(1, color="0.3", ls="--", lw=1.0, label="drop threshold")
    ax.set_xscale("log")
    ax.set_xlim(0.6, 1.15 * max(1, *(n for pts in drawn.values() for n, _ in pts)))
    lo, hi = ax.get_ylim()
    ax.set_ylim(lo, hi + 0.3 * (hi - lo))  # room for the legend above the lines
    save(fig, ax, path, "certify rays run on the point (0 at 0.7)", r"$B^*$ / $(1-\mathrm{tie})\,Q_{\max}$",
         loc="upper center", ncol=2, fontsize=11, columnspacing=1.0, handletextpad=0.4)
    return ax


def trace(log: list[dict], path: Path) -> None:
    fig, ax, _ = create_figure()
    pts = {L: [] for L in LEVEL}  # funnel.py 'scored' events: every boundary design's Q
    best, cur, n = [], -float("inf"), 0
    for x in log:
        if x.get("ev") == "scored":
            n += 1
            pts[x["level"]].append((n, x["Q"]))
            if x["level"] == "certify":
                cur = max(cur, x["Q"])
                best.append((n, cur))
    for L, (col, mk, lab) in LEVEL.items():
        if pts[L]:
            ax.plot([a for a, _ in pts[L]], [b for _, b in pts[L]], mk, color=col, ms=4 if L == "proxy" else 6, label=lab)
    if best:
        ax.step([a for a, _ in best], [b for _, b in best], where="post", color="crimson", lw=1.4, label="best certified")
    save(fig, ax, path, "boundary designs scored (in order)", r"$Q$ of the boundary design", loc="lower right")


def agree(res: dict, spec: dict, path: Path) -> None:
    free = list(spec["design"]["free"])
    (b,) = spec["design"]["boundary"]
    pt = lambda d: tuple(round(d[k], 6) for k in free)  # noqa: E731
    prox = {pt(r["design"]): r["Q"] for r in res["proxy"]}
    rows = [(r["Q"], prox[pt(r["design"])]) for r in res["screen"] if pt(r["design"]) in prox]
    same = [r for r in res["calibration"]["boundary"] if r["screen"] == r["proxy"]]
    rays = lambda L: 12 + spec["fidelity"][L]["dirs"]  # noqa: E731  (12 axis rays + seeded random ones)
    sym = {"beta": r"\beta"}.get(b, b)
    fig, ax, _ = create_figure()
    lo, hi = min(min(q) for q in rows), max(max(q) for q in rows)
    pad = 0.05 * (hi - lo)
    ax.plot([lo - pad, hi + pad], [lo - pad, hi + pad], color="0.4", lw=1.0, ls="--", label="equal")
    ax.plot([q for q, _ in rows], [p for _, p in rows], "o", color=LEVEL["proxy"][0], mec="black", mew=0.5, ms=7,
            label=f"{len(rows)} designs; ${sym}^*$ equal at {len(same)}/{len(res['calibration']['boundary'])}")
    ax.set_xlim(lo - pad, hi + pad)
    ax.set_ylim(lo - pad, hi + pad)
    save(fig, ax, path, f"screen $Q$ ({rays('screen')} rays)", f"proxy $Q$ ({rays('proxy')} rays)", loc="upper left", fontsize=12)


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("out", type=Path)
    a.add_argument("--line", type=Path, required=True)
    a.add_argument("--before", type=Path)
    a.add_argument("--funnel", type=Path)
    a.add_argument("--bound", type=Path)
    a.add_argument("--bound-before", type=Path)
    a.add_argument("--prefix", type=int)
    o = a.parse_args()
    apply_common_style()
    o.out.mkdir(parents=True, exist_ok=True)
    n = iter(range(o.prefix, o.prefix + 10)) if o.prefix is not None else None
    name = lambda stem: o.out / (f"{next(n)}-{stem}.png" if n else f"{stem}.png")  # noqa: E731
    res, spec = load(o.line)
    line_q(res, spec, name(f"method-{spec['name']}-q-vs-{next(iter(spec['design']['free']))}"))
    if o.before:
        old, ospec = load(o.before)
        m = lambda s: s["fidelity"]["certify"].get("method", "root")  # noqa: E731
        lab = lambda s: f"{m(s)} rays,\n{'IK' if m(s) == 'root' else 'screen'} bound"  # noqa: E731
        cost([(lab(ospec), old), (lab(spec), res)], name(f"method-{spec['name']}-cost"))
    if o.funnel:
        fres, fspec = load(o.funnel)
        trace(events(o.funnel), name(f"funnel-{fspec['name']}-trace"))
        agree(fres, fspec, name(f"funnel-{fspec['name']}-proxy-vs-screen"))
    if o.bound:
        bres, bspec = load(o.bound)
        old = load(o.bound_before)[0] if o.bound_before else None
        bound_trace(events(o.bound), bres, bspec, name(f"cert-{bspec['name']}-bound"), old)
        if old:
            cost([("screen bound", old), ("certify bound", bres)], name(f"cert-{bspec['name']}-cost"))


if __name__ == "__main__":
    main()
