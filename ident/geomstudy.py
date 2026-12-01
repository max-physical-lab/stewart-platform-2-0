"""The geometric identification study of 12-01 (docs/geometric-identification.md), reproduced from its frozen records: model B
(CAD's legs, each crank's zero, each drive's backlash: host/cal/geomfit.py) fitted on the records' train and home stills from the
store they were taken in, then every still and every scan step judged by the camera:

    rows    per still: record, tag (train | test | home | scan), the camera's pose, its distance from home (geomfit `spread`), each leg's
            load (kin/lash.py, the fitted legs), the crank error (deg: the camera's pose through the model, less the encoders), the same
            without the backlash term (what the backlash has to explain), the crank tip's displacement (mm)
    region  geomfit's region cards on the test stills, and the verdict
    plots   distance.png: each still's worst crank tip against its distance from home, the error ball and the region;
            lash.png: the scanned legs' error without the backlash term against their load, with the fitted beta/2 tanh(load/BAND)

    uv run python -m ident.geomstudy [--data DIR] [--recs geom-1201d,geom-1201f,geom-1201h,geom-1201i] [--plots-only]
    (the fit is minutes: on felix, sh tools/run.sh 2 uv run python -m ident.geomstudy)
Out: DIR/study.json (the rows, the cards, the fitted blocks) and DIR/plots/. --plots-only redraws from study.json."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from host.cal import geomfit as GF
from host.cal import geomsolve as ID
from kin import lash as LA

DATA = Path(__file__).resolve().parents[1] / "bench" / "results" / "2026-12-01-geomid"
RECS = ("geom-1201d", "geom-1201f", "geom-1201h", "geom-1201i")  # the four records taken in one encoder frame (rev 88, same zero, turns)
SCAN = "scan-*.jsonl"  # a record's controlled scans: one leg's load swept through its change (geom-1201d)


def rows_of(dirs: list[Path]) -> list[dict]:
    """Every record's stills, then its scans tagged scan (not fitted, not held out: the backlash's picture)."""
    _, rows, _ = GF.load(dirs)
    for d in dirs:
        for f in sorted(d.glob(SCAN)):
            rows += [{**json.loads(x), "tag": "scan", "rec": d.name} for x in f.read_text().splitlines() if x.strip()]
    return [r for r in rows if len(r.get("ids", [])) >= GF.MIN_CORNERS]


def judge(prob: ID.Problem, values: dict, rows: list[dict]) -> list[dict]:
    """Each row as the camera sees it on the fitted model (a row whose pose the camera does not give, or a leg does not reach, is left out
    with its reason)."""
    ik = prob.ik(values)
    geo = getattr(ik, "geo", ik)  # (the legs: the backlash's term is judged apart)
    out = []
    for r in rows:
        s = GF.still(r)
        try:
            q, pose = ID.camera_view(prob, values, "board", s.obs["board"])
            q_geo, ok = geo.reach(pose)
            load = LA.load(geo, pose, q_geo) if ok.all() else np.full(6, np.nan)
        except (ValueError, np.linalg.LinAlgError) as e:
            out.append({"rec": r["rec"], "tag": r["tag"], "skip": f"{type(e).__name__}: {e}"})
            continue
        e = q - s.q
        out.append({"rec": r["rec"], "tag": r["tag"], "leg": r.get("leg"), "pose": pose.round(4).tolist(),
                    "spread": round(float(GF.spread(pose)), 4), "load": np.round(load, 3).tolist(),
                    "e_deg": np.degrees(e).round(4).tolist(), "e_geo_deg": np.degrees(q_geo - s.q).round(4).tolist(),
                    "tip_mm": (np.abs(e) * geo.c).round(4).tolist()})
    return out


def study(data: Path, recs: list[str], max_nfev: int = 300) -> dict:
    from host.served.realtwin import rig_of

    dirs = [data / "records" / r for r in recs]
    doc = json.loads((data / "start-calibration.json").read_text())
    heads, rows, _ = GF.load(dirs)
    res = GF.fit(doc, rig_of(), rows, max_nfev, log=lambda s: print(s, flush=True))
    f = res["fit"]
    m = f.values[ID.MECH]
    return {"recs": recs, "encoders": [{k: h.get(k) for k in ("rev", "zero", "turns", "seed", "rho")} for h in heads],
            "stills": {"train": res["train"], "test": res["test"]}, "held_out": res["held"], "before": res["before"],
            "region": res["region"], "accepted": res["accepted"], "why": res["why"], "cad": res["cad"], "px_rms": f.px_rms,
            "zero_deg": np.degrees(m["zero"]).round(4).tolist(), "lash_deg": np.degrees(m["lash"]).round(4).tolist(),
            "band": LA.BAND, "half": GF.HALF.tolist(), "gauge": gauge(res["prob"], f.values),
            "rows": judge(res["prob"], f.values, rows_of(dirs))}


def gauge(prob: ID.Problem, values: dict) -> dict:
    """What the camera cannot tell apart from the zeros (the common mode: every crank turned the same way lifts the plate, and a camera
    moved the same way sees the same board): the fitted camera less the store's (eye mm, turn deg), and the pose the fitted machine
    stands at when its encoders read CAD's IK of home (the plate's move when the fit is applied, mm and deg)."""
    from space.scene import home_pose

    home, ik0 = home_pose(), prob.ik0
    if ik0 is None:
        raise ValueError("gauge: the problem has no mechanism")
    q = ik0.reach(home)[0]
    moved = prob.ik(values).forward(q, guess=home, chord=False) - home
    return {"camera": (np.asarray(values["board"]["camera"]) - np.asarray(prob.values["board"]["camera"])).round(3).tolist(),
            "home_moves": moved.round(3).tolist()}


def plot_distance(st: dict, path: Path) -> None:
    """Each still's worst crank tip (mm) against its distance from home: test filled, train hollow; the error ball; the region."""
    from bench.plot_style import apply_common_style, create_figure, style_axes
    from space.error import ERR

    apply_common_style()
    fig, ax, _ = create_figure()
    rows = [r for r in st["rows"] if "skip" not in r and r["tag"] in ("train", "test")]
    tr, te = ([r for r in rows if r["tag"] == t] for t in ("train", "test"))
    ax.scatter([r["spread"] for r in tr], [max(r["tip_mm"]) for r in tr], s=18, linewidths=0.9, facecolors="none", edgecolors="tab:blue",
               label="train (fitted)")
    ax.scatter([r["spread"] for r in te], [max(r["tip_mm"]) for r in te], s=18, color="tab:orange", label="test (held out)")
    ax.axhline(ERR["e"], color="k", ls="--", lw=1.0, label=r"error ball $e$")
    if (rho := st["region"]["rho"]) is not None:
        ax.axvspan(0, rho, color="tab:green", alpha=0.12, label=rf"region $\rho = {rho}$")
    ax.set_xlabel(r"distance from home $\rho$ (share of the box)")
    ax.set_ylabel(r"worst crank tip error (mm)")
    ax.set_title("Model B: error against distance")
    ax.set_xlim(0, None)
    ax.set_ylim(0, None)
    ax.legend(loc="upper left", frameon=False)
    style_axes(ax, grid=True)
    fig.savefig(path, dpi=300, facecolor="white")


def plot_lash(st: dict, path: Path) -> None:
    """The scanned legs' crank error without the backlash term (deg) against their own load, with the fitted beta/2 tanh(load/BAND)."""
    from bench.plot_style import apply_common_style, create_figure, style_axes

    apply_common_style()
    fig, ax, _ = create_figure()
    scan = [r for r in st["rows"] if "skip" not in r and r["tag"] == "scan"]
    colors = ("tab:blue", "tab:orange", "tab:green", "tab:red", "tab:purple", "tab:brown")
    x = np.linspace(-30, 30, 241)
    for leg in sorted({r["leg"] for r in scan}):
        sel = [r for r in scan if r["leg"] == leg]
        L = np.array([r["load"][leg] for r in sel])
        E = np.array([r["e_geo_deg"][leg] for r in sel])
        ax.scatter(L, E, s=16, color=colors[leg], label=rf"leg {leg}, $\beta = {st['lash_deg'][leg]:.2f}^\circ$")
        ax.plot(x, st["lash_deg"][leg] / 2 * np.tanh(x / st["band"]), color=colors[leg], lw=1.0)
    ax.axvspan(-GF.REGION_LOAD, GF.REGION_LOAD, color="0.5", alpha=0.12, label="kept out of the region")
    ax.set_xlabel(r"leg load (J$^{-T}$ of a unit force down)")
    ax.set_ylabel(r"crank error, no backlash term ($^{\circ}$)")
    ax.set_title("Backlash: error against load")
    ax.legend(loc="lower right", frameon=False, fontsize=10)
    style_axes(ax, grid=True)
    fig.savefig(path, dpi=300, facecolor="white")


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--data", type=Path, default=DATA)
    ap.add_argument("--recs", default=",".join(RECS))
    ap.add_argument("--max-nfev", type=int, default=300)
    ap.add_argument("--plots-only", action="store_true", help="redraw from DIR/study.json")
    a = ap.parse_args()
    out = a.data / "study.json"
    if a.plots_only:
        st = json.loads(out.read_text())
    else:
        st = study(a.data, a.recs.split(","), a.max_nfev)
        out.write_text(json.dumps(st, indent=1))
    (a.data / "plots").mkdir(exist_ok=True)
    plot_distance(st, a.data / "plots" / "distance.png")
    plot_lash(st, a.data / "plots" / "lash.png")
    print(json.dumps({k: st[k] for k in ("held_out", "region", "accepted", "why", "zero_deg", "lash_deg", "gauge")}), flush=True)


if __name__ == "__main__":
    main()
