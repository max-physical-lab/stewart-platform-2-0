"""Design-study figures (academic style, bench/plot_style.py).

    uv run python -m design.plot_study OUT_DIR study.json|.jsonl... [--e E] [--pick R,BETA,E]
        [--select select.json] [--es E1,E2,...]

Studies are merged per design (r, beta, e): later files add or override
fields, so coverage, full-model and home-only runs of the same design combine
(as design.select: a run without rays never hides coverage, a run with
rays but no full model drops the earlier fullReach).
Figures, versus the pair half-angle beta, one line per joint radius r, at
total crank extension E (default the built one, web/assets/rig.json):
  study_coverage.png    workspace coverage s_min (1 = the whole task workspace)
  study_stiffness.png   worst-case translational stiffness (full model over
                        the poses the design reaches, design.study fullReach)
  study_accel.png       worst-case translational acceleration (same poses)
and over the extensions --es (default every one in the data):
  study_threshold.png   smallest collision-free beta vs r: over every ray with
                        --select (design.threshold via design.select --threshold,
                        required), else at home
  study_frontier.png    with --select: stability min(Kt, Kr) vs coverage
                        relative to the built plate; threshold designs of the
                        extensions; dashed: constant Q = J s^2 (the
                        design.select criterion) through the built plate and
                        through the pick
  study_ridge.png       with --select: along the threshold of each extension,
                        Q, J = min(Kt, Kr) and (s_min / built)^2 vs r; the
                        band marks Q within design.select --tie of the best (a
                        tie goes to the stiffer design), the circle its pick
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

from bench.plot_style import (  # noqa: E402
    SUMMARY_AXES_STYLE,
    apply_common_style,
    create_figure,
    style_axes,
)

CMAP = matplotlib.colormaps["viridis"]
MARKS = "osD^v<>phX*"
RIG = Path(__file__).resolve().parent.parent / "web" / "assets" / "rig.json"
# a study result's coverage fields (design/evaluate.mjs COVERAGE)
COVERAGE = ("valid", "faults", "sMin", "sMean", "sigmaMinWorst", "kappaWorst", "home", "rays", "refine")


def key(x: dict) -> tuple:
    d = x["design"]
    return round(d["r"], 3), round(d["beta"], 3), round(d["e"], 3)


def load(f: Path) -> list[dict]:
    text = f.read_text()
    return [json.loads(line) for line in text.splitlines() if line] if f.suffix == ".jsonl" else json.loads(text)


def merged(files: list[Path]) -> dict[tuple, dict]:
    out: dict[tuple, dict] = {}
    failed = 0
    for f in files:
        for x in load(f):
            failed += bool(x.get("error") or x.get("infeasible"))
            if x.get("error") or x.get("infeasible") or x["design"].get("baseline"):
                continue
            if "radius" in x["design"]:  # the figures compare designs on their smallest disks
                raise SystemExit(f"{f.name}: a design with a fixed plate radius ({x['design']}): plot studies run without --radius")
            k = key(x)
            prev = out.get(k, {})
            if x.get("rays") == [] and prev.get("rays"):  # a home-only run never hides a full one
                x = {k2: v for k2, v in x.items() if k2 not in COVERAGE}
            merged_x = {**prev, **x}
            if x.get("rays") and "fullReach" not in x:  # computed on the earlier rays (as design.select)
                merged_x.pop("fullReach", None)
            out[k] = merged_x
    if failed:
        print(f"{failed} failed or infeasible results left out")
    return out


def colour(i: int, n: int):
    return CMAP(i / max(1, n - 1))


def save(fig, ax, out: Path, name: str, xlabel: str, ylabel: str, log=False, **leg) -> None:
    if log:
        ax.set_yscale("log")
    style_axes(ax, axis_style=SUMMARY_AXES_STYLE, grid=True)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.legend(loc=leg.pop("loc", "best"), frameon=False, **leg)
    fig.savefig(out / name, dpi=300)
    print(out / name)


def versus_beta(rows: dict, e: float, out: Path, pick) -> None:
    at_e = [x for k, x in rows.items() if k[2] == e]
    radii = sorted({key(x)[0] for x in at_e})
    series = [("sMin", None, "study_coverage.png", r"Workspace coverage $s_{\min}$", False),
              ("fullReach", "stiffT", "study_stiffness.png", r"Worst-case stiffness $K_t$ (N/mm)", True),
              ("fullReach", "accT", "study_accel.png", r"Worst-case acceleration $a_t$ (m/s$^2$)", False)]
    for field, sub, name, label, log in series:
        fig, ax, _ = create_figure(dpi=300)
        for i, r in enumerate(radii):
            # full-model figures only where the plate is buildable (an invalid
            # design's reach collapses to home and reads falsely stiff)
            pts = sorted((key(x)[1], x[field][sub] if sub else x[field]) for x in at_e
                         if key(x)[0] == r and field in x and x[field] is not None
                         and (field == "sMin" or x.get("valid")))
            if pts:
                ax.plot(*zip(*pts), marker="o", ms=2.5, lw=1.5, color=colour(i, len(radii)),
                        label=rf"$r = {r:g}$ mm")
        if field == "sMin":
            ax.axhline(1.0, ls="--", lw=1.5, color="black")
        if pick and pick[2] == e and pick in rows and field in rows[pick]:
            y = rows[pick][field][sub] if sub else rows[pick][field]
            ax.plot([pick[1]], [y], marker="o", ms=11, mfc="none", mec="tab:red", mew=1.8, ls="none",
                    label="chosen")
        save(fig, ax, out, name, r"Pair half-angle $\beta$ (deg)", label, log, fontsize=8, ncol=2)


def chosen(have: set, want: list | None) -> list:
    """The extensions to draw: --es (each must be in the data) or all."""
    if want is None:
        return sorted(have)
    if missing := [e for e in want if e not in have]:
        raise SystemExit(f"--es {missing}: not in the data (have {sorted(have)})")
    return want


def threshold(rows: dict, out: Path, sel: dict | None, es: list) -> None:
    """Smallest collision-free beta: over every ray (select.json) or at home."""
    fig, ax, _ = create_figure(dpi=300)
    if sel:
        for i, e in enumerate(es):
            pts = sorted((t["design"]["r"], t["design"]["beta"]) for t in sel["threshold"] if t["design"]["e"] == e)
            ax.plot(*zip(*pts), marker=MARKS[i % len(MARKS)], ms=4, lw=1.5, color=colour(i, len(es)),
                    label=rf"$e = {e:g}$ mm")
        save(fig, ax, out, "study_threshold.png", r"Plate joint radius $r$ (mm)",
             r"Smallest collision-free $\beta$ (deg)")
        return
    for i, e in enumerate(es):
        pts = []
        for r in sorted({k[0] for k in rows if k[2] == e}):
            seq = sorted((k[1], rows[k].get("home", {}).get("violation") is None)
                         for k in rows if k[0] == r and k[2] == e and "home" in rows[k])
            bad = [b for b, ok in seq if not ok]
            free = [b for b, ok in seq if ok and (not bad or b > max(bad))]
            if free:
                pts.append((r, min(free)))
        if pts:
            ax.plot(*zip(*pts), marker=MARKS[i % len(MARKS)], ms=4, lw=1.5, color=colour(i, len(es)),
                    label=rf"$e = {e:g}$ mm")
    save(fig, ax, out, "study_threshold.png", r"Plate joint radius $r$ (mm)",
         r"Smallest $\beta$ collision-free at home (deg)")


def frontier(sel: dict, out: Path, pick, es: list) -> None:
    """Stability vs coverage relative to the built plate; threshold designs per e."""
    fig, ax, _ = create_figure(dpi=300)
    ax.plot([r["sMin"] for r in sel["rows"]], [r["J"] for r in sel["rows"]], marker="o", ms=2, ls="none",
            color="0.75", label="valid designs")
    for i, e in enumerate(es):
        pts = [(t["sMin"], t["J"]) for t in sel["threshold"] if t["design"]["e"] == e and not t.get("missing")]
        ax.plot(*zip(*pts), marker=MARKS[i % len(MARKS)], ms=4, ls="none", color=colour(i, len(es)),
                label=rf"smallest $\beta$, $e = {e:g}$ mm")
    s0 = sel["base"]["sMin"]
    grid = [0.25 + 0.01 * k for k in range(100)]
    hit = [r for r in sel["rows"] if pick and key({"design": r["design"]}) == pick]
    for q, lab in [(1.0, "built plate")] + ([(hit[0]["Q"], "pick")] if hit else []):
        ax.plot(grid, [q * s0 ** 2 / s ** 2 for s in grid], ls="--", lw=1.0, color="black",
                label=rf"$Q = {q:.2f}$ ({lab})")
    ax.plot([s0], [1.0], marker="*", ms=12, ls="none", color="black", label="built plate")
    if hit:
        ax.plot([hit[0]["sMin"]], [hit[0]["J"]], marker="o", ms=12, mfc="none", mec="tab:red", mew=1.8,
                ls="none", label="chosen")
    ax.set_ylim(0, 1.15 * max(r["J"] for r in sel["rows"]))
    ax.set_xlim(0.25, 1.25)
    save(fig, ax, out, "study_frontier.png", r"Workspace coverage $s_{\min}$",
         r"Stability $\min(K_t, K_r)$ / built plate", fontsize=7, loc="upper right")


def ridge(sel: dict, out: Path, es: list) -> None:
    """Q = J (s/s0)^2 and its two factors along the threshold, per extension."""
    fig, ax, _ = create_figure(dpi=300)
    s0 = sel["base"]["sMin"]
    rows = [t for t in sel["threshold"] if not t.get("missing")]
    best, tie = max(t["Q"] for t in rows), sel["tie"]
    ax.axhspan((1 - tie) * best, best, color="0.9", lw=0, label=rf"$Q$ within {tie:.0%} of the best")
    for i, e in enumerate(es):
        pts = sorted((t["design"]["r"], t["Q"], t["J"], (t["sMin"] / s0) ** 2) for t in rows if t["design"]["e"] == e)
        c = colour(i, len(es))
        sfx = rf", $e = {e:g}$ mm" if len(es) > 1 else ""
        for k, (ls, mk, lab) in enumerate([("-", "o", "$Q$"), ("--", "s", r"$J = \min(K_t, K_r)$"),
                                          (":", "^", r"$(s_{\min}/s_{\min,0})^2$")], start=1):
            ax.plot([p[0] for p in pts], [p[k] for p in pts], ls=ls, marker=mk, ms=4, lw=1.5, color=c, label=lab + sfx)
    hit = [sel["pick"]] if sel.get("pick") else []
    if hit:
        ax.plot([hit[0]["design"]["r"]], [hit[0]["Q"]], marker="o", ms=12, mfc="none", mec="tab:red", mew=1.8,
                ls="none", label="chosen")
    b = sel["base"]["design"]
    ax.text(0.2, 0.03, rf"reference: $r = {b['r']:.4g}$ mm, $\beta = {b['beta']:.4g}^\circ$, $e = {b['e']:g}$ mm",
            transform=ax.transAxes, fontsize=7, va="bottom")
    save(fig, ax, out, "study_ridge.png", r"Plate joint radius $r$ (mm)", "Relative to the reference",
         fontsize=7, loc="lower right")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("studies", nargs="+", type=Path)
    ap.add_argument("--e", type=float, help="total crank extension (default: the built one)")
    ap.add_argument("--es", type=lambda s: [float(v) for v in s.split(",")], help="extensions in the threshold/frontier figures")
    ap.add_argument("--pick", type=lambda s: tuple(round(float(v), 3) for v in s.split(",")))
    ap.add_argument("--select", type=Path, help="design.select --json output")
    a = ap.parse_args()
    if a.pick is not None and len(a.pick) != 3:
        ap.error("--pick R,BETA,E")
    if a.e is None:
        if "crank_extension" not in (rig := json.loads(RIG.read_text())):
            ap.error(f"{RIG} has no crank_extension: run `npm run build`")
        a.e = rig["crank_extension"]
    rows = merged(a.studies)
    if a.pick is not None and a.pick not in rows:
        ap.error(f"--pick {a.pick}: no such design in the data")
    if a.pick is not None and a.pick[2] != round(a.e, 3):
        ap.error(f"--pick {a.pick}: its extension differs from --e {a.e}")
    sel = json.loads(a.select.read_text()) if a.select else None
    if sel is not None and any("radius" in r["design"] for r in sel["rows"]):
        ap.error(f"{a.select}: rows with a fixed plate radius; the figures compare designs on their smallest disks")
    if sel is not None and not sel.get("threshold"):
        ap.error(f"{a.select}: no threshold table (run design.select with --threshold)")
    if sel is not None and not sel["rows"]:
        ap.error(f"{a.select}: no valid designs")
    if sel is not None and (all(t.get("missing") for t in sel["threshold"]) or "tie" not in sel):
        ap.error(f"{a.select}: no threshold design with full-model data, or no tie (re-run design.select)")
    if sel is not None and a.pick is not None and not any(key({"design": r["design"]}) == a.pick for r in sel["rows"]):
        ap.error(f"--pick {a.pick}: not a valid design in {a.select}")
    if sel is not None and (missing := [t["design"] for t in sel["threshold"] if t.get("missing")]):
        print(f"threshold designs without full-model data, left out of the frontier: {missing}")
    # every input checked before the first figure is written
    if not any(k[2] == round(a.e, 3) for k in rows):
        ap.error(f"--e {a.e}: no design at this extension (have {sorted({k[2] for k in rows})})")
    es_thr = chosen({t["design"]["e"] for t in sel["threshold"]} if sel else {k[2] for k in rows}, a.es)
    es_front = chosen({t["design"]["e"] for t in sel["threshold"] if not t.get("missing")}, a.es) if sel else []
    apply_common_style()
    a.out.mkdir(parents=True, exist_ok=True)
    versus_beta(rows, round(a.e, 3), a.out, a.pick)
    threshold(rows, a.out, sel, es_thr)
    if sel:
        frontier(sel, a.out, a.pick, es_front)
        ridge(sel, a.out, es_front)


if __name__ == "__main__":
    main()
