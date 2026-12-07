"""The study's figures (ident/geomstudy), from main.json and jumps.json, in the academic style (bench/plot_style.py)."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from host.cal import geomfit as GF

COLORS = ("tab:blue", "tab:orange", "tab:green", "tab:red", "tab:purple", "tab:brown")


def distance(st: dict, path: Path) -> None:
    """Each still's worst crank tip (mm) against its distance from home: test filled, train hollow; the error ball; the region."""
    from bench.plot_style import apply_common_style, create_figure, style_axes  # lazy: defers matplotlib
    from space.error import ERR  # lazy: defers numba

    apply_common_style()
    fig, ax, _ = create_figure()
    rows = [r for r in st["rows"] if "skip" not in r]
    tr, te = ([r for r in rows if r["tag"] == t] for t in ("train", "test"))
    ax.scatter(
        [r["spread"] for r in tr], [max(r["tip_mm"]) for r in tr], s=18, linewidths=0.9, facecolors="none", edgecolors="tab:blue", label="train (fitted)"
    )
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


def lash(st: dict, path: Path) -> None:
    """The scanned legs' crank error without the backlash term (deg) against their own load, with the fitted beta/2 tanh(load/BAND)."""
    from bench.plot_style import apply_common_style, create_figure, style_axes  # lazy: defers matplotlib

    apply_common_style()
    fig, ax, _ = create_figure()
    scan = [r for r in st["rows"] if "skip" not in r and r["tag"] == "scan" and r["scan"]]
    x = np.linspace(-30, 30, 241)
    for leg in sorted({r["leg"] for r in scan}):
        sel = [r for r in scan if r["leg"] == leg]
        ax.scatter(
            [r["load"][leg] for r in sel],
            [r["e_geo_deg"][leg] for r in sel],
            s=16,
            color=COLORS[leg],
            label=rf"leg {leg}, $\beta = {st['lash_deg'][leg]:.2f}^\circ$",
        )
        ax.plot(x, st["lash_deg"][leg] / 2 * np.tanh(x / st["band"]), color=COLORS[leg], lw=1.0)
    ax.axvspan(-GF.REGION_LOAD, GF.REGION_LOAD, color="0.5", alpha=0.12, label="kept out of the region")
    ax.set_xlabel(r"leg load (J$^{-T}$ of a unit force down)")
    ax.set_ylabel(r"crank error, no backlash term ($^{\circ}$)")
    ax.set_title("Backlash: error against load")
    ax.legend(loc="lower right", frameon=False, fontsize=10)
    style_axes(ax, grid=True)
    fig.savefig(path, dpi=300, facecolor="white")


def jumps(j: dict, path: Path) -> None:
    """Each leg's crank error as the camera sees it on its symmetric scan (deg; less its own negative side's mean) against its load."""
    from bench.plot_style import apply_common_style, create_figure, style_axes  # lazy: defers matplotlib

    apply_common_style()
    fig, ax, _ = create_figure()
    for x in j["jumps"]:
        if x["jump"] is None or not x["step"] or x["rec"] not in j["figure"]:
            continue
        sel = sorted((r for r in j["rows"] if r["scan"] == x["scan"] and r["leg"] == x["leg"]), key=lambda r: r["load"])
        s, lim = x["step"], j["jump_load"]
        ax.plot(
            [r["load"] for r in sel],
            [r["e"] - x["minus"]["mean"] for r in sel],
            "o-",
            ms=3.5,
            lw=0.8,
            color=COLORS[x["leg"]],
            label=rf"leg {x['leg']}: jump ${x['jump']:.2f}^\circ$, $\beta = {s['beta']:.2f}^\circ$",
        )
        for sgn in (-1, 1):  # (the step-and-slope fit on its side, |load| >= the band)
            L = np.linspace(lim, max(sgn * r["load"] for r in sel), 20) * sgn  # (over that side's own scan only)
            ax.plot(L, s["c"] + s["k"] * L + sgn * s["beta"] / 2 - x["minus"]["mean"], "--", lw=1.0, color=COLORS[x["leg"]])
    lim = j["jump_load"]
    ax.plot([], [], "k--", lw=1.0, label=r"$c + kL + \frac{\beta}{2}\,\mathrm{sign}\,L$")
    ax.axvspan(-lim, lim, color="0.5", alpha=0.12, label=rf"$|L| < {lim:g}$: not fitted")
    ax.set_xlabel(r"leg load (J$^{-T}$ of a unit force down)")
    ax.set_ylabel(r"crank error less its negative side ($^{\circ}$)")
    ax.set_title("Backlash as the camera sees it")
    ax.legend(loc="upper left", frameon=False, fontsize=8)
    style_axes(ax, grid=True)
    fig.savefig(path, dpi=300, facecolor="white")


def draw(st: dict, out: Path, j: dict) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    paths = [out / "distance.png", out / "lash.png", out / "jumps.png"]
    distance(st, paths[0])
    lash(st, paths[1])
    jumps(j, paths[2])
    return paths
