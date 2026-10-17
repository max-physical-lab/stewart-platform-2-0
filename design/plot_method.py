"""Design-method figures (academic style, bench/plot_style.py), from the
outputs of design/run.mjs (design/out/studies/<name>-<hash>/result.json,
log.jsonl).

    uv run python -m design.plot_method OUT_DIR --line DIR [--before DIR] [--funnel DIR]
        [--prefix N]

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
--prefix N names the files N-…, N+1-… (docs/process numbering).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

from matplotlib.ticker import NullLocator  # noqa: E402

from bench.plot_style import apply_common_style, create_figure, style_axes  # noqa: E402

C = matplotlib.colormaps["viridis"]
LEVEL = {"proxy": (C(0.85), "s", "proxy"), "screen": (C(0.45), "o", "screen"), "certify": (C(0.05), "D", "certify")}


def load(d: Path) -> tuple[dict, dict]:
    return json.loads((d / "result.json").read_text()), json.loads((d / "spec.json").read_text())


def events(d: Path) -> list[dict]:
    return [json.loads(x) for x in (d / "log.jsonl").read_text().splitlines() if x]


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
    ub = [r for r in scr if r.get("ub") is not None]
    ax.plot([r[f] for r in ub], [r["ub"] for r in ub], "v", color="0.55", ms=6, label="upper bound (certify)")
    ax.plot([r[f] for r in scr], [r["Q"] for r in scr], "o", mfc="white", mec=LEVEL["screen"][0], mew=1.4, ms=7, label="screen")
    ax.plot([r[f] for r in cer], [r["Q"] for r in cer], "D", color=LEVEL["certify"][0], ms=6, label="certify")
    ax.axhline((1 - tie) * res["Qmax"], color="0.3", ls="--", lw=1.0, label=f"tie band ({tie:.0%} of best)")
    p = res["pick"]
    ax.plot([p["design"][f]], [p["Q"]], "o", mfc="none", mec="crimson", mew=1.8, ms=15, label="pick")
    q = [r["Q"] for r in scr] + [r["ub"] for r in ub]
    ax.set_ylim(min(q) - 0.45 * (max(q) - min(q)), max(q) + 0.05 * (max(q) - min(q)))  # room for the legend below
    sym, unit = {"gamma": (r"\gamma", "°"), "rho": (r"\rho", "mm"), "beta": (r"\beta", "°")}.get(f, (f, "mm" if f != "scale" else ""))
    save(fig, ax, path, f"${sym}$ ({unit})" if unit else f"${sym}$", r"$Q = J\,(s_{\min}/s_{\min,b})^2$",
         loc="lower right", fontsize=12, handletextpad=0.3, borderaxespad=0.3)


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


def trace(log: list[dict], path: Path) -> None:
    fig, ax, _ = create_figure()
    pts = {L: [] for L in LEVEL}  # funnel.mjs 'scored' events: every boundary design's Q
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


if __name__ == "__main__":
    main()
