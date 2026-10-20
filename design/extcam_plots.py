"""Figures of the external-camera studies (design/extcam_validate.py, design/extcam_layout.py)."""

from __future__ import annotations

import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

COLOR = {"under": "#555555", "ext3": "#0072B2", "ext3_fast": "#E69F00", "ext3_ideal": "#009E73", "ring3": "#CC79A7", "ext3_best": "#D55E00", "ext3_listed": "#56B4E9"}


def validation_figure(rows: list[dict], sig: list[dict], path, sensors: list[str]) -> None:
    fig, ax = plt.subplots(1, 3, figsize=(16, 4.6))
    for name in COLOR:
        if name == "under":
            continue
        pts = [r for r in sig if r["layout"] == name and "sz" in r]
        for key, ls in (("sz", "-"), ("sx", "--")):
            ax[0].plot([r["z"] for r in pts], [r[key] for r in pts], ls, color=COLOR[name], label=f"{name} σ{key[1]}" if key == "sz" else None)
    ax[0].set(xlabel="height over the plate (mm)", ylabel="triangulated σ (mm rms)", yscale="log", title="σ of the ball: depth z (solid), x (dashed)")
    ax[0].legend(fontsize=8)
    labels = sorted({(r["kind"], r["label"]) for r in rows}, key=lambda e: (e[0] != "drop", e[1]))
    w = 0.8 / len(sensors)
    for j, s in enumerate(sensors):
        lead = [np.median([r["lead"] for r in rows if r["label"] == lab and r["sensor"] == s]) * 1e3 for _, lab in labels]
        near = [np.nanmedian([r.get("seen_near", math.nan) for r in rows if r["label"] == lab and r["sensor"] == s]) for _, lab in labels]
        ax[1].bar(np.arange(len(labels)) + j * w, lead, w, color=COLOR[s], label=s)
        if s != "under":
            ax[2].bar(np.arange(len(labels)) + j * w, near, w, color=COLOR[s], label=s)
    for a, t, yl in ((ax[1], "lead before impact at the planners' gate", "ms"), (ax[2], "seen by ≥ 2 cameras, last 100 mm above the plate", "share of time")):
        a.set_xticks(np.arange(len(labels)) + 0.4, [lab for _, lab in labels], rotation=60, ha="right", fontsize=8)
        a.set(title=t, ylabel=yl)
    ax[1].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def layout_figure(rows: list[dict], front: list[dict], top3: list[dict], path) -> None:
    """Lead against the last-100-mm coverage of every feasible layout (colour: touch σ, size: coverage of tilted approaches); the Pareto front ringed."""
    fig, ax = plt.subplots(1, 2, figsize=(13, 5))
    x, y = [r["L"] for r in rows], [r["near"] for r in rows]
    sc = ax[0].scatter(x, y, c=[r["touch_mm"] for r in rows], s=[20 + 160 * r["tilt"] for r in rows], cmap="viridis_r", alpha=0.7)
    ax[0].scatter([r["L"] for r in front], [r["near"] for r in front], s=120, facecolors="none", edgecolors="k", label="Pareto front")
    for i, r in enumerate(top3):
        ax[0].annotate(f"#{i + 1}", (r["L"], r["near"]), textcoords="offset points", xytext=(6, 6), fontsize=10, weight="bold")
    fig.colorbar(sc, ax=ax[0], label="touch σ (mm) at 100 ms")
    ax[0].set(xlabel="mean lead / 0.4 s (capped)", ylabel="seen by ≥ 2 cameras, last 100 mm", title="3 rim cameras: layouts searched")
    ax[0].legend()
    ax[1].hist([r["J"] for r in rows], bins=30, color="#0072B2")
    ax[1].set(xlabel="score J", ylabel="layouts", title="distribution of the score")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)
