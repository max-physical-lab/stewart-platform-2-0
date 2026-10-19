"""Figures of the Return study (academic format, catching/plots.py's).

reach:    per ball, per incoming throw: the target map (azimuth × distance), σ_L where a strike reaches
          it (one hue, light -> dark = worse), the binding limit's letter where none does
lead:     the shortest lead (s of known flight before the ball reaches the plate) per throw
frontier: the Monte Carlo landing error (p50, p90) against the target distance, per ball
sets:     the achievable set per incoming throw: perfect estimate (reach.json), the camera alone, and with the
          pitcher's launch prior committed early (prior.json: launcher, hand)

    uv run python -m returning.plots [design/out/return] [-o docs/process] [--prefix 344]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from bench.plots import TAB

from .reach import OUT

LETTER = {"strike": "S", "edge": "E", "tilt": "T", "wall": "W", "rate": "V", "accel": "A", "clear": "C", "time": "L",
          "reach": "R"}


def reach(res: dict, out: Path, name: str) -> None:
    balls = list(res)
    n = len(res[balls[0]]["incoming"])
    fig, axes = plt.subplots(len(balls), n, figsize=(2.1 * n, 2.4 * len(balls)), dpi=300, sharex=True, sharey=True,
                             squeeze=False)
    vmax = 150.0
    for i, b in enumerate(balls):
        r = res[b]
        az, D = r["target_az"], r["target_d"]
        for j, inc in enumerate(r["incoming"]):
            ax = axes[i, j]
            grid = np.array([[c["sigma"] if c["ok"] else np.nan for c in row] for row in inc["grid"]])
            im = ax.imshow(grid, origin="lower", cmap="Blues", vmin=0, vmax=vmax, aspect="auto",
                           extent=(-0.5, len(az) - 0.5, -0.5, len(D) - 0.5))
            ax.set_facecolor("#e9e9e9")
            for y, row in enumerate(inc["grid"]):
                for x, c in enumerate(row):
                    if not c["ok"]:
                        ax.text(x, y, LETTER.get(c["binding"], "?"), ha="center", va="center", fontsize=3.6,
                                color="#555555")
            ax.set_title(f"{b}: {inc['label']}\n{inc['speed'] / 1e3:.1f} m/s, {inc['descent_deg']:.0f} deg down",
                         fontsize=5.5)
            ax.set_xticks(range(0, len(az), 4), [f"{a:g}" for a in az[::4]], fontsize=5)
            ax.set_yticks(range(len(D)), [f"{d:g}" for d in D], fontsize=5)
            if i == len(balls) - 1:
                ax.set_xlabel("target azimuth (deg; thrower at 0)", fontsize=5.5)
            if j == 0:
                ax.set_ylabel("target distance (m)", fontsize=5.5)
    cb = fig.colorbar(im, ax=axes, shrink=0.6, pad=0.01)
    cb.set_label("predicted landing error $\\sigma_L$ (mm)", fontsize=6)
    cb.ax.tick_params(labelsize=5)
    fig.text(0.5, 0.005, "gray: no strike reaches it; letter = the binding limit: T tilt cone, W stroke wall, "
             "V crank speed, A acceleration, E plate edge, S impossible strike, C clearance, L lead time, R no contact",
             ha="center", fontsize=5)
    fig.savefig(out / f"{name}.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def lead(res: dict, out: Path, name: str) -> None:
    fig, ax = plt.subplots(figsize=(4.2, 2.6), dpi=300)
    for c, (b, r) in zip(TAB, res.items()):
        labels, need = [], []
        for inc in r["incoming"]:
            ok = [x["lead"] for x in inc["leads"] if x["ok"]]
            labels.append(inc["label"])
            need.append(min(ok) if ok else np.nan)
        x = np.arange(len(labels)) + (0.08 if b == "pingpong" else -0.08)
        ax.plot(x, need, "o", color=c, ms=4, label=b)
        for xi, ni in zip(x, need):
            if not np.isfinite(ni):
                ax.annotate("none", (xi, 0.3), ha="center", fontsize=5, color=c)
    ax.set_xticks(range(len(labels)), labels, fontsize=5.5, rotation=20)
    ax.set_ylabel("shortest lead that strikes (s)", fontsize=6.5)
    ax.set_ylim(0, 0.33)
    ax.set_title("Known flight needed before the ball reaches the plate (target 1 m on, azimuth 180)", fontsize=6.5)
    ax.tick_params(labelsize=6)
    ax.grid(alpha=0.3, lw=0.5)
    ax.legend(fontsize=6, frameon=False)
    fig.tight_layout()
    fig.savefig(out / f"{name}.png", dpi=300)
    plt.close(fig)


def frontier(bench: dict, out: Path, name: str) -> None:
    rows = [r for r in bench["rows"] if r.get("planned") and r.get("contacts") == 1 and r.get("err") is not None]
    fig, ax = plt.subplots(figsize=(4.2, 2.8), dpi=300)
    for c, b in zip(TAB, sorted({r["ball"] for r in rows})):
        ds = sorted({r["d"] for r in rows if r["ball"] == b})
        e = [np.array([r["err"] for r in rows if r["ball"] == b and r["d"] == d]) for d in ds]
        s = [np.median([r["sigma_L"] for r in rows if r["ball"] == b and r["d"] == d]) for d in ds]
        ax.plot(ds, [np.median(x) for x in e], "o-", color=c, lw=1, ms=3, label=f"{b}: p50")
        ax.plot(ds, [np.percentile(x, 90) for x in e], "s--", color=c, lw=0.8, ms=2.5, label=f"{b}: p90")
        ax.plot(ds, s, ":", color=c, lw=0.8, label=f"{b}: plan's $\\sigma_L$")
    ax.set_xlabel("target distance (m)", fontsize=6.5)
    ax.set_ylabel("landing error (mm)", fontsize=6.5)
    ax.set_title("Return on the simulated machine: landing error of the planned strikes", fontsize=6.5)
    ax.tick_params(labelsize=6)
    ax.grid(alpha=0.3, lw=0.5)
    ax.legend(fontsize=5.5, frameon=False, ncol=2)
    fig.tight_layout()
    fig.savefig(out / f"{name}.png", dpi=300)
    plt.close(fig)


def sets(res: dict, prior: dict, out: Path, name: str) -> None:
    from .prior import HIT, score  # noqa: PLC0415
    balls = list(res)
    labels = [i["label"] for i in res[balls[0]]["incoming"]]
    fig, axes = plt.subplots(1, len(balls), figsize=(3.3 * len(balls), 2.6), dpi=300, sharey=True, squeeze=False)
    for ax, b in zip(axes[0], balls):
        bars = {"perfect estimate (0.2 s)": [sum(c["ok"] for row in i["grid"] for c in row) for i in res[b]["incoming"]]}
        for pr in ("launcher", "hand"):
            rows = {r["incoming"]: r for r in prior["rows"] if r["ball"] == b and r["prior"] == pr}
            sc = {k: np.array([score(c, r["on_plate"]) for row in r["cells"] for c in row]) for k, r in rows.items()}
            if pr == "launcher":
                bars["camera alone"] = [int((sc[k][:, 0] >= HIT).sum()) for k in labels]
            bars[f"+ {pr} prior"] = [int((sc[k].max(1) >= HIT).sum()) for k in labels]
        x = np.arange(len(labels))
        w = 0.8 / len(bars)
        for i, ((lab, v), c) in enumerate(zip(bars.items(), TAB)):
            ax.bar(x + (i - (len(bars) - 1) / 2) * w, v, w * 0.9, color=c, label=lab)
        ax.set_xticks(x, labels, rotation=30, ha="right", fontsize=5.5)
        ax.set_title(b, fontsize=6.5)
        ax.tick_params(labelsize=6)
        ax.grid(alpha=0.3, lw=0.5, axis="y")
    axes[0, 0].set_ylabel(f"targets struck (of {len(res[balls[0]]['target_d']) * len(res[balls[0]]['target_az'])})",
                          fontsize=6.5)
    axes[0, 0].legend(fontsize=5, frameon=False)
    fig.suptitle("Return's achievable set: what committing on the launch prior buys (same camera)", fontsize=6.5)
    fig.tight_layout()
    fig.savefig(out / f"{name}.png", dpi=300)
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("src", nargs="?", type=Path, default=OUT)
    ap.add_argument("-o", "--out", type=Path, default=Path("docs/process"))
    ap.add_argument("--prefix", type=int, default=344)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    res = json.loads((a.src / "reach.json").read_text())
    reach(res, a.out, f"{a.prefix}-return-reach-map")
    lead(res, a.out, f"{a.prefix + 1}-return-lead")
    if (a.src / "bench.json").exists():
        frontier(json.loads((a.src / "bench.json").read_text()), a.out, f"{a.prefix + 2}-return-frontier")
    if (a.src / "prior.json").exists():
        sets(res, json.loads((a.src / "prior.json").read_text()), a.out, f"{a.prefix + 3}-return-prior")


if __name__ == "__main__":
    main()
